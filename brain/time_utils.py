import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Europe/Athens"


def get_timezone_name() -> str:
    return os.getenv("JARVIS_TIMEZONE", DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE


def get_tz():
    """Επιστρέφει το ZoneInfo του JARVIS_TIMEZONE (default Europe/Athens) με ασφαλές fallback."""
    tz_name = get_timezone_name()
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return datetime.now().astimezone().tzinfo or timezone.utc


def now_local() -> datetime:
    """
    Επιστρέφει την τρέχουσα ώρα Ελλάδας (ή JARVIS_TIMEZONE) ως naive datetime,
    συμβατή με όλες τις αποθηκευμένες ημερομηνίες στη SQLite ακόμα κι αν ο server τρέχει σε UTC.
    """
    return datetime.now(get_tz()).replace(tzinfo=None)


def to_local_naive(dt: datetime) -> datetime:
    """Μετατρέπει aware datetime σε naive τοπικής ζώνης (Europe/Athens)."""
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(get_tz()).replace(tzinfo=None)


def local_naive_to_utc(dt: datetime) -> datetime:
    """Μετατρέπει naive datetime τοπικής ζώνης (Europe/Athens) σε aware UTC datetime."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=get_tz()).astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)
