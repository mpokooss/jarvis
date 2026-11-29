import imaplib
import threading
import time
from datetime import datetime, timedelta
from typing import Callable, Optional

from automation.notifications import send_windows_notification
from brain.planner_db import init_db, list_task_records, mark_task_notified
from tools.eclass_imap import is_imap_configured, sync_eclass_emails
from tools.eclass_calendar import (
    EclassAuthError,
    is_eclass_calendar_configured,
    sync_eclass_calendar_daily,
)
from tools.apple_calendar import (
    AppleCalendarAuthError,
    is_apple_calendar_configured,
    sync_pending_tasks_to_apple,
)

IMAP_CHECK_INTERVAL_SECONDS = 600  # 10 λεπτά
DEADLINE_CHECK_INTERVAL_SECONDS = 60  # 1 λεπτό


class JarvisScheduler:
    def __init__(self, on_chat_alert: Optional[Callable[[str], None]] = None):
        self.on_chat_alert = on_chat_alert
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_imap_check = 0.0
        self._imap_disabled_due_to_auth = False
        self._eclass_cal_disabled_due_to_auth = False
        self._apple_cal_disabled_due_to_auth = False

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
                    self._emit_alert(
                        f"Νέες προθεσμίες eClass ({len(new_items)})",
                        f"{preview}{extra}",
                        url="https://eclass.upatras.gr/main/personal_calendar/index.php",
                    )
            except EclassAuthError as e:
                self._eclass_cal_disabled_due_to_auth = True
                self._emit_alert(
                    "Σφάλμα eClass Calendar Sync",
                    f"Ο αυτόματος συγχρονισμός σταμάτησε για ασφάλεια ({e}).",
                )
            except Exception as e:
                print(f"[Scheduler eClass Calendar Warning]: {e}")

    def _sync_apple_calendar(self) -> None:
      if self._apple_cal_disabled_due_to_auth or not is_apple_calendar_configured():
          return
      try:
          synced = sync_pending_tasks_to_apple()
          if synced > 0:
              print(f"[Apple Calendar]: Auto-synced {synced} task(s) to iCloud.")
      except AppleCalendarAuthError as e:
          self._apple_cal_disabled_due_to_auth = True
          self._emit_alert(
              "Σφάλμα Apple Calendar",
              f"Ο συγχρονισμός iCloud σταμάτησε ({e}). Έλεγξε το App-Specific Password στο .env.",
          )
      except Exception as e:
          print(f"[Scheduler Apple Calendar Warning]: {e}")

    def start(self) -> None:
        init_db()
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _emit_alert(self, title: str, message: str, url: str = "") -> None:
        send_windows_notification(title=title, message=message, url=url)
        if callable(self.on_chat_alert):
            self.on_chat_alert(f"[ΕΙΔΟΠΟΙΗΣΗ] {title}: {message}")

    def _check_deadlines(self) -> None:
        now = datetime.now()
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

            # 1. Έφτασε η ώρα / λήξη
            if delta <= timedelta(0) and not t["notified_due"]:
                mark_task_notified(t["id"], "notified_due")
                mark_task_notified(t["id"], "notified_3h")
                mark_task_notified(t["id"], "notified_24h")
                self._emit_alert(
                    "Προθεσμία / Υπενθύμιση",
                    f"{label} (ώρα: {t['due_at']})",
                )
            # 2. 3 ώρες πριν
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
            # 3. 1 μέρα πριν (24 ώρες)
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

                title = f"{kind_gr}" + (f" — {item['course']}" if item["course"] else "")
                self._emit_alert(title, item["subject"], url=item["url"])
        except imaplib.IMAP4.error as e:
            # Circuit breaker: αν αποτύχει το login, σταματάει να ξαναπροσπαθεί
            self._imap_disabled_due_to_auth = True
            self._emit_alert(
                "Σφάλμα σύνδεσης IMAP",
                f"Το αυτόματο eClass check σταμάτησε για ασφάλεια ({e}). Έλεγξε τα στοιχεία στο .env.",
            )
        except Exception as e:
            print(f"[Scheduler IMAP Warning]: {e}")

    def _run_loop(self) -> None:
        # Μικρή καθυστέρηση 3 δευτερολέπτων για να προλάβει να φορτώσει το GUI
        if self._stop_event.wait(3):
            return

        while not self._stop_event.is_set():
            try:
                self._check_eclass_calendar_daily()
                self._sync_apple_calendar()
                self._check_deadlines()
                self._check_eclass_imap()
            except Exception as e:
                print(f"[Scheduler Error]: {e}")

            self._stop_event.wait(DEADLINE_CHECK_INTERVAL_SECONDS)

    