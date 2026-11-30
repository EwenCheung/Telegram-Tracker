"""Pure report logic: status history in, online periods and summaries out. No database, no Telegram."""
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from .store import TrackedUser

Period = Tuple[datetime, datetime]


def online_intervals(history: List[Tuple[bool, datetime]], since: datetime, until: datetime) -> List[Period]:
    """history: [(online, time)] oldest first. Returns online (start, end) periods clipped to [since, until]."""
    out, online_from = [], None
    for online, t in history:
        if online and online_from is None:
            online_from = t
        elif not online and online_from is not None:
            out.append((max(online_from, since), min(t, until)))
            online_from = None
    if online_from is not None:
        out.append((max(online_from, since), until))
    return [(s, e) for s, e in out if e > s]


def summarize(user: TrackedUser, history: List[Tuple[bool, datetime]], now: datetime, hours: int) -> dict:
    """Status + online periods for the last `hours`."""
    # Online session still open: count until it expired (if the "went offline" update never arrived)
    until = min(now, user.expires) if user.online and user.expires else now
    periods = online_intervals(history, now - timedelta(hours=hours), until)
    online_now = user.online and until == now
    return {
        'online_now': online_now,
        'last_seen': None if online_now else (user.expires if user.online else user.time),
        'periods': periods,
        'online_seconds': sum((e - s).total_seconds() for s, e in periods),
    }


def fmt_duration(seconds: float) -> str:
    h, m = divmod(int(seconds) // 60, 60)
    return f'{h}h {m}m' if h else f'{m}m'


def report_text(label: str, summary: Optional[dict], hours: int) -> str:
    if summary is None:
        return f'{label}\n  No data yet'
    state = '🟢 online now' if summary['online_now'] else f"⚪ last seen {summary['last_seen']:%d %b %H:%M}"
    return f"{label} - {state}\n  Online {fmt_duration(summary['online_seconds'])} in last {hours}h, " \
           f"{len(summary['periods'])} sessions"
