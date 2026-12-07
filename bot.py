from __future__ import annotations

import asyncio
import contextlib
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from app.config import load_settings
from app.database import Database
from app.handlers.admin import admin_router
from app.handlers.user import fallback_router, user_router
from app.workers import (
    auto_refresh_worker,
    broadcast_deletion_worker,
    broadcast_ui_refresh,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


async def main() -> None:
    settings = load_settings()
    db = Database(
        db_path=settings.db_path,
        default_bells=settings.default_bells,
        default_base_schedule=settings.default_base_schedule,
    )
    await db.init()
    logger.info(
        "Database initialized at %s (admin_id=%s, tz=%s)",
        settings.db_path,
        settings.admin_id,
        settings.tz_name,
    )

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp["db"] = db
    dp["settings"] = settings

    dp.include_router(user_router)
    dp.include_router(admin_router)
    dp.include_router(fallback_router)

    background_tasks: list[asyncio.Task[None]] = []

    @dp.startup()
    async def on_startup() -> None:
        logger.info("Starting background workers...")
        background_tasks.append(
            asyncio.create_task(
                auto_refresh_worker(bot, db, settings),
                name="auto_refresh_worker",
            )
        )
        background_tasks.append(
            asyncio.create_task(
                broadcast_deletion_worker(bot, db),
                name="broadcast_deletion_worker",
            )
        )
        background_tasks.append(
            asyncio.create_task(
                broadcast_ui_refresh(bot, db, settings),
                name="startup_ui_refresh",
            )
        )

    @dp.shutdown()
    async def on_shutdown() -> None:
        logger.info("Shutting down background workers and database...")
        for task in background_tasks:
            task.cancel()
        for task in background_tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await db.close()

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
