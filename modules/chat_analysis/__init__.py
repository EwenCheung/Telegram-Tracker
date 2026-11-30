"""chat-analysis: analyse a Telegram chat - from your account (/analyse) or an exported result.json sent to the bot.

Each chat's report is saved (analysing it again replaces it) and shown on the dashboard's "Chat analysis" tab.
Optional AI summary through any OpenAI-compatible API: AI_API_KEY, AI_MODEL, AI_BASE_URL (default: OpenAI).
"""
import asyncio
import json
import os
import urllib.request
from datetime import datetime, timedelta
from urllib.parse import quote

from telethon import Button, types, utils

from core.db import to_datetime

from . import analysis, sources

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_MESSAGES = 50_000   # ponytail: sized for Render free (512 MB RAM); raise it on a bigger instance
MAX_FILE_MB = 25        # ponytail: parsing JSON takes ~10x its size in memory; Render free has 512 MB
RANGES = [('7 days', 7), ('30 days', 30), ('1 year', 365), ('All time', 0)]
AI_MAX_CHARS = 24_000   # ponytail: the AI only reads the most recent messages that fit in this many characters
AI_PROMPT = ('You summarise a Telegram chat for its owner. From the messages below, write: the main topics, notable '
             'events, plans or decisions, the overall tone, and one line on each main participant. Use short headings '
             'and bullet points. Be specific and only state what the messages show.')
WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


def setup(app):
    ChatAnalysis(app)


class ChatAnalysis:

    def __init__(self, app):
        self.app = app
        with open(os.path.join(HERE, 'schema.sql')) as f:
            app.db.apply_schema(f.read())
        self._lock = asyncio.Lock()  # one analysis at a time, to stay within memory
        self._task = None

        app.command('analyse', 'Analyse a chat', '[chat name]')(self.cmd_analyse)
        app.button('ca')(self.on_button)
        app.on_file(self.on_file)
        app.page('/chat-analysis/', 'Chat analysis', os.path.join(HERE, 'dashboard.html'))
        app.api('/chat-analysis/api/list', self.api_list)
        app.api('/chat-analysis/api/report', self.api_report)
        app.api('/chat-analysis/api/report', self.api_delete, method='DELETE')
        app.api('/chat-analysis/api/import', self.api_import, method='POST')

    # --- Bot: /analyse -> pick a chat -> pick a period ---

    async def cmd_analyse(self, event, arg: str):
        dialogs = await self.app.client.get_dialogs(limit=300 if arg else 10)
        if arg:
            q = arg.lower().lstrip('@')
            dialogs = [d for d in dialogs if q in d.name.lower()
                       or q == (getattr(d.entity, 'username', None) or '').lower()][:10]
            if not dialogs:
                entity = await self.app.resolve(arg)
                if entity is None:
                    await event.reply(f'No chat matching "{arg}".')
                    return
                await event.reply(f'Analyse {utils.get_display_name(entity)} - which period?',
                                  buttons=self._periods(utils.get_peer_id(entity)))
                return
        await event.reply('Which chat? Use /analyse <name> to search, or send me an exported result.json.',
                          buttons=[[Button.inline(d.name[:40] or str(d.id), f'ca:pick:{d.id}')] for d in dialogs])

    @staticmethod
    def _periods(chat_id: int):
        b = [Button.inline(label, f'ca:run:{chat_id}:{days}') for label, days in RANGES]
        return [b[:2], b[2:]]

    async def on_button(self, event, data: str):
        await event.answer()
        action, _, rest = data.partition(':')
        if action == 'pick':
            entity = await self.app.client.get_entity(int(rest))
            await event.edit(f'Analyse {utils.get_display_name(entity)} - which period?',
                             buttons=self._periods(int(rest)))
        elif action == 'run':
            chat_id, days = map(int, rest.split(':'))
            await self._start(event.edit, self._analyse_chat(event.edit, chat_id, days))

    async def on_file(self, event):
        if not (event.file.name or '').lower().endswith('.json'):
            return
        if (event.file.size or 0) > MAX_FILE_MB * 2 ** 20:
            await event.reply(f'That file is over {MAX_FILE_MB} MB. Export a shorter period, without media.')
            return
        status = await event.reply('Reading export…')
        await self._start(status.edit, self._analyse_file(status.edit, event))

    async def _start(self, say, job):
        """Run `job` in the background so the bot stays responsive; report failures in the chat."""
        if self._lock.locked():
            job.close()
            await say(BUSY)
            return
        await self._lock.acquire()  # taken now, so a second request can't slip in before the job starts

        async def run():
            try:
                await job
            except Exception as e:
                await say(f'❌ Analysis failed: {e}')
            finally:
                self._lock.release()
        self._task = asyncio.ensure_future(run())

    async def _analyse_chat(self, say, chat_id: int, days: int):
        entity = await self.app.client.get_entity(chat_id)
        title = utils.get_display_name(entity)
        since = datetime.now().astimezone() - timedelta(days=days) if days else None
        msgs, read = [], 0
        await say(f'Reading {title}…')
        async for m in self.app.client.iter_messages(entity, limit=MAX_MESSAGES):  # newest first
            if since and m.date < since:
                break
            read += 1
            if read % 2000 == 0:
                await say(f'Reading {title}… {read:,} messages')
            msg = sources.from_telethon(m)
            if msg:
                msgs.append(msg)
        source = 'Telegram, ' + (f'last {days} days' if days else 'all time')
        await self._finish(say, f'tg:{chat_id}', title, isinstance(entity, types.User), source, msgs,
                           capped=read >= MAX_MESSAGES)

    async def _analyse_file(self, say, event):
        raw = await event.download_media(file=bytes)
        loop = asyncio.get_running_loop()
        key, title, private, msgs, capped = await loop.run_in_executor(None, parse_export, raw)
        await self._finish(say, key, title, private, 'Imported export', msgs, capped)

    async def _build(self, key, title, private, source, msgs, capped, say=None) -> dict:
        """Analyse, add the AI summary if configured, save. Slow parts run in a thread so tracking keeps going."""
        say = say or _quiet
        await say(f'Analysing {len(msgs):,} messages…')
        loop = asyncio.get_running_loop()
        report = await loop.run_in_executor(None, analysis.analyse, msgs, private)
        report.update(title=title, source=source, capped=capped, ai_summary=None, ai_error=None)
        if os.getenv('AI_API_KEY'):
            await say('Writing AI summary…')
            try:
                report['ai_summary'] = await loop.run_in_executor(None, ai_summary, title, msgs)
            except Exception as e:
                report['ai_error'] = str(e)
        self.save(key, title, source, report)
        return report

    async def _finish(self, say, key, title, private, source, msgs, capped):
        report = await self._build(key, title, private, source, msgs, capped, say)
        link = self.app.dashboard_link('/#/chat-analysis/?id=' + quote(key))
        await say(summary_text(report), buttons=[Button.url('Open full report', link)] if link else None)

    async def api_import(self, query: dict, body: bytes):
        """Dashboard upload of a Telegram Desktop result.json. Returns {'id'} or {'error'}."""
        if self._lock.locked():
            return {'error': BUSY}
        async with self._lock:
            try:
                loop = asyncio.get_running_loop()
                key, title, private, msgs, capped = await loop.run_in_executor(None, parse_export, body)
                await self._build(key, title, private, 'Imported export', msgs, capped)
            except Exception as e:
                return {'error': str(e)}
        return {'id': key}

    # --- Saved reports ---

    def save(self, key: str, title: str, source: str, report: dict):
        db = self.app.db
        db.execute('DELETE FROM chat_analysis_reports WHERE id = ?', (key,))
        db.execute('INSERT INTO chat_analysis_reports (id, title, source, messages, created, report) '
                   'VALUES (?, ?, ?, ?, ?, ?)',
                   (key, title, source, report['overview']['messages'], datetime.now().astimezone(), json.dumps(report)))
        db.commit()

    def api_list(self, query: dict):
        rows = self.app.db.execute('SELECT id, title, source, messages, created FROM chat_analysis_reports '
                                   'ORDER BY created DESC').fetchall()
        return [{'id': r['id'], 'title': r['title'], 'source': r['source'], 'messages': r['messages'],
                 'created': to_datetime(r['created']).isoformat()} for r in rows]

    def api_report(self, query: dict):
        r = self.app.db.execute('SELECT report, created FROM chat_analysis_reports WHERE id = ?',
                                (query.get('id', ''),)).fetchone()
        if r is None:
            return {'error': 'Report not found'}
        return {**json.loads(r['report']), 'created': to_datetime(r['created']).isoformat()}

    def api_delete(self, query: dict):
        self.app.db.execute('DELETE FROM chat_analysis_reports WHERE id = ?', (query.get('id', ''),))
        self.app.db.commit()
        return {'ok': True}


BUSY = 'Another analysis is still running - try again when it finishes.'


async def _quiet(*args, **kwargs):
    pass


def parse_export(raw: bytes):
    """result.json bytes -> (report id, title, private, messages, capped). Keeps the most recent MAX_MESSAGES."""
    try:
        data = json.loads(raw)
    except ValueError:
        raise ValueError('That file is not valid JSON. Export the chat from Telegram Desktop with format JSON.')
    title, private, chat_id, msgs = sources.from_export(data)
    if not msgs:
        raise ValueError('No messages in this export')
    capped = len(msgs) > MAX_MESSAGES
    msgs = sorted(msgs, key=lambda m: m.time)[-MAX_MESSAGES:]
    return f'file:{chat_id if chat_id is not None else title[:50]}', title, private, msgs, capped


def _duration(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f'{h}h {m}m' if h else f'{m}m {s}s' if m else f'{s}s'


def summary_text(r: dict) -> str:
    """Short report for the bot chat; the full one is on the dashboard."""
    o = r['overview']
    first, last = datetime.fromisoformat(o['first']), datetime.fromisoformat(o['last'])
    lines = [f"📊 {r['title']}",
             f"{o['messages']:,} messages over {o['span_days']} day{'s' if o['span_days'] != 1 else ''} "
             f"({first:%d %b %Y} – {last:%d %b %Y})",
             'Most active: ' + ', '.join(f"{m['name']} {m['share']:.0%}" for m in r['members'][:3]),
             f"Busiest: {WEEKDAYS[o['peak_weekday']]}s around {o['peak_hour']:02d}:00 · {o['style']}"]
    if r['private'] and len(r['members']) == 2:
        starter = max(r['members'], key=lambda m: m['started'])
        lines.append(f"Starts conversations more: {starter['name']} ({starter['started']} of {o['conversations']})")
        replied = [m for m in r['members'] if m['reply_median'] is not None]
        if replied:
            fast = min(replied, key=lambda m: m['reply_median'])
            lines.append(f"Replies faster: {fast['name']} (typically {_duration(fast['reply_median'])})")
    if r['capped']:
        lines.append(f'⚠️ Only the latest {MAX_MESSAGES:,} messages were analysed')
    if r['ai_error']:
        lines.append(f"⚠️ AI summary failed: {r['ai_error']}")
    elif r['ai_summary']:
        lines.append('🤖 AI summary is in the full report')
    return '\n'.join(lines)


def ai_summary(title: str, msgs) -> str:
    """Summary from any OpenAI-compatible chat-completions API. Sends the most recent messages to that provider."""
    model = os.getenv('AI_MODEL')
    if not model:
        raise ValueError('set AI_MODEL next to AI_API_KEY')
    lines, size = [], 0
    for m in sorted(msgs, key=lambda m: m.time, reverse=True):
        if m.text:
            line = f'[{m.time:%Y-%m-%d %H:%M}] {m.name}: {m.text}'
            size += len(line) + 1
            if size > AI_MAX_CHARS:
                break
            lines.append(line)
    body = {'model': model, 'messages': [
        {'role': 'system', 'content': AI_PROMPT},
        {'role': 'user', 'content': f'Chat: {title}\n\n' + '\n'.join(reversed(lines))}]}
    base = os.getenv('AI_BASE_URL', 'https://api.openai.com/v1').rstrip('/')
    request = urllib.request.Request(base + '/chat/completions', json.dumps(body).encode(), {
        'Authorization': 'Bearer ' + os.environ['AI_API_KEY'], 'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)['choices'][0]['message']['content'].strip()
