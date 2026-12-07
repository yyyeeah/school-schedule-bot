from __future__ import annotations

import hashlib
import html
from datetime import date, datetime, timedelta

from aiogram.types import InlineKeyboardMarkup

from app.config import Settings, SwimmingConfig
from app.database import Database
from app.keyboards import build_main_keyboard
from app.schedule_service import (
    EffectiveDaySchedule,
    EffectiveLesson,
    get_effective_schedule,
    get_live_status,
)
from app.time_utils import (
    WEEKDAY_NAMES,
    format_date_ru,
    format_duration_minutes,
    format_short_date_ru,
    format_week_range_ru,
    get_display_week_monday,
    get_next_monday,
    get_tomorrow_target_date,
    get_weekday_target_date,
    now_local,
)


def compute_content_hash(text: str, markup: InlineKeyboardMarkup) -> str:
    """Compute stable SHA-256 hash of message text and inline keyboard."""
    payload = f"{text}\n{markup.model_dump_json()}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _format_lesson_line(lesson: EffectiveLesson) -> str:
    subj = html.escape(lesson.subject)
    time_str = f"<code>{lesson.start_time}–{lesson.end_time}</code>"

    if lesson.is_cancelled:
        return f"<s>{lesson.lesson_number}. {time_str} — {subj}</s> <i>(снят)</i>"

    tag = ""
    if lesson.is_substitution:
        tag = " <i>(замена)</i>"
    elif lesson.is_extra:
        tag = " <i>(доп. урок)</i>"

    return f"{lesson.lesson_number}. {time_str} — {subj}{tag}"


def _format_day_body(sched: EffectiveDaySchedule, *, is_tomorrow: bool = False) -> str:
    if sched.is_weekend:
        return (
            "Выходной — уроков завтра нет."
            if is_tomorrow
            else "Выходной — уроков сегодня нет, можно отдохнуть."
        )

    if sched.is_day_off:
        prefix = "🏖 <b>Завтра выходной</b>" if is_tomorrow else "🏖 <b>Выходной</b>"
        if sched.day_off_reason:
            return f"{prefix}\n<i>Причина: {html.escape(sched.day_off_reason)}</i>"
        return prefix

    if not sched.lessons:
        return "В этот день уроков нет."

    lines = [_format_lesson_line(lesson) for lesson in sched.lessons]
    if not sched.active_lessons:
        lines.append("\n<i>Все уроки в этот день сняты.</i>")
    return "\n".join(lines)


def _format_day_header(prefix: str, sched: EffectiveDaySchedule) -> str:
    weekday_name = WEEKDAY_NAMES[sched.target_date.weekday()]
    date_str = format_date_ru(sched.target_date)
    changes_badge = " <i>(есть изменения)</i>" if sched.has_changes and not sched.is_day_off else ""
    return f"{prefix} <b>{weekday_name} · {date_str}</b>{changes_badge}"


async def render_home_view(
    class_name: str, is_admin: bool
) -> tuple[str, InlineKeyboardMarkup]:
    text = (
        f"<b>Привет! Это расписание {html.escape(class_name)}</b> 👋\n\n"
        "Здесь собраны уроки на каждый день, звонки, замены и живой таймер до конца урока или перемены.\n\n"
        "Выбирай нужный раздел ниже 👇"
    )
    return text, build_main_keyboard(is_admin=is_admin)


async def render_today_view(
    db: Database,
    now_dt: datetime,
    swimming_cfg: SwimmingConfig,
    is_admin: bool,
) -> tuple[str, InlineKeyboardMarkup]:
    today = now_dt.date()
    sched = await get_effective_schedule(db, today, swimming_cfg)
    header = _format_day_header("📅 Сегодня ·", sched)
    body = _format_day_body(sched, is_tomorrow=False)
    monday_target = (
        get_next_monday(today) if (sched.is_weekend or sched.is_day_off) else None
    )
    return (
        f"{header}\n\n{body}",
        build_main_keyboard(is_admin=is_admin, monday_target_date=monday_target),
    )


async def render_tomorrow_view(
    db: Database,
    now_dt: datetime,
    swimming_cfg: SwimmingConfig,
    is_admin: bool,
) -> tuple[str, InlineKeyboardMarkup]:
    target_date = get_tomorrow_target_date(now_dt)
    sched = await get_effective_schedule(db, target_date, swimming_cfg)
    prefix = "➡️ Завтра (на утро) ·" if now_dt.hour < 5 else "➡️ Завтра ·"
    header = _format_day_header(prefix, sched)
    body = _format_day_body(sched, is_tomorrow=True)
    monday_target = (
        get_next_monday(target_date) if (sched.is_weekend or sched.is_day_off) else None
    )
    return (
        f"{header}\n\n{body}",
        build_main_keyboard(is_admin=is_admin, monday_target_date=monday_target),
    )


async def render_date_view(
    db: Database,
    target_date: date,
    swimming_cfg: SwimmingConfig,
    is_admin: bool,
) -> tuple[str, InlineKeyboardMarkup]:
    sched = await get_effective_schedule(db, target_date, swimming_cfg)
    header = _format_day_header("📅", sched)
    body = _format_day_body(sched, is_tomorrow=False)
    return f"{header}\n\n{body}", build_main_keyboard(is_admin=is_admin)


async def render_now_view(
    db: Database,
    now_dt: datetime,
    swimming_cfg: SwimmingConfig,
    is_admin: bool,
) -> tuple[str, InlineKeyboardMarkup]:
    status = await get_live_status(db, now_dt, swimming_cfg)
    sched = status.schedule
    weekday_name = WEEKDAY_NAMES[now_dt.weekday()]
    header = (
        f"⏱️ <b>Сейчас · {now_dt:%H:%M}</b> "
        f"<i>({weekday_name}, {format_date_ru(now_dt.date())})</i>"
    )

    if status.kind == "day_off":
        if sched.is_day_off and sched.day_off_reason:
            body = (
                "Сегодня уроков нет — выходной.\n"
                f"<i>Причина: {html.escape(sched.day_off_reason)}</i>"
            )
        else:
            body = "Сегодня выходной — уроков нет."
    elif status.kind == "all_cancelled":
        body = "На сегодня все уроки сняты — уроков нет."
    elif status.kind == "before_lessons":
        nxt = status.next_lesson
        assert nxt is not None and status.minutes_left is not None
        dur = format_duration_minutes(status.minutes_left)
        body = (
            "Уроки ещё не начались.\n\n"
            f"Первый урок: <b>{nxt.lesson_number}. {html.escape(nxt.subject)}</b>\n"
            f"Начало в <code>{nxt.start_time}</code> (через <b>{dur}</b>)."
        )
    elif status.kind == "in_lesson":
        cur = status.current_lesson
        assert cur is not None and status.minutes_left is not None
        dur = format_duration_minutes(status.minutes_left)
        lines = [
            f"Идёт <b>{cur.lesson_number}-й урок — {html.escape(cur.subject)}</b>",
            f"Время: <code>{cur.start_time}–{cur.end_time}</code> · до звонка <b>{dur}</b>",
        ]
        if status.next_lesson is not None:
            nxt = status.next_lesson
            lines.append(
                f"\nДальше: <b>{nxt.lesson_number}. {html.escape(nxt.subject)}</b> "
                f"(<code>{nxt.start_time}</code>)"
            )
        else:
            lines.append("\nЭто последний урок на сегодня.")
        body = "\n".join(lines)
    elif status.kind == "break":
        nxt = status.next_lesson
        assert nxt is not None and status.minutes_left is not None
        dur = format_duration_minutes(status.minutes_left)
        body = (
            "Сейчас перемена.\n\n"
            f"Следующий урок: <b>{nxt.lesson_number}. {html.escape(nxt.subject)}</b>\n"
            f"Начало в <code>{nxt.start_time}</code> (через <b>{dur}</b>)."
        )
    else:  # after_lessons
        lines = ["<b>На сегодня уроков больше нет.</b>"]
        if status.tomorrow_first_lesson is not None:
            nxt = status.tomorrow_first_lesson
            lines.append(
                f"\nЗавтра первый урок — <b>{nxt.lesson_number}. {html.escape(nxt.subject)}</b> "
                f"в <code>{nxt.start_time}</code>."
            )
        body = "\n".join(lines)

    return (
        f"{header}\n\n{body}",
        build_main_keyboard(is_admin=is_admin, include_refresh=True),
    )


async def render_week_view(
    db: Database,
    now_dt: datetime,
    swimming_cfg: SwimmingConfig,
    is_admin: bool,
) -> tuple[str, InlineKeyboardMarkup]:
    today = now_dt.date()
    monday = get_display_week_monday(today)
    header = f"🗓️ <b>Вся неделя · {format_week_range_ru(monday)}</b>"

    blocks: list[str] = []
    for offset in range(5):
        target_date = monday + timedelta(days=offset)
        sched = await get_effective_schedule(db, target_date, swimming_cfg)
        day_title = f"<b>{WEEKDAY_NAMES[offset]} · {format_short_date_ru(target_date)}</b>"
        if sched.has_changes and not sched.is_day_off:
            day_title += " <i>(изм.)</i>"

        if sched.is_day_off:
            reason = (
                f" — {html.escape(sched.day_off_reason)}"
                if sched.day_off_reason
                else ""
            )
            blocks.append(f"{day_title}\n🏖 Выходной{reason}")
            continue

        if not sched.lessons:
            blocks.append(f"{day_title}\n— уроков нет")
            continue

        day_lines = [day_title]
        for lesson in sched.lessons:
            subj = html.escape(lesson.subject)
            if lesson.is_cancelled:
                day_lines.append(
                    f"<s>{lesson.lesson_number}. {subj}</s> <i>(снят)</i>"
                )
            elif lesson.is_extra:
                day_lines.append(
                    f"{lesson.lesson_number}. {subj} "
                    f"(<code>{lesson.start_time}–{lesson.end_time}</code>) <i>(доп.)</i>"
                )
            elif lesson.is_substitution:
                day_lines.append(
                    f"{lesson.lesson_number}. {subj} <i>(замена)</i>"
                )
            else:
                day_lines.append(f"{lesson.lesson_number}. {subj}")
        blocks.append("\n".join(day_lines))

    return f"{header}\n\n" + "\n\n".join(blocks), build_main_keyboard(is_admin=is_admin)


async def render_bells_view(
    db: Database, now_dt: datetime, is_admin: bool
) -> tuple[str, InlineKeyboardMarkup]:
    bells = await db.get_bell_schedule()
    lines = ["🔔 <b>Расписание звонков</b>\n"]

    for slot in bells.values():
        break_info = (
            f" <i>(перемена {slot.break_minutes} мин)</i>"
            if slot.break_minutes > 0
            else ""
        )
        lines.append(
            f"{slot.lesson_number}. <code>{slot.start_time}–{slot.end_time}</code>{break_info}"
        )

    extras_today = await db.get_extra_lessons(now_dt.date())
    if extras_today:
        lines.append("\n➕ <b>Доп. уроки сегодня:</b>")
        for extra in extras_today:
            lines.append(
                f"{extra.lesson_number}. <code>{extra.start_time}–{extra.end_time}</code> — "
                f"{html.escape(extra.subject)}"
            )

    return "\n".join(lines), build_main_keyboard(is_admin=is_admin)


async def render_user_view(
    db: Database,
    user_id: int,
    view: str,
    settings: Settings,
    now_dt: datetime | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Render any user-facing view by its stored view identifier."""
    current_dt = now_dt or now_local(settings.tz)
    is_admin = user_id == settings.admin_id

    if view == "today":
        return await render_today_view(db, current_dt, settings.swimming, is_admin)
    if view == "tomorrow":
        return await render_tomorrow_view(db, current_dt, settings.swimming, is_admin)
    if view == "now":
        return await render_now_view(db, current_dt, settings.swimming, is_admin)
    if view == "week":
        return await render_week_view(db, current_dt, settings.swimming, is_admin)
    if view == "bells":
        return await render_bells_view(db, current_dt, is_admin)

    if view.startswith("weekday:"):
        try:
            weekday = int(view.split(":", 1)[1])
            if 0 <= weekday <= 4:
                target_date = get_weekday_target_date(current_dt.date(), weekday)
                return await render_date_view(
                    db, target_date, settings.swimming, is_admin
                )
        except ValueError:
            pass

    if view.startswith("date:"):
        try:
            target_date = date.fromisoformat(view.split(":", 1)[1])
            return await render_date_view(db, target_date, settings.swimming, is_admin)
        except ValueError:
            pass

    return await render_home_view(settings.class_name, is_admin)
