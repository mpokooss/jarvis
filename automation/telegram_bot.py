import json
import logging
import os
import threading
import time
import requests
import shutil

from typing import Callable, Optional
from dotenv import load_dotenv
from brain.logging_config import redact_secrets
from brain.planner_db import (
    count_eclass_updates,
    get_sync_state,
    init_db,
    list_task_records,
    set_sync_state,
)
from brain.time_utils import get_timezone_name, now_local

load_dotenv()
init_db()

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org/bot{token}/{method}"
UPDATE_OFFSET_KEY = "telegram_last_update_id"


def transcribe_telegram_voice(file_id: str, bot_token: str) -> str:
    """Κατεβάζει φωνητικό μήνυμα από το Telegram και το μετατρέπει σε κείμενο με Groq Whisper."""
    groq_api_key = os.getenv("GROQ_API_KEY")
    if not groq_api_key:
        raise ValueError("Λείπει το GROQ_API_KEY από το .env")

    # 1. Βρίσκουμε το file_path από το Telegram
    file_info_url = f"https://api.telegram.org/bot{bot_token}/getFile"
    file_info = requests.get(file_info_url, params={"file_id": file_id}, timeout=15).json()
    file_path = file_info["result"]["file_path"]

    # 2. Κατεβάζουμε το αρχείο ήχου (.ogg) στη μνήμη
    download_url = f"https://api.telegram.org/file/bot{bot_token}/{file_path}"
    audio_bytes = requests.get(download_url, timeout=30).content

    # 3. Το στέλνουμε στο Groq Whisper για μετατροπή σε κείμενο
    groq_url = "https://api.groq.com/openai/v1/audio/transcriptions"
    headers = {"Authorization": f"Bearer {groq_api_key}"}
    files = {"file": ("voice.ogg", audio_bytes, "audio/ogg")}
    data = {
        "model": "whisper-large-v3-turbo",
        # Αν μιλάς σχεδόν μόνο ελληνικά, μπορείς να ξεσχολιάσεις την από κάτω γραμμή:
        # "language": "el",
    }

    resp = requests.post(groq_url, headers=headers, files=files, data=data, timeout=30)
    resp.raise_for_status()
    return resp.json().get("text", "").strip()

def is_telegram_configured() -> bool:
    return bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))


def _get_credentials() -> tuple[str, str]:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    return token, chat_id


def _split_message(text: str, max_len: int = 3900) -> list[str]:
    text = (text or "").strip()
    if len(text) <= max_len:
        return [text] if text else []

    chunks = []
    while text:
        if len(text) <= max_len:
            chunks.append(text)
            break
        split_at = text.rfind("\n", 0, max_len)
        if split_at == -1:
            split_at = max_len
        chunks.append(text[:split_at].strip())
        text = text[split_at:].strip()
    return chunks


def send_telegram_message(
    text: str,
    url: str = "",
    url_label: str = "Άνοιγμα στο eClass",
    reply_to_message_id: Optional[int] = None,
) -> bool:
    """Στέλνει μήνυμα/ειδοποίηση στο προσωπικό σου Telegram chat (χωρίς διαρροή token σε logs)."""
    token, chat_id = _get_credentials()
    if not (token and chat_id):
        return False

    chunks = _split_message(text)
    if not chunks:
        return False

    endpoint = TELEGRAM_API_BASE.format(token=token, method="sendMessage")
    success = True

    for idx, chunk in enumerate(chunks):
        payload = {
            "chat_id": chat_id,
            "text": chunk,
            "disable_web_page_preview": True,
        }
        if idx == 0 and reply_to_message_id:
            payload["reply_to_message_id"] = reply_to_message_id
        if idx == len(chunks) - 1 and url and url.startswith(("http://", "https://")):
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": url_label, "url": url}]]
            }

        try:
            resp = requests.post(endpoint, json=payload, timeout=15)
            if not resp.ok:
                logger.warning(
                    "Telegram send warning: HTTP %s - %s",
                    resp.status_code,
                    redact_secrets(resp.text[:160]),
                )
                success = False
        except requests.RequestException as e:
            logger.warning("Telegram send error (%s): %s", type(e).__name__, redact_secrets(str(e)))
            success = False

    return success

def send_telegram_audio(
    file_path: str,
    title: str = "",
    reply_to_message_id: Optional[int] = None,
) -> bool:
    """Στέλνει αρχείο ήχου (MP3) στο Telegram chat."""
    token, chat_id = _get_credentials()
    if not (token and chat_id):
        return False

    endpoint = TELEGRAM_API_BASE.format(token=token, method="sendAudio")
    data = {"chat_id": chat_id}
    if title:
        data["title"] = title
    if reply_to_message_id:
        data["reply_to_message_id"] = str(reply_to_message_id)
    
    try:
        with open(file_path, "rb") as audio_file:
            files = {"audio": (os.path.basename(file_path), audio_file, "audio/mpeg")}
            resp = requests.post(endpoint, data=data, files=files, timeout=120)
            if not resp.ok:
                logger.warning("Telegram sendAudio warning: HTTP %s", resp.status_code)
                return False
            return True
    except Exception as e:
        logger.warning("Telegram sendAudio error: %s", redact_secrets(str(e)))
        return False


def _send_typing_action(token: str, chat_id: str) -> None:
    try:
        requests.post(
            TELEGRAM_API_BASE.format(token=token, method="sendChatAction"),
            json={"chat_id": chat_id, "action": "typing"},
            timeout=10,
        )
    except requests.RequestException:
        pass


class TelegramBridge:
    """
    Ακούει εντολές/απαντήσεις από το Telegram (αυστηρά μόνο από το δικό σου Chat ID),
    υποστηρίζει άμεσες εντολές 0-tokens (/tasks, /eclass, /sync, /status, /help)
    και εκτελεί φυσικές εντολές μέσω του J.A.R.V.I.S.
    """

    def __init__(
        self,
        process_command_callback: Callable[[str], str],
        on_gui_log: Optional[Callable[[str], None]] = None,
        mode_label: str = "Desktop",
    ):
        self.process_command_callback = process_command_callback
        self.on_gui_log = on_gui_log
        self.mode_label = mode_label
        self._started_at = time.time()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if not is_telegram_configured():
            logger.info("Telegram Bridge disabled (missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID).")
            return
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _handle_slash_command(self, text: str) -> Optional[str]:
        """Άμεσες εντολές που δεν καταναλώνουν Groq tokens."""
        cmd = text.split()[0].lower().split("@")[0]

        if cmd == "/start":
            return f"J.A.R.V.I.S. online ({self.mode_label}), Sir. Στείλε /help για γρήγορες εντολές."

        if cmd == "/help":
            return (
                "⚡ Γρήγορες εντολές (0 tokens):\n"
                "/tasks — Εκκρεμείς εργασίες & αντίστροφη μέτρηση\n"
                "/eclass — Τελευταίες 5 ανακοινώσεις/μηνύματα eClass\n"
                "/sync — Χειροκίνητος συγχρονισμός eClass + IMAP + Apple Calendar\n"
                "/status — Κατάσταση συστήματος & uptime\n\n"
                "/briefing — Πρωινό briefing με υπενθυμίσεις, καιρικές συνθήκες, ειδήσεις\n" \
                "/mp3 <YouTube link> — Κατεβάζει και στέλνει MP3 από YouTube (μέχρι 50MB)\n\n"
                "Ή γράψε ελεύθερα οποιαδήποτε εντολή στα Ελληνικά/Αγγλικά."
            )

        if cmd == "/status":
            uptime_mins = int((time.time() - self._started_at) // 60)
            hrs, mins = divmod(uptime_mins, 60)
            pending_cnt = len(list_task_records(status="pending", category="all"))
            eclass_cnt = count_eclass_updates()
            last_ics = get_sync_state("last_eclass_ics_sync") or "Ποτέ"
            return (
                f"🤖 J.A.R.V.I.S. Status ({self.mode_label})\n"
                f"• Ώρα ({get_timezone_name()}): {now_local().strftime('%Y-%m-%d %H:%M')}\n"
                f"• Uptime: {hrs}ω {mins}λ\n"
                f"• Εκκρεμή tasks: {pending_cnt}\n"
                f"• Αποθηκευμένες ανακοινώσεις eClass: {eclass_cnt}\n"
                f"• Τελευταίο eClass iCal sync: {last_ics}"
            )

        if cmd == "/tasks":
            from tools.planner import format_tasks_summary

            return "📋 Εκκρεμείς εργασίες & υπενθυμίσεις:\n" + format_tasks_summary(
                status="pending", category="all"
            )

        if cmd == "/briefing":
            from automation.scheduler import build_morning_briefing

            return build_morning_briefing()

        if cmd == "/mp3":
            parts = text.split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip().startswith(("http://", "https://")):
                return "Χρήση: /mp3 <YouTube link>"

            url = parts[1].strip()
            send_telegram_message("⏳ Κατεβάζω και μετατρέπω σε MP3...")
            temp_dir = ""
            try:
                from tools.youtube_mp3 import download_youtube_mp3

                mp3_path, title, temp_dir = download_youtube_mp3(url)
                size_mb = os.path.getsize(mp3_path) / (1024 * 1024)
                if size_mb > 49:
                    return f"⚠️ Το αρχείο ({size_mb:.1f} MB) ξεπερνά το όριο των 50 MB του Telegram."

                ok = send_telegram_audio(mp3_path, title=title)
                return "" if ok else "⚠️ Αποτυχία αποστολής του MP3 στο Telegram."
            except Exception as e:
                return f"⚠️ Σφάλμα μετατροπής YouTube σε MP3: {e}"
            finally:
                if temp_dir:
                    shutil.rmtree(temp_dir, ignore_errors=True)

        if cmd == "/eclass":
            from tools.eclass_imap import format_eclass_updates_summary

            return "🎓 Τελευταίες ενημερώσεις eClass:\n" + format_eclass_updates_summary(
                kind="all", limit=5
            )

        if cmd == "/sync":
            from tools.apple_calendar import (
                is_apple_calendar_configured,
                sync_pending_tasks_to_apple,
            )
            from tools.eclass_calendar import (
                is_eclass_calendar_configured,
                sync_eclass_calendar_daily,
            )
            from tools.eclass_imap import is_imap_configured, sync_eclass_emails

            report = []
            if is_eclass_calendar_configured():
                try:
                    res = sync_eclass_calendar_daily(force=True)
                    report.append(f"• eClass iCal: {res['message']}")
                except Exception as e:
                    report.append(f"• eClass iCal error: {e}")
            if is_imap_configured():
                try:
                    new_emails = sync_eclass_emails(limit=25)
                    report.append(f"• eClass IMAP: {len(new_emails)} νέα email(s)")
                except Exception as e:
                    report.append(f"• eClass IMAP error: {e}")
            if is_apple_calendar_configured():
                try:
                    synced = sync_pending_tasks_to_apple()
                    report.append(f"• Apple Calendar: {len(synced)} νέο(α) event(s)")
                except Exception as e:
                    report.append(f"• Apple Calendar error: {e}")

            return "🔄 Αποτελέσματα Συγχρονισμού:\n" + (
                "\n".join(report) if report else "Δεν υπάρχουν ρυθμισμένες υπηρεσίες."
            )

        return None

    def _get_initial_offset(self, token: str) -> Optional[int]:
        saved = get_sync_state(UPDATE_OFFSET_KEY)
        if saved.isdigit():
            return int(saved) + 1

        try:
            resp = requests.get(
                TELEGRAM_API_BASE.format(token=token, method="getUpdates"),
                params={"timeout": 0},
                timeout=10,
            )
            data = resp.json()
            results = data.get("result", [])
            if results:
                last_id = results[-1]["update_id"]
                set_sync_state(UPDATE_OFFSET_KEY, str(last_id))
                return last_id + 1
        except Exception:
            pass
        return None

    def _poll_loop(self) -> None:
        token, allowed_chat_id = _get_credentials()
        if not (token and allowed_chat_id):
            return

        endpoint = TELEGRAM_API_BASE.format(token=token, method="getUpdates")
        offset = self._get_initial_offset(token)
        logger.info("Telegram Bridge active (%s) — listening for commands.", self.mode_label)

        while not self._stop_event.is_set():
            params = {
                "timeout": 20,
                "allowed_updates": json.dumps(["message"]),
            }
            if offset is not None:
                params["offset"] = offset

            try:
                resp = requests.get(endpoint, params=params, timeout=30)
                if resp.status_code == 401:
                    logger.error("Invalid TELEGRAM_BOT_TOKEN. Stopping Telegram Bridge.")
                    return
                if resp.status_code == 409:
                    logger.warning(
                        "Telegram 409 Conflict: Another J.A.R.V.I.S. instance is already polling this bot token. Retrying in 15s..."
                    )
                    self._stop_event.wait(15)
                    continue

                data = resp.json()
                if not data.get("ok"):
                    self._stop_event.wait(5)
                    continue

                for update in data.get("result", []):
                    update_id = update["update_id"]
                    offset = update_id + 1
                    set_sync_state(UPDATE_OFFSET_KEY, str(update_id))

                    msg = update.get("message")
                    if not msg:
                        continue

                    sender_chat_id = str(msg.get("chat", {}).get("id", ""))
                    if sender_chat_id != allowed_chat_id:
                        continue

                    text = (msg.get("text") or "").strip()
                    if not text and "voice" in msg:
                        file_id = msg["voice"].get("file_id")
                        try:
                            _send_typing_action(token, allowed_chat_id)
                            text = transcribe_telegram_voice(file_id, token)
                            send_telegram_message(
                                f"🎤 Μετατροπή φωνής σε κείμενο:\n{text}",
                                reply_to_message_id=msg.get("message_id"),
                            )
                        except Exception as e:
                            logger.error("Σφάλμα κατά την μετατροπή φωνής: %s", redact_secrets(str(e)))
                            send_telegram_message(
                                "⚠️ Δεν μπόρεσα να μετατρέψω το φωνητικό μήνυμα.",
                                reply_to_message_id=msg.get("message_id"),
                            )
                            continue
                    if not text:
                        continue

                    msg_id = msg.get("message_id")

                    # Άμεσες 0-token slash commands
                    if text.startswith("/"):
                        _send_typing_action(token, allowed_chat_id)
                        slash_reply = self._handle_slash_command(text)
                        if slash_reply is not None:
                            send_telegram_message(slash_reply, reply_to_message_id=msg_id)
                            continue

                    reply_ctx = ""
                    replied = msg.get("reply_to_message")
                    if replied and replied.get("text"):
                        snippet = replied["text"][:300]
                        reply_ctx = f"[Απάντηση στην ειδοποίηση: «{snippet}»]\n"

                    command_text = f"{reply_ctx}{text}"

                    if callable(self.on_gui_log):
                        self.on_gui_log(f"USER (Telegram): {text}\n")

                    _send_typing_action(token, allowed_chat_id)
                    try:
                        reply = self.process_command_callback(command_text)
                        final_reply = reply or "Done, Sir."
                    except Exception as e:
                        final_reply = f"Σφάλμα κατά την εκτέλεση: {redact_secrets(str(e))}"

                    if callable(self.on_gui_log):
                        self.on_gui_log(f"J.A.R.V.I.S: {final_reply}\n")

                    send_telegram_message(final_reply, reply_to_message_id=msg_id)

            except requests.RequestException as e:
                logger.warning("Telegram poll network error (%s). Retrying in 5s.", type(e).__name__)
                self._stop_event.wait(5)
            except Exception as e:
                logger.warning("Telegram Bridge warning: %s", redact_secrets(str(e)))
                self._stop_event.wait(5)
