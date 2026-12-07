from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.config import Settings
from app.database import Database
from app.renderer import compute_content_hash, render_user_view
from app.time_utils import now_local

logger = logging.getLogger(__name__)

user_router = Router(name="user")
fallback_router = Router(name="user_fallback")


async def _safe_delete_message(bot: Bot, chat_id: int, message_id: int | None) -> None:
    if message_id is None:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except (TelegramBadRequest, TelegramForbiddenError):
        pass
    except Exception:
        logger.debug("Ignoring error deleting message %s in %s", message_id, chat_id)


async def reset_to_home_message(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    """Delete incoming message and previous bot message, then send a fresh home screen."""
    if message.from_user is None:
        return

    await state.clear()

    user_id = message.from_user.id
    username = message.from_user.username
    full_name = message.from_user.full_name

    existing = await db.get_user(user_id)
    await _safe_delete_message(bot, message.chat.id, message.message_id)
    if existing and existing.active_message_id:
        await _safe_delete_message(bot, message.chat.id, existing.active_message_id)

    text, markup = await render_user_view(
        db=db,
        user_id=user_id,
        view="home",
        settings=settings,
        now_dt=now_local(settings.tz),
    )
    content_hash = compute_content_hash(text, markup)

    sent = await bot.send_message(
        chat_id=message.chat.id,
        text=text,
        reply_markup=markup,
    )
    await db.upsert_user_state(
        user_id=user_id,
        username=username,
        full_name=full_name,
        active_message_id=sent.message_id,
        current_view="home",
        last_content_hash=content_hash,
    )


@user_router.message(CommandStart(), StateFilter("*"))
async def handle_start(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    await reset_to_home_message(message, bot, db, settings, state)


@user_router.callback_query(F.data.startswith("view:"))
async def handle_view_callback(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if callback.from_user is None or callback.message is None:
        await callback.answer()
        return

    await state.clear()

    view = (callback.data or "view:home").removeprefix("view:")
    user_id = callback.from_user.id
    username = callback.from_user.username
    full_name = callback.from_user.full_name

    text, markup = await render_user_view(
        db=db,
        user_id=user_id,
        view=view,
        settings=settings,
        now_dt=now_local(settings.tz),
    )
    content_hash = compute_content_hash(text, markup)

    msg_id = callback.message.message_id
    existing = await db.get_user(user_id)
    if existing and existing.active_message_id and existing.active_message_id != msg_id:
        await _safe_delete_message(bot, callback.message.chat.id, existing.active_message_id)

    try:
        await callback.message.edit_text(text=text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            sent = await bot.send_message(
                chat_id=callback.message.chat.id,
                text=text,
                reply_markup=markup,
            )
            await _safe_delete_message(bot, callback.message.chat.id, msg_id)
            msg_id = sent.message_id

    await db.upsert_user_state(
        user_id=user_id,
        username=username,
        full_name=full_name,
        active_message_id=msg_id,
        current_view=view,
        last_content_hash=content_hash,
    )
    await callback.answer()


@fallback_router.message()
async def handle_stray_message(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    """Delete any stray user text/media outside admin FSM and restore single home message."""
    await reset_to_home_message(message, bot, db, settings, state)
