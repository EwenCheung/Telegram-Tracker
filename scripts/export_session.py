#!/usr/bin/env python3
"""Print your logged-in session as a string, for the SESSION_STRING env var on Render.
Run from the project folder after logging in locally once (python main.py).
Treat the output like a password: it gives full access to your Telegram account."""
from telethon.sessions import SQLiteSession, StringSession

print(StringSession.save(SQLiteSession('status-collector')))
