"""Owner-only control bot. Modules add commands, inline-button handlers and file handlers.

/start and /help are built from the registered commands. Everyone except the owner is ignored.
"""
import re
from typing import Awaitable, Callable, Dict, List, Optional

from telethon import TelegramClient, events, functions, types

# handler(event, arg) - arg is the text after the command, stripped ('' if none)
Handler = Callable[[events.NewMessage.Event, str], Awaitable[None]]
# handler(event, data) - data is the button's payload after "prefix:"
ButtonHandler = Callable[[events.CallbackQuery.Event, str], Awaitable[None]]
FileHandler = Callable[[events.NewMessage.Event], Awaitable[None]]


class CommandRouter:

    def __init__(self, client: TelegramClient):
        self.client = client
        self.owner_id: Optional[int] = None
        self._commands: Dict[str, tuple] = {}  # name -> (description, usage, handler)
        self._buttons: Dict[str, ButtonHandler] = {}  # payload prefix -> handler
        self._file_handlers: List[FileHandler] = []

    def add(self, name: str, description: str, handler: Handler, usage: str = ''):
        if name in self._commands or name in ('start', 'help'):
            raise ValueError(f'Bot command /{name} is already registered')
        self._commands[name] = (description, usage, handler)

    def add_button(self, prefix: str, handler: ButtonHandler):
        if prefix in self._buttons or ':' in prefix:
            raise ValueError(f'Button prefix {prefix!r} is already registered or contains ":"')
        self._buttons[prefix] = handler

    def add_file_handler(self, handler: FileHandler):
        self._file_handlers.append(handler)

    def help_text(self) -> str:
        return '\n'.join(f'/{n}{" " + u if u else ""} - {d}' for n, (d, u, _) in self._commands.items())

    def attach(self):
        """Call once, after all commands are added."""
        names = '|'.join(map(re.escape, ['start', 'help', *self._commands]))
        self.client.add_event_handler(self._dispatch, events.NewMessage(
            pattern=rf'^/({names})(?:@\w+)?(?:\s+(.+))?$'))
        self.client.add_event_handler(self._on_button, events.CallbackQuery())
        self.client.add_event_handler(self._on_file, events.NewMessage(func=lambda e: e.file is not None))

    async def start(self, token: str, owner_id: int):
        self.owner_id = owner_id
        await self.client.start(bot_token=token)
        await self.client(functions.bots.SetBotCommandsRequest(  # the bot's "/" menu
            scope=types.BotCommandScopeDefault(), lang_code='',
            commands=[types.BotCommand(command=n, description=d) for n, (d, _, _) in self._commands.items()]
            + [types.BotCommand(command='help', description='Show all commands')]))

    async def _dispatch(self, event):
        if event.sender_id != self.owner_id:
            return  # ignore everyone except the logged-in account's owner
        name, arg = event.pattern_match.group(1), (event.pattern_match.group(2) or '').strip()
        if name in ('start', 'help'):
            await event.reply(self.help_text())
        else:
            await self._commands[name][2](event, arg)

    async def _on_button(self, event):
        prefix, _, data = event.data.decode(errors='replace').partition(':')
        handler = self._buttons.get(prefix)
        if event.sender_id != self.owner_id or handler is None:
            await event.answer()  # stops the button's loading spinner
            return
        await handler(event, data)

    async def _on_file(self, event):
        if event.sender_id != self.owner_id:
            return
        for handler in self._file_handlers:  # each handler checks whether the file is for it
            await handler(event)
