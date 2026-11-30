import logging

from automation.scheduler import JarvisScheduler
from automation.telegram_bot import TelegramBridge
from brain.agent import create_jarvis_agent
from brain.logging_config import setup_logging
from gui.interface import JarvisGUI

logger = logging.getLogger(__name__)


def start_jarvis():
    setup_logging()
    logger.info("Φόρτωση συστημάτων J.A.R.V.I.S. (Desktop)...")

    ask_jarvis = create_jarvis_agent(headless=False)
    app = JarvisGUI(process_command_callback=ask_jarvis)

    scheduler = JarvisScheduler(
        on_chat_alert=lambda msg: app.append_to_chat(f"{msg}\n"),
        enable_windows_notifications=True,
    )
    telegram_bridge = TelegramBridge(
        process_command_callback=ask_jarvis,
        on_gui_log=app.append_to_chat,
        mode_label="Desktop",
    )

    def on_shutdown():
        logger.info("Τερματισμός J.A.R.V.I.S. (Desktop)...")
        scheduler.stop()
        telegram_bridge.stop()

    app.on_close_callback = on_shutdown
    scheduler.start()
    telegram_bridge.start()
    app.mainloop()


if __name__ == "__main__":
    start_jarvis()
