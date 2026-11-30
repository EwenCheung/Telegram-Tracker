"""Chat analysis maths: messages in, one JSON-ready report out. No Telegram, no database.

The metrics follow ChatLab's views (github.com/ChatLab/ChatLab): overview cards, time analysis, member rankings,
and for private chats the relationship view. Reimplemented here, not copied.
"""
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from statistics import median
from typing import Dict, List, NamedTuple, Optional

import emoji


class Msg(NamedTuple):
    id: int
    time: datetime            # timezone-aware
    sender: str               # stable id
    name: str                 # display name
    kind: str                 # text, photo, video, sticker, gif, voice, file, other
    text: str
    reply_to: Optional[int]   # id of the message this replies to


CONVERSATION_GAP = timedelta(hours=6)    # silence longer than this ends a conversation
ICE_BREAK_GAP = timedelta(hours=24)      # "ice breaker": first message after a day of silence
FOLLOW_UP_GAP = timedelta(minutes=30)    # "follow-up": writing again after no reply for this long
NIGHT_HOURS = range(0, 6)
MAX_MEMBERS = 100                        # members listed in the report (largest first)

TIME_STYLES = [('Night owl', range(0, 6)), ('Early bird', range(6, 9)), ('Morning', range(9, 12)),
               ('Lunch chatter', range(12, 14)), ('Afternoon', range(14, 18)), ('Evening talker', range(18, 24))]

STOPWORDS = set('''
a an the and or but if so to of in on at by for with from as is are was were be been am it its this that these those
i me my you your u he him his she her we us our they them their what which who when where why how not no yes ok okay
do does did done have has had will would can could should just like also there here then than too very really get got
im i'm dont don't its it's thats that's lol haha hahaha yeah ya oh ah eh hmm la lah leh lor one all about up out
'''.split())
WORD = re.compile(r"[^\W\d_][\w']+")
CJK = re.compile(r'[぀-ヿ㐀-鿿가-힯]+')
LINK = re.compile(r'https?://\S+')


def words(text: str):
    text = LINK.sub(' ', text.lower())
    for run in CJK.findall(text):
        # ponytail: Chinese/Japanese have no spaces, so character pairs stand in for words; use jieba if it matters
        yield from (run[i:i + 2] for i in range(len(run) - 1))
    for w in WORD.findall(CJK.sub(' ', text)):
        if w not in STOPWORDS:
            yield w


def streak(days) -> int:
    """Longest run of consecutive dates."""
    best = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev and d - prev == timedelta(days=1) else 1
        best, prev = max(best, run), d
    return best


def time_style(hourly: List[int]) -> str:
    """The time-of-day bucket with the most messages per hour."""
    return max(TIME_STYLES, key=lambda s: sum(hourly[h] for h in s[1]) / len(s[1]))[0]


def analyse(msgs: List[Msg], private: bool) -> dict:
    msgs = sorted(msgs, key=lambda m: m.time)
    if not msgs:
        raise ValueError('No messages in this period')
    total = len(msgs)
    names = {m.sender: m.name for m in msgs}  # latest name wins

    # --- One pass over the timeline: conversations, replies, monthly trend ---
    started, ended, ice_breaks, follow_ups = Counter(), Counter(), Counter(), Counter()
    reply_gaps: Dict[str, List[float]] = defaultdict(list)
    months: Dict[str, dict] = defaultdict(lambda: {'messages': 0, 'conversations': 0, 'by': Counter(),
                                                   'started': Counter()})
    for i, m in enumerate(msgs):
        gap = m.time - msgs[i - 1].time if i else None
        month = months[m.time.strftime('%Y-%m')]
        month['messages'] += 1
        month['by'][m.sender] += 1
        if gap is None or gap > CONVERSATION_GAP:
            started[m.sender] += 1
            month['conversations'] += 1
            month['started'][m.sender] += 1
            if i:
                ended[msgs[i - 1].sender] += 1
        else:
            if m.sender != msgs[i - 1].sender:
                reply_gaps[m.sender].append(gap.total_seconds())
            elif gap >= FOLLOW_UP_GAP:
                follow_ups[m.sender] += 1
        if gap is not None and gap >= ICE_BREAK_GAP:
            ice_breaks[m.sender] += 1
    ended[msgs[-1].sender] += 1

    # --- Overview ---
    days = Counter(m.time.date() for m in msgs)
    hourly, heatmap = [0] * 24, [[0] * 24 for _ in range(7)]
    for m in msgs:
        hourly[m.time.hour] += 1
        heatmap[m.time.weekday()][m.time.hour] += 1
    span = (msgs[-1].time.date() - msgs[0].time.date()).days + 1
    peak_day = max(days.items(), key=lambda kv: kv[1])
    overview = {
        'messages': total,
        'first': msgs[0].time.isoformat(),
        'last': msgs[-1].time.isoformat(),
        'span_days': span,
        'active_days': len(days),
        'daily_avg': round(total / span, 1),
        'longest_streak': streak(days),
        'peak_day': [peak_day[0].isoformat(), peak_day[1]],
        'peak_hour': hourly.index(max(hourly)),
        'peak_weekday': max(range(7), key=lambda d: sum(heatmap[d])),
        'weekend_share': sum(sum(heatmap[d]) for d in (5, 6)) / total,
        'night_share': sum(hourly[h] for h in NIGHT_HOURS) / total,
        'style': time_style(hourly),
        'conversations': sum(started.values()),
        'members': len(names),
        'daily': [[d.isoformat(), n] for d, n in sorted(days.items())],
        'hourly': hourly,
        'heatmap': heatmap,
        'types': dict(Counter(m.kind for m in msgs).most_common()),
    }

    # --- Members (every ranking is a sort of this table) ---
    by_sender: Dict[str, List[Msg]] = defaultdict(list)
    for m in msgs:
        by_sender[m.sender].append(m)
    members = []
    for sender, ms in sorted(by_sender.items(), key=lambda kv: -len(kv[1]))[:MAX_MEMBERS]:
        texts = [m.text for m in ms if m.text]
        member_hourly = [0] * 24
        for m in ms:
            member_hourly[m.time.hour] += 1
        phrases = Counter(t.strip().lower() for t in texts if 0 < len(t.strip()) <= 30 and not LINK.search(t))
        members.append({
            'id': sender,
            'name': names[sender],
            'messages': len(ms),
            'share': len(ms) / total,
            'avg_length': round(sum(map(len, texts)) / len(texts), 1) if texts else 0,
            'media': sum(m.kind != 'text' for m in ms),
            'stickers': sum(m.kind == 'sticker' for m in ms),
            'night': sum(member_hourly[h] for h in NIGHT_HOURS),
            'active_days': len({m.time.date() for m in ms}),
            'streak': streak({m.time.date() for m in ms}),
            'last': ms[-1].time.isoformat(),
            'style': time_style(member_hourly),
            'started': started[sender],
            'ended': ended[sender],
            'ice_breaks': ice_breaks[sender],
            'follow_ups': follow_ups[sender],
            'replies': len(reply_gaps[sender]),
            'reply_median': median(reply_gaps[sender]) if reply_gaps[sender] else None,
            'catchphrases': [[p, n] for p, n in phrases.most_common(5) if n >= 3],
            'words': Counter(w for t in texts for w in words(t)).most_common(8),
        })

    # --- Who replies to whom (Telegram's explicit replies) ---
    sender_of = {m.id: m.sender for m in msgs}
    pairs = Counter((m.sender, sender_of[m.reply_to]) for m in msgs
                    if m.reply_to in sender_of and sender_of[m.reply_to] != m.sender)

    # --- Hot repeats: the same short message sent in a row by 3+ different people ---
    repeats, chain = [], None
    for m in msgs + [Msg(0, msgs[-1].time, '', '', 'text', '', None)]:  # sentinel flushes the last chain
        text = m.text.strip().lower()
        if chain and text and text == chain['text']:
            chain['people'].add(m.sender)
            chain['count'] += 1
            continue
        if chain and len(chain['people']) >= 3:
            repeats.append({'text': chain['text'], 'people': len(chain['people']), 'count': chain['count'],
                            'time': chain['time']})
        chain = {'text': text, 'people': {m.sender}, 'count': 1, 'time': m.time.isoformat()} \
            if text and len(text) <= 50 else None
    repeats.sort(key=lambda r: (-r['people'], -r['count']))

    monthly = []
    for key, mo in sorted(months.items()):
        row = {'month': key, 'messages': mo['messages'], 'conversations': mo['conversations'],
               'active_members': len(mo['by'])}
        if private:  # per-person split only makes sense for two people
            row['by'], row['started'] = dict(mo['by']), dict(mo['started'])
        monthly.append(row)

    all_text = [m.text for m in msgs if m.text]
    return {
        'private': private,
        'overview': overview,
        'members': members,
        'monthly': monthly,
        'words': Counter(w for t in all_text for w in words(t)).most_common(40),
        'emojis': Counter(e['emoji'] for t in all_text for e in emoji.emoji_list(t)).most_common(20),
        'interactions': [[names[a], names[b], n] for (a, b), n in pairs.most_common(15)],
        'repeats': repeats[:10],
    }
