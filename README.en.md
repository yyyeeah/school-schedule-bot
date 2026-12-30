# School Schedule Bot

[🇷🇺 Русский](README.md) | **🇬🇧 English**

[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![aiogram 3.x](https://img.shields.io/badge/aiogram-3.x-26A5E4?logo=telegram&logoColor=white)](https://docs.aiogram.dev/)
[![Storage: SQLite](https://img.shields.io/badge/storage-SQLite-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Docker Ready](https://img.shields.io/badge/docker-ready-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A minimalist Telegram bot for school lesson and bell schedules built with **Python 3.12+**, **aiogram 3.x**, **aiosqlite (SQLite)**, and **Docker**.

The entire interface operates on a **single-message architecture**: the bot deletes stray user messages, edits one active message in place, and automatically refreshes open screens for all connected classmates in real time whenever an admin updates the schedule.

## Features

- **Single-Message UI** — keeps exactly one active bot message per chat; stray user messages and admin text inputs are deleted automatically.
- **Live "⏱️ Now" Status** — displays the ongoing lesson and minutes until the bell, current break and upcoming lesson, countdown to the 1st lesson, or end-of-day summary (auto-updates at the start of every minute + manual `🔄 Refresh` button).
- **Smart Date & Timezone Logic** — all calculations strictly follow the configured IANA timezone; between `00:00` and `04:59`, `➡️ Tomorrow` shows the starting calendar day, and on weekends `Mon–Fri` and `🗓️ Full Week` roll over to next week.
- **Weekend & Holiday Handling** — if `Today` or `Tomorrow` falls on a weekend or one-off day off, the bot informs the user and attaches a `📅 Monday Schedule` inline button.
- **Real-Time Client Sync** — any change in the admin panel triggers `broadcast_ui_refresh`, updating open schedules for all active users immediately.
- **Full Admin Panel (`ADMIN_ID`)** — alternating group rotation (e.g., Friday swimming), one-off substitutions/cancellations, custom-time extra lessons, one-off days off, and permanent schedule editing.
- **Expiring & Manually Deletable Broadcasts** — announcements are sent as separate messages, automatically deleted after **48 hours** (persisted in SQLite across container restarts), and can be manually deleted by the admin from all chats at any time.
- **GitHub-Safe Configuration** — personal IDs, bot token, and real class schedule live in gitignored files (`schedule_config.json` and `.env`).

## Workflow

```mermaid
flowchart LR
    U["Student"] -->|"/start / buttons"| B["School Schedule Bot"]
    B -->|"Single active message (edit_text)"| U
    W["Background workers (60s)"] -->|"Refresh ⏱️ Now & 00:00 / 05:00"| B
    W -->|"Delete broadcasts after 48h"| U
    A["Admin"] -->|"Edits in 🛠 Admin Panel"| B
    B -->|"broadcast_ui_refresh"| U
```

## Quick Start

### 1. Requirements

- **Docker / Docker Compose** (or **OrbStack** on macOS) — recommended
- Or **Python 3.12+** for local execution
- A Telegram bot token from [@BotFather](https://t.me/BotFather)

### 2. Configuration

```bash
git clone https://github.com/yyyeeah/school-schedule-bot.git
cd school-schedule-bot

cp .env.example .env
cp schedule_config.example.json schedule_config.json
```

Fill in:
- **`.env`** — set your `BOT_TOKEN` from `@BotFather`.
- **`schedule_config.json`** — set `class_name`, your Telegram `admin_id`, `timezone`, alternating group settings, `bells`, and `base_schedule` (`monday`–`friday`).

### 3. Run with Docker Compose (OrbStack / Docker Desktop / Linux)

```bash
docker compose up -d --build
```

Useful commands:

```bash
# Follow logs
docker compose logs -f bot

# Rebuild and restart after code or schedule_config.json changes
docker compose up -d --build --remove-orphans

# Stop container
docker compose down
```

The SQLite database is automatically initialized on first startup and persisted at `./data/bot.db` (`./data:/app/data`).

### 4. Run Locally Without Docker

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python bot.py
```

## Configuration Reference

### Environment Variables (`.env`)

| Variable | Required | Default | Description |
| --- | :---: | --- | --- |
| `BOT_TOKEN` | Yes | — | Telegram bot token from `@BotFather` |
| `ADMIN_ID` | No* | From `schedule_config.json` | Admin Telegram user ID (overrides JSON) |
| `TZ` | No* | From `schedule_config.json` | IANA timezone (e.g. `Asia/Yekaterinburg`) |
| `DB_PATH` | No | `./data/bot.db` | SQLite database file path |
| `SCHEDULE_CONFIG_PATH` | No | `./schedule_config.json` | Path to schedule & class settings JSON |

\* Must be provided in either `.env` or `schedule_config.json`.

### `schedule_config.json` Fields

| Field | Description |
| --- | --- |
| `class_name` | Class label displayed in welcome and admin messages |
| `admin_id` | Admin Telegram user ID |
| `timezone` | IANA timezone name |
| `broadcast_ttl_hours` | Hours before broadcast messages auto-delete (default `48`) |
| `swimming` | Alternating lesson config (`enabled`, `weekday`, `subject_name`, `reference_friday`, `group_a_label`, `group_b_label`) |
| `bells` | Bell slots (`lesson`, `start`, `end`, `break_minutes`) |
| `base_schedule` | Permanent weekly schedule for `monday`–`friday` |

## Project Structure

```text
school-schedule-bot/
├── .env.example                 # Environment variables template
├── .gitignore                   # Excludes .env, schedule_config.json, data/, .DS_Store
├── Dockerfile                   # python:3.12-slim image
├── docker-compose.yml           # Bot service with ./data and ./schedule_config.json volumes
├── requirements.txt             # Python dependencies
├── schedule_config.example.json # Schedule, bells, and class settings template
├── README.md                    # Documentation (RU)
├── README.en.md                 # Documentation (EN)
├── bot.py                       # Entry point, DB init, routers, and background workers
└── app/
    ├── config.py                # .env and schedule_config.json loader
    ├── database.py              # Async SQLite repository (WAL) and schema migrations
    ├── time_utils.py            # Date, night-rule, weekend rollover, and rotation helpers
    ├── schedule_service.py      # Effective schedule builder and live status evaluator
    ├── keyboards.py             # User and admin inline keyboards
    ├── renderer.py              # HTML view rendering and content hashing
    ├── states.py                # Admin FSM states
    ├── workers.py               # UI auto-refresh and broadcast deletion workers
    └── handlers/
        ├── user.py              # /start, view navigation, and stray message cleanup
        └── admin.py             # Admin panel (substitutions, extras, days off, broadcasts)
```
