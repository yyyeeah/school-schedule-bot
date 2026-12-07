from __future__ import annotations

from datetime import date

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.database import ActiveBroadcastRecord, ExtraLessonRecord
from app.time_utils import WEEKDAY_NAMES, WEEKDAY_SHORT, format_short_date_ru


def build_main_keyboard(
    *,
    is_admin: bool,
    include_refresh: bool = False,
    monday_target_date: date | None = None,
) -> InlineKeyboardMarkup:
    """Build minimalist main inline keyboard with optional top contextual button."""
    rows: list[list[InlineKeyboardButton]] = []

    if include_refresh:
        rows.append(
            [InlineKeyboardButton(text="🔄 Обновить", callback_data="view:now")]
        )

    if monday_target_date is not None:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📅 Расписание на понедельник",
                    callback_data=f"view:date:{monday_target_date.isoformat()}",
                )
            ]
        )

    rows.extend(
        [
            [
                InlineKeyboardButton(text="📅 Сегодня", callback_data="view:today"),
                InlineKeyboardButton(text="➡️ Завтра", callback_data="view:tomorrow"),
            ],
            [
                InlineKeyboardButton(text="⏱️ Сейчас", callback_data="view:now"),
                InlineKeyboardButton(text="🗓️ Вся неделя", callback_data="view:week"),
            ],
            [
                InlineKeyboardButton(text="🔔 Звонки", callback_data="view:bells"),
            ],
            [
                InlineKeyboardButton(
                    text=WEEKDAY_SHORT[idx], callback_data=f"view:weekday:{idx}"
                )
                for idx in range(5)
            ],
        ]
    )

    if is_admin:
        rows.append(
            [InlineKeyboardButton(text="🛠 Админка", callback_data="adm:menu")]
        )

    return InlineKeyboardMarkup(inline_keyboard=rows)


# ---- Admin Keyboards ----


def build_admin_menu_keyboard(ttl_hours: int = 48) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🏊 Чередование плавания", callback_data="adm:swim"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Разовые замены", callback_data="adm:sub"
                ),
                InlineKeyboardButton(
                    text="➕ Разовый урок", callback_data="adm:ext"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🏖 Разовый выходной", callback_data="adm:off"
                ),
                InlineKeyboardButton(
                    text="📝 Пост. расписание", callback_data="adm:base"
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"📢 Рассылка ({ttl_hours} ч)", callback_data="adm:bcast"
                ),
                InlineKeyboardButton(
                    text="🗑 Удалить объявление", callback_data="adm:bcast:list"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔙 Выйти из админки", callback_data="adm:exit"
                )
            ],
        ]
    )


def build_admin_swimming_keyboard(
    group_a: str = "девочки", group_b: str = "мальчики"
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🔄 Поменять неделю ({group_a.capitalize()} ↔ {group_b.capitalize()})",
                    callback_data="adm:swim:toggle",
                )
            ],
            [InlineKeyboardButton(text="◀️ В админку", callback_data="adm:menu")],
        ]
    )


def build_admin_dates_keyboard(
    *,
    dates: list[date],
    prefix: str,
    today: date,
    markers: dict[str, set[str]],
    marker_key: str,
    marker_emoji: str,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    marked_set = markers.get(marker_key, set())
    day_offs = markers.get("day_offs", set())

    row: list[InlineKeyboardButton] = []
    for d in dates:
        iso = d.isoformat()
        tag = ""
        if iso in day_offs and marker_key != "day_offs":
            tag = " 🏖"
        elif iso in marked_set:
            tag = f" {marker_emoji}"
        elif d == today:
            tag = " · сег."

        label = f"{WEEKDAY_SHORT[d.weekday()]} {format_short_date_ru(d)}{tag}"
        row.append(InlineKeyboardButton(text=label, callback_data=f"{prefix}:{iso}"))
        if len(row) == 2:
            rows.append(row)
            row = []

    if row:
        rows.append(row)

    rows.append([InlineKeyboardButton(text="◀️ В админку", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_sub_slots_keyboard(
    target_date: date, has_subs: bool
) -> InlineKeyboardMarkup:
    iso = target_date.isoformat()
    slot_row_1 = [
        InlineKeyboardButton(text=str(n), callback_data=f"adm:sub:s:{iso}:{n}")
        for n in range(1, 5)
    ]
    slot_row_2 = [
        InlineKeyboardButton(text=str(n), callback_data=f"adm:sub:s:{iso}:{n}")
        for n in range(5, 8)
    ]
    rows: list[list[InlineKeyboardButton]] = [slot_row_1, slot_row_2]

    if has_subs:
        rows.append(
            [
                InlineKeyboardButton(
                    text="↩️ Сбросить изменения дня",
                    callback_data=f"adm:sub:reset_day:{iso}",
                )
            ]
        )

    rows.append(
        [
            InlineKeyboardButton(text="◀️ К датам", callback_data="adm:sub"),
            InlineKeyboardButton(text="🛠 Меню", callback_data="adm:menu"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_sub_slot_action_keyboard(
    target_date: date, lesson_number: int, has_sub_for_slot: bool
) -> InlineKeyboardMarkup:
    iso = target_date.isoformat()
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text="🗑 Снять урок",
                callback_data=f"adm:sub:cancel:{iso}:{lesson_number}",
            )
        ]
    ]
    if has_sub_for_slot:
        rows.append(
            [
                InlineKeyboardButton(
                    text="↩️ Вернуть базовый урок",
                    callback_data=f"adm:sub:reset_slot:{iso}:{lesson_number}",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="❌ Отмена", callback_data=f"adm:sub:d:{iso}"
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_extra_day_keyboard(
    target_date: date, extras: list[ExtraLessonRecord]
) -> InlineKeyboardMarkup:
    iso = target_date.isoformat()
    rows: list[list[InlineKeyboardButton]] = []

    for extra in extras:
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🗑 Удалить {extra.lesson_number}. {extra.subject} ({extra.start_time})",
                    callback_data=f"adm:ext:del:{extra.id}",
                )
            ]
        )

    rows.append(
        [
            InlineKeyboardButton(
                text="➕ Добавить доп. урок", callback_data=f"adm:ext:add:{iso}"
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text="◀️ К датам", callback_data="adm:ext"),
            InlineKeyboardButton(text="🛠 Меню", callback_data="adm:menu"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_extra_position_keyboard(
    target_date: date, default_pos: int
) -> InlineKeyboardMarkup:
    iso = target_date.isoformat()
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"✅ {default_pos}-й урок (по умолчанию)",
                callback_data=f"adm:ext:pos:{default_pos}",
            )
        ]
    ]
    choices = [n for n in range(1, 10) if n != default_pos]
    row: list[InlineKeyboardButton] = []
    for n in choices:
        row.append(
            InlineKeyboardButton(text=f"{n}-й", callback_data=f"adm:ext:pos:{n}")
        )
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    rows.append(
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"adm:ext:d:{iso}")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_cancel_to_callback(callback_data: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data=callback_data)]
        ]
    )


def build_admin_day_off_action_keyboard(
    target_date: date, is_currently_day_off: bool
) -> InlineKeyboardMarkup:
    iso = target_date.isoformat()
    rows: list[list[InlineKeyboardButton]] = []
    if is_currently_day_off:
        rows.append(
            [
                InlineKeyboardButton(
                    text="🏫 Вернуть учебный день",
                    callback_data=f"adm:off:unset:{iso}",
                )
            ]
        )
    else:
        rows.append(
            [
                InlineKeyboardButton(
                    text="✅ Сделать выходным без комментария",
                    callback_data=f"adm:off:set_empty:{iso}",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(text="◀️ К датам", callback_data="adm:off"),
            InlineKeyboardButton(text="🛠 Меню", callback_data="adm:menu"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_base_weekdays_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=WEEKDAY_NAMES[idx], callback_data=f"adm:base:w:{idx}"
            )
        ]
        for idx in range(5)
    ]
    rows.append([InlineKeyboardButton(text="◀️ В админку", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_base_day_keyboard(
    weekday: int, lesson_numbers: list[int]
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for num in lesson_numbers:
        row.append(
            InlineKeyboardButton(
                text=f"✏️ {num}", callback_data=f"adm:base:e:{weekday}:{num}"
            )
        )
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    actions: list[InlineKeyboardButton] = []
    if len(lesson_numbers) < 7:
        actions.append(
            InlineKeyboardButton(
                text="➕ Добавить в конец", callback_data=f"adm:base:add:{weekday}"
            )
        )
    if lesson_numbers:
        actions.append(
            InlineKeyboardButton(
                text="🗑 Удалить последний", callback_data=f"adm:base:del_last:{weekday}"
            )
        )
    if actions:
        rows.append(actions)

    rows.append(
        [
            InlineKeyboardButton(text="◀️ К дням", callback_data="adm:base"),
            InlineKeyboardButton(text="🛠 Меню", callback_data="adm:menu"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_broadcast_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Отправить всем", callback_data="adm:bcast:send"
                ),
                InlineKeyboardButton(
                    text="❌ Отмена", callback_data="adm:bcast:cancel"
                ),
            ]
        ]
    )


def build_admin_broadcast_sent_keyboard(broadcast_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🗑 Удалить это объявление сейчас",
                    callback_data=f"adm:bcast:del:{broadcast_id}",
                )
            ],
            [InlineKeyboardButton(text="◀️ В админку", callback_data="adm:menu")],
        ]
    )


def build_admin_broadcasts_list_keyboard(
    broadcasts: list[ActiveBroadcastRecord],
    legacy_count: int = 0,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for idx, item in enumerate(broadcasts, start=1):
        snippet = item.preview_text[:24] + ("…" if len(item.preview_text) > 24 else "")
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🗑 #{idx} · {snippet} ({item.remaining_count})",
                    callback_data=f"adm:bcast:del:{item.id}",
                )
            ]
        )
    if legacy_count > 0:
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🗑 Старая рассылка ({legacy_count} сообщ.)",
                    callback_data="adm:bcast:del_legacy",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(text="📢 Новая рассылка", callback_data="adm:bcast"),
            InlineKeyboardButton(text="◀️ В админку", callback_data="adm:menu"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_broadcast_delete_confirm_keyboard(
    confirm_callback: str,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, удалить у всех", callback_data=confirm_callback
                ),
                InlineKeyboardButton(
                    text="❌ Назад", callback_data="adm:bcast:list"
                ),
            ]
        ]
    )


def build_admin_broadcast_deleted_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🗑 К списку объявлений", callback_data="adm:bcast:list"
                ),
                InlineKeyboardButton(text="◀️ В админку", callback_data="adm:menu"),
            ]
        ]
    )


def build_admin_back_to_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="◀️ В админку", callback_data="adm:menu")]
        ]
    )
