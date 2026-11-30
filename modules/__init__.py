"""Enabled modules. To add one: create modules/<name>/ with setup(app), then list it here."""
from modules import chat_analysis, user_tracker

MODULES = [user_tracker, chat_analysis]
