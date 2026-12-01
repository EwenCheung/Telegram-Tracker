"""chat-analysis: analyse a Telegram chat - from your account (/analyse) or an exported result.json sent to the bot.

Analysing is plain code (fast): each chat's report is saved (analysing it again replaces it) and shown on the
dashboard's "Chat analysis" tab, together with the analysed messages, so the AI insight and Ask AI can read it later.
The AI insight is a separate, on-demand step - for the whole chat and for single people in it, queued and run one
at a time. All of it runs as background jobs whose progress every open dashboard polls.
AI features use any OpenAI-compatible API: AI_API_KEY, AI_MODEL, AI_BASE_URL (default: OpenAI) - see ai.py.
"""
import asyncio
import json
import math
import os
import time
from datetime import datetime, timedelta
from urllib.parse import quote

from telethon import Button, types, utils

from core.db import to_datetime

from . import ai, analysis, sources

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
        # 'analyse' (one at a time, to stay within memory) and 'insight:<report id>:group|person:<id>' -> state
        self.jobs = {}
        self._tasks = {}  # job key -> asyncio task, to cancel a queued AI job
        self._ai_turn = asyncio.Lock()  # AI jobs wait here and run one at a time, first come first served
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
        app.api('/chat-analysis/api/jobs', self.api_jobs)
        app.api('/chat-analysis/api/analyse', self.api_analyse, method='POST')
        app.api('/chat-analysis/api/insight', self.api_insight, method='POST')
        app.api('/chat-analysis/api/insight', self.api_remove_insight, method='DELETE')
        app.api('/chat-analysis/api/jobs', self.api_cancel_job, method='DELETE')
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
            error = self._bot_job(event.edit, f'tg:{chat_id}:{days}', lambda update: self._analyse_chat(update, chat_id, days))
            if error:
                await event.edit(error)

    async def on_file(self, event):
        if not (event.file.name or '').lower().endswith('.json'):
            return
        if (event.file.size or 0) > MAX_FILE_MB * 2 ** 20:
            await event.reply(f'That file is over {MAX_FILE_MB} MB. Export a shorter period, without media.')
            return
        status = await event.reply('Reading export…')

        async def work(update):
            await update('Downloading the export', 0.05)
            return await self._analyse_file(update, await event.download_media(file=bytes))
        error = self._bot_job(status.edit, event.file.name, work)
        if error:
            await status.edit(error)

    # --- Background jobs: every dashboard polls /api/jobs, so they all show the same progress ---

    def _job(self, key: str, target: str, work, on_done=None, queue: asyncio.Lock = None):
        """Start `await work(update)` in the background as job `key`, or return why not: that job is still queued or
        running, or it just finished for the same target (COOLDOWN stops a double click or a second device repeating
        it). With `queue`, the job waits for its turn on that lock first."""
        old, now = self.jobs.get(key), time.time()
        if old and old['finished'] is None:
            return BUSY if key == 'analyse' else 'Already queued or running.'
        if old and old['target'] == target and not old['error'] and now - old['finished'] < COOLDOWN:
            return f"That was just done - try again in {math.ceil(COOLDOWN - (now - old['finished']))}s."
        state = self.jobs[key] = {'key': key, 'target': target, 'title': '', 'step': 'Starting', 'detail': '',
                                  'progress': 0.0, 'started': now, 'finished': None, 'error': None, 'result': None,
                                  'queued': queue is not None}

        async def update(step: str, progress: float = None, detail: str = '', **extra):
            """progress: 0-1, or None while it can't be measured (the bar then just shows it's working)."""
            state.update(step=step, progress=progress, detail=detail, **extra)

        async def run():
            try:
                if queue:
                    async with queue:
                        state.update(queued=False, started=time.time(), step='Starting')
                        state.update(result=await work(update), progress=1.0)
                else:
                    state.update(result=await work(update), progress=1.0)
            except asyncio.CancelledError:
                state['error'] = 'Cancelled'
            except Exception as e:
                state['error'] = str(e) or type(e).__name__
            finally:
                state['finished'] = time.time()
                self._tasks.pop(key, None)
            if on_done:
                await on_done(state)
        self._tasks[key] = asyncio.ensure_future(run())
        return None

    def _bot_job(self, say, target: str, work):
        """An analysis started from the bot: also shown on the dashboard; the bot message follows it, then
        becomes the summary."""
        last = [0.0]

        async def bot_work(update):
            async def both(step, progress=None, detail='', **extra):
                await update(step, progress, detail, **extra)
                if time.monotonic() - last[0] > 3:  # Telegram limits how often a message can be edited
                    last[0] = time.monotonic()
                    await say(f"{step}… {detail}".strip())
            return await work(both)

        async def done(state):
            if state['error']:
                await say(f"❌ Analysis failed: {state['error']}")
                return
            key = state['result']
            link = self.app.dashboard_link('/#/chat-analysis/?id=' + quote(key))
            await say(summary_text(self._report(key)), buttons=[Button.url('Open full report', link)] if link else None)
        return self._job('analyse', target, bot_work, done)

    def api_jobs(self, query: dict):
        """Running and recently finished jobs, for every open dashboard. 'elapsed' uses the server's clock."""
        now = time.time()
        for key in [k for k, j in self.jobs.items() if j['finished'] and now - j['finished'] > 600]:
            del self.jobs[key]
        waiting = sorted((j['started'], k) for k, j in self.jobs.items() if j.get('queued') and not j['finished'])
        position = {k: i + 1 for i, (_, k) in enumerate(waiting)}  # 1 = next in line
        return {'jobs': [{**j, 'elapsed': (j['finished'] or now) - j['started'], 'position': position.get(k),
                          'ago': now - j['finished'] if j['finished'] else None} for k, j in self.jobs.items()]}

    def api_cancel_job(self, query: dict):
        """Cancel a queued AI job. A running one finishes: its answer is already being paid for."""
        key, job = query.get('key', ''), self.jobs.get(query.get('key', ''))
        if not job or not job.get('queued') or job['finished'] or key not in self._tasks:
            return {'error': 'Only waiting jobs can be cancelled'}
        self._tasks[key].cancel()
        return {'ok': True}

    async def _analyse_chat(self, update, chat_id: int, days: int) -> str:
        await update('Opening the chat', 0.02)
        entity = await self.app.client.get_entity(chat_id)
        title = utils.get_display_name(entity)
        now = datetime.now().astimezone()
        since = now - timedelta(days=days) if days else None
        # How far along reading is: by date for a period (newest first), by count for all time
        total = None if days else min((await self.app.client.get_messages(entity, limit=0)).total or 0, MAX_MESSAGES)
        await update('Reading messages', 0.05, title=title)
        msgs, read = [], 0
        async for m in self.app.client.iter_messages(entity, limit=MAX_MESSAGES):  # newest first
            if since and m.date < since:
                break
            read += 1
            if read % 500 == 0:
                done = (now - m.date) / (now - since) if since else read / total if total else None
                await update('Reading messages', None if done is None else 0.05 + 0.75 * min(done, 1),
                             f'{read:,} so far')
            msg = sources.from_telethon(m)
            if msg:
                msgs.append(msg)
        source = 'Telegram, ' + (f'last {days} days' if days else 'all time')
        me = str((await self.app.client.get_me()).id)
        await self._build(update, f'tg:{chat_id}', title, isinstance(entity, types.User), source, msgs,
                          capped=read >= MAX_MESSAGES, me=me)
        return f'tg:{chat_id}'

    async def _analyse_file(self, update, raw: bytes) -> str:
        await update('Reading the export', 0.1)
        loop = asyncio.get_running_loop()
        key, title, private, msgs, capped = await loop.run_in_executor(None, parse_export, raw)
        await update('Reading the export', 0.8, f'{len(msgs):,} messages', title=title)
        await self._build(update, key, title, private, 'Imported export', msgs, capped)
        return key

    async def _build(self, update, key, title, private, source, msgs, capped, me=None):
        """Compute the statistics (plain code, no AI) and save. Slow parts run in a thread so tracking keeps going."""
        await update('Computing statistics', 0.82, f'{len(msgs):,} messages')
        loop = asyncio.get_running_loop()
        report = await loop.run_in_executor(None, analysis.analyse, msgs, private)
        report.update(title=title, source=source, capped=capped)
        report['me'] = me or guess_me(report)  # whose point of view the AI takes; changeable on the dashboard
        await update('Saving', 0.95)
        packed = await loop.run_in_executor(None, sources.pack, sorted(msgs, key=lambda m: m.time))
        self.save(key, title, source, report, packed)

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

    def api_analyse(self, query: dict, body: bytes):
        """Dashboard version of /analyse: starts the job and returns at once; progress comes from /api/jobs."""
        try:
            request = json.loads(body or b'{}')
            chat_id, days = int(request['chat_id']), int(request.get('days', 30))
        except (KeyError, TypeError, ValueError):
            return {'error': 'Pick a chat'}
        error = self._job('analyse', f'tg:{chat_id}:{days}', lambda update: self._analyse_chat(update, chat_id, days))
        return {'error': error} if error else {'ok': True}

    def api_import(self, query: dict, body: bytes):
        """Dashboard upload of a Telegram Desktop result.json: starts the job, like api_analyse."""
        error = self._job('analyse', f'file:{len(body)}', lambda update: self._analyse_file(update, body))
        return {'error': error} if error else {'ok': True}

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

    def api_insight(self, query: dict, body: bytes):
        """Queue AI analyses: body {id, me, language, targets: ['group', '<member id>', ...]}. Each target is its own
        job (blocked only if that same one is already queued or running); they run one at a time, in order.
        Returns {'queued': [targets], 'errors': {target: why}}."""
        try:
            request, key, report, msgs, me = self._ai_inputs(body)
        except ValueError as e:
            return {'error': str(e)}
        language = request.get('language') if request.get('language') in ai.LANGUAGES else 'en'
        members = {m['id'] for m in report['members']}
        targets = [str(t) for t in request.get('targets') or ['group']][:50]
        queued, errors = [], {}
        for target in dict.fromkeys(targets):  # once each, in the order picked
            if target != 'group' and target not in members:
                errors[target] = 'Not a member of this chat'
                continue
            error = self._job(f'insight:{key}:' + (target if target == 'group' else 'person:' + target),
                              f'{key}:{target}:{language}:{me}', self._insight_work(key, target, msgs, me, language),
                              queue=self._ai_turn)
            if error:
                errors[target] = error
            else:
                queued.append(target)
        return {'queued': queued, 'errors': errors}

    def _insight_work(self, key: str, target: str, msgs, me, language: str):
        person = None if target == 'group' else target

        async def work(update):
            report = self._report(key)  # read when its turn comes, so it sees analyses that finished meanwhile
            if report is None:
                raise ValueError('The report was deleted')
            await update('Reading the messages', 0.05, title=report['title'])
            async for event in ai.insight_stream(report, msgs, me, language, person):
                if event['type'] == 'progress':
                    await update(*insight_step(event))
                elif event['type'] == 'insight':
                    await update('Saving', 0.98)
                    self._save_insight(key, person, {**event['insight'], 'language': language, 'me': me,
                                                     'model': ai.model(),
                                                     'created': datetime.now().astimezone().isoformat()})
            return key
        return work

    def _save_insight(self, key: str, person, insight: dict):
        """Group: replaces the group insight, which now includes the notes from personal analyses, so they're cleared.
        Person: kept next to the others; its note about the group is added to the (capped) notes."""
        report = self._report(key)
        if report is None:
            return
        if person is None:
            report['insight'] = insight
            report['group_notes'] = []
        else:
            ai.add_note(report, person, insight.pop('group_note', ''))
            report.setdefault('people_insights', {})[person] = insight
        self._update_report(key, report)

    def api_remove_insight(self, query: dict):
        """Delete saved AI analyses: ?id=<report>&target=group|<member id>|all."""
        key, target = query.get('id', ''), query.get('target', '')
        report = self._report(key)
        if report is None:
            return {'error': 'Report not found'}
        if target == 'all':
            for k in ('insight', 'people_insights', 'group_notes'):
                report.pop(k, None)
        elif target == 'group':
            report.pop('insight', None)
        else:
            (report.get('people_insights') or {}).pop(target, None)
            report['group_notes'] = [n for n in report.get('group_notes') or [] if n['id'] != target]
        self._update_report(key, report)
        return {'ok': True}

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
COOLDOWN = 30  # seconds before the same analysis or insight can be started again


def insight_step(event: dict):
    """AI progress event -> (step, progress 0-1, detail). The model's length is unknown, so the bar eases towards
    the end of each stage instead of claiming an exact percentage."""
    chars = event.get('chars', 0)
    if event['stage'] == 'reading':
        return 'Reading the messages', 0.08, f"{event.get('lines', 0):,} lines sampled"
    if event['stage'] == 'thinking':
        return 'Thinking it through', 0.12 + 0.43 * (1 - math.exp(-chars / 8000)), ''
    return 'Writing the insight', 0.58 + 0.38 * (1 - math.exp(-chars / 4000)), f'{chars:,} characters'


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
    if ai.enabled():
        lines.append('✨ Open the full report for a candid AI insight, and Ask AI')
    return '\n'.join(lines)

