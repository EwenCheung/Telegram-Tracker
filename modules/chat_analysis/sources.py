"""Where messages come from: your Telegram account (Telethon) or a Telegram Desktop export (result.json)."""
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from telethon import utils

from .analysis import Msg


def _kind(m) -> str:
    if m.sticker:
        return 'sticker'
    if m.gif:
        return 'gif'
    if m.voice:
        return 'voice'
    if m.video or m.video_note:
        return 'video'
    if m.photo:
        return 'photo'
    if m.document:
        return 'file'
    if m.media:
        return 'other'  # poll, location, contact, ...
    return 'text'


def from_telethon(m) -> Optional[Msg]:
    """Telethon message -> Msg. None for service messages (joins, pins, ...)."""
    if m.action:
        return None
    sender = str(m.sender_id)
    name = utils.get_display_name(m.sender) if m.sender else ''
    return Msg(m.id, m.date.astimezone(), sender, name or sender, _kind(m), m.message or '', m.reply_to_msg_id)


EXPORT_MEDIA = {'sticker': 'sticker', 'animation': 'gif', 'voice_message': 'voice', 'video_message': 'video',
                'video_file': 'video', 'audio_file': 'file'}


def from_export(data: dict) -> Tuple[str, bool, Optional[int], List[Msg]]:
    """Telegram Desktop: open the chat -> ⋮ -> Export chat history -> format JSON.

    Returns (title, private, chat id, messages).
    """
    if not isinstance(data, dict) or not isinstance(data.get('messages'), list):
        raise ValueError('Not a single-chat export. In Telegram Desktop open the chat → ⋮ → Export chat history, '
                         'format JSON, and use the result.json it creates')
    msgs = []
    for m in data['messages']:
        if m.get('type') != 'message':
            continue  # service messages
        if 'date_unixtime' in m:
            time = datetime.fromtimestamp(int(m['date_unixtime']), timezone.utc).astimezone()
        else:  # older exports: local time of the exporting computer
            time = datetime.fromisoformat(m['date']).astimezone()
        text = m.get('text', '')
        if isinstance(text, list):  # formatted text comes as a list of strings and {type, text} parts
            text = ''.join(p if isinstance(p, str) else p.get('text', '') for p in text)
        if m.get('media_type') in EXPORT_MEDIA:
            kind = EXPORT_MEDIA[m['media_type']]
        elif 'photo' in m:
            kind = 'photo'
        elif 'file' in m:
            kind = 'file'
        elif any(k in m for k in ('poll', 'location_information', 'contact_information')):
            kind = 'other'
        else:
            kind = 'text'
        sender = str(m.get('from_id') or m.get('from') or 'unknown')
        msgs.append(Msg(m['id'], time, sender, m.get('from') or sender, kind, text, m.get('reply_to_message_id')))
    private = data.get('type') in ('personal_chat', 'bot_chat', 'saved_messages')
    return data.get('name') or 'Imported chat', private, data.get('id'), msgs
