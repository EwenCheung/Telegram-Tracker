"""user-tracker: records when chosen people go online/offline. Bot commands, reports and a dashboard.

Settings: LOG_USER_UPDATES=true prints every change; ESCAPE_EMOJIS=true stores emoji in names as text.
"""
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
        app.command('report', 'Online report (default last 24h)', '[@username] [hours]')(self.cmd_report)
        app.command('add', 'Start tracking someone', '@username or +phone')(self.cmd_add)
        app.command('remove', 'Stop tracking someone', '@username or +phone')(self.cmd_remove)
        app.command('list', 'Show tracked users')(self.cmd_list)
        app.page('/user-tracker/', 'User tracker', os.path.join(HERE, 'dashboard.html'))
        app.api('/user-tracker/api/data', self.dashboard_data)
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

    # --- Bot commands ---

    async def _resolve(self, event, who: str):
        user = await self.app.resolve(who)
        if user is None:
            await event.reply(f'Could not find {who}. Phone numbers only work for people in your contacts.')
        return user

    async def cmd_report(self, event, arg: str):
        parts = arg.split()
        hours = int(parts.pop()) if parts and parts[-1].isdigit() else 24
        if parts:
            u = await self._resolve(event, parts[0])
            if u:
                await event.reply(stats.report_text(self.tracked.get(u.id, parts[0]), self.summary(u.id, hours), hours))
        elif self.tracked:
            await event.reply('\n\n'.join(stats.report_text(label, self.summary(i, hours), hours)
                                          for i, label in self.tracked.items()))
        else:
            await event.reply('Nobody tracked yet. Use /add')

    async def cmd_add(self, event, arg: str):
        if not arg:
            await event.reply('Usage: /add @username or +phone')
            return
        u = await self._resolve(event, arg)
        if u:
            label = f'@{u.username}' if u.username else f'{u.first_name} ({u.id})'
            self.store.track(u.id, label)
            self.tracked[u.id] = label
            warn = '' if u.contact else '\n⚠️ Not in your contacts - add them in Telegram, or no updates will arrive.'
            await event.reply(f'Now tracking {label}{warn}')

    async def cmd_remove(self, event, arg: str):
        if not arg:
            await event.reply('Usage: /remove @username or +phone')
            return
        u = await self._resolve(event, arg)
        if u:
            label = self.tracked.pop(u.id, f'@{u.username}' if u.username else str(u.id))
            self.store.untrack(u.id)
            await event.reply(f'Stopped tracking {label}')

    async def cmd_list(self, event, arg: str):
        await event.reply('Tracking:\n' + '\n'.join(self.tracked.values()) if self.tracked
                          else 'Nobody tracked yet. Use /add')
