"""chat-analysis: analyse a Telegram chat - from your account (/analyse) or an exported result.json sent to the bot.

Each chat's report is saved (analysing it again replaces it) and shown on the dashboard's "Chat analysis" tab,
together with the analysed messages, so the AI insight and Ask AI can read the chat later.
AI features use any OpenAI-compatible API: AI_API_KEY, AI_MODEL, AI_BASE_URL (default: OpenAI) - see ai.py.
"""
import asyncio
import json
import os
from datetime import datetime, timedelta
from urllib.parse import quote

from telethon import Button, types, utils

from core.db import to_datetime

from . import ai, analysis, sources
from .ai import ai_summary  # noqa: F401 - part of the module's interface

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_MESSAGES = 50_000   # ponytail: sized for Render free (512 MB RAM); raise it on a bigger instance
MAX_FILE_MB = 25        # ponytail: parsing JSON takes ~10x its size in memory; Render free has 512 MB
RANGES = [('7 days', 7), ('30 days', 30), ('1 year', 365), ('All time', 0)]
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
        self._cache = (None, None)  # (report id, messages) - the last chat the AI read

        app.command('analyse', 'Analyse a chat', '[chat name]')(self.cmd_analyse)
        app.button('ca')(self.on_button)
        app.on_file(self.on_file)
        app.page('/chat-analysis/', 'Chat analysis', os.path.join(HERE, 'dashboard.html'))
        app.api('/chat-analysis/api/list', self.api_list)
        app.api('/chat-analysis/api/report', self.api_report)
        app.api('/chat-analysis/api/report', self.api_delete, method='DELETE')
        app.api('/chat-analysis/api/import', self.api_import, method='POST')
        app.api('/chat-analysis/api/chats', self.api_chats)
        app.api('/chat-analysis/api/analyse', self.api_analyse, method='POST')
        app.api('/chat-analysis/api/insight', self.api_insight, method='POST')
        app.api('/chat-analysis/api/ask', self.api_ask, method='POST')
        app.api('/chat-analysis/api/conversation', self.api_conversation)
        app.api('/chat-analysis/api/conversation', self.api_clear_conversation, method='DELETE')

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
        me = str((await self.app.client.get_me()).id)
        await self._finish(say, f'tg:{chat_id}', title, isinstance(entity, types.User), source, msgs,
                           capped=read >= MAX_MESSAGES, me=me)
        return f'tg:{chat_id}'

    async def _analyse_file(self, say, event):
        raw = await event.download_media(file=bytes)
        loop = asyncio.get_running_loop()
        key, title, private, msgs, capped = await loop.run_in_executor(None, parse_export, raw)
        await self._finish(say, key, title, private, 'Imported export', msgs, capped)

    async def _build(self, key, title, private, source, msgs, capped, say=None, me=None) -> dict:
        """Analyse, add the AI summary if configured, save. Slow parts run in a thread so tracking keeps going."""
        say = say or _quiet
        await say(f'Analysing {len(msgs):,} messages…')
        loop = asyncio.get_running_loop()
        report = await loop.run_in_executor(None, analysis.analyse, msgs, private)
        report.update(title=title, source=source, capped=capped, ai_summary=None, ai_error=None)
        report['me'] = me or guess_me(report)  # whose point of view the AI takes; changeable on the dashboard
        if ai.enabled():
            await say('Writing AI summary…')
            try:
                report['ai_summary'] = await loop.run_in_executor(None, ai.ai_summary, title, msgs)
            except Exception as e:
                report['ai_error'] = str(e)
        packed = await loop.run_in_executor(None, sources.pack, sorted(msgs, key=lambda m: m.time))
        self.save(key, title, source, report, packed)
        return report

    async def _finish(self, say, key, title, private, source, msgs, capped, me=None):
        report = await self._build(key, title, private, source, msgs, capped, say, me)
        link = self.app.dashboard_link('/#/chat-analysis/?id=' + quote(key))
        await say(summary_text(report), buttons=[Button.url('Open full report', link)] if link else None)

    async def api_chats(self, query: dict):
        """Your recent chats for the dashboard's "Analyse a chat" picker; ?q= searches by name."""
        q = query.get('q', '').strip().lower().lstrip('@')
        dialogs = await self.app.client.get_dialogs(limit=300 if q else 40)
        if q:
            dialogs = [d for d in dialogs if q in (d.name or '').lower()
                       or q == (getattr(d.entity, 'username', None) or '').lower()]
        done = {r['id'] for r in self.app.db.execute('SELECT id FROM chat_analysis_reports').fetchall()}
        return {'chats': [{'id': d.id, 'name': d.name or str(d.id),
                           'kind': 'private' if isinstance(d.entity, types.User) else 'group',
                           'analysed': f'tg:{d.id}' in done} for d in dialogs[:40]]}

    async def api_analyse(self, query: dict, body: bytes):
        """Dashboard version of /analyse: streams progress lines, then {'type': 'done', 'id'}."""
        if self._lock.locked():
            yield {'type': 'error', 'message': BUSY}
            return
        request = json.loads(body or b'{}')
        try:
            chat_id, days = int(request['chat_id']), int(request.get('days', 30))
        except (KeyError, TypeError, ValueError):
            yield {'type': 'error', 'message': 'Pick a chat'}
            return
        events = asyncio.Queue()

        async def say(text, buttons=None):
            await events.put({'type': 'progress', 'text': text.split('\n')[0]})

        async def job():  # keeps running even if the page is closed; the report is saved either way
            async with self._lock:
                try:
                    await events.put({'type': 'done', 'id': await self._analyse_chat(say, chat_id, days)})
                except Exception as e:
                    await events.put({'type': 'error', 'message': str(e)})
        self._task = asyncio.ensure_future(job())
        while True:
            event = await events.get()
            yield event
            if event['type'] in ('done', 'error'):
                return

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

    def save(self, key: str, title: str, source: str, report: dict, packed: bytes = None):
        """Save a new report (replacing this chat's old one, its messages and its Ask AI conversation)."""
        db = self.app.db
        self._forget(key)
        db.execute('INSERT INTO chat_analysis_reports (id, title, source, messages, created, report) '
                   'VALUES (?, ?, ?, ?, ?, ?)',
                   (key, title, source, report['overview']['messages'], datetime.now().astimezone(), json.dumps(report)))
        if packed is not None:
            db.execute('INSERT INTO chat_analysis_messages (id, data) VALUES (?, ?)', (key, packed))
        db.commit()

    def _forget(self, key: str):
        for table in ('chat_analysis_reports', 'chat_analysis_messages', 'chat_analysis_conversations'):
            self.app.db.execute(f'DELETE FROM {table} WHERE id = ?', (key,))
        if self._cache[0] == key:
            self._cache = (None, None)

    def _report(self, key: str):
        r = self.app.db.execute('SELECT report FROM chat_analysis_reports WHERE id = ?', (key,)).fetchone()
        return json.loads(r['report']) if r else None

    def _update_report(self, key: str, report: dict):
        self.app.db.execute('UPDATE chat_analysis_reports SET report = ? WHERE id = ?', (json.dumps(report), key))
        self.app.db.commit()

    def _messages(self, key: str):
        if self._cache[0] != key:
            r = self.app.db.execute('SELECT data FROM chat_analysis_messages WHERE id = ?', (key,)).fetchone()
            self._cache = (key, sources.unpack(r['data']) if r else None)
        return self._cache[1]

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
        stored = self.app.db.execute('SELECT 1 FROM chat_analysis_messages WHERE id = ?', (query['id'],)).fetchone()
        return {**json.loads(r['report']), 'created': to_datetime(r['created']).isoformat(),
                'has_messages': stored is not None, 'ai': {'enabled': ai.enabled(), 'model': os.getenv('AI_MODEL')}}

    def api_delete(self, query: dict):
        self._forget(query.get('id', ''))
        self.app.db.commit()
        return {'ok': True}

    # --- AI insight and Ask AI (streamed to the dashboard as JSON lines) ---

    def _ai_inputs(self, body: bytes):
        """POST body -> (request, report id, report, messages, me); raises ValueError with a message for the user."""
        if not ai.enabled():
            raise ValueError('AI is off. Set AI_API_KEY and AI_MODEL (on Render: Environment), then redeploy.')
        request = json.loads(body or b'{}')
        key = str(request.get('id', ''))
        report, msgs = self._report(key), self._messages(key)
        if report is None:
            raise ValueError('Report not found')
        if msgs is None:
            raise ValueError('This analysis was made before AI features existed. Analyse or import the chat again.')
        me = request.get('me') or report.get('me')
        if me and me != report.get('me'):  # the user picked who they are: remember it
            report['me'] = me
            self._update_report(key, report)
        return request, key, report, msgs, me

    async def api_insight(self, query: dict, body: bytes):
        try:
            request, key, report, msgs, me = self._ai_inputs(body)
            language = request.get('language') if request.get('language') in ai.LANGUAGES else 'en'
            async for event in ai.insight_stream(report, msgs, me, language):
                if event['type'] == 'insight':
                    report = self._report(key) or report
                    report['insight'] = {**event['insight'], 'language': language, 'me': me, 'model': ai.model(),
                                         'created': datetime.now().astimezone().isoformat()}
                    self._update_report(key, report)
                    event = {'type': 'insight', 'insight': report['insight']}
                yield event
        except Exception as e:
            yield {'type': 'error', 'message': str(e)}

    def _conversation(self, key: str) -> list:
        r = self.app.db.execute('SELECT messages FROM chat_analysis_conversations WHERE id = ?', (key,)).fetchone()
        return json.loads(r['messages']) if r else []

    def api_conversation(self, query: dict):
        return {'messages': self._conversation(query.get('id', ''))}

    def api_clear_conversation(self, query: dict):
        self.app.db.execute('DELETE FROM chat_analysis_conversations WHERE id = ?', (query.get('id', ''),))
        self.app.db.commit()
        return {'ok': True}

    async def api_ask(self, query: dict, body: bytes):
        try:
            request, key, report, msgs, me = self._ai_inputs(body)
            question = str(request.get('question', '')).strip()[:4000]
            if not question:
                raise ValueError('Ask a question')
            history, steps = self._conversation(key), []
            async for event in ai.ask_stream(report, msgs, me, history, question):
                if event['type'] == 'tool':
                    steps.append(event['label'])
                if event['type'] == 'done':
                    history += [{'role': 'user', 'content': question},
                                {'role': 'assistant', 'content': event['answer'] or '(no answer)', 'steps': steps}]
                    self.app.db.execute('DELETE FROM chat_analysis_conversations WHERE id = ?', (key,))
                    self.app.db.execute('INSERT INTO chat_analysis_conversations (id, messages) VALUES (?, ?)',
                                        (key, json.dumps(history[-100:])))
                    self.app.db.commit()
                yield event
        except Exception as e:
            yield {'type': 'error', 'message': str(e)}


BUSY = 'Another analysis is still running - try again when it finishes.'


async def _quiet(*args, **kwargs):
    pass


def guess_me(report: dict):
    """In an imported private chat, the export is named after the other person - so "me" is the one who isn't."""
    others = [m['id'] for m in report['members'] if m['name'] != report['title']]
    return others[0] if report['private'] and len(report['members']) == 2 and len(others) == 1 else None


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
        lines.append('✨ Open the full report for the AI summary, a candid AI insight, and Ask AI')
    return '\n'.join(lines)

