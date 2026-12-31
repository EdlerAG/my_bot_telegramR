# Jarvis, a Telegram assistant

[![tests](https://github.com/EdlerAG/my_bot_telegramR/actions/workflows/tests.yml/badge.svg)](https://github.com/EdlerAG/my_bot_telegramR/actions/workflows/tests.yml)

A Telegram bot for reminders and notes. You write or say "remind me about bread at six", it understands the time, asks to confirm and reminds you. It speaks Ukrainian and English.

## What it can do

- **Reminders.** From plain text, by voice, or step by step with a calendar. Once, daily or weekly.
- **Notes.** Save, search, edit. The assistant takes them into account when it answers.
- **Morning message.** The weather, today's plans and one of your old notes.
- **Voice and photos.** It turns a voice message into text and describes a picture.
- **YouTube.** Send a link and get a short summary made from the subtitles.
- **For the owner.** Statistics, backup, and blocking of users.

## How it works

```mermaid
flowchart LR
  user([Telegram]) --> B[Bot, aiogram] --> D[(SQLite)]
  B --> G[Gemini: text, photo, voice]
  B --> W[Open-Meteo: weather]
  S[Check every 30 seconds] --> D
  S -->|time has come| user
```

The language model returns a fixed set of fields: is it a reminder, what about, and when. The bot saves the reminder only after you press the button. If the model does not answer, the menu with reminders and notes keeps working.

## Run it

You need Python 3.12, a token from [@BotFather](https://t.me/BotFather) and, for the AI, a key from [Google AI Studio](https://aistudio.google.com/apikey).

```bash
pip install -r requirements.txt
python bot.py
```

Put the settings in a file named `.env`:

```ini
BOT_TOKEN=...
GEMINI_API_KEY=...        # without it the bot works, but without AI
ADMIN_IDS=123456789       # your Telegram id
TIMEZONE=Europe/Kyiv
```

## Files

| File | What it does |
|---|---|
| [`bot.py`](bot.py) | Start, commands, schedule |
| [`handlers.py`](handlers.py) | Answers to messages and buttons |
| [`ai_engine.py`](ai_engine.py) | Requests to the language, vision and speech models |
| [`tasks.py`](tasks.py) | Sending reminders, morning message, cleaning |
| [`database.py`](database.py) | Users, reminders, notes |
| [`tests`](tests) | AI part against a stand-in server, no key needed |

Notes are stored without encryption, and the owner of the bot can read them. Messages, photos, voice and recent notes go to Google for the AI answers; on the free tier Google may use them to improve its products.
