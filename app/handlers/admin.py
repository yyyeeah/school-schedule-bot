from __future__ import annotations

import asyncio
import html
import logging
import time
from datetime import date, datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.config import Settings
from app.database import Database, ScheduledDeletionRecord
from app.keyboards import (
    build_admin_back_to_menu_keyboard,
    build_admin_base_day_keyboard,
    build_admin_base_weekdays_keyboard,
    build_admin_broadcast_confirm_keyboard,
    build_admin_broadcast_delete_confirm_keyboard,
    build_admin_broadcast_deleted_keyboard,
    build_admin_broadcast_sent_keyboard,
    build_admin_broadcasts_list_keyboard,
    build_admin_cancel_to_callback,
    build_admin_dates_keyboard,
    build_admin_day_off_action_keyboard,
    build_admin_extra_day_keyboard,
    build_admin_extra_position_keyboard,
    build_admin_menu_keyboard,
    build_admin_sub_slot_action_keyboard,
    build_admin_sub_slots_keyboard,
    build_admin_swimming_keyboard,
)
from app.renderer import compute_content_hash, render_user_view
from app.schedule_service import get_effective_schedule, resolve_subject_name
from app.states import AdminStates
from app.time_utils import (
    WEEKDAY_NAMES,
    format_date_ru,
    format_duration_minutes,
    format_short_date_ru,
    get_display_week_monday,
    get_upcoming_school_dates,
    is_swimming_girls,
    now_local,
    parse_time_range,
)
from app.workers import broadcast_ui_refresh

logger = logging.getLogger(__name__)

admin_router = Router(name="admin")


async def _safe_delete_message(bot: Bot, chat_id: int, message_id: int | None) -> None:
    if message_id is None:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except (TelegramBadRequest, TelegramForbiddenError):
        pass
    except Exception:
        logger.debug("Ignoring delete failure for %s in %s", message_id, chat_id)


def _trigger_ui_refresh(bot: Bot, db: Database, settings: Settings) -> None:
    asyncio.create_task(broadcast_ui_refresh(bot, db, settings))


async def _edit_admin_screen(
    bot: Bot,
    db: Database,
    user_id: int,
    username: str | None,
    full_name: str | None,
    message_id: int | None,
    text: str,
    markup: InlineKeyboardMarkup,
) -> int:
    """Update the admin's single active message in place and keep current_view='admin'."""
    target_msg_id = message_id
    if target_msg_id is None:
        user = await db.get_user(user_id)
        if user is not None:
            target_msg_id = user.active_message_id

    if target_msg_id is not None:
        try:
            await bot.edit_message_text(
                chat_id=user_id,
                message_id=target_msg_id,
                text=text,
                reply_markup=markup,
            )
            await db.upsert_user_state(
                user_id=user_id,
                username=username,
                full_name=full_name,
                active_message_id=target_msg_id,
                current_view="admin",
                last_content_hash=None,
            )
            return target_msg_id
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                await db.upsert_user_state(
                    user_id=user_id,
                    username=username,
                    full_name=full_name,
                    active_message_id=target_msg_id,
                    current_view="admin",
                    last_content_hash=None,
                )
                return target_msg_id

    sent = await bot.send_message(chat_id=user_id, text=text, reply_markup=markup)
    if target_msg_id is not None and target_msg_id != sent.message_id:
        await _safe_delete_message(bot, user_id, target_msg_id)
    await db.upsert_user_state(
        user_id=user_id,
        username=username,
        full_name=full_name,
        active_message_id=sent.message_id,
        current_view="admin",
        last_content_hash=None,
    )
    return sent.message_id


async def _get_admin_message_id(
    db: Database, state: FSMContext, user_id: int
) -> int | None:
    data = await state.get_data()
    msg_id = data.get("admin_msg_id")
    if isinstance(msg_id, int):
        return msg_id
    user = await db.get_user(user_id)
    return user.active_message_id if user else None


def _is_admin_callback(callback: CallbackQuery, settings: Settings) -> bool:
    return callback.from_user is not None and callback.from_user.id == settings.admin_id


# ---- Screen Renderers ----


async def _show_admin_menu(
    bot: Bot,
    db: Database,
    settings: Settings,
    user_id: int,
    username: str | None,
    full_name: str | None,
    message_id: int | None,
) -> None:
    text = (
        f"🛠 <b>Админ-панель {html.escape(settings.class_name)}</b>\n\n"
        "Все изменения расписания сразу обновят экраны у одноклассников, "
        "у которых сейчас открыт бот."
    )
    await _edit_admin_screen(
        bot,
        db,
        user_id,
        username,
        full_name,
        message_id,
        text,
        build_admin_menu_keyboard(settings.broadcast_ttl_hours),
    )


async def _show_swimming_screen(
    bot: Bot,
    db: Database,
    settings: Settings,
    user_id: int,
    username: str | None,
    full_name: str | None,
    message_id: int | None,
) -> None:
    swim = settings.swimming
    today = now_local(settings.tz).date()
    display_monday = get_display_week_monday(today)
    first_friday = display_monday + timedelta(days=swim.weekday)
    second_friday = first_friday + timedelta(days=7)

    offset = await db.get_swimming_offset()
    first_is_a = is_swimming_girls(first_friday, offset, swim.reference_friday)
    second_is_a = is_swimming_girls(second_friday, offset, swim.reference_friday)

    first_label = (
        f"👧 {swim.group_a_label.capitalize()}"
        if first_is_a
        else f"👦 {swim.group_b_label.capitalize()}"
    )
    second_label = (
        f"👧 {swim.group_a_label.capitalize()}"
        if second_is_a
        else f"👦 {swim.group_b_label.capitalize()}"
    )

    week_caption = "Ближайшая учебная неделя" if today.weekday() >= 5 else "Текущая неделя"
    text = (
        f"🏊 <b>Чередование ({html.escape(swim.subject_name.lower())})</b>\n\n"
        f"• {week_caption} (<code>{format_short_date_ru(first_friday)}</code>): <b>{html.escape(first_label)}</b>\n"
        f"• Следующая неделя (<code>{format_short_date_ru(second_friday)}</code>): <b>{html.escape(second_label)}</b>\n\n"
        "Нажми кнопку ниже, чтобы поменять чередование местами."
    )
    await _edit_admin_screen(
        bot,
        db,
        user_id,
        username,
        full_name,
        message_id,
        text,
        build_admin_swimming_keyboard(swim.group_a_label, swim.group_b_label),
    )


async def _show_sub_day_screen(
    bot: Bot,
    db: Database,
    settings: Settings,
    user_id: int,
    username: str | None,
    full_name: str | None,
    message_id: int | None,
    target_date: date,
) -> None:
    sched = await get_effective_schedule(db, target_date, settings.swimming)
    subs = await db.get_substitutions(target_date)
    weekday_name = WEEKDAY_NAMES[target_date.weekday()]

    lines = [
        f"🔄 <b>Разовые замены · {weekday_name}, {format_date_ru(target_date)}</b>\n"
    ]
    if sched.is_day_off:
        lines.append("🏖 На эту дату поставлен разовый выходной.\n")
    else:
        bells = await db.get_bell_schedule()
        base = await db.get_base_day(target_date.weekday())
        swimming_offset = (
            await db.get_swimming_offset()
            if (
                settings.swimming.enabled
                and target_date.weekday() == settings.swimming.weekday
            )
            else 0
        )

        for slot in range(1, 8):
            bell = bells[slot]
            sub = subs.get(slot)
            base_subj = base.get(slot)
            if sub is not None:
                if sub.is_cancelled:
                    base_name = (
                        resolve_subject_name(
                            base_subj, target_date, swimming_offset, settings.swimming
                        )
                        if base_subj
                        else "—"
                    )
                    lines.append(
                        f"{slot}. <code>{bell.start_time}</code> — "
                        f"<s>{html.escape(base_name)}</s> <i>(снят)</i>"
                    )
                else:
                    lines.append(
                        f"{slot}. <code>{bell.start_time}</code> — "
                        f"<b>{html.escape(sub.new_subject or '')}</b> <i>(замена)</i>"
                    )
            elif base_subj is not None:
                resolved = resolve_subject_name(
                    base_subj, target_date, swimming_offset, settings.swimming
                )
                lines.append(
                    f"{slot}. <code>{bell.start_time}</code> — {html.escape(resolved)}"
                )
            else:
                lines.append(
                    f"{slot}. <code>{bell.start_time}</code> — <i>(окно / нет урока)</i>"
                )

    lines.append("\nВыбери номер урока (1–7) для замены или снятия:")
    await _edit_admin_screen(
        bot,
        db,
        user_id,
        username,
        full_name,
        message_id,
        "\n".join(lines),
        build_admin_sub_slots_keyboard(target_date, has_subs=bool(subs)),
    )


async def _show_extra_day_screen(
    bot: Bot,
    db: Database,
    user_id: int,
    username: str | None,
    full_name: str | None,
    message_id: int | None,
    target_date: date,
) -> None:
    extras = await db.get_extra_lessons(target_date)
    weekday_name = WEEKDAY_NAMES[target_date.weekday()]
    lines = [
        f"➕ <b>Разовые уроки · {weekday_name}, {format_date_ru(target_date)}</b>\n"
    ]
    if extras:
        for extra in extras:
            lines.append(
                f"• {extra.lesson_number}. <code>{extra.start_time}–{extra.end_time}</code> — "
                f"{html.escape(extra.subject)}"
            )
    else:
        lines.append("На эту дату дополнительных уроков пока нет.")

    await _edit_admin_screen(
        bot,
        db,
        user_id,
        username,
        full_name,
        message_id,
        "\n".join(lines),
        build_admin_extra_day_keyboard(target_date, extras),
    )


async def _show_day_off_screen(
    bot: Bot,
    db: Database,
    user_id: int,
    username: str | None,
    full_name: str | None,
    message_id: int | None,
    target_date: date,
    state: FSMContext,
) -> None:
    reason = await db.get_day_off(target_date)
    weekday_name = WEEKDAY_NAMES[target_date.weekday()]
    is_off = reason is not None

    if is_off:
        await state.clear()
        reason_text = f"\nКомментарий: <i>{html.escape(reason)}</i>" if reason else ""
        text = (
            f"🏖 <b>Разовый выходной · {weekday_name}, {format_date_ru(target_date)}</b>\n\n"
            f"Статус: <b>выходной</b>.{reason_text}"
        )
    else:
        await state.set_state(AdminStates.waiting_day_off_reason)
        await state.update_data(
            target_date=target_date.isoformat(),
            admin_msg_id=message_id,
        )
        text = (
            f"🏖 <b>Разовый выходной · {weekday_name}, {format_date_ru(target_date)}</b>\n\n"
            "Статус: <b>обычный учебный день</b>.\n\n"
            "Отправь в чат короткий комментарий к выходному (например, <i>День здоровья</i>) "
            "или нажми кнопку ниже, чтобы сделать выходным без комментария."
        )

    await _edit_admin_screen(
        bot,
        db,
        user_id,
        username,
        full_name,
        message_id,
        text,
        build_admin_day_off_action_keyboard(target_date, is_currently_day_off=is_off),
    )


async def _show_base_day_screen(
    bot: Bot,
    db: Database,
    user_id: int,
    username: str | None,
    full_name: str | None,
    message_id: int | None,
    weekday: int,
) -> None:
    base = await db.get_base_day(weekday)
    bells = await db.get_bell_schedule()

    lines = [f"📝 <b>Постоянное расписание · {WEEKDAY_NAMES[weekday]}</b>\n"]
    if base:
        for num, subj in base.items():
            bell = bells.get(num)
            time_part = f"<code>{bell.start_time}–{bell.end_time}</code> " if bell else ""
            lines.append(f"{num}. {time_part}— {html.escape(subj)}")
    else:
        lines.append("Уроков пока нет.")

    lines.append("\nВыбери номер урока для правки или используй кнопки ниже:")
    await _edit_admin_screen(
        bot,
        db,
        user_id,
        username,
        full_name,
        message_id,
        "\n".join(lines),
        build_admin_base_day_keyboard(weekday, sorted(base.keys())),
    )


# ---- Menu & Navigation Callbacks ----


@admin_router.callback_query(F.data == "adm:menu")
async def cb_admin_menu(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    await _show_admin_menu(
        bot,
        db,
        settings,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
    )
    await callback.answer()


@admin_router.callback_query(F.data == "adm:exit")
async def cb_admin_exit(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    user_id = callback.from_user.id
    text, markup = await render_user_view(
        db=db,
        user_id=user_id,
        view="home",
        settings=settings,
        now_dt=now_local(settings.tz),
    )
    content_hash = compute_content_hash(text, markup)
    try:
        await callback.message.edit_text(text=text, reply_markup=markup)
    except TelegramBadRequest:
        pass
    await db.upsert_user_state(
        user_id=user_id,
        username=callback.from_user.username,
        full_name=callback.from_user.full_name,
        active_message_id=callback.message.message_id,
        current_view="home",
        last_content_hash=content_hash,
    )
    await callback.answer()


# ---- 1. Swimming Rotation ----


@admin_router.callback_query(F.data == "adm:swim")
async def cb_admin_swim(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    await _show_swimming_screen(
        bot,
        db,
        settings,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
    )
    await callback.answer()


@admin_router.callback_query(F.data == "adm:swim:toggle")
async def cb_admin_swim_toggle(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    await db.toggle_swimming_offset()
    _trigger_ui_refresh(bot, db, settings)
    await _show_swimming_screen(
        bot,
        db,
        settings,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
    )
    await callback.answer("Чередование плавания переключено.")


# ---- 2. One-off Substitutions ----


@admin_router.callback_query(F.data == "adm:sub")
async def cb_admin_sub_dates(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    today = now_local(settings.tz).date()
    dates = get_upcoming_school_dates(today)
    markers = await db.get_date_markers(dates)
    markup = build_admin_dates_keyboard(
        dates=dates,
        prefix="adm:sub:d",
        today=today,
        markers=markers,
        marker_key="subs",
        marker_emoji="🔄",
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        "🔄 <b>Разовые замены</b>\n\nВыбери учебный день:",
        markup,
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:sub:d:"))
async def cb_admin_sub_day(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    target_date = date.fromisoformat((callback.data or "").split(":")[-1])
    await _show_sub_day_screen(
        bot,
        db,
        settings,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        target_date,
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:sub:s:"))
async def cb_admin_sub_slot(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    target_date = date.fromisoformat(parts[3])
    slot = int(parts[4])

    subs = await db.get_substitutions(target_date)
    base = await db.get_base_day(target_date.weekday())
    swimming_offset = (
        await db.get_swimming_offset()
        if (
            settings.swimming.enabled
            and target_date.weekday() == settings.swimming.weekday
        )
        else 0
    )

    sub = subs.get(slot)
    base_subj = base.get(slot)
    if sub is not None:
        current_label = (
            "урок снят"
            if sub.is_cancelled
            else f"{sub.new_subject} (замена)"
        )
    elif base_subj is not None:
        current_label = resolve_subject_name(
            base_subj, target_date, swimming_offset, settings.swimming
        )
    else:
        current_label = "окно (урока нет)"

    await state.set_state(AdminStates.waiting_sub_subject)
    await state.update_data(
        target_date=target_date.isoformat(),
        slot=slot,
        admin_msg_id=callback.message.message_id,
    )

    text = (
        f"🔄 <b>Замена · {WEEKDAY_NAMES[target_date.weekday()]}, {format_date_ru(target_date)} · {slot}-й урок</b>\n\n"
        f"Сейчас: <b>{html.escape(current_label)}</b>\n\n"
        "Напиши в чат новое название предмета (сообщение удалится автоматически), "
        "либо воспользуйся кнопками ниже:"
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        text,
        build_admin_sub_slot_action_keyboard(
            target_date, slot, has_sub_for_slot=(sub is not None)
        ),
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:sub:cancel:"))
async def cb_admin_sub_cancel_lesson(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    target_date = date.fromisoformat(parts[3])
    slot = int(parts[4])

    await state.clear()
    await db.set_substitution(target_date, slot, new_subject=None, is_cancelled=True)
    _trigger_ui_refresh(bot, db, settings)
    await _show_sub_day_screen(
        bot,
        db,
        settings,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        target_date,
    )
    await callback.answer("Урок снят.")


@admin_router.callback_query(F.data.startswith("adm:sub:reset_slot:"))
async def cb_admin_sub_reset_slot(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    target_date = date.fromisoformat(parts[3])
    slot = int(parts[4])

    await state.clear()
    await db.delete_substitution(target_date, slot)
    _trigger_ui_refresh(bot, db, settings)
    await _show_sub_day_screen(
        bot,
        db,
        settings,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        target_date,
    )
    await callback.answer("Замена для урока сброшена.")


@admin_router.callback_query(F.data.startswith("adm:sub:reset_day:"))
async def cb_admin_sub_reset_day(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    target_date = date.fromisoformat((callback.data or "").split(":")[-1])
    await state.clear()
    await db.clear_substitutions_for_date(target_date)
    _trigger_ui_refresh(bot, db, settings)
    await _show_sub_day_screen(
        bot,
        db,
        settings,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        target_date,
    )
    await callback.answer("Замены дня сброшены.")


@admin_router.message(
    StateFilter(AdminStates.waiting_sub_subject),
    F.text,
    ~F.text.startswith("/"),
)
async def msg_admin_sub_subject(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if message.from_user is None or message.from_user.id != settings.admin_id:
        return

    await _safe_delete_message(bot, message.chat.id, message.message_id)
    subject = (message.text or "").strip()
    data = await state.get_data()
    target_date = date.fromisoformat(data["target_date"])
    slot = int(data["slot"])
    admin_msg_id = await _get_admin_message_id(db, state, message.from_user.id)

    if not subject or len(subject) > 100:
        await _edit_admin_screen(
            bot,
            db,
            message.from_user.id,
            message.from_user.username,
            message.from_user.full_name,
            admin_msg_id,
            "⚠️ Название предмета должно быть от 1 до 100 символов. Попробуй ещё раз:",
            build_admin_cancel_to_callback(f"adm:sub:d:{target_date.isoformat()}"),
        )
        return

    await state.clear()
    await db.set_substitution(target_date, slot, new_subject=subject, is_cancelled=False)
    _trigger_ui_refresh(bot, db, settings)
    await _show_sub_day_screen(
        bot,
        db,
        settings,
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name,
        admin_msg_id,
        target_date,
    )


# ---- 3. One-off Extra Lessons ----


@admin_router.callback_query(F.data == "adm:ext")
async def cb_admin_extra_dates(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    today = now_local(settings.tz).date()
    dates = get_upcoming_school_dates(today)
    markers = await db.get_date_markers(dates)
    markup = build_admin_dates_keyboard(
        dates=dates,
        prefix="adm:ext:d",
        today=today,
        markers=markers,
        marker_key="extras",
        marker_emoji="➕",
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        "➕ <b>Разовые доп. уроки (со своим временем)</b>\n\nВыбери учебный день:",
        markup,
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:ext:d:"))
async def cb_admin_extra_day(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    target_date = date.fromisoformat((callback.data or "").split(":")[-1])
    await _show_extra_day_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        target_date,
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:ext:del:"))
async def cb_admin_extra_delete(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    extra_id = int((callback.data or "").split(":")[-1])
    record = await db.get_extra_lesson_by_id(extra_id)
    if record is None:
        await callback.answer("Урок уже удалён.")
        return

    await db.delete_extra_lesson(extra_id)
    _trigger_ui_refresh(bot, db, settings)
    await _show_extra_day_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        date.fromisoformat(record.target_date),
    )
    await callback.answer("Доп. урок удалён.")


@admin_router.callback_query(F.data.startswith("adm:ext:add:"))
async def cb_admin_extra_add_start(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    iso = (callback.data or "").split(":")[-1]
    target_date = date.fromisoformat(iso)

    await state.set_state(AdminStates.waiting_extra_subject)
    await state.update_data(
        target_date=iso,
        admin_msg_id=callback.message.message_id,
    )
    text = (
        f"➕ <b>Новый доп. урок · {WEEKDAY_NAMES[target_date.weekday()]}, {format_date_ru(target_date)}</b>\n\n"
        "Шаг 1/3. Отправь в чат название предмета:"
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        text,
        build_admin_cancel_to_callback(f"adm:ext:d:{iso}"),
    )
    await callback.answer()


@admin_router.message(
    StateFilter(AdminStates.waiting_extra_subject),
    F.text,
    ~F.text.startswith("/"),
)
async def msg_admin_extra_subject(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if message.from_user is None or message.from_user.id != settings.admin_id:
        return

    await _safe_delete_message(bot, message.chat.id, message.message_id)
    subject = (message.text or "").strip()
    data = await state.get_data()
    iso = data["target_date"]
    target_date = date.fromisoformat(iso)
    admin_msg_id = await _get_admin_message_id(db, state, message.from_user.id)

    if not subject or len(subject) > 100:
        await _edit_admin_screen(
            bot,
            db,
            message.from_user.id,
            message.from_user.username,
            message.from_user.full_name,
            admin_msg_id,
            "⚠️ Название предмета должно быть от 1 до 100 символов. Попробуй ещё раз:",
            build_admin_cancel_to_callback(f"adm:ext:d:{iso}"),
        )
        return

    sched = await get_effective_schedule(db, target_date, settings.swimming)
    max_num = max((l.lesson_number for l in sched.lessons), default=0)
    default_pos = max_num + 1

    await state.set_state(AdminStates.waiting_extra_position)
    await state.update_data(extra_subject=subject)

    text = (
        f"➕ <b>Новый доп. урок · {format_date_ru(target_date)}</b>\n"
        f"Предмет: <b>{html.escape(subject)}</b>\n\n"
        "Шаг 2/3. Выбери номер урока в списке:"
    )
    await _edit_admin_screen(
        bot,
        db,
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name,
        admin_msg_id,
        text,
        build_admin_extra_position_keyboard(target_date, default_pos),
    )


@admin_router.callback_query(
    StateFilter(AdminStates.waiting_extra_position),
    F.data.startswith("adm:ext:pos:"),
)
async def cb_admin_extra_position(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    lesson_number = int((callback.data or "").split(":")[-1])
    data = await state.get_data()
    iso = data["target_date"]
    subject = data["extra_subject"]
    target_date = date.fromisoformat(iso)

    await state.set_state(AdminStates.waiting_extra_time)
    await state.update_data(
        extra_lesson_number=lesson_number,
        admin_msg_id=callback.message.message_id,
    )

    text = (
        f"➕ <b>Новый доп. урок · {format_date_ru(target_date)}</b>\n"
        f"Урок: <b>{lesson_number}. {html.escape(subject)}</b>\n\n"
        "Шаг 3/3. Отправь время проведения в формате <code>ЧЧ:ММ-ЧЧ:ММ</code>\n"
        "Например: <code>14:25-15:05</code>"
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        text,
        build_admin_cancel_to_callback(f"adm:ext:d:{iso}"),
    )
    await callback.answer()


@admin_router.message(
    StateFilter(AdminStates.waiting_extra_time),
    F.text,
    ~F.text.startswith("/"),
)
async def msg_admin_extra_time(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if message.from_user is None or message.from_user.id != settings.admin_id:
        return

    await _safe_delete_message(bot, message.chat.id, message.message_id)
    data = await state.get_data()
    iso = data["target_date"]
    target_date = date.fromisoformat(iso)
    subject = data["extra_subject"]
    lesson_number = int(data["extra_lesson_number"])
    admin_msg_id = await _get_admin_message_id(db, state, message.from_user.id)

    parsed = parse_time_range(message.text or "")
    if parsed is None:
        text = (
            "⚠️ Некорректный формат времени.\n\n"
            "Введи время строго как <code>ЧЧ:ММ-ЧЧ:ММ</code>, "
            "где начало раньше конца (например: <code>14:25-15:05</code>):"
        )
        await _edit_admin_screen(
            bot,
            db,
            message.from_user.id,
            message.from_user.username,
            message.from_user.full_name,
            admin_msg_id,
            text,
            build_admin_cancel_to_callback(f"adm:ext:d:{iso}"),
        )
        return

    start_time, end_time = parsed
    await state.clear()
    await db.add_extra_lesson(target_date, lesson_number, subject, start_time, end_time)
    _trigger_ui_refresh(bot, db, settings)
    await _show_extra_day_screen(
        bot,
        db,
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name,
        admin_msg_id,
        target_date,
    )


# ---- 4. One-off Day Off ----


@admin_router.callback_query(F.data == "adm:off")
async def cb_admin_day_off_dates(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    today = now_local(settings.tz).date()
    dates = get_upcoming_school_dates(today)
    markers = await db.get_date_markers(dates)
    markup = build_admin_dates_keyboard(
        dates=dates,
        prefix="adm:off:d",
        today=today,
        markers=markers,
        marker_key="day_offs",
        marker_emoji="🏖",
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        "🏖 <b>Разовый выходной</b>\n\nВыбери учебный день:",
        markup,
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:off:d:"))
async def cb_admin_day_off_detail(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    target_date = date.fromisoformat((callback.data or "").split(":")[-1])
    await _show_day_off_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        target_date,
        state,
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:off:set_empty:"))
async def cb_admin_day_off_set_empty(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    target_date = date.fromisoformat((callback.data or "").split(":")[-1])
    await db.set_day_off(target_date, None)
    _trigger_ui_refresh(bot, db, settings)
    await _show_day_off_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        target_date,
        state,
    )
    await callback.answer("День отмечен как выходной.")


@admin_router.callback_query(F.data.startswith("adm:off:unset:"))
async def cb_admin_day_off_unset(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    target_date = date.fromisoformat((callback.data or "").split(":")[-1])
    await db.delete_day_off(target_date)
    _trigger_ui_refresh(bot, db, settings)
    await _show_day_off_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        target_date,
        state,
    )
    await callback.answer("Учебный день восстановлен.")


@admin_router.message(
    StateFilter(AdminStates.waiting_day_off_reason),
    F.text,
    ~F.text.startswith("/"),
)
async def msg_admin_day_off_reason(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if message.from_user is None or message.from_user.id != settings.admin_id:
        return

    await _safe_delete_message(bot, message.chat.id, message.message_id)
    reason = (message.text or "").strip()
    data = await state.get_data()
    iso = data["target_date"]
    target_date = date.fromisoformat(iso)
    admin_msg_id = await _get_admin_message_id(db, state, message.from_user.id)

    if len(reason) > 150:
        await _edit_admin_screen(
            bot,
            db,
            message.from_user.id,
            message.from_user.username,
            message.from_user.full_name,
            admin_msg_id,
            "⚠️ Комментарий слишком длинный (максимум 150 символов). Попробуй короче:",
            build_admin_day_off_action_keyboard(target_date, is_currently_day_off=False),
        )
        return

    await db.set_day_off(target_date, reason)
    _trigger_ui_refresh(bot, db, settings)
    await _show_day_off_screen(
        bot,
        db,
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name,
        admin_msg_id,
        target_date,
        state,
    )


# ---- 5. Permanent Schedule ----


@admin_router.callback_query(F.data == "adm:base")
async def cb_admin_base_weekdays(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        f"📝 <b>Постоянное расписание {html.escape(settings.class_name)}</b>\n\nВыбери день недели:",
        build_admin_base_weekdays_keyboard(),
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:base:w:"))
async def cb_admin_base_day(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    weekday = int((callback.data or "").split(":")[-1])
    await _show_base_day_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        weekday,
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:base:e:"))
async def cb_admin_base_edit_slot(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    parts = (callback.data or "").split(":")
    weekday = int(parts[3])
    slot = int(parts[4])

    base = await db.get_base_day(weekday)
    current = base.get(slot, "—")

    await state.set_state(AdminStates.waiting_base_subject)
    await state.update_data(
        weekday=weekday,
        slot=slot,
        admin_msg_id=callback.message.message_id,
    )
    text = (
        f"📝 <b>Постоянное расписание · {WEEKDAY_NAMES[weekday]} · {slot}-й урок</b>\n\n"
        f"Текущий предмет: <b>{html.escape(current)}</b>\n\n"
        "Отправь в чат новое название предмета:"
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        text,
        build_admin_cancel_to_callback(f"adm:base:w:{weekday}"),
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:base:add:"))
async def cb_admin_base_add_slot(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    weekday = int((callback.data or "").split(":")[-1])
    base = await db.get_base_day(weekday)
    if len(base) >= 7:
        await callback.answer("Максимум 7 базовых уроков в день.", show_alert=True)
        return

    next_num = (max(base.keys()) + 1) if base else 1
    await state.set_state(AdminStates.waiting_base_add_subject)
    await state.update_data(
        weekday=weekday,
        admin_msg_id=callback.message.message_id,
    )
    text = (
        f"📝 <b>Постоянное расписание · {WEEKDAY_NAMES[weekday]}</b>\n\n"
        f"Отправь название для <b>{next_num}-го урока</b>:"
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        text,
        build_admin_cancel_to_callback(f"adm:base:w:{weekday}"),
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:base:del_last:"))
async def cb_admin_base_delete_last(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    weekday = int((callback.data or "").split(":")[-1])
    deleted_slot = await db.delete_last_base_lesson(weekday)
    if deleted_slot is None:
        await callback.answer("В этот день уже нет уроков.")
        return

    _trigger_ui_refresh(bot, db, settings)
    await _show_base_day_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        weekday,
    )
    await callback.answer(f"Урок №{deleted_slot} удалён.")


@admin_router.message(
    StateFilter(AdminStates.waiting_base_subject),
    F.text,
    ~F.text.startswith("/"),
)
async def msg_admin_base_subject(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if message.from_user is None or message.from_user.id != settings.admin_id:
        return

    await _safe_delete_message(bot, message.chat.id, message.message_id)
    subject = (message.text or "").strip()
    data = await state.get_data()
    weekday = int(data["weekday"])
    slot = int(data["slot"])
    admin_msg_id = await _get_admin_message_id(db, state, message.from_user.id)

    if not subject or len(subject) > 100:
        await _edit_admin_screen(
            bot,
            db,
            message.from_user.id,
            message.from_user.username,
            message.from_user.full_name,
            admin_msg_id,
            "⚠️ Название предмета должно быть от 1 до 100 символов. Попробуй ещё раз:",
            build_admin_cancel_to_callback(f"adm:base:w:{weekday}"),
        )
        return

    await state.clear()
    await db.update_base_lesson(weekday, slot, subject)
    _trigger_ui_refresh(bot, db, settings)
    await _show_base_day_screen(
        bot,
        db,
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name,
        admin_msg_id,
        weekday,
    )


@admin_router.message(
    StateFilter(AdminStates.waiting_base_add_subject),
    F.text,
    ~F.text.startswith("/"),
)
async def msg_admin_base_add_subject(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if message.from_user is None or message.from_user.id != settings.admin_id:
        return

    await _safe_delete_message(bot, message.chat.id, message.message_id)
    subject = (message.text or "").strip()
    data = await state.get_data()
    weekday = int(data["weekday"])
    admin_msg_id = await _get_admin_message_id(db, state, message.from_user.id)

    if not subject or len(subject) > 100:
        await _edit_admin_screen(
            bot,
            db,
            message.from_user.id,
            message.from_user.username,
            message.from_user.full_name,
            admin_msg_id,
            "⚠️ Название предмета должно быть от 1 до 100 символов. Попробуй ещё раз:",
            build_admin_cancel_to_callback(f"adm:base:w:{weekday}"),
        )
        return

    await state.clear()
    await db.add_base_lesson(weekday, subject)
    _trigger_ui_refresh(bot, db, settings)
    await _show_base_day_screen(
        bot,
        db,
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name,
        admin_msg_id,
        weekday,
    )


# ---- 6. Broadcast (Auto-delete in 48 hours + Manual Delete Anytime) ----


async def _delete_broadcast_messages(
    bot: Bot, items: list[ScheduledDeletionRecord]
) -> tuple[int, int]:
    deleted_count = 0
    skipped_count = 0
    for item in items:
        for attempt in range(2):
            try:
                await bot.delete_message(
                    chat_id=item.chat_id,
                    message_id=item.message_id,
                )
                deleted_count += 1
                break
            except TelegramRetryAfter as exc:
                if attempt == 0:
                    await asyncio.sleep(exc.retry_after + 0.1)
                    continue
                skipped_count += 1
                break
            except (TelegramBadRequest, TelegramForbiddenError):
                skipped_count += 1
                break
            except Exception:
                logger.exception(
                    "Failed deleting broadcast message %s in chat %s",
                    item.message_id,
                    item.chat_id,
                )
                skipped_count += 1
                break
        await asyncio.sleep(0.05)
    return deleted_count, skipped_count


async def _show_active_broadcasts_screen(
    bot: Bot,
    db: Database,
    settings: Settings,
    user_id: int,
    username: str | None,
    full_name: str | None,
    message_id: int | None,
) -> None:
    active = await db.get_active_broadcasts()
    legacy_count = await db.get_legacy_deletions_count()

    if not active and legacy_count == 0:
        text = (
            "🗑 <b>Активные объявления</b>\n\n"
            "Сейчас нет отправленных объявлений — все уже удалены или истекли."
        )
    else:
        now_ts = int(time.time())
        lines = ["🗑 <b>Активные объявления</b>\n"]
        for idx, item in enumerate(active, start=1):
            sent_dt = datetime.fromtimestamp(item.created_at, tz=settings.tz)
            mins_left = max(1, (item.delete_at - now_ts + 59) // 60)
            lines.append(
                f"{idx}. <code>{sent_dt:%d.%m %H:%M}</code> · "
                f"<b>{item.remaining_count}</b> чат(ов) · "
                f"автоудаление через {format_duration_minutes(mins_left)}\n"
                f"   <i>{html.escape(item.preview_text)}</i>"
            )
        if legacy_count > 0:
            lines.append(
                f"\n• Старая рассылка без описания: <b>{legacy_count}</b> сообщ."
            )
        lines.append("\nВыбери объявление, которое нужно удалить прямо сейчас:")
        text = "\n".join(lines)

    await _edit_admin_screen(
        bot,
        db,
        user_id,
        username,
        full_name,
        message_id,
        text,
        build_admin_broadcasts_list_keyboard(active, legacy_count),
    )


@admin_router.callback_query(F.data == "adm:bcast")
async def cb_admin_broadcast_start(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.set_state(AdminStates.waiting_broadcast_text)
    await state.update_data(admin_msg_id=callback.message.message_id)

    text = (
        "📢 <b>Рассылка классу</b>\n\n"
        "Отправь в чат текст объявления.\n"
        f"Сообщение придёт всем пользователям бота и автоматически удалится через <b>{settings.broadcast_ttl_hours} ч</b> "
        "(при желании его можно удалить раньше вручную)."
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        text,
        build_admin_cancel_to_callback("adm:bcast:cancel"),
    )
    await callback.answer()


@admin_router.message(
    StateFilter(AdminStates.waiting_broadcast_text),
    F.text,
    ~F.text.startswith("/"),
)
async def msg_admin_broadcast_preview(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if message.from_user is None or message.from_user.id != settings.admin_id:
        return

    await _safe_delete_message(bot, message.chat.id, message.message_id)
    raw_text = (message.text or "").strip()
    admin_msg_id = await _get_admin_message_id(db, state, message.from_user.id)

    if not raw_text or len(raw_text) > 3500:
        await _edit_admin_screen(
            bot,
            db,
            message.from_user.id,
            message.from_user.username,
            message.from_user.full_name,
            admin_msg_id,
            "⚠️ Текст объявления должен быть от 1 до 3500 символов. Попробуй ещё раз:",
            build_admin_cancel_to_callback("adm:bcast:cancel"),
        )
        return

    broadcast_html = message.html_text or html.escape(raw_text)
    broadcast_preview = " ".join(raw_text.split())[:80]
    recipients = await db.get_all_user_ids()

    await state.set_state(AdminStates.waiting_broadcast_confirm)
    await state.update_data(
        broadcast_html=broadcast_html,
        broadcast_preview=broadcast_preview,
        admin_msg_id=admin_msg_id,
    )

    preview = (
        "📢 <b>Предпросмотр рассылки</b>\n"
        f"Получателей в базе: <b>{len(recipients)}</b>\n"
        f"Автоудаление: через <b>{settings.broadcast_ttl_hours} ч</b>\n\n"
        "———\n"
        f"📢 <b>Объявление</b>\n\n{broadcast_html}\n"
        "———"
    )
    await _edit_admin_screen(
        bot,
        db,
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name,
        admin_msg_id,
        preview,
        build_admin_broadcast_confirm_keyboard(),
    )


@admin_router.callback_query(
    StateFilter(AdminStates.waiting_broadcast_confirm),
    F.data == "adm:bcast:send",
)
async def cb_admin_broadcast_send(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    data = await state.get_data()
    broadcast_html = data.get("broadcast_html")
    broadcast_preview = str(data.get("broadcast_preview") or "Объявление")
    await state.clear()

    if not broadcast_html:
        await _show_admin_menu(
            bot,
            db,
            settings,
            callback.from_user.id,
            callback.from_user.username,
            callback.from_user.full_name,
            callback.message.message_id,
        )
        await callback.answer("Текст рассылки не найден.")
        return

    await callback.answer("Отправляю рассылку...")

    full_text = f"📢 <b>Объявление</b>\n\n{broadcast_html}"
    user_ids = await db.get_all_user_ids()
    now_ts = int(time.time())
    delete_at = now_ts + settings.broadcast_ttl_hours * 3600

    sent_count = 0
    failed_count = 0
    sent_pairs: list[tuple[int, int]] = []

    for uid in user_ids:
        for attempt in range(2):
            try:
                sent_msg = await bot.send_message(chat_id=uid, text=full_text)
                sent_pairs.append((uid, sent_msg.message_id))
                sent_count += 1
                break
            except TelegramRetryAfter as exc:
                if attempt == 0:
                    await asyncio.sleep(exc.retry_after + 0.1)
                    continue
                failed_count += 1
                break
            except (TelegramForbiddenError, TelegramBadRequest):
                failed_count += 1
                break
            except Exception:
                logger.exception("Failed sending broadcast to user %s", uid)
                failed_count += 1
                break

        await asyncio.sleep(0.05)

    broadcast_id: int | None = None
    if sent_pairs:
        broadcast_id = await db.create_broadcast(
            preview_text=broadcast_preview,
            created_at=now_ts,
            delete_at=delete_at,
        )
        scheduled_items = [
            (broadcast_id, uid, msg_id, delete_at) for uid, msg_id in sent_pairs
        ]
        await db.add_scheduled_deletions(scheduled_items)

    summary = (
        "✅ <b>Рассылка завершена</b>\n\n"
        f"• Доставлено: <b>{sent_count}</b>\n"
        f"• Ошибок / заблокировали бота: <b>{failed_count}</b>\n\n"
        f"Все отправленные сообщения автоматически удалятся через <b>{settings.broadcast_ttl_hours} ч</b>, "
        "или ты можешь удалить их прямо сейчас."
    )
    markup = (
        build_admin_broadcast_sent_keyboard(broadcast_id)
        if broadcast_id is not None
        else build_admin_back_to_menu_keyboard()
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        summary,
        markup,
    )


@admin_router.callback_query(F.data == "adm:bcast:list")
async def cb_admin_broadcast_list(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    await _show_active_broadcasts_screen(
        bot,
        db,
        settings,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:bcast:del:"))
async def cb_admin_broadcast_delete_prompt(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    broadcast_id = int((callback.data or "").split(":")[-1])
    record = await db.get_broadcast_by_id(broadcast_id)
    if record is None or record.remaining_count == 0:
        await _show_active_broadcasts_screen(
            bot,
            db,
            settings,
            callback.from_user.id,
            callback.from_user.username,
            callback.from_user.full_name,
            callback.message.message_id,
        )
        await callback.answer("Объявление уже удалено.")
        return

    text = (
        "🗑 <b>Удаление объявления</b>\n\n"
        f"Текст: <i>{html.escape(record.preview_text)}</i>\n"
        f"Сообщений в чатах: <b>{record.remaining_count}</b>\n\n"
        "Удалить это объявление у всех пользователей прямо сейчас?"
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        text,
        build_admin_broadcast_delete_confirm_keyboard(
            f"adm:bcast:del_confirm:{broadcast_id}"
        ),
    )
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm:bcast:del_confirm:"))
async def cb_admin_broadcast_delete_execute(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    broadcast_id = int((callback.data or "").split(":")[-1])
    items = await db.get_deletions_by_broadcast(broadcast_id)
    if not items:
        await db.delete_broadcast_records(broadcast_id)
        await _show_active_broadcasts_screen(
            bot,
            db,
            settings,
            callback.from_user.id,
            callback.from_user.username,
            callback.from_user.full_name,
            callback.message.message_id,
        )
        await callback.answer("Объявление уже удалено.")
        return

    await callback.answer("Удаляю объявление из чатов...")
    deleted_count, skipped_count = await _delete_broadcast_messages(bot, items)
    await db.delete_broadcast_records(broadcast_id)

    text = (
        "✅ <b>Объявление удалено</b>\n\n"
        f"• Удалено сообщений: <b>{deleted_count}</b>\n"
        f"• Уже отсутствовали / недоступны: <b>{skipped_count}</b>"
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        text,
        build_admin_broadcast_deleted_keyboard(),
    )


@admin_router.callback_query(F.data == "adm:bcast:del_legacy")
async def cb_admin_broadcast_delete_legacy_prompt(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    legacy_count = await db.get_legacy_deletions_count()
    if legacy_count == 0:
        await _show_active_broadcasts_screen(
            bot,
            db,
            settings,
            callback.from_user.id,
            callback.from_user.username,
            callback.from_user.full_name,
            callback.message.message_id,
        )
        await callback.answer("Сообщений не найдено.")
        return

    text = (
        "🗑 <b>Удаление старой рассылки</b>\n\n"
        f"Найдено сообщений в чатах: <b>{legacy_count}</b>\n\n"
        "Удалить их у всех пользователей прямо сейчас?"
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        text,
        build_admin_broadcast_delete_confirm_keyboard("adm:bcast:del_legacy_confirm"),
    )
    await callback.answer()


@admin_router.callback_query(F.data == "adm:bcast:del_legacy_confirm")
async def cb_admin_broadcast_delete_legacy_execute(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    items = await db.get_legacy_deletions()
    if not items:
        await _show_active_broadcasts_screen(
            bot,
            db,
            settings,
            callback.from_user.id,
            callback.from_user.username,
            callback.from_user.full_name,
            callback.message.message_id,
        )
        await callback.answer("Сообщений не найдено.")
        return

    await callback.answer("Удаляю сообщения...")
    deleted_count, skipped_count = await _delete_broadcast_messages(bot, items)
    await db.delete_legacy_deletions()

    text = (
        "✅ <b>Старая рассылка удалена</b>\n\n"
        f"• Удалено сообщений: <b>{deleted_count}</b>\n"
        f"• Уже отсутствовали / недоступны: <b>{skipped_count}</b>"
    )
    await _edit_admin_screen(
        bot,
        db,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
        text,
        build_admin_broadcast_deleted_keyboard(),
    )


@admin_router.callback_query(F.data == "adm:bcast:cancel")
async def cb_admin_broadcast_cancel(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if not _is_admin_callback(callback, settings):
        await callback.answer("Недостаточно прав.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return

    await state.clear()
    await _show_admin_menu(
        bot,
        db,
        settings,
        callback.from_user.id,
        callback.from_user.username,
        callback.from_user.full_name,
        callback.message.message_id,
    )
    await callback.answer("Рассылка отменена.")


# ---- Catch non-text inputs during active admin FSM ----


@admin_router.message(
    StateFilter(
        AdminStates.waiting_sub_subject,
        AdminStates.waiting_extra_subject,
        AdminStates.waiting_extra_time,
        AdminStates.waiting_day_off_reason,
        AdminStates.waiting_base_subject,
        AdminStates.waiting_base_add_subject,
        AdminStates.waiting_broadcast_text,
    )
)
async def msg_admin_non_text_in_fsm(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    state: FSMContext,
) -> None:
    if message.from_user is None or message.from_user.id != settings.admin_id:
        return

    await _safe_delete_message(bot, message.chat.id, message.message_id)
    admin_msg_id = await _get_admin_message_id(db, state, message.from_user.id)
    await _edit_admin_screen(
        bot,
        db,
        message.from_user.id,
        message.from_user.username,
        message.from_user.full_name,
        admin_msg_id,
        "⚠️ Ожидается текстовое сообщение. Попробуй снова или вернись в меню:",
        build_admin_back_to_menu_keyboard(),
    )
