from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import date, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

_WEEKDAY_KEY_MAP: dict[str, int] = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "0": 0,
    "1": 1,
    "2": 2,
    "3": 3,
    "4": 4,
}


def resolve_timezone(tz_name: str) -> tzinfo:
    """Resolve configured timezone, falling back to fixed UTC+5 if zoneinfo data is missing."""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=5), name=tz_name)


@dataclass(frozen=True, slots=True)
class SwimmingConfig:
    enabled: bool
    weekday: int
    subject_name: str
    reference_friday: date
    group_a_label: str
    group_b_label: str


@dataclass(frozen=True, slots=True)
class Settings:
    bot_token: str
    admin_id: int
    tz_name: str
    tz: tzinfo
    db_path: Path
    class_name: str
    broadcast_ttl_hours: int
    swimming: SwimmingConfig
    default_bells: tuple[tuple[int, str, str, int], ...]
    default_base_schedule: dict[int, tuple[tuple[int, str], ...]]


def _resolve_config_path() -> Path:
    env_path = os.getenv("SCHEDULE_CONFIG_PATH", "").strip()
    if env_path:
        candidate = Path(env_path)
        if candidate.is_file():
            return candidate
        raise RuntimeError(f"SCHEDULE_CONFIG_PATH file not found: {candidate}")

    primary = Path("schedule_config.json")
    if primary.is_file():
        return primary

    example = Path("schedule_config.example.json")
    if example.is_file():
        logger.warning(
            "schedule_config.json not found; falling back to %s", example
        )
        return example

    raise RuntimeError(
        "Neither schedule_config.json nor schedule_config.example.json was found"
    )


def _parse_bells(raw_bells: list[dict[str, Any]]) -> tuple[tuple[int, str, str, int], ...]:
    bells: list[tuple[int, str, str, int]] = []
    for item in raw_bells:
        bells.append(
            (
                int(item["lesson"]),
                str(item["start"]).strip(),
                str(item["end"]).strip(),
                int(item.get("break_minutes", 15)),
            )
        )
    return tuple(sorted(bells, key=lambda b: b[0]))


def _parse_base_schedule(
    raw_schedule: dict[str, list[str]],
) -> dict[int, tuple[tuple[int, str], ...]]:
    parsed: dict[int, tuple[tuple[int, str], ...]] = {}
    for key, subjects in raw_schedule.items():
        weekday = _WEEKDAY_KEY_MAP.get(str(key).strip().lower())
        if weekday is None:
            raise RuntimeError(f"Invalid weekday key in base_schedule: {key!r}")
        parsed[weekday] = tuple(
            (idx + 1, str(subj).strip()) for idx, subj in enumerate(subjects)
        )
    return parsed


def load_settings() -> Settings:
    """Load secrets from .env and schedule/personal config from schedule_config.json."""
    load_dotenv()

    bot_token = os.getenv("BOT_TOKEN", "").strip()
    if not bot_token:
        raise RuntimeError("BOT_TOKEN is required in environment or .env file")

    config_path = _resolve_config_path()
    with config_path.open("r", encoding="utf-8") as fh:
        raw_cfg: dict[str, Any] = json.load(fh)

    admin_id_raw = os.getenv("ADMIN_ID", "").strip()
    if admin_id_raw:
        try:
            admin_id = int(admin_id_raw)
        except ValueError as exc:
            raise RuntimeError(f"Invalid ADMIN_ID value: {admin_id_raw!r}") from exc
    elif "admin_id" in raw_cfg:
        admin_id = int(raw_cfg["admin_id"])
    else:
        raise RuntimeError("ADMIN_ID is required in .env or schedule_config.json")

    tz_name = (
        os.getenv("TZ", "").strip()
        or str(raw_cfg.get("timezone", "UTC")).strip()
        or "UTC"
    )
    tz = resolve_timezone(tz_name)

    db_path_raw = os.getenv("DB_PATH", "./data/bot.db").strip() or "./data/bot.db"
    db_path = Path(db_path_raw)

    class_name = str(raw_cfg.get("class_name", "10А")).strip() or "10А"
    broadcast_ttl_hours = max(1, int(raw_cfg.get("broadcast_ttl_hours", 48)))

    raw_swim = raw_cfg.get("swimming", {})
    swimming = SwimmingConfig(
        enabled=bool(raw_swim.get("enabled", False)),
        weekday=int(raw_swim.get("weekday", 4)),
        subject_name=str(raw_swim.get("subject_name", "Плавание")).strip(),
        reference_friday=date.fromisoformat(
            str(raw_swim.get("reference_friday", "2026-09-04"))
        ),
        group_a_label=str(raw_swim.get("group_a_label", "девочки")).strip(),
        group_b_label=str(raw_swim.get("group_b_label", "мальчики")).strip(),
    )

    default_bells = _parse_bells(raw_cfg.get("bells", []))
    default_base_schedule = _parse_base_schedule(raw_cfg.get("base_schedule", {}))

    return Settings(
        bot_token=bot_token,
        admin_id=admin_id,
        tz_name=tz_name,
        tz=tz,
        db_path=db_path,
        class_name=class_name,
        broadcast_ttl_hours=broadcast_ttl_hours,
        swimming=swimming,
        default_bells=default_bells,
        default_base_schedule=default_base_schedule,
    )
