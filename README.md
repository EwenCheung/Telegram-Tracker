# Telegram Manager

![python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)

Tools for managing your Telegram account, controlled from your own Telegram bot, with a password-protected web dashboard. Built from **modules** - each one adds bot commands and a dashboard tab.

> [!NOTE]
> **For educational purposes only.** It only uses what Telegram already shows your account: **online status only works for people whose *Last seen & online* privacy setting lets you see it** (e.g. *Everybody*, or *My contacts* when you're their contact) - people who hide it can't be tracked. Chat analysis only covers chats you're already in, or exports you have. See the [Disclaimer](#disclaimer).

## Modules

| Module | What it does |
|---|---|
| **User tracker** | Records when chosen people go online and offline. `/add @someone` in the bot (or add them on the dashboard), and a dashboard tab with a timeline, summary, and every session (from / to / duration) |
| **Chat analysis** | `/analyse` any chat, or import a Telegram Desktop export on the dashboard, for a saved report: activity over time, when people talk, rankings, who starts conversations and replies fastest, words and catchphrases. With an AI key: a neutral, blunt **AI insight** of the whole chat and of single people in it, written in the third person (communication pattern, who feels what about whom, personalities, strengths and weaknesses, red and green flags, a bottom line) and **Ask AI**, a chatbot that answers questions about the chat with quotes |

**Want another module or feature?** [Open an issue](https://github.com/EwenCheung/Telegram-Tracker/issues/new) describing what you'd like, or share ideas and questions in [Discussions](https://github.com/EwenCheung/Telegram-Tracker/discussions) - or build it yourself, see [Adding a module](#adding-a-module).

Only you can control the bot. All times are Singapore Time (SGT).

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/EwenCheung/Telegram-Tracker)

> Do steps 1 and 2 before clicking this button - Render will ask for values you get there.

**Setup overview** (about 20 minutes, all free):

1. [Get your keys](#1-get-your-keys) - Telegram API ID/hash + a bot
2. [Run it on your computer once](#2-run-it-on-your-computer-once) - log in to Telegram
3. [Deploy to Render](#3-deploy-to-render) - runs 24/7
4. [Open the dashboard](#4-open-the-dashboard)
5. [Keep it awake with UptimeRobot](#5-keep-it-awake-with-uptimerobot)
6. [Use it](#6-use-it) - 4 bot commands, everything else on the dashboard

Setting it up again (new bot, deleted Render app)? Start with [Starting over](#starting-over).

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
Optional - for the AI insight and Ask AI, also fill in the three `AI_...` lines at the bottom (remove the `#` in front). See [AI features](#ai-features-optional). You can add them later.

Then:
```bash
python main.py                     # creates the local database automatically
```

When asked:
1. **Phone** → your phone number with country code, e.g. `+6591234567`
2. **Code** → the code Telegram sends to your Telegram app (and your 2FA password if you have one)

Not asked? You logged in on this computer before - the login is saved in `status-collector.session` and reused. (Delete that file to log in again, e.g. as another account.)

When you see `Running.` it works. Open your bot in Telegram, send `/start` - it should answer with the list of commands.

Press `Ctrl+C` to stop it before deploying.

---

## 3. Deploy to Render

1. **Export your login** (in the project folder, on your computer):
   ```bash
   python scripts/export_session.py
   ```
   Copy the long text it prints. It is like a password for your Telegram account - don't share it.

2. **Pick which repo Render deploys from.** Either works:
   - **This repo, as is** - use the **Deploy to Render** button at the top. You get the code as it is today; your copy doesn't update when this repo changes, and you can't change the code.
   - **Your own fork** - fork this repo first, then pick your fork in Render. Use this if you want to change the code: Render redeploys on every push to your fork.

3. **Start the Blueprint.** A Blueprint is the `render.yaml` in this repo: it tells Render to create the web service *and* the database for you - you don't create either by hand.
   - Sign up / log in at [render.com](https://dashboard.render.com) with GitHub, and allow Render to access your repo (if your repo isn't listed later: *Configure GitHub* → grant access to it).
   - Click **Deploy to Render** at the top of this page - or in Render: **New → Blueprint** → pick your repo → branch `main`.
   - **Blueprint name**: anything, e.g. `telegram-tracker`.
   - Render lists what it will create: a web service **telegram-tracker** and a Postgres database **telegram-tracker-db** (both *Free*).

4. Render asks for these values - paste them in:

   | Key | Value |
   |---|---|
   | `API_ID` | from step 1 |
   | `API_HASH` | from step 1 |
   | `BOT_TOKEN` | from step 1 |
   | `SESSION_STRING` | the text from `export_session.py` |
   | `DASHBOARD_PASSWORD` | make up a strong password (for the web dashboard) |
   | `AI_API_KEY`, `AI_MODEL`, `AI_BASE_URL` | *optional* - AI insight and Ask AI ([details](#ai-features-optional)). `AI_BASE_URL` is only needed for providers other than OpenAI. Leave all three blank to skip; you can add them later under *Environment* |

   Everything else (`PYTHON_VERSION`, `DB_TYPE`, `DATABASE_URL`) is filled in by the Blueprint - leave it. `DATABASE_URL` is wired to the new database automatically.

5. Click **Deploy Blueprint** (called **Apply** on some Render screens). Render creates the database first, then builds and starts the app - about 3-5 minutes.

6. **Check it worked**: open the **telegram-tracker** service → **Logs**. You should see `user-tracker: tracking 0 users` and then `Running.` Send `/start` to your bot - it answers.

Your app URL looks like `https://telegram-tracker-xxxx.onrender.com` (shown at the top of the service page in Render). Optional: group the service and database into a project from the Render dashboard (*New → Project*, then move both in) - it changes nothing else.

> **Blueprint failed with a database error?** Render allows only **one free Postgres per workspace**. Delete the old one (*Dashboard → the database → Settings → Delete Database*) and retry - see [Starting over](#starting-over).

> **Don't run `python main.py` on your computer while Render is running.** Using the same Telegram login in two places at once can get it cancelled.

---

## 4. Open the dashboard

Open your app URL (or send `/dashboard` to your bot and tap the button) → log in with your `DASHBOARD_PASSWORD`. Works on your phone too.

Left `DASHBOARD_PASSWORD` blank in step 3? The dashboard stays off until you set it: Render → your **telegram-tracker** service → **Environment** → **Add Environment Variable** `DASHBOARD_PASSWORD` = a strong password → **Save, rebuild, and deploy**.

| URL | What it is |
|---|---|
| `https://…onrender.com/` | Dashboard (asks for the password), with a tab per module: **User tracker**, **Chat analysis** |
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

> **Already have a monitor from an earlier setup?** A new Render service gets a new URL - edit the monitor's URL instead of creating another.

> **Monitor shows "Down"?** Check the URL ends with `/health`. The main URL (`/`) is the password-protected dashboard, so it answers "403 / 401" to UptimeRobot, which counts as down.

---

## 6. Use it

The bot has just four commands (it only answers you - the account you logged in with):

| Command | What it does |
|---|---|
| `/list` | Who you're tracking |
| `/add @username` or `/add +6591234567` | Start tracking someone |
| `/analyse` | Pick one of your recent chats and a period to analyse (`/analyse family` searches by name) |
| `/dashboard` | Button that opens the web dashboard |

**Everything else is on the dashboard** - it works on your phone too:

| Tab | What you can do |
|---|---|
| **User tracker** | Add and remove people · for 24h / 3 days / 7 days: a timeline of when each person was online, a summary (online now / last seen, time online, sessions, average and longest session), and every session from / to / duration |
| **Chat analysis** | **＋ Analyse a chat** (pick a chat and a period) or **Import** an export · switch between saved reports · **Delete** one · and on each report: 📊 Stats, ✨ AI insight, 💬 Ask AI ([details](#analyse-a-chat)) |

### Someone not showing up?

Telegram only shares someone's online status if:
- they're **in your Telegram contacts** (the bot and the dashboard warn you when you add someone who isn't), and
- their *Privacy → Last seen & online* setting lets you see it.

Nobody can see the status of people who hide it - that's Telegram's rule, not this app's.

### Analyse a chat

1. On the dashboard's **Chat analysis** tab click **＋ Analyse a chat** → pick a chat (search by name) → pick a period (7 days, 30 days, 1 year, all time) → **Analyse**. Or send `/analyse` to your bot and tap a chat and a period.
2. It reads the messages from your account and computes the stats with plain code - no AI, so it's quick. A progress bar shows each step (reading messages → computing statistics → saving). The report opens when it's done (the bot replies with a short summary and an **Open full report** button)
3. It runs on the server: switch tabs, close the page, or open the dashboard on your phone - every device shows the same progress. Starting the same analysis twice is blocked, and the same chat can be analysed again 30 seconds after it finishes.
4. The report is saved on the dashboard's **Chat analysis** tab until you delete it there. Analysing the same chat again replaces it.

**Import a chat export instead** - useful for chats you've left, or exports someone sent you:
1. In Telegram Desktop open the chat → **⋮** → **Export chat history** → untick photos/videos/files → format **Machine-readable JSON** → **Export**
2. On the dashboard's **Chat analysis** tab click **Import** (or drop the file on the page) and pick the `result.json` - or send that file to your bot

Files up to 25 MB (about 80,000 messages).

What the report shows - private chats get the relationship view, groups get rankings:

| Section | What it shows |
|---|---|
| Overview | messages, daily average, active days, longest daily streak, busiest day, peak time, weekend and late-night share |
| Over time | messages per day / week / month; for private chats, split by person |
| When | hour × weekday heatmap |
| Relationship *(private)* | who starts conversations, has the last word, breaks a 24h+ silence, writes again without a reply, typical reply time |
| Highlights *(groups)* | most active, night owl, conversation starter, ice breaker, longest streak, fastest replier, quietest lately |
| Members | every metric per person - click a column to rank by it |
| Words | most used words, emoji, each person's catchphrases; groups also get who-replies-to-whom and "hot repeats" |

**With an AI key** each report also gets two more views (tabs above the report). The AI only runs when you ask: **Analyse with AI** on the stats, or **＋ Analyse…** on the AI insight tab:

| View | What it does |
|---|---|
| **✨ AI insight** | Tick what to analyse - the **whole group** (or the **relationship** in a private chat) and any **people** in it - and they queue up and run one at a time, each with its own progress bar, the same on every device. **Whole chat:** what it is, the communication pattern, how interested each side is (0–100, with quotes), who invests more, personalities, green and red flags, conflicts, how it changed, the bottom line. **One person:** their role, personality, strengths and weaknesses, what they talk about, characteristic quotes, how they feel about the people they talk to most and how those people feel about them (0–100, both ways), and the bottom line. Everything is written like a neutral outside observer would: third person, direct, nobody's side - so there's no "who are you" to pick. Every analysis is kept, each in its own collapsible section (group first); the list at the top is the summary and jumps to a section. What personal analyses find about the group shows on the group view (at most 8 notes), and regenerating the group analysis folds them in. Pick the language (English / 中文); *Copy as text* to keep one elsewhere |
| **💬 Ask AI** | A chatbot for the chat: "Do they like me? Show evidence", "What did we argue about in March?", "这个群最近在聊什么？". It searches the messages itself (you see each search), then answers with quotes and dates. The conversation is saved; *New chat* starts over |

Up to 50,000 messages per analysis (the most recent), to fit Render's free memory.

### AI features (optional)

The ✨ AI insight and 💬 Ask AI work with any OpenAI-compatible API (OpenAI, OpenRouter, Groq, DeepSeek, a local Ollama, a university or company AI gateway, …). Set three values - in `.env` on your computer, and under *Environment* on Render (then *Save, rebuild, and deploy*):
```
AI_API_KEY=sk-...                     # your provider's API key
AI_MODEL=gpt-4o-mini                  # a chat model your provider offers
AI_BASE_URL=https://api.openai.com/v1 # your provider's API address, ending in /v1 - leave out for OpenAI
```
Without `AI_API_KEY` the reports still work; the AI tabs just explain how to turn them on.
Which model? Tested on SoCLaaS: `qwen3.8:27b` gives the sharpest insight but thinks for 3-6 minutes; `gpt-oss-120b` takes ~20 seconds and is a bit shallower. Ask AI is fast with both. Any model you use must support tool calling for Ask AI.

> **Privacy:** the AI features send messages to that provider - only when you start them: the insight a ~36,000-character sample across the whole chat, and Ask AI whatever its searches find. Without `AI_API_KEY` nothing leaves your server.
>
> To make the insight and Ask AI possible, the analysed messages are **stored (compressed) in your database** with the report. Deleting the analysis deletes them, and its Ask AI conversation. Reports made before this version keep working but need to be analysed again for the AI views.

---

## Good to know

- **Free Postgres expires after 30 days** on Render (deleted 14 days later, with its data). Before then, upgrade it in Render, or create a new free Postgres and update `DATABASE_URL` - or use another free Postgres such as [Supabase](https://supabase.com) by setting `DATABASE_URL` to its connection string.
- **Updates deploy automatically** if Render deploys from your own repo or fork: every push to it redeploys on Render.
- **Something wrong?** Check the *Logs* tab of your service in Render.
- **Changing the Telegram account**: delete `status-collector.session`, run step 2 again with the new account, then update `SESSION_STRING` in Render.

### Starting over

To set everything up again from scratch (e.g. a new bot or a new Render app). This deletes all tracking history and saved analyses.

1. **Render** ([dashboard.render.com](https://dashboard.render.com)) - delete all three, so the new Blueprint can create fresh ones:
   - the **telegram-tracker** web service: open it → *Settings* → **Delete Web Service**
   - the **telegram-tracker-db** database: open it → *Settings* → **Delete Database** (only one free Postgres is allowed per workspace)
   - the old Blueprint: **Blueprints** (left menu) → open it → **Delete Blueprint**
2. **Old bot** (optional): in [@BotFather](https://t.me/BotFather) send `/deletebot` and pick it. Then `/newbot` for a new token (step 1).
3. **On your computer**, in the project folder (no need to clone again):
   - `git pull` to get the latest version, then `pip install -r requirements.txt`
   - **keep your `.env`** - don't run `cp .env.example .env` again, it would overwrite your keys. Just put the new `BOT_TOKEN` in it
   - delete `bot.session` if it exists - it belongs to the old bot, and would stop the new token from being used
   - keep `status-collector.session` (your Telegram login) to skip the phone login, or delete it to log in again
4. Run `python main.py`, check the new bot answers `/start`, stop it with `Ctrl+C` - then follow steps [3](#3-deploy-to-render) to [6](#6-use-it), including a fresh `export_session.py` for `SESSION_STRING`.
5. Re-add the people to track - on the dashboard's **User tracker** tab, or with `/add`.

### Dashboard on your computer (optional)

Add to `.env`, restart `python main.py`, then open http://localhost:8080 and log in with that password:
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
| `AI_API_KEY` | - | chat-analysis: API key for the AI insight and Ask AI. Unset = AI off |
| `AI_MODEL` | - | chat-analysis: model name, e.g. `gpt-4o-mini` (must support tool calling for Ask AI) |
| `AI_BASE_URL` | `https://api.openai.com/v1` | chat-analysis: any OpenAI-compatible API, ending in `/v1` |

---

## How the code is organised

```
main.py                   starts the app with every module
core/                     the platform - shared by all modules
  app.py                  App: Telegram login, bot, web server, database, run loop
  bot.py                  owner-only bot commands, /help and the "/" menu
  web.py                  /health, password login, pages and JSON APIs
  dashboard.html          the dashboard frame: one tab per module page
  db.py                   SQLite (local) or Postgres (Render), same interface
modules/
  __init__.py             MODULES = [...]  - the enabled modules
  user_tracker/           online/offline tracking
    __init__.py           setup(app): wires commands, events, pages
    store.py              its database tables and queries
    stats.py              report maths (pure functions)
    schema.sql            its tables (created automatically)
    dashboard.html        its dashboard page
  chat_analysis/          /analyse and chat-export import
    __init__.py           bot flow, dashboard APIs, saved reports
    analysis.py           the metrics (pure functions)
    ai.py                 AI insight, Ask AI (chatbot + its search tools)
    sources.py            Telegram messages / result.json -> one message format
    schema.sql, dashboard.html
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
| `button(prefix)` | handle taps on inline buttons made with `Button.inline(text, f'{prefix}:{data}')` |
| `on_file(fn)` | handle a file the owner sends the bot (ignore files that aren't yours) |
| `page(path, title, html_file)` | add a password-protected dashboard tab |
| `api(path, fn, method='GET')` | add a password-protected JSON endpoint: `fn(query) -> dict` (may be async); `'DELETE'` for deletes; `'POST'` takes a JSON upload: `fn(query, body)` |
| `dashboard_link(path)` | https link to the dashboard for a Telegram button (or `None`) |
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
from modules import chat_analysis, message_stats, user_tracker

MODULES = [user_tracker, chat_analysis, message_stats]
```

Rules of thumb:
- **Prefix your tables** with the module name (`message_stats_...`) and use `CREATE TABLE IF NOT EXISTS` - schemas run on every start.
- **Put web paths under the module name** (`/message-stats/...`). Each `page` becomes a dashboard tab; link to one with `/#/message-stats/`.
- **Keep logic pure where you can** (like `user_tracker/stats.py`) so it's easy to test in `tests/`.

---

## Disclaimer

This project is for **educational purposes only**. Use it responsibly, respect other people's privacy, and follow [Telegram's Terms of Service](https://telegram.org/tos).

- It only uses information Telegram already shows your account: the online status of people whose *Last seen & online* privacy setting allows you to see it, and chats you're a member of.
- AI features send chat messages to the AI provider you configure.
- The authors take no responsibility for how it's used, or for accounts that Telegram limits.

## License

[MIT](LICENSE)
