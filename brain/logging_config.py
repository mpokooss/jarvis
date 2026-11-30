import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_FILE = PROJECT_ROOT / "jarvis.log"

SENSITIVE_ENV_VARS = (
    "GROQ_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "ICLOUD_APP_PASSWORD",
    "UPNET_PASSWORD",
    "IMAP_PASSWORD",
    "SPOTIPY_CLIENT_SECRET",
    "SIRI_API_KEY",
)


def redact_secrets(text: str) -> str:
    """Κρύβει τυχόν API keys/tokens/passwords πριν γραφτούν σε logs ή σφάλματα."""
    if not text:
        return ""
    masked = str(text)
    for var in SENSITIVE_ENV_VARS:
        secret = os.getenv(var, "").strip()
        if secret and len(secret) >= 6 and secret in masked:
            masked = masked.replace(secret, "***REDACTED***")
    return masked


class SensitiveDataFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = redact_secrets(rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


def setup_logging(level: int = logging.INFO) -> None:
    """Ρυθμίζει καθαρό logging σε κονσόλα + rotating αρχείο (jarvis.log) με απόκρυψη μυστικών."""
    root = logging.getLogger()
    if getattr(root, "_jarvis_configured", False):
        return

    root.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    secret_filter = SensitiveDataFilter()

    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(formatter)
    console.addFilter(secret_filter)
    root.addHandler(console)

    try:
        file_handler = RotatingFileHandler(
            LOG_FILE,
            maxBytes=2 * 1024 * 1024,  # 2 MB
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        file_handler.addFilter(secret_filter)
        root.addHandler(file_handler)
    except OSError:
        pass

    # Σίγαση θορυβωδών third-party warnings
    logging.getLogger("quic").setLevel(logging.ERROR)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    setattr(root, "_jarvis_configured", True)