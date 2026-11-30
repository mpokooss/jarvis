import logging
import os
import signal
import threading

# Ενεργοποιεί αυτόματα headless mode (χωρίς GUI, χωρίς Windows tools, ασφαλές Spotify OAuth)
os.environ.setdefault("HEADLESS", "true")
from automation.siri_api import SiriAPIServer
from automation.scheduler import JarvisScheduler
from automation.telegram_bot import TelegramBridge, is_telegram_configured
from brain.agent import create_jarvis_agent
from brain.logging_config import setup_logging

logger = logging.getLogger(__name__)


def run_server() -> None:
    setup_logging()
    logger.info("Εκκίνηση J.A.R.V.I.S. 24/7 Headless Server...")

    if not is_telegram_configured():
        logger.warning(
            "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not configured! "
            "Server will run scheduler only without Telegram chat."
        )

    ask_jarvis = create_jarvis_agent(headless=True)

    scheduler = JarvisScheduler(
        on_chat_alert=None,
        enable_windows_notifications=False,
    )

    siri_api = SiriAPIServer(process_command_callback=ask_jarvis)
    siri_api.start()

    telegram_bridge = TelegramBridge(
        process_command_callback=ask_jarvis,
        on_gui_log=None,
        mode_label="Server 24/7",
    )

    stop_event = threading.Event()

    def _handle_signal(signum, _frame):
        logger.info("Received signal %s — shutting down J.A.R.V.I.S. cleanly...", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    scheduler.start()
    telegram_bridge.start()
    logger.info("J.A.R.V.I.S. Server online. Press Ctrl+C to stop.")

    try:
        while not stop_event.is_set():
            stop_event.wait(1)
    finally:
        scheduler.stop()
        telegram_bridge.stop()
        logger.info("J.A.R.V.I.S. Server stopped cleanly.")


if __name__ == "__main__":
    run_server()
