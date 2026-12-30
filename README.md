# School Schedule Bot

**🇷🇺 Русский** | [🇬🇧 English](README.en.md)

[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![aiogram 3.x](https://img.shields.io/badge/aiogram-3.x-26A5E4?logo=telegram&logoColor=white)](https://docs.aiogram.dev/)
[![Storage: SQLite](https://img.shields.io/badge/storage-SQLite-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Docker Ready](https://img.shields.io/badge/docker-ready-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Minimalist Telegram-бот для школьного расписания уроков и звонков на стеке **Python 3.12+**, **aiogram 3.x** и **aiosqlite (SQLite)** с готовой упаковкой в **Docker**.

Весь интерфейс работает в формате **одного сообщения** (Single-Message UI): бот удаляет лишние сообщения пользователя, редактирует одно активное сообщение и автоматически обновляет открытые экраны у всех одноклассников в реальном времени при любых изменениях в админке.

## Возможности

- **Архитектура одного сообщения** — в чате всегда ровно одно активное меню бота; входящие сообщения и ввод админа автоматически удаляются.
- **Живой статус «⏱️ Сейчас»** — показывает текущий урок и время до звонка, перемену и следующий урок, время до 1-го урока или завершение учебного дня (обновляется каждую минуту в начале минуты и по кнопке `🔄 Обновить`).
- **Умная логика дат и часового пояса** — все расчёты строго в настроенном часовом поясе; с `00:00` до `04:59` кнопка `➡️ Завтра` показывает расписание на начинающийся день, а в выходные кнопки `Пн–Пт` и `🗓️ Вся неделя` автоматически переключаются на следующую неделю.
- **Обработка выходных** — если `Сегодня` или `Завтра` выпадает на выходной или разовый выходной, бот сообщает об этом и добавляет кнопку `📅 Расписание на понедельник`.
- **Синхронное автообновление у всех клиентов** — после любой правки в админ-панели фоновая задача `broadcast_ui_refresh` сразу перерисовывает открытые экраны у всех пользователей.
- **Полная админ-панель (`ADMIN_ID`)** — чередование групп (например, плавание по пятницам), разовые замены и снятие уроков, разовые доп. уроки со своим временем, разовые выходные и правка постоянного расписания.
- **Рассылки с таймером и ручным удалением** — объявления отправляются отдельным сообщением, автоматически удаляются через **48 часов** (таймеры хранятся в SQLite) и при необходимости удаляются админом вручную в любой момент.
- **Приватный конфиг для GitHub** — реальное расписание, ID администратора и токен вынесены в `.gitignore` (`schedule_config.json` и `.env`).

## Как устроен рабочий процесс

```mermaid
flowchart LR
    U["Ученик"] -->|"/start / кнопки"| B["School Schedule Bot"]
    B -->|"Единое сообщение (edit_text)"| U
    W["Фоновые воркеры (60 с)"] -->|"Обновление ⏱️ Сейчас и 00:00 / 05:00"| B
    W -->|"Удаление рассылок через 48 ч"| U
    A["Админ"] -->|"Правки в 🛠 Админке"| B
    B -->|"broadcast_ui_refresh"| U
```

## Быстрый старт

### 1. Требования

- **Docker / Docker Compose** (или **OrbStack** на macOS) — рекомендуемый способ
- Либо **Python 3.12+** для локального запуска
- Токен Telegram-бота от [@BotFather](https://t.me/BotFather)

### 2. Подготовка конфигурации

```bash
git clone https://github.com/yyyeeah/school-schedule-bot.git
cd school-schedule-bot

cp .env.example .env
cp schedule_config.example.json schedule_config.json
```

Заполните:
- **`.env`** — укажите `BOT_TOKEN` от `@BotFather`.
- **`schedule_config.json`** — укажите `class_name`, ваш Telegram ID в `admin_id`, `timezone`, параметры чередования, звонки и постоянное расписание на `monday`–`friday`.

### 3. Запуск через Docker Compose (включая OrbStack на macOS)

```bash
docker compose up -d --build
```

Полезные команды:

```bash
# Просмотр логов
docker compose logs -f bot

# Перезапуск после обновления кода или schedule_config.json
docker compose up -d --build --remove-orphans

# Остановка
docker compose down
```

База данных SQLite автоматически инициализируется при первом запуске и сохраняется в `./data/bot.db` (`./data:/app/data`).

### 4. Локальный запуск без Docker

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python bot.py
```

## Конфигурация

### Переменные окружения (`.env`)

| Переменная | Обязательна | По умолчанию | Описание |
| --- | :---: | --- | --- |
| `BOT_TOKEN` | Да | — | Токен Telegram-бота от `@BotFather` |
| `ADMIN_ID` | Нет* | Из `schedule_config.json` | Telegram ID администратора (переопределяет JSON) |
| `TZ` | Нет* | Из `schedule_config.json` | Часовой пояс IANA (например, `Asia/Yekaterinburg`) |
| `DB_PATH` | Нет | `./data/bot.db` | Путь к файлу базы данных SQLite |
| `SCHEDULE_CONFIG_PATH` | Нет | `./schedule_config.json` | Путь к JSON-файлу расписания и настроек |

\* Должны быть заданы либо в `.env`, либо в `schedule_config.json`.

### Параметры `schedule_config.json`

| Поле | Описание |
| --- | --- |
| `class_name` | Название класса для приветствия и админки (например, `11А`) |
| `admin_id` | Telegram ID администратора |
| `timezone` | Часовой пояс IANA |
| `broadcast_ttl_hours` | Через сколько часов удалять рассылки автоматически (по умолчанию `48`) |
| `swimming` | Настройки чередующегося урока (`enabled`, `weekday`, `subject_name`, `reference_friday`, `group_a_label`, `group_b_label`) |
| `bells` | Список слотов звонков (`lesson`, `start`, `end`, `break_minutes`) |
| `base_schedule` | Постоянное расписание уроков по дням `monday`–`friday` |

## Структура проекта

```text
school-schedule-bot/
├── .env.example                 # Шаблон переменных окружения
├── .gitignore                   # Исключает .env, schedule_config.json, data/, .DS_Store
├── Dockerfile                   # Образ на базе python:3.12-slim
├── docker-compose.yml           # Сервис бота с volume ./data и ./schedule_config.json
├── requirements.txt             # Python-зависимости
├── schedule_config.example.json # Шаблон расписания, звонков и настроек класса
├── README.md                    # Документация (RU)
├── README.en.md                 # Документация (EN)
├── bot.py                       # Точка входа, инициализация БД, роутеров и воркеров
└── app/
    ├── config.py                # Загрузка .env и schedule_config.json
    ├── database.py              # Асинхронный слой SQLite (WAL) и миграции
    ├── time_utils.py            # Логика дат, ночного правила, выходных и чередования
    ├── schedule_service.py      # Сборка эффективного расписания и live-статуса
    ├── keyboards.py             # Пользовательская и админская inline-клавиатуры
    ├── renderer.py              # Рендеринг экранов (HTML) и хеширование контента
    ├── states.py                # FSM-состояния админ-панели
    ├── workers.py               # Фоновые воркеры автообновления UI и удаления рассылок
    └── handlers/
        ├── user.py              # /start, навигация и удаление лишних сообщений
        └── admin.py             # Админ-панель (замены, доп. уроки, выходные, рассылки)
```
