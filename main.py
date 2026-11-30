#!/usr/bin/env python3
"""Telegram Manager: runs the core platform with every module in modules/__init__.py."""
from core.app import App
from modules import MODULES

if __name__ == '__main__':
    App().run(MODULES)
