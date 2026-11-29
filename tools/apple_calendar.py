import os
from datetime import datetime, timedelta, timezone
from typing import Optional

import caldav
from caldav.lib import error as caldav_error
from dotenv import load_dotenv
from langchain_core.tools import tool

from brain.planner_db import (
    get_task_by_id,
    get_unsynced_apple_tasks,
    init_db,
    set_task_apple_uid,
)

load_dotenv()
init_db()

ICLOUD_CALDAV_URL = "https://caldav.icloud.com/"

CATEGORY_LABELS = {
    "assignment": "Εργασία",
    "exercise": "Άσκηση",
    "reminder": "Υπενθύμιση",
    "todo": "To-Do",
    "event": "Γεγονός",
}


class AppleCalendarAuthError(RuntimeError):
    """Σηματοδοτεί σφάλμα authentication στο iCloud για το circuit breaker."""


def is_apple_calendar_configured() -> bool:
    return bool(os.getenv("ICLOUD_EMAIL") and os.getenv("ICLOUD_APP_PASSWORD"))


def _escape_ics_text(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _get_target_calendar() -> caldav.Calendar:
    username = os.getenv("ICLOUD_EMAIL", "").strip()
    password = os.getenv("ICLOUD_APP_PASSWORD", "").strip()
    cal_name = os.getenv("ICLOUD_CALENDAR_NAME", "Jarvis").strip() or "Jarvis"

    if not username or not password:
        raise AppleCalendarAuthError("Missing ICLOUD_EMAIL or ICLOUD_APP_PASSWORD in .env.")

    try:
        client = caldav.DAVClient(
            url=ICLOUD_CALDAV_URL,
            username=username,
            password=password,
            timeout=20,
        )
        principal = client.principal()
        calendars = principal.calendars()
    except caldav_error.AuthorizationError as e:
        raise AppleCalendarAuthError(f"iCloud authorization failed: {e}") from e

    vevent_calendars = []
    for cal in calendars:
        try:
            supported = cal.get_supported_components()
            if supported and "VEVENT" not in supported:
                continue
        except Exception:
            pass
        vevent_calendars.append(cal)

        if (cal.name or "").strip().lower() == cal_name.lower():
            return cal

    # Δημιουργία ξεχωριστού ημερολογίου "Jarvis" αν δεν υπάρχει ήδη
    try:
        return principal.make_calendar(name=cal_name, supported_calendar_component_set=["VEVENT"])
    except Exception:
        if vevent_calendars:
            return vevent_calendars[0]
        raise RuntimeError("No usable iCloud calendar found and could not create a new one.")


def _build_vevent_ics(task: dict, uid: str) -> str:
    local_due = datetime.strptime(task["due_at"], "%Y-%m-%d %H:%M")
    now_local = datetime.now()

    start_utc = local_due.astimezone(timezone.utc)
    end_utc = (local_due + timedelta(minutes=30)).astimezone(timezone.utc)
    stamp_utc = datetime.now(timezone.utc)

    label = CATEGORY_LABELS.get(task.get("category", "todo"), "Task")
    course = f" ({task['course']})" if task.get("course") else ""
    summary = f"[{label}] {task['title']}{course}"

    desc_parts = [f"Κατηγορία: {label}"]
    if task.get("course"):
        desc_parts.append(f"Μάθημα: {task['course']}")
    if task.get("notes"):
        desc_parts.append(task["notes"])
    description = "\n".join(desc_parts)

    # Επιλογή alarms: για σύντομα reminders (<4 ώρες) μόνο στην ώρα τους,
    # για όλα τα υπόλοιπα 1 μέρα πριν + 3 ώρες πριν (και στην ώρα τους)
    remaining = local_due - now_local
    if task.get("category") == "reminder" and remaining <= timedelta(hours=4):
        triggers = ["PT0S"]
    else:
        triggers = ["-P1D", "-PT3H"]

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//J.A.R.V.I.S.//Personal Assistant//EL",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{stamp_utc.strftime('%Y%m%dT%H%M%SZ')}",
        f"DTSTART:{start_utc.strftime('%Y%m%dT%H%M%SZ')}",
        f"DTEND:{end_utc.strftime('%Y%m%dT%H%M%SZ')}",
        f"SUMMARY:{_escape_ics_text(summary)}",
        f"DESCRIPTION:{_escape_ics_text(description)}",
    ]

    for trigger in triggers:
        lines.extend(
            [
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_escape_ics_text(summary)}",
                f"TRIGGER:{trigger}",
                "END:VALARM",
            ]
        )

    lines.extend(["END:VEVENT", "END:VCALENDAR"])
    return "\r\n".join(lines) + "\r\n"


def sync_single_task_to_apple(task_id: int, calendar: Optional[caldav.Calendar] = None) -> bool:
    """Ανεβάζει ένα συγκεκριμένο task στο Apple Calendar. Επιστρέφει True αν ανέβηκε."""
    if not is_apple_calendar_configured():
        return False

    task = get_task_by_id(task_id)
    if not task or not task.get("due_at") or task.get("apple_event_uid"):
        return False

    try:
        due_dt = datetime.strptime(task["due_at"], "%Y-%m-%d %H:%M")
    except ValueError:
        return False

    # Δεν ανεβάζουμε ήδη ληγμένα tasks
    if due_dt < datetime.now() - timedelta(minutes=5):
        return False

    cal = calendar or _get_target_calendar()
    uid = f"jarvis-task-{task['id']}@jarvis.local"
    ics_payload = _build_vevent_ics(task, uid)
    cal.save_event(ics_payload)
    set_task_apple_uid(task["id"], uid)
    return True


def sync_pending_tasks_to_apple() -> int:
    """Συγχρονίζει όλα τα pending tasks με προθεσμία που δεν έχουν ανέβει ακόμα στο iCloud."""
    if not is_apple_calendar_configured():
        return 0

    unsynced = get_unsynced_apple_tasks()
    if not unsynced:
        return 0

    now = datetime.now()
    future_tasks = []
    for t in unsynced:
        try:
            if datetime.strptime(t["due_at"], "%Y-%m-%d %H:%M") >= now - timedelta(minutes=5):
                future_tasks.append(t)
        except ValueError:
            continue

    if not future_tasks:
        return 0

    cal = _get_target_calendar()
    synced_count = 0
    for t in future_tasks:
        if sync_single_task_to_apple(t["id"], calendar=cal):
            synced_count += 1

    return synced_count


def delete_task_from_apple(apple_uid: str) -> bool:
    """Διαγράφει ένα event από το Apple Calendar με βάση το UID του."""
    if not apple_uid or not is_apple_calendar_configured():
        return False
    try:
        cal = _get_target_calendar()
        event = cal.event_by_uid(apple_uid)
        event.delete()
        return True
    except Exception as e:
        print(f"[Apple Calendar Delete Warning]: {e}")
        return False


@tool
def sync_apple_calendar() -> str:
    """
    Syncs all pending assignments, exercises, reminders, and deadlines to the user's
    Apple Calendar (iCloud) with automatic 1-day and 3-hour notifications for iPhone.
    """
    if not is_apple_calendar_configured():
        return "Apple Calendar is not configured. Add ICLOUD_EMAIL and ICLOUD_APP_PASSWORD to .env."

    try:
        count = sync_pending_tasks_to_apple()
        if count == 0:
            return "Apple Calendar is already up to date, Sir."
        return f"Synced {count} upcoming item(s) to your Apple Calendar (Jarvis), Sir."
    except AppleCalendarAuthError as e:
        return f"Apple Calendar authentication failed: {str(e)}"
    except Exception as e:
        return f"Error syncing with Apple Calendar: {str(e)}"