from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.config import SwimmingConfig
from app.database import Database
from app.time_utils import combine_date_hhmm, is_swimming_girls, time_to_minutes


@dataclass(frozen=True, slots=True)
class EffectiveLesson:
    lesson_number: int
    subject: str
    start_time: str
    end_time: str
    is_substitution: bool = False
    is_extra: bool = False
    is_cancelled: bool = False
    extra_id: int | None = None


@dataclass(frozen=True, slots=True)
class EffectiveDaySchedule:
    target_date: date
    is_weekend: bool
    is_day_off: bool
    day_off_reason: str | None
    lessons: list[EffectiveLesson]
    active_lessons: list[EffectiveLesson]
    has_changes: bool


@dataclass(frozen=True, slots=True)
class LiveStatus:
    kind: str  # "day_off" | "all_cancelled" | "before_lessons" | "in_lesson" | "break" | "after_lessons"
    schedule: EffectiveDaySchedule
    current_lesson: EffectiveLesson | None = None
    next_lesson: EffectiveLesson | None = None
    minutes_left: int | None = None
    tomorrow_first_lesson: EffectiveLesson | None = None


def resolve_subject_name(
    subject: str,
    target_date: date,
    swimming_offset: int,
    swimming_cfg: SwimmingConfig,
) -> str:
    """Resolve dynamic subject names such as swimming group alternation."""
    if (
        swimming_cfg.enabled
        and target_date.weekday() == swimming_cfg.weekday
        and subject.strip().lower() == swimming_cfg.subject_name.lower()
    ):
        if is_swimming_girls(target_date, swimming_offset, swimming_cfg.reference_friday):
            return f"{swimming_cfg.subject_name} ({swimming_cfg.group_a_label})"
        return f"{swimming_cfg.subject_name} ({swimming_cfg.group_b_label})"
    return subject


async def get_effective_schedule(
    db: Database,
    target_date: date,
    swimming_cfg: SwimmingConfig,
) -> EffectiveDaySchedule:
    """Build effective schedule for target_date combining base, substitutions, extras, and day-offs."""
    if target_date.weekday() >= 5:
        return EffectiveDaySchedule(
            target_date=target_date,
            is_weekend=True,
            is_day_off=False,
            day_off_reason=None,
            lessons=[],
            active_lessons=[],
            has_changes=False,
        )

    day_off_reason = await db.get_day_off(target_date)
    if day_off_reason is not None:
        return EffectiveDaySchedule(
            target_date=target_date,
            is_weekend=False,
            is_day_off=True,
            day_off_reason=day_off_reason or None,
            lessons=[],
            active_lessons=[],
            has_changes=True,
        )

    bells = await db.get_bell_schedule()
    base_lessons = await db.get_base_day(target_date.weekday())
    substitutions = await db.get_substitutions(target_date)
    extra_lessons = await db.get_extra_lessons(target_date)
    swimming_offset = (
        await db.get_swimming_offset()
        if (swimming_cfg.enabled and target_date.weekday() == swimming_cfg.weekday)
        else 0
    )

    lessons: list[EffectiveLesson] = []
    has_changes = bool(substitutions or extra_lessons)

    all_slots = sorted(set(base_lessons.keys()) | set(substitutions.keys()))
    for slot in all_slots:
        bell = bells.get(slot)
        if bell is None:
            continue

        sub = substitutions.get(slot)
        base_subject = base_lessons.get(slot)

        if sub is not None:
            if sub.is_cancelled:
                if base_subject is not None:
                    lessons.append(
                        EffectiveLesson(
                            lesson_number=slot,
                            subject=resolve_subject_name(
                                base_subject, target_date, swimming_offset, swimming_cfg
                            ),
                            start_time=bell.start_time,
                            end_time=bell.end_time,
                            is_cancelled=True,
                        )
                    )
                continue

            if sub.new_subject:
                lessons.append(
                    EffectiveLesson(
                        lesson_number=slot,
                        subject=resolve_subject_name(
                            sub.new_subject, target_date, swimming_offset, swimming_cfg
                        ),
                        start_time=bell.start_time,
                        end_time=bell.end_time,
                        is_substitution=True,
                    )
                )
                continue

        if base_subject is not None:
            lessons.append(
                EffectiveLesson(
                    lesson_number=slot,
                    subject=resolve_subject_name(
                        base_subject, target_date, swimming_offset, swimming_cfg
                    ),
                    start_time=bell.start_time,
                    end_time=bell.end_time,
                )
            )

    for extra in extra_lessons:
        lessons.append(
            EffectiveLesson(
                lesson_number=extra.lesson_number,
                subject=extra.subject,
                start_time=extra.start_time,
                end_time=extra.end_time,
                is_extra=True,
                extra_id=extra.id,
            )
        )

    lessons.sort(
        key=lambda item: (
            time_to_minutes(item.start_time),
            item.lesson_number,
            1 if item.is_extra else 0,
        )
    )
    active_lessons = [lesson for lesson in lessons if not lesson.is_cancelled]

    return EffectiveDaySchedule(
        target_date=target_date,
        is_weekend=False,
        is_day_off=False,
        day_off_reason=None,
        lessons=lessons,
        active_lessons=active_lessons,
        has_changes=has_changes,
    )


async def get_live_status(
    db: Database,
    now_dt: datetime,
    swimming_cfg: SwimmingConfig,
) -> LiveStatus:
    """Compute real-time lesson/break status for now_dt."""
    today = now_dt.date()
    tz = now_dt.tzinfo
    if tz is None:
        raise ValueError("now_dt must be timezone-aware")

    today_sched = await get_effective_schedule(db, today, swimming_cfg)
    if today_sched.is_weekend or today_sched.is_day_off:
        return LiveStatus(kind="day_off", schedule=today_sched)

    lessons = today_sched.active_lessons
    if not lessons:
        return LiveStatus(kind="all_cancelled", schedule=today_sched)

    first_start = combine_date_hhmm(today, lessons[0].start_time, tz)
    if now_dt < first_start:
        minutes_left = math.ceil((first_start - now_dt).total_seconds() / 60)
        return LiveStatus(
            kind="before_lessons",
            schedule=today_sched,
            next_lesson=lessons[0],
            minutes_left=minutes_left,
        )

    for idx, lesson in enumerate(lessons):
        start_dt = combine_date_hhmm(today, lesson.start_time, tz)
        end_dt = combine_date_hhmm(today, lesson.end_time, tz)

        if start_dt <= now_dt < end_dt:
            minutes_left = math.ceil((end_dt - now_dt).total_seconds() / 60)
            next_lesson = lessons[idx + 1] if idx + 1 < len(lessons) else None
            return LiveStatus(
                kind="in_lesson",
                schedule=today_sched,
                current_lesson=lesson,
                next_lesson=next_lesson,
                minutes_left=minutes_left,
            )

        if idx + 1 < len(lessons):
            next_lesson = lessons[idx + 1]
            next_start_dt = combine_date_hhmm(today, next_lesson.start_time, tz)
            if end_dt <= now_dt < next_start_dt:
                minutes_left = math.ceil((next_start_dt - now_dt).total_seconds() / 60)
                return LiveStatus(
                    kind="break",
                    schedule=today_sched,
                    next_lesson=next_lesson,
                    minutes_left=minutes_left,
                )

    tomorrow_sched = await get_effective_schedule(
        db, today + timedelta(days=1), swimming_cfg
    )
    tomorrow_first = (
        tomorrow_sched.active_lessons[0]
        if (
            not tomorrow_sched.is_weekend
            and not tomorrow_sched.is_day_off
            and tomorrow_sched.active_lessons
        )
        else None
    )
    return LiveStatus(
        kind="after_lessons",
        schedule=today_sched,
        tomorrow_first_lesson=tomorrow_first,
    )
