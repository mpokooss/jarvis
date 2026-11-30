import logging
import sys

logger = logging.getLogger(__name__)


def send_windows_notification(title: str, message: str, url: str = "") -> None:
    """Εμφανίζει Windows toast ειδοποίηση κάτω δεξιά στην οθόνη (no-op σε Linux/headless)."""
    if sys.platform != "win32":
        return

    clean_title = (title or "J.A.R.V.I.S.").strip()[:80]
    clean_msg = (message or "").strip()[:240]

    try:
        from winotify import Notification, audio

        toast = Notification(
            app_id="J.A.R.V.I.S.",
            title=clean_title,
            msg=clean_msg,
            duration="long",
        )
        toast.set_audio(audio.Default, loop=False)

        if url and url.startswith(("http://", "https://")):
            toast.add_actions(label="Άνοιγμα στο eClass", launch=url)

        toast.show()
    except Exception as e:
        logger.warning("Windows notification fallback (%s: %s) err=%s", clean_title, clean_msg, e)
