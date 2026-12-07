from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from app.config import Settings
from app.database import Database, UserRecord
from app.renderer import compute_content_hash, render_user_view
from app.time_utils import now_local

logger = logging.getLogger(__name__)

_refresh_lock = asyncio.Lock()


async def _refresh_user_message(
    bot: Bot,
    db: Database,
    settings: Settings,
    user: UserRecord,
    *,
    force: bool = False,
) -> None:
    if user.active_message_id is None or user.current_view == "admin":
        return

    now_dt = now_local(settings.tz)
    text, markup = await render_user_view(
        db=db,
        user_id=user.user_id,
        view=user.current_view,
        settings=settings,
        now_dt=now_dt,
    )
    new_hash = compute_content_hash(text, markup)

    if not force and user.last_content_hash == new_hash:
        return

    for attempt in range(2):
        try:
            await bot.edit_message_text(
                chat_id=user.user_id,
                message_id=user.active_message_id,
                text=text,
                reply_markup=markup,
            )
            await db.update_user_content_hash(user.user_id, new_hash)
            return
        except TelegramRetryAfter as exc:
            if attempt == 0:
                await asyncio.sleep(exc.retry_after + 0.1)
                continue
            logger.warning(
                "RetryAfter persisted for user %s during UI refresh", user.user_id
            )
            return
        except TelegramBadRequest as exc:
            msg = str(exc).lower()
            if "message is not modified" in msg:
                await db.update_user_content_hash(user.user_id, new_hash)
                return
            if "message to edit not found" in msg or "message can't be edited" in msg:
                await db.clear_active_message(user.user_id)
                return
            logger.warning("BadRequest refreshing user %s: %s", user.user_id, exc)
            return
        except TelegramForbiddenError:
            await db.clear_active_message(user.user_id)
            return
        except Exception:
            logger.exception("Unexpected error refreshing user %s", user.user_id)
            return


async def broadcast_ui_refresh(
    bot: Bot, db: Database, settings: Settings
) -> None:
    """Re-render and update active messages for all non-admin users after data changes."""
    async with _refresh_lock:
        users = await db.get_users_for_refresh()
        for user in users:
            if user.current_view == "home":
                continue
            await _refresh_user_message(bot, db, settings, user)
            await asyncio.sleep(0.05)


async def auto_refresh_worker(
    bot: Bot, db: Database, settings: Settings
) -> None:
    """Minute-aligned UTC+5 worker updating live 'now' and rollover views."""
    logger.info("Auto-refresh worker started (TZ=%s)", settings.tz_name)
    last_date = now_local(settings.tz).date()
    last_hour = now_local(settings.tz).hour

    while True:
        try:
            now_dt = now_local(settings.tz)
            next_minute = now_dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
            sleep_seconds = max(0.5, (next_minute - now_dt).total_seconds())
            await asyncio.sleep(sleep_seconds)

            tick_dt = now_local(settings.tz)
            day_changed = tick_dt.date() != last_date
            five_am_rollover = tick_dt.hour == 5 and last_hour < 5
            last_date = tick_dt.date()
            last_hour = tick_dt.hour

            async with _refresh_lock:
                if day_changed or five_am_rollover:
                    users = await db.get_users_for_refresh()
                else:
                    users = await db.get_users_for_refresh(views=("now",))

                for user in users:
                    if user.current_view == "home":
                        continue
                    await _refresh_user_message(bot, db, settings, user)
                    await asyncio.sleep(0.05)

        except asyncio.CancelledError:
            logger.info("Auto-refresh worker stopped")
            raise
        except Exception:
            logger.exception("Error in auto_refresh_worker")
            await asyncio.sleep(5)


async def broadcast_deletion_worker(bot: Bot, db: Database) -> None:
    """Worker checking scheduled_deletions every 60 seconds and removing expired broadcasts."""
    logger.info("Broadcast deletion worker started")
    while True:
        try:
            now_ts = int(time.time())
            due_items = await db.get_due_deletions(now_ts)
            processed_ids: list[int] = []

            for item in due_items:
                for attempt in range(2):
                    try:
                        await bot.delete_message(
                            chat_id=item.chat_id,
                            message_id=item.message_id,
                        )
                        processed_ids.append(item.id)
                        break
                    except TelegramRetryAfter as exc:
                        if attempt == 0:
                            await asyncio.sleep(exc.retry_after + 0.1)
                            continue
                        break
                    except (TelegramBadRequest, TelegramForbiddenError):
                        processed_ids.append(item.id)
                        break
                    except Exception:
                        logger.exception(
                            "Failed deleting scheduled broadcast %s in chat %s",
                            item.message_id,
                            item.chat_id,
                        )
                        break

                await asyncio.sleep(0.05)

            if processed_ids:
                await db.delete_scheduled_deletion_ids(processed_ids)

            await asyncio.sleep(60)
        except asyncio.CancelledError:
            logger.info("Broadcast deletion worker stopped")
            raise
        except Exception:
            logger.exception("Error in broadcast_deletion_worker")
            await asyncio.sleep(15)
