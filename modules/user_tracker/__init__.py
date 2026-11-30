"""user-tracker: records when chosen people go online/offline. /add and /list in the bot; a dashboard tab with reports
where people can also be added and removed.

Settings: LOG_USER_UPDATES=true prints every change; ESCAPE_EMOJIS=true stores emoji in names as text.
"""
import json
import os
from datetime import datetime

import emoji
from telethon import events, types

from . import stats
from .store import TrackedUser, TrackerStore

HERE = os.path.dirname(os.path.abspath(__file__))


def setup(app):
    UserTracker(app)


class UserTracker:

    def __init__(self, app):
        self.app = app
        with open(os.path.join(HERE, 'schema.sql')) as f:
            app.db.apply_schema(f.read())
        self.store = TrackerStore(app.db)
        self.tracked = self.store.tracked()  # {user_id: label} - only these users are recorded
        self.log_updates = os.getenv('LOG_USER_UPDATES', 'false').lower() == 'true'
        self.escape_emojis = os.getenv('ESCAPE_EMOJIS', 'false').lower() == 'true'

        app.client.add_event_handler(self.on_status, events.UserUpdate())
        app.command('list', 'Who you are tracking')(self.cmd_list)
        app.command('add', 'Start tracking someone', '@username or +phone')(self.cmd_add)
        app.page('/user-tracker/', 'User tracker', os.path.join(HERE, 'dashboard.html'))
        app.api('/user-tracker/api/data', self.dashboard_data)
        app.api('/user-tracker/api/track', self.api_add, method='POST')
        app.api('/user-tracker/api/track', self.api_remove, method='DELETE')
        app.on_startup(self.on_startup)

    async def on_startup(self):
        print(f'user-tracker: tracking {len(self.tracked)} users', flush=True)

    # --- Recording ---

    async def on_status(self, event):
        update = event.original_update
        if not isinstance(update, types.UpdateUserStatus) or update.user_id not in self.tracked:
            return
        try:
            tg_user = await self.app.client.get_entity(update.user_id)
        except ValueError:
            return  # not in the session's entity cache (not a contact/dialog) - can't resolve

        online = isinstance(update.status, types.UserStatusOnline)
        known = online or isinstance(update.status, types.UserStatusOffline)
        first, last = tg_user.first_name, tg_user.last_name
        if self.escape_emojis:
            first, last = emoji.demojize(first), emoji.demojize(last) if last else None

        user = TrackedUser(
            id=tg_user.id,
            online=online,
            time=datetime.now().astimezone() if online or not known else update.status.was_online.astimezone(),
            expires=update.status.expires.astimezone() if online else None,
            username=tg_user.username, first_name=first, last_name=last, phone=tg_user.phone,
        )
        if self.log_updates:
            print(f"{'✅' if online else '❌'} {first}{' ' + last if last else ''}", flush=True)
        self.store.record(user)

    # --- Reports ---

    def summary(self, user_id: int, hours: int):
        user = self.store.get(user_id)
        if user is None:
            return None
        return stats.summarize(user, self.store.history(user_id), datetime.now().astimezone(), hours)

    def dashboard_data(self, query: dict) -> dict:
        hours = query.get('hours', '24')
        hours = min(int(hours), 24 * 31) if hours.isdigit() and int(hours) > 0 else 24
        users = []
        for user_id, label in self.tracked.items():
            s = self.summary(user_id, hours)
            users.append({
                'id': user_id,
                'label': label,
                'online_now': bool(s and s['online_now']),
                'last_seen': s['last_seen'].isoformat() if s and s['last_seen'] else None,
                'online_seconds': s['online_seconds'] if s else 0,
                'periods': [[a.isoformat(), b.isoformat()] for a, b in s['periods']] if s else [],
            })
        return {'hours': hours, 'now': datetime.now().astimezone().isoformat(), 'users': users}

    # --- Who is tracked: bot (/add, /list) and dashboard (add, remove) ---

    async def add(self, who: str):
        """@username, +phone or id -> (label, warning or None). Raises ValueError with a message for the user."""
        who = (who or '').strip()
        if not who:
            raise ValueError('Enter an @username or a phone number like +6591234567')
        user = await self.app.resolve(who)
        if user is None:
            raise ValueError(f'Could not find {who}. Use their @username - phone numbers only work for your contacts.')
        if not isinstance(user, types.User) or user.bot:
            raise ValueError(f'{who} is a group, channel or bot - only people can be tracked.')
        label = f'@{user.username}' if user.username else f'{user.first_name} ({user.id})'
        self.store.track(user.id, label)
        self.tracked[user.id] = label
        warning = None if user.contact else ('Not in your contacts - add them in Telegram, or their online status '
                                             'may never arrive.')
        return label, warning

    def remove(self, user_id: int):
        """Stop recording someone. Their history so far is kept."""
        self.tracked.pop(user_id, None)
        self.store.untrack(user_id)

    async def cmd_add(self, event, arg: str):
        try:
            label, warning = await self.add(arg)
        except ValueError as e:
            await event.reply(str(e) if arg else 'Usage: /add @username or /add +6591234567')
            return
        await event.reply(f'Now tracking {label}' + (f'\n⚠️ {warning}' if warning else ''))

    async def cmd_list(self, event, arg: str):
        people = '\n'.join(f'• {label}' for label in self.tracked.values())
        await event.reply((f'Tracking {len(self.tracked)}:\n{people}' if self.tracked else 'Nobody tracked yet.')
                          + '\n\nAdd: /add @username · Remove people and see reports: /dashboard')

    async def api_add(self, query: dict, body: bytes):
        try:
            label, warning = await self.add(json.loads(body or b'{}').get('who', ''))
        except ValueError as e:
            return {'error': str(e)}
        return {'label': label, 'warning': warning}

    def api_remove(self, query: dict):
        if not query.get('id', '').isdigit():
            return {'error': 'Missing id'}
        self.remove(int(query['id']))
        return {'ok': True}
