import imaplib
import logging
import sys
import threading
import time
import os
from datetime import datetime, timedelta
from typing import Callable, Optional

from automation.notifications import send_windows_notification
from automation.telegram_bot import send_telegram_message
from brain.planner_db import init_db, list_task_records, mark_task_notified, get_sync_state, set_sync_state
from brain.time_utils import now_local
from tools.apple_calendar import (
    AppleCalendarAuthError,
    is_apple_calendar_configured,
    sync_pending_tasks_to_apple,
)
from tools.eclass_calendar import (
    EclassAuthError,
    is_eclass_calendar_configured,
    sync_eclass_calendar_daily,
)
from tools.eclass_imap import is_imap_configured, sync_eclass_emails

logger = logging.getLogger(__name__)

IMAP_CHECK_INTERVAL_SECONDS = 600  # 10 λεπτά
DEADLINE_CHECK_INTERVAL_SECONDS = 60  # 1 λεπτό
MORNING_BRIEFING_HOUR = 9
MORNING_BRIEFING_STATE_KEY = "last_morning_briefing_date"

def build_morning_briefing() -> str:
    """Συγκεντρώνει καιρό, εκκρεμή tasks και τελευταίες ενημερώσεις eClass (0 tokens)."""
    from tools.eclass_imap import format_eclass_updates_summary
    from tools.planner import format_tasks_summary
    from tools.weather import get_weather

    today_str = now_local().strftime("%d/%m/%Y")
    city = os.getenv("BRIEFING_CITY", "Patras")

    try:
        weather_info = get_weather.invoke({"location": city})
    except Exception:
        weather_info = "Δεν ήταν δυνατή η λήψη καιρού."

    tasks_info = format_tasks_summary(status="pending", category="all")
    eclass_info = format_eclass_updates_summary(kind="all", limit=3)

    return (
        f"☀️ Καλημέρα Sir! Πρωινό Briefing ({today_str})\n\n"
        f"🌤️ Καιρός:\n{weather_info}\n\n"
        f"📋 Εκκρεμείς εργασίες & υπενθυμίσεις:\n{tasks_info}\n\n"
        f"🎓 Τελευταία από eClass:\n{eclass_info}"
    )

class JarvisScheduler:
    def __init__(
        self,
        on_chat_alert: Optional[Callable[[str], None]] = None,
        enable_windows_notifications: Optional[bool] = None,
    ):
        self.on_chat_alert = on_chat_alert
        if enable_windows_notifications is None:
            self.enable_windows_notifications = sys.platform == "win32"
        else:
            self.enable_windows_notifications = enable_windows_notifications

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_imap_check = 0.0
        self._imap_disabled_due_to_auth = False
        self._eclass_cal_disabled_due_to_auth = False
        self._apple_cal_disabled_due_to_auth = False

    def _check_morning_briefing(self) -> None:
        now = now_local()
        if now.hour != MORNING_BRIEFING_HOUR:
            return

        today_key = now.strftime("%Y-%m-%d")
        if get_sync_state(MORNING_BRIEFING_STATE_KEY) == today_key:
            return

        try:
            briefing_text = build_morning_briefing()
            sent = send_telegram_message(briefing_text)
            if sent:
                set_sync_state(MORNING_BRIEFING_STATE_KEY, today_key)
                logger.info("Morning briefing sent for %s.", today_key)
        except Exception as e:
            logger.warning("Scheduler morning briefing warning: %s", e)

    def start(self) -> None:
        init_db()
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _emit_alert(
        self,
        title: str,
        message: str,
        url: str = "",
        send_telegram: bool = True,
    ) -> None:
        if self.enable_windows_notifications:
            send_windows_notification(title=title, message=message, url=url)
        if send_telegram:
            send_telegram_message(f"🔔 {title}\n{message}", url=url)
        if callable(self.on_chat_alert):
            self.on_chat_alert(f"[ΕΙΔΟΠΟΙΗΣΗ] {title}: {message}")

    def _check_eclass_calendar_daily(self) -> None:
        if self._eclass_cal_disabled_due_to_auth or not is_eclass_calendar_configured():
            return

        try:
            result = sync_eclass_calendar_daily(force=False)
            if result.get("skipped_already_synced"):
                return

            new_items = result.get("new_items", [])
            if new_items:
                preview = ", ".join(it["title"] for it in new_items[:3])
                extra = f" (+{len(new_items) - 3} ακόμα)" if len(new_items) > 3 else ""
                # Αποφεύγει διπλό Telegram ping όταν το Apple Calendar θα στείλει αμέσως το αναλυτικό μήνυμα
                send_tg_here = not (
                    is_apple_calendar_configured() and not self._apple_cal_disabled_due_to_auth
                )
                self._emit_alert(
                    f"Νέες προθεσμίες eClass ({len(new_items)})",
                    f"{preview}{extra}",
                    url="https://eclass.upatras.gr/main/personal_calendar/index.php",
                    send_telegram=send_tg_here,
                )
        except EclassAuthError as e:
            self._eclass_cal_disabled_due_to_auth = True
            self._emit_alert(
                "Σφάλμα eClass Calendar Sync",
                f"Ο αυτόματος συγχρονισμός σταμάτησε για ασφάλεια ({e}).",
            )
        except Exception as e:
            logger.warning("Scheduler eClass Calendar warning: %s", e)

    def _sync_apple_calendar(self) -> None:
        if self._apple_cal_disabled_due_to_auth or not is_apple_calendar_configured():
            return
        try:
            synced_tasks = sync_pending_tasks_to_apple()
            if synced_tasks:
                logger.info("Apple Calendar auto-synced %d task(s) to iCloud.", len(synced_tasks))
                lines = [
                    f"• {t['title']} — μέχρι {t['due_at']}"
                    for t in synced_tasks[:8]
                ]
                extra = f"\n(+{len(synced_tasks) - 8} ακόμα)" if len(synced_tasks) > 8 else ""
                send_telegram_message(
                    f"📅 Προστέθηκαν στο Apple Calendar ({len(synced_tasks)}):\n"
                    + "\n".join(lines)
                    + extra
                    + "\n\n(Ειδοποιήσεις Apple Calendar: 1 μέρα & 3 ώρες πριν)",
                    url="https://eclass.upatras.gr/main/personal_calendar/index.php",
                )
        except AppleCalendarAuthError as e:
            self._apple_cal_disabled_due_to_auth = True
            self._emit_alert(
                "Σφάλμα Apple Calendar",
                f"Ο συγχρονισμός iCloud σταμάτησε ({e}). Έλεγξε το App-Specific Password στο .env.",
            )
        except Exception as e:
            logger.warning("Scheduler Apple Calendar warning: %s", e)

    def _check_deadlines(self) -> None:
        now = now_local()
        tasks = list_task_records(status="pending", category="all")

        for t in tasks:
            if not t["due_at"]:
                continue
            try:
                due_dt = datetime.strptime(t["due_at"], "%Y-%m-%d %H:%M")
            except ValueError:
                continue

            delta = due_dt - now
            course_prefix = f"[{t['course']}] " if t["course"] else ""
            label = f"{course_prefix}{t['title']}"

            if delta <= timedelta(0) and not t["notified_due"]:
                mark_task_notified(t["id"], "notified_due")
                mark_task_notified(t["id"], "notified_3h")
                mark_task_notified(t["id"], "notified_24h")
                self._emit_alert(
                    "Προθεσμία / Υπενθύμιση",
                    f"{label} (ώρα: {t['due_at']})",
                )
            elif timedelta(0) < delta <= timedelta(hours=3) and not t["notified_3h"]:
                mark_task_notified(t["id"], "notified_3h")
                mark_task_notified(t["id"], "notified_24h")
                mins = int(delta.total_seconds() // 60)
                hrs, rem = divmod(mins, 60)
                time_left = f"{hrs}ώ {rem}λ" if hrs else f"{rem} λεπτά"
                self._emit_alert(
                    "Επείγον (3 ώρες πριν)",
                    f"{label} — απομένουν {time_left} (λήξη {t['due_at']})",
                )
            elif timedelta(hours=3) < delta <= timedelta(hours=24) and not t["notified_24h"]:
                mark_task_notified(t["id"], "notified_24h")
                hrs = int(delta.total_seconds() // 3600)
                self._emit_alert(
                    "Υπενθύμιση (1 μέρα πριν)",
                    f"{label} — απομένουν ~{hrs} ώρες (λήξη {t['due_at']})",
                )

    def _check_eclass_imap(self) -> None:
        if self._imap_disabled_due_to_auth or not is_imap_configured():
            return

        now_ts = time.time()
        if now_ts - self._last_imap_check < IMAP_CHECK_INTERVAL_SECONDS:
            return
        self._last_imap_check = now_ts

        try:
            new_items = sync_eclass_emails(limit=25)
            for item in new_items:
                kind_gr = {
                    "announcement": "Νέα Ανακοίνωση eClass",
                    "message": "Νέο Μήνυμα eClass",
                    "assignment": "Εργασία / Άσκηση eClass",
                }.get(item["kind"], "Ειδοποίηση eClass")

                alert_title = f"{kind_gr}" + (f" — {item['course']}" if item["course"] else "")
                self._emit_alert(alert_title, item["subject"], url=item["url"])
        except imaplib.IMAP4.error as e:
            self._imap_disabled_due_to_auth = True
            self._emit_alert(
                "Σφάλμα σύνδεσης IMAP",
                f"Το αυτόματο eClass check σταμάτησε για ασφάλεια ({e}). Έλεγξε τα στοιχεία στο .env.",
            )
        except Exception as e:
            logger.warning("Scheduler IMAP warning: %s", e)

    def _run_loop(self) -> None:
        if self._stop_event.wait(3):
            return

        while not self._stop_event.is_set():
            try:
                self._check_eclass_calendar_daily()
                self._sync_apple_calendar()
                self._check_deadlines()
                self._check_eclass_imap()
                self._check_morning_briefing()
            except Exception as e:
                logger.exception("Scheduler loop error: %s", e)

            self._stop_event.wait(DEADLINE_CHECK_INTERVAL_SECONDS)