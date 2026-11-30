"""The platform every module plugs into: Telegram clients, database, bot commands, web pages, run loop.

A module is a package with setup(app). Everything a module may use is in the "Module interface" section below.
"""
import os
import time
from typing import Awaitable, Callable, List, Optional

from dotenv import load_dotenv
from telethon import Button, TelegramClient, functions
from telethon.sessions import StringSession

from core.bot import ButtonHandler, CommandRouter, FileHandler, Handler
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

    # ---- Module interface ----

    def command(self, name: str, description: str, usage: str = ''):
        """Decorator: owner-only bot command. Handler: async (event, arg) -> None. No-op without BOT_TOKEN."""
        def register(handler: Handler) -> Handler:
            if self.commands:
                self.commands.add(name, description, handler, usage)
            return handler
        return register

    def button(self, prefix: str):
        """Decorator: owner-only handler for inline buttons made with Button.inline(text, f'{prefix}:{data}').

        Handler: async (event, data) -> None. Telegram limits a button's payload to 64 bytes.
        """
        def register(handler: ButtonHandler) -> ButtonHandler:
            if self.commands:
                self.commands.add_button(prefix, handler)
            return handler
        return register

    def on_file(self, handler: FileHandler) -> FileHandler:
        """Run when the owner sends the bot a file. Handler: async (event) -> None; ignore files that aren't yours."""
        if self.commands:
            self.commands.add_file_handler(handler)
        return handler

    def page(self, path: str, title: str, file: str):
        """Password-protected HTML page served from `file`. It becomes a tab on the dashboard."""
        self.web.add_page(path, title, file)

    def api(self, path: str, fn: Callable, method: str = 'GET'):
        """Password-protected JSON endpoint returning fn's JSON-serialisable value. fn may be async.

        GET / DELETE: fn(query params). POST: fn(query params, body bytes) - the body must be JSON, at most 25 MB.
        """
        self.web.add_api(path, fn, method)

    def dashboard_link(self, path: str = '/') -> Optional[str]:
        """Public https link to the dashboard for Telegram buttons, or None (dashboard off, or only on localhost)."""
        url = public_url()
        return url + path if url and url.startswith('https://') and self.web.enabled else None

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

    def setup(self, modules: list):
        """Let each module register itself. /dashboard goes last, so the bot's menu ends with it."""
        for module in modules:
            module.setup(self)
        self.command('dashboard', 'Open the web dashboard - everything else is there')(self._cmd_dashboard)
        if self.commands:
            self.commands.attach()

    def run(self, modules: list):
        self.setup(modules)

        while True:
            try:
                # Our own phone prompt: Telethon's default also offers 'or bot token', which would log in as the bot
                with self.client.start(phone=lambda: input('Please enter your phone number: ')):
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
        url, link = public_url(), self.dashboard_link()
        if not url or not self.web.enabled:
            await event.reply('Dashboard is off. Set PORT and DASHBOARD_PASSWORD (on Render: only DASHBOARD_PASSWORD).')
        elif link:
            await event.reply('📊 Your dashboard (log in with any username + your DASHBOARD_PASSWORD)',
                              buttons=Button.url('Open dashboard', link))
        else:  # Telegram rejects buttons to localhost, so send the link as text
            await event.reply(f'📊 Your dashboard: {url}\n(only opens on the computer running the tracker)')
