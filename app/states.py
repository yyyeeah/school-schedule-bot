from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class AdminStates(StatesGroup):
    waiting_sub_subject = State()
    waiting_extra_subject = State()
    waiting_extra_position = State()
    waiting_extra_time = State()
    waiting_day_off_reason = State()
    waiting_base_subject = State()
    waiting_base_add_subject = State()
    waiting_broadcast_text = State()
    waiting_broadcast_confirm = State()
