"""user-tracker persistence: who is tracked, each user's current status, and the history of status changes."""
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from core.db import Database, to_datetime


@dataclass
class TrackedUser:
    id: int
    online: bool
    time: datetime               # when the current status started
    expires: Optional[datetime]  # when "online" lapses unless Telegram renews it
    username: Optional[str]
    first_name: str
    last_name: Optional[str]
    phone: Optional[str]


class TrackerStore:

    def __init__(self, db: Database):
        self.db = db

    # --- Who is tracked ---

    def tracked(self) -> Dict[int, str]:
        return {r['id']: r['label'] for r in self.db.execute('SELECT id, label FROM tracked').fetchall()}

    def track(self, user_id: int, label: str):
        self.db.execute('DELETE FROM tracked WHERE id = ?', (user_id,))
        self.db.execute('INSERT INTO tracked (id, label) VALUES (?, ?)', (user_id, label))
        self.db.commit()

    def untrack(self, user_id: int):
        self.db.execute('DELETE FROM tracked WHERE id = ?', (user_id,))
        self.db.commit()

    # --- Status ---

    def get(self, user_id: int) -> Optional[TrackedUser]:
        r = self.db.execute('SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()
        if r is None:
            return None
        return TrackedUser(
            id=r['id'], online=bool(r['status_online']), time=to_datetime(r['status_time']),
            expires=to_datetime(r['status_expires']), username=r['username'],
            first_name=r['first_name'], last_name=r['last_name'], phone=r['phone_number'],
        )

    def record(self, new: TrackedUser):
        """Save a status update. A change of online/offline is appended to the history."""
        old = self.get(new.id)

        if old is None:
            self.db.execute(
                'INSERT INTO users (id, status_online, status_time, status_expires, username, first_name, last_name, '
                'phone_number) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (new.id, new.online, new.time, new.expires, new.username, new.first_name, new.last_name, new.phone))
            self._add_change(new.id, new.online, new.time)
            self.db.commit()
            return

        if old.online and old.expires and old.expires < datetime.now().astimezone():
            # Online status expired without an "offline" update: record offline at expiry time
            self.db.execute('UPDATE users SET status_online = FALSE, status_time = ?, status_expires = NULL '
                            'WHERE id = ?', (old.expires, new.id))
            self._add_change(new.id, False, old.expires)
            old.online = False

        if old.online == new.online:
            if new.online:  # still online: Telegram renewed the expiry
                self.db.execute('UPDATE users SET status_expires = ? WHERE id = ?', (new.expires, new.id))
        else:
            self._add_change(new.id, new.online, new.time)
            self.db.execute(
                'UPDATE users SET status_online = ?, status_time = ?, status_expires = ?, username = ?, '
                'first_name = ?, last_name = ?, phone_number = ? WHERE id = ?',
                (new.online, new.time, new.expires, new.username, new.first_name, new.last_name, new.phone, new.id))
        self.db.commit()

    def history(self, user_id: int) -> List[Tuple[bool, datetime]]:
        """All (online, time) changes for a user, oldest first."""
        # ponytail: loads the user's full history; add a time filter if it gets slow
        rows = self.db.execute('SELECT state, time FROM updates WHERE id = ?', (user_id,)).fetchall()
        return sorted(((bool(r['state']), to_datetime(r['time'])) for r in rows), key=lambda r: r[1])

    def _add_change(self, user_id: int, online: bool, at: datetime):
        self.db.execute('INSERT INTO updates (id, state, time) VALUES (?, ?, ?)', (user_id, online, at))
