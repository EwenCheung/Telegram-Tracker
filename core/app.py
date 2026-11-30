"""The platform every module plugs into: Telegram clients, database, bot commands, web pages, run loop.

A module is a package with setup(app). Everything a module may use is in the "Module interface" section below.
"""
import os
import time
from typing import Awaitable, Callable, List, Optional

from dotenv import load_dotenv
from telethon import Button, TelegramClient, functions
from telethon.sessions import StringSession

from core.bot import CommandRouter, Handler
from core.db import Database, connect
from core.web import WebServer, public_url

load_dotenv()

# All times in Singapore Time (SGT, UTC+8), even on UTC servers like Render
os.environ['TZ'] = 'Asia/Singapore'
if hasattr(time, 'tzset'):  # not available on Windows
    time.tzset()


class App:

    def __init__(self):
        api_id, api_hash = os.getenv('API_ID', ''), os.getenv('API_HASH')
        if not api_id.isdigit() or not api_hash:
            raise SystemExit('Set API_ID (a number) and API_HASH in .env - see README')

        # SESSION_STRING (scripts/export_session.py) on hosts without a disk, else local session files
        session = os.getenv('SESSION_STRING')
        self.client = TelegramClient(StringSession(session) if session else 'status-collector', int(api_id), api_hash)
        self.db: Database = connect()
        self.web = WebServer(os.getenv('DASHBOARD_PASSWORD'))

        self._bot_token = os.getenv('BOT_TOKEN')
        self.commands = CommandRouter(TelegramClient(StringSession() if session else 'bot', int(api_id), api_hash)) \
            if self._bot_token else None
        self._startup_hooks: List[Callable[[], Awaitable[None]]] = []

        self.command('dashboard', 'Open the web dashboard')(self._cmd_dashboard)

    # ---- Module interface ----

    def command(self, name: str, description: str, usage: str = ''):
        """Decorator: owner-only bot command. Handler: async (event, arg) -> None. No-op without BOT_TOKEN."""
        def register(handler: Handler) -> Handler:
            if self.commands:
                self.commands.add(name, description, handler, usage)
            return handler
        return register

    def page(self, path: str, title: str, file: str):
        """Password-protected HTML page served from `file`."""
        self.web.add_page(path, title, file)

    def api(self, path: str, fn: Callable[[dict], object]):
        """Password-protected JSON endpoint: fn(query params) -> JSON-serialisable value."""
        self.web.add_api(path, fn)

    def on_startup(self, fn: Callable[[], Awaitable[None]]):
        """Run after every (re)connect to Telegram."""
        self._startup_hooks.append(fn)

    async def resolve(self, who: str):
        """@username, +phone or user id -> Telegram user, or None. Phone numbers only work for contacts."""
        try:
            return await self.client.get_entity(who)
        except (ValueError, TypeError):
            return None

    # ---- Running ----

    def run(self, modules: list):
        for module in modules:
            module.setup(self)
        if self.commands:
            self.commands.attach()

        while True:
            try:
                with self.client:
                    self.client.loop.run_until_complete(self._startup())
                    self.client.run_until_disconnected()
            except (KeyboardInterrupt, SystemExit):
                print('Exiting...')
                break
            except Exception as e:
                print(e, flush=True)
                time.sleep(30)

    async def _startup(self):
        if os.getenv('PORT'):
            await self.web.start(int(os.environ['PORT']))

        # Fill the entity cache so get_entity(user_id) works for contacts and chats
        await self.client(functions.contacts.GetContactsRequest(hash=0))
        await self.client.get_dialogs()

        if self.commands:
            await self.commands.start(self._bot_token, owner_id=(await self.client.get_me()).id)
        for hook in self._startup_hooks:
            await hook()
        print('Running.', flush=True)

    async def _cmd_dashboard(self, event, arg: str):
        url: Optional[str] = public_url()
        if not url or not self.web.enabled:
            await event.reply('Dashboard is off. Set PORT and DASHBOARD_PASSWORD (on Render: only DASHBOARD_PASSWORD).')
        elif url.startswith('https://'):
            await event.reply('📊 Your dashboard (log in with any username + your DASHBOARD_PASSWORD)',
                              buttons=Button.url('Open dashboard', url))
        else:  # Telegram rejects buttons to localhost, so send the link as text
            await event.reply(f'📊 Your dashboard: {url}\n(only opens on the computer running the tracker)')
