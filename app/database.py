from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import aiosqlite

@dataclass(frozen=True, slots=True)
class BellSlot:
    lesson_number: int
    start_time: str
    end_time: str
    break_minutes: int


@dataclass(frozen=True, slots=True)
class SubstitutionRecord:
    lesson_number: int
    new_subject: str | None
    is_cancelled: bool


@dataclass(frozen=True, slots=True)
class ExtraLessonRecord:
    id: int
    target_date: str
    lesson_number: int
    subject: str
    start_time: str
    end_time: str


@dataclass(frozen=True, slots=True)
class UserRecord:
    user_id: int
    username: str | None
    full_name: str | None
    active_message_id: int | None
    current_view: str
    last_content_hash: str | None


@dataclass(frozen=True, slots=True)
class ScheduledDeletionRecord:
    id: int
    broadcast_id: int | None
    chat_id: int
    message_id: int
    delete_at: int


@dataclass(frozen=True, slots=True)
class ActiveBroadcastRecord:
    id: int
    preview_text: str
    created_at: int
    delete_at: int
    remaining_count: int


class Database:
    """Async SQLite repository for schedule, users, and scheduled deletions."""

    def __init__(
        self,
        db_path: Path,
        default_bells: tuple[tuple[int, str, str, int], ...] = (),
        default_base_schedule: dict[int, tuple[tuple[int, str], ...]] | None = None,
    ) -> None:
        self._db_path = db_path
        self._default_bells = default_bells
        self._default_base_schedule = default_base_schedule or {}
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database connection is not initialized")
        return self._conn

    async def init(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._create_tables()
        await self._seed_initial_data()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _create_tables(self) -> None:
        await self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bell_schedule (
                lesson_number INTEGER PRIMARY KEY,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                break_minutes INTEGER NOT NULL DEFAULT 15
            );

            CREATE TABLE IF NOT EXISTS base_schedule (
                weekday INTEGER NOT NULL,
                lesson_number INTEGER NOT NULL,
                subject TEXT NOT NULL,
                PRIMARY KEY (weekday, lesson_number)
            );

            CREATE TABLE IF NOT EXISTS substitutions (
                target_date TEXT NOT NULL,
                lesson_number INTEGER NOT NULL,
                new_subject TEXT,
                is_cancelled INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (target_date, lesson_number)
            );

            CREATE TABLE IF NOT EXISTS extra_lessons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_date TEXT NOT NULL,
                lesson_number INTEGER NOT NULL,
                subject TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS day_offs (
                target_date TEXT PRIMARY KEY,
                reason TEXT
            );

            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                active_message_id INTEGER,
                current_view TEXT NOT NULL DEFAULT 'home',
                last_content_hash TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS broadcasts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                preview_text TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                delete_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS scheduled_deletions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                broadcast_id INTEGER,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                delete_at INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_extra_lessons_date
                ON extra_lessons (target_date);

            CREATE INDEX IF NOT EXISTS idx_scheduled_deletions_due
                ON scheduled_deletions (delete_at);
            """
        )
        col_cur = await self.conn.execute("PRAGMA table_info(scheduled_deletions)")
        columns = {row["name"] for row in await col_cur.fetchall()}
        if "broadcast_id" not in columns:
            await self.conn.execute(
                "ALTER TABLE scheduled_deletions ADD COLUMN broadcast_id INTEGER"
            )
        await self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_scheduled_deletions_broadcast
                ON scheduled_deletions (broadcast_id)
            """
        )
        await self.conn.commit()

    async def _seed_initial_data(self) -> None:
        cursor = await self.conn.execute(
            "SELECT value FROM settings WHERE key = 'seeded_v1'"
        )
        already_seeded = await cursor.fetchone()
        if already_seeded is not None:
            return

        await self.conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES ('swimming_offset', '0')"
        )

        if self._default_bells:
            await self.conn.executemany(
                """
                INSERT OR IGNORE INTO bell_schedule (lesson_number, start_time, end_time, break_minutes)
                VALUES (?, ?, ?, ?)
                """,
                self._default_bells,
            )

        base_rows: list[tuple[int, int, str]] = []
        for weekday, lessons in self._default_base_schedule.items():
            for lesson_number, subject in lessons:
                base_rows.append((weekday, lesson_number, subject))

        if base_rows:
            await self.conn.executemany(
                """
                INSERT OR IGNORE INTO base_schedule (weekday, lesson_number, subject)
                VALUES (?, ?, ?)
                """,
                base_rows,
            )

        await self.conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('seeded_v1', '1')"
        )
        await self.conn.commit()

    # ---- Settings ----

    async def get_swimming_offset(self) -> int:
        cursor = await self.conn.execute(
            "SELECT value FROM settings WHERE key = 'swimming_offset'"
        )
        row = await cursor.fetchone()
        if row is None:
            return 0
        try:
            return int(row["value"]) % 2
        except ValueError:
            return 0

    async def toggle_swimming_offset(self) -> int:
        current = await self.get_swimming_offset()
        new_value = 1 - current
        await self.conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('swimming_offset', ?)",
            (str(new_value),),
        )
        await self.conn.commit()
        return new_value

    # ---- Bells & Base Schedule ----

    async def get_bell_schedule(self) -> dict[int, BellSlot]:
        cursor = await self.conn.execute(
            """
            SELECT lesson_number, start_time, end_time, break_minutes
            FROM bell_schedule
            ORDER BY lesson_number
            """
        )
        rows = await cursor.fetchall()
        return {
            row["lesson_number"]: BellSlot(
                lesson_number=row["lesson_number"],
                start_time=row["start_time"],
                end_time=row["end_time"],
                break_minutes=row["break_minutes"],
            )
            for row in rows
        }

    async def get_base_day(self, weekday: int) -> dict[int, str]:
        cursor = await self.conn.execute(
            """
            SELECT lesson_number, subject
            FROM base_schedule
            WHERE weekday = ?
            ORDER BY lesson_number
            """,
            (weekday,),
        )
        rows = await cursor.fetchall()
        return {row["lesson_number"]: row["subject"] for row in rows}

    async def update_base_lesson(self, weekday: int, lesson_number: int, subject: str) -> None:
        await self.conn.execute(
            """
            INSERT OR REPLACE INTO base_schedule (weekday, lesson_number, subject)
            VALUES (?, ?, ?)
            """,
            (weekday, lesson_number, subject.strip()),
        )
        await self.conn.commit()

    async def add_base_lesson(self, weekday: int, subject: str) -> int | None:
        current = await self.get_base_day(weekday)
        next_num = (max(current.keys()) + 1) if current else 1
        if next_num > 7:
            return None
        await self.update_base_lesson(weekday, next_num, subject)
        return next_num

    async def delete_last_base_lesson(self, weekday: int) -> int | None:
        current = await self.get_base_day(weekday)
        if not current:
            return None
        last_num = max(current.keys())
        await self.conn.execute(
            "DELETE FROM base_schedule WHERE weekday = ? AND lesson_number = ?",
            (weekday, last_num),
        )
        await self.conn.commit()
        return last_num

    # ---- One-off Substitutions ----

    async def get_substitutions(self, target_date: date) -> dict[int, SubstitutionRecord]:
        cursor = await self.conn.execute(
            """
            SELECT lesson_number, new_subject, is_cancelled
            FROM substitutions
            WHERE target_date = ?
            ORDER BY lesson_number
            """,
            (target_date.isoformat(),),
        )
        rows = await cursor.fetchall()
        return {
            row["lesson_number"]: SubstitutionRecord(
                lesson_number=row["lesson_number"],
                new_subject=row["new_subject"],
                is_cancelled=bool(row["is_cancelled"]),
            )
            for row in rows
        }

    async def set_substitution(
        self,
        target_date: date,
        lesson_number: int,
        new_subject: str | None = None,
        is_cancelled: bool = False,
    ) -> None:
        await self.conn.execute(
            """
            INSERT OR REPLACE INTO substitutions
                (target_date, lesson_number, new_subject, is_cancelled)
            VALUES (?, ?, ?, ?)
            """,
            (
                target_date.isoformat(),
                lesson_number,
                new_subject.strip() if new_subject else None,
                1 if is_cancelled else 0,
            ),
        )
        await self.conn.commit()

    async def delete_substitution(self, target_date: date, lesson_number: int) -> None:
        await self.conn.execute(
            "DELETE FROM substitutions WHERE target_date = ? AND lesson_number = ?",
            (target_date.isoformat(), lesson_number),
        )
        await self.conn.commit()

    async def clear_substitutions_for_date(self, target_date: date) -> None:
        await self.conn.execute(
            "DELETE FROM substitutions WHERE target_date = ?",
            (target_date.isoformat(),),
        )
        await self.conn.commit()

    # ---- One-off Extra Lessons ----

    async def get_extra_lessons(self, target_date: date) -> list[ExtraLessonRecord]:
        cursor = await self.conn.execute(
            """
            SELECT id, target_date, lesson_number, subject, start_time, end_time
            FROM extra_lessons
            WHERE target_date = ?
            ORDER BY start_time, lesson_number, id
            """,
            (target_date.isoformat(),),
        )
        rows = await cursor.fetchall()
        return [
            ExtraLessonRecord(
                id=row["id"],
                target_date=row["target_date"],
                lesson_number=row["lesson_number"],
                subject=row["subject"],
                start_time=row["start_time"],
                end_time=row["end_time"],
            )
            for row in rows
        ]

    async def add_extra_lesson(
        self,
        target_date: date,
        lesson_number: int,
        subject: str,
        start_time: str,
        end_time: str,
    ) -> int:
        cursor = await self.conn.execute(
            """
            INSERT INTO extra_lessons
                (target_date, lesson_number, subject, start_time, end_time)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                target_date.isoformat(),
                lesson_number,
                subject.strip(),
                start_time,
                end_time,
            ),
        )
        await self.conn.commit()
        return int(cursor.lastrowid)

    async def get_extra_lesson_by_id(self, extra_id: int) -> ExtraLessonRecord | None:
        cursor = await self.conn.execute(
            """
            SELECT id, target_date, lesson_number, subject, start_time, end_time
            FROM extra_lessons
            WHERE id = ?
            """,
            (extra_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return ExtraLessonRecord(
            id=row["id"],
            target_date=row["target_date"],
            lesson_number=row["lesson_number"],
            subject=row["subject"],
            start_time=row["start_time"],
            end_time=row["end_time"],
        )

    async def delete_extra_lesson(self, extra_id: int) -> None:
        await self.conn.execute("DELETE FROM extra_lessons WHERE id = ?", (extra_id,))
        await self.conn.commit()

    # ---- One-off Day Offs ----

    async def get_day_off(self, target_date: date) -> str | None:
        """Return reason string (possibly empty) if target_date is a day off, else None."""
        cursor = await self.conn.execute(
            "SELECT reason FROM day_offs WHERE target_date = ?",
            (target_date.isoformat(),),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return row["reason"] or ""

    async def set_day_off(self, target_date: date, reason: str | None) -> None:
        cleaned = reason.strip() if reason else None
        await self.conn.execute(
            "INSERT OR REPLACE INTO day_offs (target_date, reason) VALUES (?, ?)",
            (target_date.isoformat(), cleaned),
        )
        await self.conn.commit()

    async def delete_day_off(self, target_date: date) -> None:
        await self.conn.execute(
            "DELETE FROM day_offs WHERE target_date = ?",
            (target_date.isoformat(),),
        )
        await self.conn.commit()

    async def get_date_markers(self, dates: list[date]) -> dict[str, set[str]]:
        """Return sets of ISO date strings that have substitutions, extra lessons, or day_offs."""
        if not dates:
            return {"subs": set(), "extras": set(), "day_offs": set()}

        iso_list = [d.isoformat() for d in dates]
        placeholders = ",".join("?" for _ in iso_list)

        subs_cur = await self.conn.execute(
            f"SELECT DISTINCT target_date FROM substitutions WHERE target_date IN ({placeholders})",
            iso_list,
        )
        extras_cur = await self.conn.execute(
            f"SELECT DISTINCT target_date FROM extra_lessons WHERE target_date IN ({placeholders})",
            iso_list,
        )
        offs_cur = await self.conn.execute(
            f"SELECT target_date FROM day_offs WHERE target_date IN ({placeholders})",
            iso_list,
        )

        return {
            "subs": {row["target_date"] for row in await subs_cur.fetchall()},
            "extras": {row["target_date"] for row in await extras_cur.fetchall()},
            "day_offs": {row["target_date"] for row in await offs_cur.fetchall()},
        }

    # ---- Users ----

    async def get_user(self, user_id: int) -> UserRecord | None:
        cursor = await self.conn.execute(
            """
            SELECT user_id, username, full_name, active_message_id, current_view, last_content_hash
            FROM users
            WHERE user_id = ?
            """,
            (user_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return UserRecord(
            user_id=row["user_id"],
            username=row["username"],
            full_name=row["full_name"],
            active_message_id=row["active_message_id"],
            current_view=row["current_view"],
            last_content_hash=row["last_content_hash"],
        )

    async def upsert_user_state(
        self,
        user_id: int,
        username: str | None,
        full_name: str | None,
        active_message_id: int | None,
        current_view: str,
        last_content_hash: str | None = None,
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        await self.conn.execute(
            """
            INSERT INTO users (
                user_id, username, full_name, active_message_id, current_view, last_content_hash, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                full_name = excluded.full_name,
                active_message_id = excluded.active_message_id,
                current_view = excluded.current_view,
                last_content_hash = excluded.last_content_hash,
                updated_at = excluded.updated_at
            """,
            (
                user_id,
                username,
                full_name,
                active_message_id,
                current_view,
                last_content_hash,
                now_iso,
            ),
        )
        await self.conn.commit()

    async def update_user_content_hash(self, user_id: int, content_hash: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        await self.conn.execute(
            "UPDATE users SET last_content_hash = ?, updated_at = ? WHERE user_id = ?",
            (content_hash, now_iso, user_id),
        )
        await self.conn.commit()

    async def clear_active_message(self, user_id: int) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        await self.conn.execute(
            """
            UPDATE users
            SET active_message_id = NULL, last_content_hash = NULL, updated_at = ?
            WHERE user_id = ?
            """,
            (now_iso, user_id),
        )
        await self.conn.commit()

    async def get_users_for_refresh(self, views: tuple[str, ...] | None = None) -> list[UserRecord]:
        if views is None:
            cursor = await self.conn.execute(
                """
                SELECT user_id, username, full_name, active_message_id, current_view, last_content_hash
                FROM users
                WHERE active_message_id IS NOT NULL AND current_view != 'admin'
                """
            )
        else:
            placeholders = ",".join("?" for _ in views)
            cursor = await self.conn.execute(
                f"""
                SELECT user_id, username, full_name, active_message_id, current_view, last_content_hash
                FROM users
                WHERE active_message_id IS NOT NULL
                  AND current_view != 'admin'
                  AND current_view IN ({placeholders})
                """,
                views,
            )

        rows = await cursor.fetchall()
        return [
            UserRecord(
                user_id=row["user_id"],
                username=row["username"],
                full_name=row["full_name"],
                active_message_id=row["active_message_id"],
                current_view=row["current_view"],
                last_content_hash=row["last_content_hash"],
            )
            for row in rows
        ]

    async def get_all_user_ids(self) -> list[int]:
        cursor = await self.conn.execute("SELECT user_id FROM users ORDER BY user_id")
        rows = await cursor.fetchall()
        return [int(row["user_id"]) for row in rows]

    # ---- Broadcasts & Scheduled Deletions ----

    async def create_broadcast(
        self, preview_text: str, created_at: int, delete_at: int
    ) -> int:
        cursor = await self.conn.execute(
            """
            INSERT INTO broadcasts (preview_text, created_at, delete_at)
            VALUES (?, ?, ?)
            """,
            (preview_text, created_at, delete_at),
        )
        await self.conn.commit()
        return int(cursor.lastrowid)

    async def get_broadcast_by_id(
        self, broadcast_id: int
    ) -> ActiveBroadcastRecord | None:
        cursor = await self.conn.execute(
            """
            SELECT b.id, b.preview_text, b.created_at, b.delete_at, COUNT(sd.id) AS remaining_count
            FROM broadcasts b
            LEFT JOIN scheduled_deletions sd ON sd.broadcast_id = b.id
            WHERE b.id = ?
            GROUP BY b.id
            """,
            (broadcast_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return ActiveBroadcastRecord(
            id=row["id"],
            preview_text=row["preview_text"],
            created_at=row["created_at"],
            delete_at=row["delete_at"],
            remaining_count=row["remaining_count"],
        )

    async def get_active_broadcasts(self) -> list[ActiveBroadcastRecord]:
        cursor = await self.conn.execute(
            """
            SELECT b.id, b.preview_text, b.created_at, b.delete_at, COUNT(sd.id) AS remaining_count
            FROM broadcasts b
            INNER JOIN scheduled_deletions sd ON sd.broadcast_id = b.id
            GROUP BY b.id
            HAVING remaining_count > 0
            ORDER BY b.created_at DESC, b.id DESC
            """
        )
        rows = await cursor.fetchall()
        return [
            ActiveBroadcastRecord(
                id=row["id"],
                preview_text=row["preview_text"],
                created_at=row["created_at"],
                delete_at=row["delete_at"],
                remaining_count=row["remaining_count"],
            )
            for row in rows
        ]

    async def get_legacy_deletions_count(self) -> int:
        cursor = await self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM scheduled_deletions WHERE broadcast_id IS NULL"
        )
        row = await cursor.fetchone()
        return int(row["cnt"]) if row else 0

    async def get_deletions_by_broadcast(
        self, broadcast_id: int
    ) -> list[ScheduledDeletionRecord]:
        cursor = await self.conn.execute(
            """
            SELECT id, broadcast_id, chat_id, message_id, delete_at
            FROM scheduled_deletions
            WHERE broadcast_id = ?
            ORDER BY id
            """,
            (broadcast_id,),
        )
        rows = await cursor.fetchall()
        return [
            ScheduledDeletionRecord(
                id=row["id"],
                broadcast_id=row["broadcast_id"],
                chat_id=row["chat_id"],
                message_id=row["message_id"],
                delete_at=row["delete_at"],
            )
            for row in rows
        ]

    async def get_legacy_deletions(self) -> list[ScheduledDeletionRecord]:
        cursor = await self.conn.execute(
            """
            SELECT id, broadcast_id, chat_id, message_id, delete_at
            FROM scheduled_deletions
            WHERE broadcast_id IS NULL
            ORDER BY id
            """
        )
        rows = await cursor.fetchall()
        return [
            ScheduledDeletionRecord(
                id=row["id"],
                broadcast_id=row["broadcast_id"],
                chat_id=row["chat_id"],
                message_id=row["message_id"],
                delete_at=row["delete_at"],
            )
            for row in rows
        ]

    async def delete_broadcast_records(self, broadcast_id: int) -> None:
        await self.conn.execute(
            "DELETE FROM scheduled_deletions WHERE broadcast_id = ?",
            (broadcast_id,),
        )
        await self.conn.execute(
            "DELETE FROM broadcasts WHERE id = ?",
            (broadcast_id,),
        )
        await self.conn.commit()

    async def delete_legacy_deletions(self) -> None:
        await self.conn.execute(
            "DELETE FROM scheduled_deletions WHERE broadcast_id IS NULL"
        )
        await self.conn.commit()

    async def add_scheduled_deletions(
        self, items: list[tuple[int | None, int, int, int]]
    ) -> None:
        if not items:
            return
        await self.conn.executemany(
            """
            INSERT INTO scheduled_deletions (broadcast_id, chat_id, message_id, delete_at)
            VALUES (?, ?, ?, ?)
            """,
            items,
        )
        await self.conn.commit()

    async def get_due_deletions(self, now_ts: int) -> list[ScheduledDeletionRecord]:
        cursor = await self.conn.execute(
            """
            SELECT id, broadcast_id, chat_id, message_id, delete_at
            FROM scheduled_deletions
            WHERE delete_at <= ?
            ORDER BY delete_at, id
            """,
            (now_ts,),
        )
        rows = await cursor.fetchall()
        return [
            ScheduledDeletionRecord(
                id=row["id"],
                broadcast_id=row["broadcast_id"],
                chat_id=row["chat_id"],
                message_id=row["message_id"],
                delete_at=row["delete_at"],
            )
            for row in rows
        ]

    async def delete_scheduled_deletion_ids(self, ids: list[int]) -> None:
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        await self.conn.execute(
            f"DELETE FROM scheduled_deletions WHERE id IN ({placeholders})",
            ids,
        )
        await self.conn.execute(
            """
            DELETE FROM broadcasts
            WHERE id NOT IN (
                SELECT DISTINCT broadcast_id
                FROM scheduled_deletions
                WHERE broadcast_id IS NOT NULL
            )
            """
        )
        await self.conn.commit()
