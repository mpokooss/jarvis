import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from brain.time_utils import now_local

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "jarvis_planner.db"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def init_db() -> None:
    with _connect() as conn:
        # WAL mode για σταθερή ταυτόχρονη πρόσβαση από GUI, Scheduler και Telegram
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'todo',
                course TEXT DEFAULT '',
                due_at TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                notified_24h INTEGER NOT NULL DEFAULT 0,
                notified_3h INTEGER NOT NULL DEFAULT 0,
                notified_due INTEGER NOT NULL DEFAULT 0,
                external_uid TEXT UNIQUE,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS eclass_updates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uid TEXT UNIQUE NOT NULL,
                kind TEXT NOT NULL DEFAULT 'announcement',
                course TEXT DEFAULT '',
                subject TEXT NOT NULL,
                body TEXT DEFAULT '',
                url TEXT DEFAULT '',
                received_at TEXT NOT NULL,
                notified INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sync_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )

        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()
        }
        if "apple_event_uid" not in columns:
            conn.execute(
                "ALTER TABLE tasks ADD COLUMN apple_event_uid TEXT NOT NULL DEFAULT ''"
            )


def add_task_record(
    title: str,
    category: str = "todo",
    due_at: str = "",
    course: str = "",
    notes: str = "",
    external_uid: Optional[str] = None,
) -> tuple[int, bool]:
    """Προσθέτει task. Επιστρέφει (task_id, is_new)."""
    now = now_local()
    notified_24h = 0
    notified_3h = 0
    notified_due = 0

    if due_at:
        try:
            due_dt = datetime.strptime(due_at, "%Y-%m-%d %H:%M")
            remaining = due_dt - now
            # Για σύντομα προσωπικά reminders (< 4 ώρες), ειδοποιεί μόνο στην ακριβή ώρα τους
            if category == "reminder" and remaining <= timedelta(hours=4):
                notified_24h = 1
                notified_3h = 1
            elif remaining <= timedelta(0):
                notified_24h = 1
                notified_3h = 1
                notified_due = 1
        except ValueError:
            pass

    with _connect() as conn:
        if external_uid:
            existing = conn.execute(
                "SELECT id FROM tasks WHERE external_uid = ?", (external_uid,)
            ).fetchone()
            if existing:
                return existing["id"], False

        cur = conn.execute(
            """
            INSERT INTO tasks (
                title, category, course, due_at, notes, status,
                notified_24h, notified_3h, notified_due, external_uid, created_at
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
            """,
            (
                title.strip(),
                category.strip().lower(),
                course.strip(),
                due_at.strip(),
                notes.strip(),
                notified_24h,
                notified_3h,
                notified_due,
                external_uid,
                now.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        return int(cur.lastrowid or 0), True


def list_task_records(status: str = "pending", category: str = "all") -> list[dict]:
    query = "SELECT * FROM tasks WHERE 1=1"
    params = []

    if status and status != "all":
        query += " AND status = ?"
        params.append(status)
    if category and category != "all":
        query += " AND category = ?"
        params.append(category)

    query += " ORDER BY CASE WHEN due_at = '' THEN 1 ELSE 0 END, due_at ASC, id ASC"

    with _connect() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]


def update_task_status(task_id: int, status: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = ? WHERE id = ?", (status, int(task_id))
        )
        return cur.rowcount > 0


def delete_task_record(task_id: int) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM tasks WHERE id = ?", (int(task_id),))
        return cur.rowcount > 0


def mark_task_notified(task_id: int, flag: str) -> None:
    if flag not in {"notified_24h", "notified_3h", "notified_due"}:
        return
    with _connect() as conn:
        conn.execute(f"UPDATE tasks SET {flag} = 1 WHERE id = ?", (int(task_id),))


def has_any_eclass_updates() -> bool:
    with _connect() as conn:
        row = conn.execute("SELECT 1 FROM eclass_updates LIMIT 1").fetchone()
        return row is not None


def count_eclass_updates() -> int:
    with _connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM eclass_updates").fetchone()
        return int(row["cnt"]) if row else 0


def save_eclass_update(
    uid: str,
    kind: str,
    course: str,
    subject: str,
    body: str,
    url: str,
    received_at: str,
    notified: int = 0,
) -> bool:
    """Αποθηκεύει νέα ανακοίνωση/μήνυμα. Επιστρέφει True μόνο αν δεν υπήρχε ήδη."""
    with _connect() as conn:
        try:
            conn.execute(
                """
                INSERT INTO eclass_updates (
                    uid, kind, course, subject, body, url, received_at, notified
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (uid, kind, course, subject, body, url, received_at, notified),
            )
            return True
        except sqlite3.IntegrityError:
            return False


def get_eclass_updates_records(kind: str = "all", limit: int = 10) -> list[dict]:
    query = "SELECT * FROM eclass_updates WHERE 1=1"
    params = []
    if kind and kind != "all":
        query += " AND kind = ?"
        params.append(kind)
    query += " ORDER BY received_at DESC, id DESC LIMIT ?"
    params.append(int(limit))

    with _connect() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]


def get_eclass_update_by_id(update_id: int) -> Optional[dict]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM eclass_updates WHERE id = ?", (int(update_id),)
        ).fetchone()
        return dict(row) if row else None


def get_sync_state(key: str) -> str:
    with _connect() as conn:
        row = conn.execute(
            "SELECT value FROM sync_state WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else ""


def set_sync_state(key: str, value: str) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO sync_state (key, value)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def get_task_by_id(task_id: int) -> Optional[dict]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM tasks WHERE id = ?", (int(task_id),)
        ).fetchone()
        return dict(row) if row else None


def get_unsynced_apple_tasks() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM tasks
            WHERE status = 'pending'
              AND due_at != ''
              AND (apple_event_uid IS NULL OR apple_event_uid = '')
            ORDER BY due_at ASC
            """
        ).fetchall()
        return [dict(row) for row in rows]


def set_task_apple_uid(task_id: int, apple_uid: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE tasks SET apple_event_uid = ? WHERE id = ?",
            (apple_uid, int(task_id)),
        )


def clear_task_apple_uid(task_id: int) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE tasks SET apple_event_uid = '' WHERE id = ?",
            (int(task_id),),
        )
