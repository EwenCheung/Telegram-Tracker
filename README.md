# Telegram Manager

![python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)

Tools for managing your Telegram account, controlled from your own Telegram bot, with a password-protected web dashboard. Built from **modules** - each one adds bot commands and dashboard pages.

| Module | What it does |
|---|---|
| **user-tracker** | Records when chosen people go online and offline. `/add @someone`, `/report`, and a dashboard with a timeline, summary, and every session (from / to / duration) |
| *more coming* | e.g. message analysis - see [Adding a module](#adding-a-module) |

Only you can control the bot. All times are Singapore Time (SGT).

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/EwenCheung/Telegram-Tracker)

**Setup overview** (about 20 minutes, all free):

1. [Get your keys](#1-get-your-keys) - Telegram API ID/hash + a bot
2. [Run it on your computer once](#2-run-it-on-your-computer-once) - log in to Telegram
3. [Deploy to Render](#3-deploy-to-render) - runs 24/7
4. [Set the dashboard password](#4-set-the-dashboard-password)
5. [Keep it awake with UptimeRobot](#5-keep-it-awake-with-uptimerobot)
6. [Start tracking](#6-start-tracking)

---

## 1. Get your keys

| What | How |
|---|---|
| **API ID + API hash** | Go to [my.telegram.org](https://my.telegram.org) → log in with your phone → *API development tools* → fill in any app name → copy `api_id` and `api_hash` |
| **Bot token** | In Telegram, open [@BotFather](https://t.me/BotFather) → send `/newbot` → pick a name and a username ending in `bot` → copy the token it gives you |

> These are secrets. Never share them or commit `.env` / `*.session` files (they're already in `.gitignore`).

---

## 2. Run it on your computer once

This is where you log in to Telegram. You need [Python 3.8+](https://www.python.org/downloads/).

```bash
git clone https://github.com/EwenCheung/Telegram-Tracker.git
cd Telegram-Tracker

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
```

Open `.env` and fill in:
```
API_ID=12345678
API_HASH=0123456789abcdef0123456789abcdef
BOT_TOKEN=123456789:AAH...
```

Then:
```bash
python main.py                     # creates the local database automatically
```

When asked:
1. **Phone** → your phone number with country code, e.g. `+6591234567` (not the bot token)
2. **Code** → the code Telegram sends to your Telegram app (and your 2FA password if you have one)

When you see `Running.` it works. Open your bot in Telegram, send `/start` - it should answer.

Press `Ctrl+C` to stop it before deploying.

---

## 3. Deploy to Render

1. **Export your login** (in the project folder, on your computer):
   ```bash
   python scripts/export_session.py
   ```
   Copy the long text it prints. It is like a password for your Telegram account - don't share it.

2. **Fork this repo** to your GitHub account (or push it to your own repo).

3. Click **Deploy to Render** at the top of this page (or in [Render](https://dashboard.render.com): *New → Blueprint* → pick your repo).

4. Render asks for these values - paste them in:

   | Key | Value |
   |---|---|
   | `API_ID` | from step 1 |
   | `API_HASH` | from step 1 |
   | `BOT_TOKEN` | from step 1 |
   | `SESSION_STRING` | the text from `export_session.py` |
   | `DASHBOARD_PASSWORD` | make up a strong password (for the web dashboard) |

5. Click **Apply**. Render creates a free web service + a free Postgres database and starts the tracker. After a few minutes, the *Logs* tab shows `user-tracker: tracking 0 users` and `Running.`

Your app URL looks like `https://telegram-tracker-xxxx.onrender.com` (shown at the top of the service page in Render).

> **Don't run `python main.py` on your computer while Render is running.** Using the same Telegram login in two places at once can get it cancelled.

---

## 4. Set the dashboard password

Skip this if you already filled in `DASHBOARD_PASSWORD` in step 3.

1. In Render, open your **telegram-tracker** service → **Environment**
2. **Add Environment Variable**: key `DASHBOARD_PASSWORD`, value = a strong password
3. Click **Save, rebuild, and deploy**

Open your app URL → log in with **any username** and that password.

| URL | What it is |
|---|---|
| `https://…onrender.com/` | Dashboard (asks for the password), opens `/user-tracker/` |
| `https://…onrender.com/health` | Health check - always answers `ok`, no password |

---

## 5. Keep it awake with UptimeRobot

Render's free tier **sleeps after 15 minutes without visits**, and while it sleeps nothing is tracked. A free UptimeRobot monitor visits it every 5 minutes so it never sleeps.

1. Sign up at [uptimerobot.com](https://uptimerobot.com) (free, no API key needed)
2. **+ New monitor**
3. Fill in:

   | Field | Value |
   |---|---|
   | Monitor type | **HTTP(s)** |
   | URL | `https://telegram-tracker-xxxx.onrender.com/health` ← must end with **`/health`** |
   | Monitoring interval | **5 minutes** |

4. **Create monitor**. Within a few minutes it should show **Up**.

> **Monitor shows "Down"?** Check the URL ends with `/health`. The main URL (`/`) is the password-protected dashboard, so it answers "403 / 401" to UptimeRobot, which counts as down.

---

## 6. Start tracking

Send these to your bot (it only answers you - the account you logged in with):

| Command | What it does |
|---|---|
| `/add @username` or `/add +6591234567` | Start tracking someone |
| `/remove @username` | Stop tracking |
| `/list` | Who you're tracking |
| `/report` | Report for everyone, last 24h |
| `/report 72` | Report for everyone, last 72h |
| `/report @username 48` | Report for one person, last 48h |
| `/dashboard` | Button that opens the web dashboard |
| `/help` | All commands |

Example `/report`:
```
@alice - 🟢 online now
  Online 1h 30m in last 24h, 2 sessions
```

**The dashboard** shows, for 24h / 3 days / 7 days:
- a timeline of when each person was online (hover for times)
- a summary: online now / last seen, total time online, sessions, average and longest session
- every session: from, to, and how long - filterable by person

### Someone not showing up?

Telegram only shares someone's online status if:
- they're **in your Telegram contacts** (the bot warns you after `/add` if they're not), and
- their *Privacy → Last seen & online* setting lets you see it.

Nobody can see the status of people who hide it - that's Telegram's rule, not this app's.

---

## Good to know

- **Free Postgres expires after 30 days** on Render (deleted 14 days later, with its data). Before then, upgrade it in Render, or create a new free Postgres and update `DATABASE_URL` - or use another free Postgres such as [Supabase](https://supabase.com) by setting `DATABASE_URL` to its connection string.
- **Updates deploy automatically**: every push to GitHub redeploys on Render.
- **Something wrong?** Check the *Logs* tab of your service in Render.
- **Changing the Telegram account**: run step 2 again with the new account, then update `SESSION_STRING` in Render.

### Dashboard on your computer (optional)

Add to `.env`, restart `python main.py`, then open http://localhost:8080 (any username + your password):
```
PORT=8080
DASHBOARD_PASSWORD=pick-a-strong-password
```

### All settings

| Key | Default | Meaning |
|---|---|---|
| `API_ID`, `API_HASH` | - | Telegram app credentials (required) |
| `BOT_TOKEN` | - | Bot from @BotFather (needed for commands) |
| `DASHBOARD_PASSWORD` | - | Dashboard password. Unset = dashboard off |
| `SESSION_STRING` | - | Telegram login for servers without a disk (Render) |
| `DB_TYPE` | `sqlite` | `sqlite` or `postgres` (Render uses `postgres`) |
| `DB_PATH` | `database.sqlite` | SQLite file (local) |
| `DATABASE_URL` | - | Postgres connection URL (Render sets it) |
| `PORT` | - | Web port for the dashboard and `/health` (Render sets it) |
| `LOG_USER_UPDATES` | `false` | user-tracker: print `✅ Name` / `❌ Name` on every change |
| `ESCAPE_EMOJIS` | `false` | user-tracker: store emoji in names as text |

---

## How the code is organised

```
main.py                   starts the app with every module
core/                     the platform - shared by all modules
  app.py                  App: Telegram login, bot, web server, database, run loop
  bot.py                  owner-only bot commands, /help and the "/" menu
  web.py                  /health, password login, pages and JSON APIs
  db.py                   SQLite (local) or Postgres (Render), same interface
modules/
  __init__.py             MODULES = [...]  - the enabled modules
  user_tracker/           online/offline tracking
    __init__.py           setup(app): wires commands, events, pages
    store.py              its database tables and queries
    stats.py              report maths (pure functions)
    schema.sql            its tables (created automatically)
    dashboard.html        its dashboard page
tests/                    python -m unittest
scripts/export_session.py prints SESSION_STRING for Render
```

## Adding a module

A module is a folder in `modules/` with a `setup(app)` function. Everything it needs comes from `app`:

| `app.` | Use it to |
|---|---|
| `client` | use your Telegram account (Telethon client) - read messages, listen to events |
| `db` | `db.execute(sql, params)` with `?` placeholders, `db.commit()`, `db.apply_schema(sql)` |
| `command(name, description, usage='')` | add a bot command (owner-only, shows in `/help` and the `/` menu) |
| `page(path, title, html_file)` | add a password-protected dashboard page |
| `api(path, fn)` | add a password-protected JSON endpoint: `fn(query) -> dict` |
| `on_startup(fn)` | run an async function after connecting to Telegram |
| `resolve(who)` | look up a user from `@username`, `+phone` or id |

Example - `modules/message_stats/__init__.py`:

```python
from telethon import events


def setup(app):
    app.db.apply_schema('CREATE TABLE IF NOT EXISTS message_stats_counts (chat_id bigint PRIMARY KEY, n integer)')

    @app.client.on(events.NewMessage(incoming=True))
    async def count(event):
        app.db.execute('INSERT INTO message_stats_counts (chat_id, n) VALUES (?, 1) '
                       'ON CONFLICT (chat_id) DO UPDATE SET n = message_stats_counts.n + 1', (event.chat_id,))
        app.db.commit()

    @app.command('messages', 'Messages received per chat')
    async def messages(event, arg):
        rows = app.db.execute('SELECT chat_id, n FROM message_stats_counts ORDER BY n DESC').fetchall()
        await event.reply('\n'.join(f"{r['chat_id']}: {r['n']}" for r in rows) or 'No messages yet')
```

Then enable it in `modules/__init__.py`:
```python
from modules import user_tracker, message_stats

MODULES = [user_tracker, message_stats]
```

Rules of thumb:
- **Prefix your tables** with the module name (`message_stats_...`) and use `CREATE TABLE IF NOT EXISTS` - schemas run on every start.
- **Put web paths under the module name** (`/message-stats/...`). With more than one page, `/` becomes a list of dashboards.
- **Keep logic pure where you can** (like `user_tracker/stats.py`) so it's easy to test in `tests/`.

---

## Disclaimer

For personal and educational use. Respect people's privacy and get their consent before tracking their activity. Automating a Telegram account is subject to Telegram's Terms of Service.

## License

MIT
