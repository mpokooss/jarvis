import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from langchain_core.tools import tool
from typing import Optional
from automation.telegram_bot import send_telegram_message
from brain.planner_db import (
    add_task_record,
    clear_task_apple_uid,
    delete_task_record,
    get_task_by_id,
    init_db,
    list_task_records,
    update_task_status,
)
from brain.time_utils import now_local, to_local_naive
from tools.apple_calendar import (
    delete_task_from_apple,
    is_apple_calendar_configured,
    sync_single_task_to_apple,
)

init_db()
logger = logging.getLogger(__name__)

VALID_CATEGORIES = {"todo", "reminder", "assignment", "exercise", "event"}


def format_countdown(due_at: str) -> str:
    if not due_at:
        return "Χωρίς προθεσμία"
    try:
        due_dt = datetime.strptime(due_at, "%Y-%m-%d %H:%M")
    except ValueError:
        return due_at

    delta = due_dt - now_local()
    total_minutes = int(delta.total_seconds() // 60)

    if total_minutes < 0:
        return f"ΕΛΗΞΕ ({due_at})"
    if total_minutes == 0:
        return "ΤΩΡΑ"

    days, rem_min = divmod(total_minutes, 60 * 24)
    hours, minutes = divmod(rem_min, 60)

    parts = []
    if days:
        parts.append(f"{days}μ")
    if hours:
        parts.append(f"{hours}ω")
    if minutes and not days:
        parts.append(f"{minutes}λ")
    return f"σε {' '.join(parts)} ({due_at})"


def _parse_ics_exact_datetime(raw_value: str) -> Optional[datetime]:
    val = raw_value.strip()
    try:
        if val.endswith("Z") and "T" in val:
            dt = datetime.strptime(val, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            return to_local_naive(dt)
        if "T" in val and len(val) >= 15:
            return datetime.strptime(val[:15], "%Y%m%dT%H%M%S")
        if len(val) == 8 and val.isdigit():
            return datetime.strptime(val, "%Y%m%d").replace(hour=23, minute=59)
    except ValueError:
        pass
    return None


def _parse_ics_datetime(raw_value: str) -> str:
    dt = _parse_ics_exact_datetime(raw_value)
    return dt.strftime("%Y-%m-%d %H:%M") if dt else ""


def import_ics_content(raw_text: str, source_name: str = "eClass iCal") -> dict:
    """Εισάγει συμβάντα από κείμενο .ics στη βάση χωρίς διπλότυπα και χωρίς ψεύτικες ημερομηνίες eClass."""
    unfolded = re.sub(r"\r?\n[ \t]", "", raw_text)
    events = re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", unfolded, flags=re.DOTALL)

    if not events:
        return {
            "imported": 0,
            "skipped_dup": 0,
            "skipped_old": 0,
            "skipped_no_deadline": 0,
            "new_items": [],
            "message": f"No calendar events found inside '{source_name}'.",
        }

    imported = 0
    skipped_old = 0
    skipped_dup = 0
    skipped_no_deadline = 0
    new_items = []
    fetch_now = now_local()
    cutoff = fetch_now - timedelta(hours=12)

    for block in events:
        # Αφαίρεση εσωτερικών VALARM blocks ώστε να μην υπερισχύουν τα πεδία τους
        clean_block = re.sub(
            r"BEGIN:VALARM.*?END:VALARM", "", block, flags=re.DOTALL
        )
        fields = {}
        for line in clean_block.splitlines():
            if ":" not in line:
                continue
            key_part, val = line.split(":", 1)
            key = key_part.split(";", 1)[0].strip().upper()
            fields[key] = val.strip()

        summary = _unescape_ics(fields.get("SUMMARY", ""))
        if not summary:
            continue

        raw_dt = _parse_ics_exact_datetime(
            fields.get("DTSTART", "")
        ) or _parse_ics_exact_datetime(fields.get("DTEND", ""))

        if raw_dt is None:
            skipped_no_deadline += 1
            continue

        # Bug του Open eClass: εργασίες χωρίς προθεσμία παίρνουν DTSTART = τρέχον δευτερόλεπτο
        if abs((raw_dt - fetch_now).total_seconds()) <= 120:
            skipped_no_deadline += 1
            continue

        if raw_dt < cutoff:
            skipped_old += 1
            continue

        due_at = raw_dt.strftime("%Y-%m-%d %H:%M")
        description = _unescape_ics(fields.get("DESCRIPTION", ""))
        norm_summary = re.sub(r"\s+", " ", summary).strip().lower()
        uid = fields.get("UID") or f"ics:{norm_summary}|{due_at}"

        lower_text = f"{summary} {description}".lower()
        if any(w in lower_text for w in ("εργασ", "assignment", "παράδοσ", "παραδοσ")):
            category = "assignment"
        elif any(w in lower_text for w in ("άσκησ", "ασκησ", "exercise", "quiz", "τεστ")):
            category = "exercise"
        else:
            category = "event"

        task_id, is_new = add_task_record(
            title=summary,
            category=category,
            due_at=due_at,
            notes=description[:400],
            external_uid=f"eclass_ics:{uid}",
        )
        if is_new:
            imported += 1
            new_items.append(
                {
                    "id": task_id,
                    "title": summary,
                    "category": category,
                    "due_at": due_at,
                }
            )
        else:
            skipped_dup += 1

    return {
        "imported": imported,
        "skipped_dup": skipped_dup,
        "skipped_old": skipped_old,
        "skipped_no_deadline": skipped_no_deadline,
        "new_items": new_items,
        "message": (
            f"Imported {imported} upcoming item(s) from '{source_name}' "
            f"(skipped {skipped_dup} duplicates, {skipped_old} past, {skipped_no_deadline} without real deadline)."
        ),
    }


def _unescape_ics(text: str) -> str:
    return (
        text.replace("\\n", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
        .strip()
    )


def format_tasks_summary(
    status: str = "pending", category: str = "all", days_ahead: int = 0
) -> str:
    """Επιστρέφει έτοιμη μορφοποιημένη λίστα tasks (χρησιμοποιείται από LLM tool και Telegram /tasks)."""
    tasks = list_task_records(
        status=status.strip().lower(),
        category=category.strip().lower(),
    )

    if days_ahead and int(days_ahead) > 0:
        cutoff = now_local() + timedelta(days=int(days_ahead))
        filtered = []
        for t in tasks:
            if not t["due_at"]:
                continue
            try:
                dt = datetime.strptime(t["due_at"], "%Y-%m-%d %H:%M")
                if dt <= cutoff:
                    filtered.append(t)
            except ValueError:
                pass
        tasks = filtered

    if not tasks:
        return "No matching tasks or deadlines found."

    lines = []
    for t in tasks:
        course_part = f" ({t['course']})" if t["course"] else ""
        countdown = format_countdown(t["due_at"])
        lines.append(
            f"#{t['id']} [{t['category']}/{t['status']}] {t['title']}{course_part} — {countdown}"
        )
    return "\n".join(lines)


@tool
def add_task(
    title: str,
    category: str = "todo",
    due_at: str = "",
    course: str = "",
    notes: str = "",
) -> str:
    """
    Adds a new to-do item, reminder, assignment, exercise, or event to the user's planner.
    - title: short clear title.
    - category: one of 'todo', 'reminder', 'assignment', 'exercise', 'event'.
    - due_at: optional deadline or reminder datetime strictly formatted as 'YYYY-MM-DD HH:MM' (24-hour format).
    - course: optional university course name.
    - notes: optional extra details.
    """
    cleaned_title = title.strip()
    if not cleaned_title:
        return "Please provide a title for the task."

    cat = category.strip().lower()
    if cat not in VALID_CATEGORIES:
        cat = "todo"

    cleaned_due = due_at.strip()
    if cleaned_due:
        try:
            datetime.strptime(cleaned_due, "%Y-%m-%d %H:%M")
        except ValueError:
            return "Invalid due_at format. Please use 'YYYY-MM-DD HH:MM' (e.g., '2026-12-05 23:00')."

    task_id, _ = add_task_record(
        title=cleaned_title,
        category=cat,
        due_at=cleaned_due,
        course=course,
        notes=notes,
    )

    apple_note = ""
    if cleaned_due and is_apple_calendar_configured():
        try:
            if sync_single_task_to_apple(task_id):
                apple_note = " (Synced to Apple Calendar)"
                send_telegram_message(
                    f"📅 Προστέθηκε στο Apple Calendar:\n• {cleaned_title} — μέχρι {cleaned_due}"
                )
        except Exception as e:
            logger.warning("Apple Calendar sync warning on add_task #%s: %s", task_id, e)

    countdown = format_countdown(cleaned_due)
    return f"Saved #{task_id} [{cat}]: '{cleaned_title}' | {countdown}.{apple_note}"


@tool
def list_tasks(status: str = "pending", category: str = "all", days_ahead: int = 0) -> str:
    """
    Lists items from the user's planner (to-dos, reminders, assignments, exercises, events) with countdowns.
    - status: 'pending', 'done', or 'all' (default 'pending').
    - category: 'all', 'todo', 'reminder', 'assignment', 'exercise', or 'event'.
    - days_ahead: if > 0, returns only tasks due within the next N days.
    """
    return format_tasks_summary(status=status, category=category, days_ahead=days_ahead)


@tool
def complete_task(task_id: int) -> str:
    """Marks a task, assignment, exercise, or reminder as completed by its numeric ID (and removes its iPhone alarm)."""
    task = get_task_by_id(int(task_id))
    ok = update_task_status(int(task_id), "done")
    if not ok:
        return f"Task #{task_id} was not found."

    if task and task.get("apple_event_uid"):
        if delete_task_from_apple(task["apple_event_uid"]):
            clear_task_apple_uid(int(task_id))

    return f"Task #{task_id} has been marked as completed."


@tool
def delete_task(task_id: int) -> str:
    """Permanently deletes a task or reminder by its numeric ID (and removes it from Apple Calendar)."""
    task = get_task_by_id(int(task_id))
    ok = delete_task_record(int(task_id))
    if not ok:
        return f"Task #{task_id} was not found."

    if task and task.get("apple_event_uid"):
        delete_task_from_apple(task["apple_event_uid"])

    return f"Task #{task_id} has been deleted."



@tool
def import_eclass_ics(file_path: str = "") -> str:
    """
    Imports assignments, exercises, and deadlines from a local eClass exported .ics file.
    If file_path is empty, automatically finds the newest .ics file in the user's Downloads folder.
    """
    if file_path.strip():
        ics_path = Path(file_path.strip().strip('"'))
    else:
        downloads = Path.home() / "Downloads"
        ics_files = sorted(
            downloads.glob("*.ics"), key=lambda p: p.stat().st_mtime, reverse=True
        )
        if not ics_files:
            return "No .ics file found in your Downloads folder. Export your calendar from eClass first."
        ics_path = ics_files[0]

    if not ics_path.exists():
        return f"File not found: {ics_path}"

    try:
        raw_text = ics_path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return f"Could not read .ics file: {str(e)}"

    result = import_ics_content(raw_text, source_name=ics_path.name)
    return result["message"]
