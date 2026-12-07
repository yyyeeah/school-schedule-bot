from __future__ import annotations

import re
from datetime import date, datetime, timedelta, tzinfo

WEEKDAY_NAMES = (
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
)

WEEKDAY_SHORT = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")

MONTHS_GENITIVE = (
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)

MONTHS_SHORT = (
    "",
    "янв",
    "фев",
    "мар",
    "апр",
    "мая",
    "июн",
    "июл",
    "авг",
    "сен",
    "окт",
    "ноя",
    "дек",
)

_TIME_RANGE_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*[-–—]\s*(\d{1,2}):(\d{2})\s*$")


def now_local(tz: tzinfo) -> datetime:
    """Return current timezone-aware datetime in configured UTC+5 timezone."""
    return datetime.now(tz)


def today_local(tz: tzinfo) -> date:
    """Return current calendar date in configured UTC+5 timezone."""
    return now_local(tz).date()


def get_tomorrow_target_date(now_dt: datetime) -> date:
    """Apply the 00:00–04:59 night rule for the 'Tomorrow' button."""
    if now_dt.hour < 5:
        return now_dt.date()
    return now_dt.date() + timedelta(days=1)


def get_display_week_monday(today: date) -> date:
    """Return Monday of current school week (Mon–Fri) or next school week (Sat–Sun)."""
    if today.weekday() <= 4:
        return today - timedelta(days=today.weekday())
    return today + timedelta(days=7 - today.weekday())


def get_weekday_target_date(today: date, weekday: int) -> date:
    """Return target date for Mon–Fri button (0..4) using weekend rollover rule."""
    if not 0 <= weekday <= 4:
        raise ValueError(f"weekday must be in 0..4, got {weekday}")
    return get_display_week_monday(today) + timedelta(days=weekday)


def get_next_monday(from_date: date) -> date:
    """Return the upcoming Monday strictly after from_date."""
    return from_date + timedelta(days=7 - from_date.weekday())


def get_upcoming_school_dates(today: date) -> list[date]:
    """Return upcoming Mon–Fri dates of current week (>= today) and next week."""
    current_monday = today - timedelta(days=today.weekday())
    next_monday = current_monday + timedelta(days=7)

    dates: list[date] = []
    for week_monday in (current_monday, next_monday):
        for offset in range(5):
            candidate = week_monday + timedelta(days=offset)
            if candidate >= today:
                dates.append(candidate)
    return dates


def is_swimming_girls(
    target_friday: date,
    swimming_offset: int,
    reference_friday: date,
) -> bool:
    """Determine whether group A (girls) has swimming on target_friday."""
    weeks_diff = (target_friday - reference_friday).days // 7
    return ((weeks_diff + swimming_offset) % 2) == 0


def time_to_minutes(hhmm: str) -> int:
    """Convert 'HH:MM' to minutes since 00:00."""
    hours_str, mins_str = hhmm.split(":")
    return int(hours_str) * 60 + int(mins_str)


def combine_date_hhmm(target_date: date, hhmm: str, tz: tzinfo) -> datetime:
    """Combine date and 'HH:MM' into timezone-aware datetime."""
    hours_str, mins_str = hhmm.split(":")
    return datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        int(hours_str),
        int(mins_str),
        tzinfo=tz,
    )


def parse_time_range(raw: str) -> tuple[str, str] | None:
    """Parse 'HH:MM-HH:MM' ensuring valid clock values and start < end."""
    match = _TIME_RANGE_RE.match(raw)
    if not match:
        return None

    h1, m1, h2, m2 = (int(group) for group in match.groups())
    if not (0 <= h1 <= 23 and 0 <= m1 <= 59 and 0 <= h2 <= 23 and 0 <= m2 <= 59):
        return None
    if h1 * 60 + m1 >= h2 * 60 + m2:
        return None

    return f"{h1:02d}:{m1:02d}", f"{h2:02d}:{m2:02d}"


def format_duration_minutes(total_minutes: int) -> str:
    """Format positive minute count in natural Russian."""
    minutes = max(1, total_minutes)
    hours, rem = divmod(minutes, 60)
    if hours and rem:
        return f"{hours} ч {rem} мин"
    if hours:
        return f"{hours} ч"
    return f"{rem} мин"


def format_date_ru(target_date: date) -> str:
    """Format date as '7 декабря'."""
    return f"{target_date.day} {MONTHS_GENITIVE[target_date.month]}"


def format_short_date_ru(target_date: date) -> str:
    """Format date as '7 дек'."""
    return f"{target_date.day} {MONTHS_SHORT[target_date.month]}"


def format_week_range_ru(monday: date) -> str:
    """Format Mon–Fri range as '7–11 декабря' or '30 ноября – 4 декабря'."""
    friday = monday + timedelta(days=4)
    if monday.month == friday.month:
        return f"{monday.day}–{friday.day} {MONTHS_GENITIVE[friday.month]}"
    return (
        f"{monday.day} {MONTHS_GENITIVE[monday.month]} – "
        f"{friday.day} {MONTHS_GENITIVE[friday.month]}"
    )
