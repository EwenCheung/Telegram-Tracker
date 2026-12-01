"""AI features for chat analysis, through any OpenAI-compatible API (AI_API_KEY, AI_MODEL, AI_BASE_URL).

- insight_stream: a candid, evidence-based read of the relationship / group, or of one person in it (JSON)
- ask_stream: a chatbot that answers questions about the chat, searching it with tools (like ChatLab's agent)

Network calls are blocking (urllib) and run in a thread; the async generators stream progress to the dashboard.
"""
import asyncio
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from .analysis import Msg

INSIGHT_CHARS = 36_000      # ponytail: transcript sizes are fixed budgets; make them settings if models vary a lot
NOTE_CHARS = 200            # a personal analysis adds at most one note this long to the group view
MAX_NOTES = 8               # ... and the group view keeps at most this many (newest)
TOOL_RESULT_CHARS = 14_000
MAX_TOOL_ROUNDS = 6
HISTORY_TURNS = 10          # earlier questions and answers the chatbot remembers
LANGUAGES = {'en': 'English', 'zh': 'Simplified Chinese (简体中文)'}


def enabled() -> bool:
    return bool(os.getenv('AI_API_KEY'))


def model() -> str:
    name = os.getenv('AI_MODEL')
    if not name:
        raise ValueError('set AI_MODEL next to AI_API_KEY')
    return name


# ---------------------------------------------------------------- client

def _open(body: dict, timeout=180):
    base = os.getenv('AI_BASE_URL', 'https://api.openai.com/v1').rstrip('/')
    request = urllib.request.Request(base + '/chat/completions', json.dumps(body).encode(), {
        'Authorization': 'Bearer ' + os.environ['AI_API_KEY'], 'Content-Type': 'application/json'})
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read(300).decode(errors='replace').strip()
        raise RuntimeError(f'AI provider said {e.code} {e.reason}' + (f': {detail}' if detail else '')) from None


def stream_chat(messages: list, tools: Optional[list] = None, json_mode=False):
    """Blocking generator: ('reasoning', text) / ('content', text) chunks, then ('done', (content, tool_calls))."""
    body = {'model': model(), 'messages': messages, 'stream': True}
    if tools:
        body['tools'] = tools
    if json_mode:
        body['response_format'] = {'type': 'json_object'}
    try:
        response = _open(body)
    except RuntimeError as e:
        if not json_mode or ' 400 ' not in str(e):
            raise
        del body['response_format']  # provider doesn't support JSON mode: the prompt asks for JSON anyway
        response = _open(body)
    content, calls = [], {}
    with response:
        for raw in response:
            line = raw.decode('utf-8', errors='replace').strip()
            if not line.startswith('data:'):
                continue
            data = line[5:].strip()
            if data == '[DONE]':
                break
            choices = json.loads(data).get('choices') or [{}]
            delta = choices[0].get('delta') or {}
            thinking = delta.get('reasoning') or delta.get('reasoning_content')
            if thinking:
                yield 'reasoning', thinking
            if delta.get('content'):
                content.append(delta['content'])
                yield 'content', delta['content']
            for tc in delta.get('tool_calls') or []:  # tool calls arrive in pieces; join them by index
                call = calls.setdefault(tc.get('index', 0), {'id': '', 'name': '', 'arguments': ''})
                call['id'] = tc.get('id') or call['id']
                fn = tc.get('function') or {}
                call['name'] = fn.get('name') or call['name']
                call['arguments'] += fn.get('arguments') or ''
    yield 'done', (''.join(content), [calls[i] for i in sorted(calls)])


async def in_thread(gen_fn, *args, **kwargs):
    """Run a blocking generator in a thread and iterate it asynchronously."""
    loop, queue, end = asyncio.get_running_loop(), asyncio.Queue(), object()

    def run():
        try:
            for item in gen_fn(*args, **kwargs):
                loop.call_soon_threadsafe(queue.put_nowait, item)
        except Exception as e:
            loop.call_soon_threadsafe(queue.put_nowait, e)
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, end)

    loop.run_in_executor(None, run)
    while True:
        item = await queue.get()
        if item is end:
            return
        if isinstance(item, Exception):
            raise item
        yield item


# ---------------------------------------------------------------- transcripts

def fmt(i: int, m: Msg, me: Optional[str]) -> str:
    text = (m.text or f'[{m.kind}]').replace('\n', ' ')
    text = text if len(text) <= 300 else text[:300] + '…'
    return f"[#{i}] {m.time:%Y-%m-%d %H:%M} {m.name}{' (me)' if m.sender == me else ''}: {text}"


def sample_transcript(msgs: List[Msg], me: Optional[str], budget: int, focus: Optional[str] = None) -> str:
    """Whole chat if it fits; otherwise the most recent half plus evenly spaced stretches from the rest.
    focus: a person's id - only their messages, each with the 2 before and 1 after it (what they reply to)."""
    keep = range(len(msgs))
    if focus:
        near = set()
        for i, m in enumerate(msgs):
            if m.sender == focus:
                near.update(range(max(0, i - 2), min(len(msgs), i + 2)))
        keep = sorted(near)
    lines = [fmt(i, msgs[i], me) for i in keep if msgs[i].text]
    if sum(len(l) + 1 for l in lines) <= budget:
        return '\n'.join(lines)
    recent, size = [], 0
    while lines and size + len(lines[-1]) < budget // 2:
        size += len(lines[-1]) + 1
        recent.insert(0, lines.pop())
    window = 25
    avg = max(1, size // max(1, len(recent)))
    count = max(1, (budget // 2) // (avg * window))
    starts = sorted({int(k * max(0, len(lines) - window) / max(1, count - 1)) for k in range(count)}) if lines else []
    older, last_end = [], -1
    for s in starts:
        s = max(s, last_end)
        chunk = lines[s:s + window]
        if chunk:
            older += ['…'] + chunk
            last_end = s + window
    return '\n'.join(older + ['… (most recent messages:)'] + recent)


def _dur(seconds) -> str:
    if seconds is None:
        return 'n/a'
    m = int(seconds) // 60
    return f'{m // 60}h {m % 60}m' if m >= 60 else f'{m}m {int(seconds) % 60}s'


def stats_brief(report: dict, me: Optional[str], focus: Optional[str] = None) -> str:
    """The exact numbers from the analysis, as compact text for the AI (always including `focus`)."""
    o = report['overview']
    out = [f"{o['messages']:,} messages from {o['first'][:10]} to {o['last'][:10]} ({o['span_days']} days, "
           f"active on {o['active_days']}), {o['conversations']} conversations (a new one starts after 6h+ silence), "
           f"{o['members']} people. Busiest hour {o['peak_hour']}:00, {o['weekend_share']:.0%} on weekends, "
           f"{o['night_share']:.0%} between 00:00 and 06:00.", 'Per person:']
    shown = report['members'][:12]
    if focus and focus not in [m['id'] for m in shown]:
        shown += [m for m in report['members'] if m['id'] == focus]
    for m in shown:
        out.append(f"- {m['name']}{' (me)' if m['id'] == me else ''}: {m['messages']:,} messages ({m['share']:.0%}), "
                   f"avg {m['avg_length']} chars, started {m['started']} conversations, had the last word {m['ended']}x, "
                   f"broke a 24h+ silence {m['ice_breaks']}x, wrote again after 30m+ without a reply {m['follow_ups']}x, "
                   f"typical reply time {_dur(m['reply_median'])}, {m['night']} late-night messages, "
                   f"{m['stickers']} stickers, last message {m['last'][:10]}")
    months = report.get('monthly', [])[-12:]
    if months:
        out.append('Monthly (messages / conversations' + (' / who started them' if report['private'] else '') + '):')
        names = {m['id']: m['name'] for m in report['members']}
        for mo in months:
            started = ', '.join(f'{names.get(k, k)} {v}' for k, v in mo.get('started', {}).items())
            out.append(f"- {mo['month']}: {mo['messages']} / {mo['conversations']}" + (f' / {started}' if started else ''))
    return '\n'.join(out)


def member_name(report: dict, sender: Optional[str]) -> Optional[str]:
    return next((m['name'] for m in report['members'] if m['id'] == sender), None)


# ---------------------------------------------------------------- insight

INSIGHT_SHAPE = '''{
  "headline": "one blunt sentence that sums up this %(subject)s",
  "relationship": {"label": "2-4 words, e.g. close friends / one-sided crush / work only", "description": "what this %(subject)s is, and how you can tell"},
  "communication": {"summary": "the communication pattern in 2-3 sentences", "patterns": ["specific recurring pattern", "..."]},
  "interest": [%(interest)s],
  "balance": "who invests more effort, attention and emotion, and the evidence",
  "people": [{"name": "...", "role": "%(role)s", "personality": ["trait", "..."], "strengths": ["...", "..."], "weaknesses": ["...", "..."], "style": "how they communicate"}],
  "green_flags": ["healthy sign, with evidence"],
  "red_flags": ["worrying sign, with evidence"],
  "conflicts": "how disagreements start and end, or that there are none",
  "trajectory": "how things changed over time, using the monthly numbers",
  "advice": ["specific, actionable advice for %(me)s"],
  "confidence": "low | medium | high",
  "confidence_reason": "what the judgement is based on and what's missing"
}'''

PRIVATE_INTEREST = ('{"from": "<other person>", "to": "%(me)s", "score": 0-100, "verdict": "short label", '
                    '"evidence": ["quote or statistic, with date", "..."]}, '
                    '{"from": "%(me)s", "to": "<other person>", "score": 0-100, "verdict": "...", "evidence": ["..."]}')
GROUP_INTEREST = ('{"from": "<member>", "to": "%(me)s", "score": 0-100, "verdict": "how they treat me", '
                  '"evidence": ["..."]} for the 3-5 members who interact with %(me)s most, then '
                  '{"from": "%(me)s", "to": "the group", "score": 0-100, "verdict": "my engagement", "evidence": ["..."]}')


def insight_prompt(report: dict, me: Optional[str], language: str) -> str:
    me_name = member_name(report, me) or 'the chat owner'
    private = report['private']
    shape = INSIGHT_SHAPE % {
        'subject': 'relationship' if private else 'group',
        'interest': (PRIVATE_INTEREST if private else GROUP_INTEREST) % {'me': me_name},
        'role': 'their role in this chat' if private else 'their role in the group, e.g. leader, joker, lurker',
        'me': me_name}
    return f'''You are a sharp, candid analyst of personal relationships and group dynamics. You read Telegram chats and \
tell the owner the truth about them.

The chat owner is {me_name} - "me" in what follows. This is a {'private chat between two people' if private else 'group chat'}.

Rules:
- Be objective and demanding: no flattery, no generic statements that would fit any chat. Name weaknesses, \
one-sidedness and unhealthy patterns plainly - including {me_name}'s own.
- Every judgement needs evidence: quote short messages with their date, or cite the exact statistics. Statistics are \
exact; the transcript is a sample, so don't count things from it.
- Interest scores (0-100) measure how much someone wants this {'relationship' if private else 'connection'}: \
initiative, effort, reply speed, warmth, curiosity about the other. 50 = neutral/polite. Use the full range.
- If evidence is thin, say so, keep scores near 50 and set confidence low.
- If earlier analyses of single people are given, fold what they found into this read where the messages support it.
- {'Include both people in "people".' if private else 'In "people", cover the 4-6 most important members, including me.'}
- Write every text value in {LANGUAGES.get(language, 'English')}. Keep names as they appear in the chat.
- Reply with ONLY a JSON object in exactly this shape:
{shape}'''


PERSON_SHAPE = '''{
  "headline": "one blunt sentence: who %(name)s is in this chat",
  "role": "2-4 words, e.g. the organiser / quiet observer / peacemaker",
  "personality": ["trait", "..."],
  "strengths": ["...", "..."],
  "weaknesses": ["...", "..."],
  "style": "how %(name)s communicates, in 2-3 sentences",
  "topics": ["what %(name)s talks about most", "..."],
  "quotes": ["a short, characteristic message by %(name)s, with its date", "... (at most 4)"],%(relation)s
  "trajectory": "how %(name)s's activity and tone changed over time, using the numbers",
  "advice": ["%(advice)s", "..."],
  "group_note": "ONE sentence, at most 200 characters: what %(name)s reveals about the %(subject)s that a read of the whole chat would likely miss - or an empty string",
  "confidence": "low | medium | high",
  "confidence_reason": "what the judgement is based on and what's missing"
}'''

PERSON_RELATION = '''
  "interest": [{"from": "%(name)s", "to": "%(me)s", "score": 0-100, "verdict": "short label", "evidence": ["quote or statistic, with date", "..."]}, {"from": "%(me)s", "to": "%(name)s", "score": 0-100, "verdict": "...", "evidence": ["..."]}],
  "green_flags": ["healthy sign in how %(name)s treats %(me)s or the %(subject)s, with evidence"],
  "red_flags": ["worrying sign, with evidence"],'''

SELF_RELATION = '''
  "blind_spots": ["how the others probably see %(name)s that %(name)s may not notice, with evidence"],'''


def person_prompt(report: dict, me: Optional[str], person: str, language: str) -> str:
    me_name = member_name(report, me) or 'the chat owner'
    name = member_name(report, person) or 'this person'
    is_me = person == me
    subject = 'relationship' if report['private'] else 'group'
    shape = PERSON_SHAPE % {
        'name': name, 'subject': subject,
        'relation': (SELF_RELATION if is_me else PERSON_RELATION) % {'name': name, 'me': me_name, 'subject': subject},
        'advice': f'specific, actionable advice for {name} to improve' if is_me else
                  f'specific, actionable advice for {me_name} on dealing with {name}'}
    return f'''You are a sharp, candid analyst of personal relationships and group dynamics. You read Telegram chats and \
tell the owner the truth about them.

The chat owner is {me_name} - "me" in what follows. This is a {'private chat between two people' if report['private'] else 'group chat'}. \
Analyse ONE person in depth: {name}{' - that is me, so be an honest mirror' if is_me else ''}.

Rules:
- Be objective and demanding: no flattery, no generic statements that would fit anyone. Name weaknesses and unhealthy \
patterns plainly.
- Every judgement needs evidence: quote short messages with their date, or cite the exact statistics. Statistics are \
exact; the transcript is {name}'s messages with what they replied to, sampled, so don't count things from it.
- Interest scores (0-100) measure how much someone wants this connection: initiative, effort, reply speed, warmth, \
curiosity about the other. 50 = neutral/polite. Use the full range.
- If evidence is thin, say so, keep scores near 50 and set confidence low.
- Stay consistent with the earlier analysis of the whole chat (if given), but correct it where {name}'s messages show otherwise.
- Write every text value in {LANGUAGES.get(language, 'English')}. Keep names as they appear in the chat.
- Reply with ONLY a JSON object in exactly this shape:
{shape}'''


def group_context(report: dict) -> str:
    """What the earlier analyses found, for the next one - capped, so it never grows with the number of analyses."""
    out = []
    group = report.get('insight') or {}
    if group:
        rel = group.get('relationship') or {}
        out.append(f"Earlier analysis of the whole chat: {str(group.get('headline', ''))[:300]} "
                   f"{str(rel.get('description', ''))[:400]}")
    people = report.get('people_insights') or {}
    if people:
        out.append('Earlier analyses of single people:')
        for pid, p in list(people.items())[-MAX_NOTES:]:
            out.append(f"- {member_name(report, pid) or pid} ({str(p.get('role', ''))[:40]}): "
                       f"{str(p.get('headline', ''))[:NOTE_CHARS]}")
    notes = report.get('group_notes') or []
    if notes:
        out.append('Found by the analyses of single people, about the whole chat:')
        out += [f"- {n['note']}" for n in notes[-MAX_NOTES:]]
    return '\n'.join(out)


def add_note(report: dict, person: str, note) -> None:
    """Keep a personal analysis's finding about the group: one per person, at most MAX_NOTES, each capped."""
    note = ' '.join(str(note or '').split())
    if len(note) > NOTE_CHARS:
        note = note[:NOTE_CHARS - 1].rstrip() + '…'
    notes = [n for n in report.get('group_notes') or [] if n['id'] != person]
    if note:
        notes.append({'id': person, 'note': note, 'created': datetime.now().astimezone().isoformat()})
    report['group_notes'] = notes[-MAX_NOTES:]


def parse_json(text: str) -> dict:
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.S)
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end < start:
        raise ValueError('The AI did not return an insight. Try again, or use a different AI_MODEL.')
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        raise ValueError('The AI returned an unreadable insight. Try again, or use a different AI_MODEL.')
    if not isinstance(data, dict) or not data.get('headline'):
        raise ValueError('The AI returned an incomplete insight. Try again, or use a different AI_MODEL.')
    return data


async def insight_stream(report: dict, msgs: List[Msg], me: Optional[str], language: str,
                         person: Optional[str] = None):
    """The whole chat, or one `person` in it. Yields {'type': 'progress', ...} while the AI works, then
    {'type': 'insight', 'insight': {...}}."""
    transcript = sample_transcript(msgs, me, INSIGHT_CHARS, focus=person)
    prompt = person_prompt(report, me, person, language) if person else insight_prompt(report, me, language)
    known = group_context(report)
    messages = [{'role': 'system', 'content': prompt},
                {'role': 'user', 'content': f"Chat: {report['title']}\n\nStatistics:\n{stats_brief(report, me, person)}\n\n"
                                            + (f"{known}\n\n" if known else '') +
                                            f"Messages ({transcript.count(chr(10)) + 1} lines sampled):\n{transcript}\n\n"
                                            f"Now reply with the JSON object. Write every text value in "
                                            f"{LANGUAGES.get(language, 'English')}, and keep people's names exactly as "
                                            f"written in the chat - don't translate them."}]
    yield {'type': 'progress', 'stage': 'reading', 'lines': transcript.count('\n') + 1}
    thinking = written = 0
    last = 0.0
    async for kind, value in in_thread(stream_chat, messages, json_mode=True):
        if kind == 'reasoning':
            thinking += len(value)
        elif kind == 'content':
            written += len(value)
        elif kind == 'done':
            yield {'type': 'insight', 'insight': parse_json(value[0])}
            return
        if time.monotonic() - last > 0.3:
            last = time.monotonic()
            yield {'type': 'progress', 'stage': 'writing' if written else 'thinking', 'chars': written + thinking}


# ---------------------------------------------------------------- Ask AI (chatbot with tools)

TOOLS = [
    {'type': 'function', 'function': {
        'name': 'search_messages',
        'description': 'Find messages containing any of the keywords (case-insensitive substring match). Try several '
                       'keywords, synonyms, and both languages if the chat mixes them. Returns the most recent matches.',
        'parameters': {'type': 'object', 'required': ['keywords'], 'properties': {
            'keywords': {'type': 'array', 'items': {'type': 'string'}},
            'sender': {'type': 'string', 'description': 'only messages from this person (name, or "me")'},
            'start_date': {'type': 'string', 'description': 'YYYY-MM-DD, inclusive'},
            'end_date': {'type': 'string', 'description': 'YYYY-MM-DD, inclusive'},
            'limit': {'type': 'integer', 'description': 'max messages to return, default 40'}}}}},
    {'type': 'function', 'function': {
        'name': 'get_messages',
        'description': 'Read the messages in a date range (Singapore time), e.g. to summarise a period. Long ranges '
                       'are sampled evenly - narrow the range to read everything.',
        'parameters': {'type': 'object', 'required': ['start_date'], 'properties': {
            'start_date': {'type': 'string', 'description': 'YYYY-MM-DD, inclusive'},
            'end_date': {'type': 'string', 'description': 'YYYY-MM-DD, inclusive; default = start_date'},
            'sender': {'type': 'string', 'description': 'only messages from this person (name, or "me")'}}}}},
    {'type': 'function', 'function': {
        'name': 'get_context',
        'description': 'Read the conversation around specific messages, using the #ids shown in message lines.',
        'parameters': {'type': 'object', 'required': ['message_ids'], 'properties': {
            'message_ids': {'type': 'array', 'items': {'type': 'integer'}},
            'size': {'type': 'integer', 'description': 'messages before and after each one, default 8'}}}}},
]


class ChatTools:
    """The chatbot's tools: plain functions over the stored messages (oldest first)."""

    def __init__(self, msgs: List[Msg], me: Optional[str]):
        self.msgs, self.me = msgs, me

    def _senders(self, who: Optional[str]):
        if not who:
            return None
        q = who.strip().lower()
        if q in ('me', 'i', 'myself', '我', '自己') and self.me:
            return {self.me}
        return {m.sender for m in self.msgs if q in m.name.lower() or q == m.sender.lower()} or {'-'}

    @staticmethod
    def _day(text: Optional[str], end=False) -> Optional[datetime]:
        if not text:
            return None
        day = datetime.strptime(text.strip()[:10], '%Y-%m-%d').astimezone()
        return day + timedelta(days=1) if end else day

    def _lines(self, indexes: List[int], header: str) -> str:
        out, size = [header], len(header)
        for i in indexes:
            line = '…' if i < 0 else fmt(i, self.msgs[i], self.me)
            if size + len(line) > TOOL_RESULT_CHARS:
                out.append('… (cut off - narrow the search)')
                break
            out.append(line)
            size += len(line) + 1
        return '\n'.join(out)

    def search_messages(self, keywords, sender=None, start_date=None, end_date=None, limit=40):
        words = [k.lower() for k in (keywords or []) if str(k).strip()]
        senders, start, end = self._senders(sender), self._day(start_date), self._day(end_date, True)
        hits = [i for i, m in enumerate(self.msgs) if m.text and any(w in m.text.lower() for w in words)
                and (not senders or m.sender in senders) and (not start or m.time >= start) and (not end or m.time < end)]
        shown = hits[-max(1, min(int(limit or 40), 100)):]
        label = f"Searched “{', '.join(keywords or [])}” · {len(hits)} found"
        return self._lines(shown, f'{len(hits)} matching messages (showing the {len(shown)} most recent):'), label

    def get_messages(self, start_date, end_date=None, sender=None):
        start, end, senders = self._day(start_date), self._day(end_date or start_date, True), self._senders(sender)
        sel = [i for i, m in enumerate(self.msgs) if start <= m.time < end and (not senders or m.sender in senders)]
        fits = max(1, TOOL_RESULT_CHARS // 90)
        step = max(1, math.ceil(len(sel) / fits))
        shown = sel[::step]
        span = start_date if not end_date or end_date == start_date else f'{start_date} – {end_date}'
        note = f' (every {step}th shown - narrow the dates to read all)' if step > 1 else ''
        return self._lines(shown, f'{len(sel)} messages in {span}{note}:'), f'Read messages {span} · {len(sel)}'

    def get_context(self, message_ids, size=8):
        size = max(1, min(int(size or 8), 30))
        keep = sorted({j for i in (message_ids or []) for j in range(int(i) - size, int(i) + size + 1)
                       if 0 <= j < len(self.msgs)})
        with_gaps = []
        for j in keep:
            if with_gaps and j != with_gaps[-1] + 1:
                with_gaps.append(-1)
            with_gaps.append(j)
        n = len(message_ids or [])
        return self._lines(with_gaps, 'Context:'), f"Read the conversation around {n} message{'s' if n != 1 else ''}"

    def run(self, name: str, arguments: str):
        """-> (result text for the AI, short label for the user)."""
        try:
            args = json.loads(arguments or '{}')
            fn = {'search_messages': self.search_messages, 'get_messages': self.get_messages,
                  'get_context': self.get_context}[name]
            return fn(**args)
        except (KeyError, TypeError, ValueError) as e:
            return f'Tool error: {e}. Check the tool name and arguments.', f'Tried {name}'


def ask_prompt(report: dict, msgs: List[Msg], me: Optional[str]) -> str:
    me_name = member_name(report, me) or 'the chat owner'
    recent, size = [], 0
    for i in range(len(msgs) - 1, -1, -1):
        line = fmt(i, msgs[i], me)
        size += len(line) + 1
        if size > 6000 or len(recent) >= 60:
            break
        recent.insert(0, line)
    known = group_context(report)
    known = '\n' + known if known else ''
    return f'''You help {me_name} understand their Telegram {'private chat' if report['private'] else 'group chat'} \
"{report['title']}". Today is {datetime.now().astimezone():%A %d %B %Y} (Singapore time). "Me", "I" or "我" in a \
question means {me_name}.

Exact statistics:
{stats_brief(report, me)}{known}

Most recent messages:
{chr(10).join(recent)}

How to answer:
- Reply in the language of the question.
- For anything about what was said or happened, look it up before answering: search_messages (try several keywords, \
synonyms and both languages), get_messages for a period, get_context to read around a hit. Don't guess or invent.
- Support claims with short quotes and their dates. If you can't find evidence, say so plainly.
- Use the statistics above for counts and comparisons - they are exact.
- Be candid and objective, not flattering. Be concise; use short headings or bullet points when it helps.
- Message lines look like "[#123] 2026-03-01 21:04 Name: text"; #123 is the id for get_context. Don't show ids to the \
user.'''


async def ask_stream(report: dict, msgs: List[Msg], me: Optional[str], history: List[Dict], question: str):
    """Yields {'type': 'thinking'} / {'type': 'tool', 'label'} / {'type': 'token', 'text'} / {'type': 'done', 'answer'}."""
    tools = ChatTools(msgs, me)
    messages = [{'role': 'system', 'content': ask_prompt(report, msgs, me)}]
    messages += [{'role': h['role'], 'content': h['content']} for h in history[-HISTORY_TURNS * 2:]]
    messages.append({'role': 'user', 'content': question})
    answer = []
    for round_ in range(MAX_TOOL_ROUNDS + 1):
        last_round = round_ == MAX_TOOL_ROUNDS  # out of tool budget: answer with what was found
        thinking_sent, content, calls = False, '', []
        async for kind, value in in_thread(stream_chat, messages, None if last_round else TOOLS):
            if kind == 'reasoning' and not thinking_sent:
                thinking_sent = True
                yield {'type': 'thinking'}
            elif kind == 'content':
                answer.append(value)
                yield {'type': 'token', 'text': value}
            elif kind == 'done':
                content, calls = value
        if not calls:
            break
        messages.append({'role': 'assistant', 'content': content or None, 'tool_calls': [
            {'id': c['id'] or f'call_{round_}_{n}', 'type': 'function',
             'function': {'name': c['name'], 'arguments': c['arguments'] or '{}'}} for n, c in enumerate(calls)]})
        for n, c in enumerate(calls):
            result, label = tools.run(c['name'], c['arguments'])
            yield {'type': 'tool', 'label': label}
            messages.append({'role': 'tool', 'tool_call_id': c['id'] or f'call_{round_}_{n}', 'content': result})
    yield {'type': 'done', 'answer': ''.join(answer).strip()}
