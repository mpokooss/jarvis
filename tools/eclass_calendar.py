import os
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from langchain_core.tools import tool

from brain.planner_db import get_sync_state, init_db, set_sync_state
from brain.time_utils import now_local
from tools.planner import import_ics_content

load_dotenv()
init_db()

BASE_URL = "https://eclass.upatras.gr"
ICAL_URL = f"{BASE_URL}/main/personal_calendar/icalendar.php"
SYNC_KEY = "last_eclass_ics_sync"


class EclassAuthError(RuntimeError):
    """Σηματοδοτεί σφάλμα credentials (όχι προσωρινό outage) για το circuit breaker."""


def is_eclass_calendar_configured() -> bool:
    return bool(os.getenv("UPNET_USERNAME") and os.getenv("UPNET_PASSWORD"))


def _fetch_eclass_ics_text() -> str:
    username = os.getenv("UPNET_USERNAME", "").strip()
    password = os.getenv("UPNET_PASSWORD", "").strip()

    if not username or not password:
        raise EclassAuthError("Missing UPNET_USERNAME or UPNET_PASSWORD in .env.")

    with requests.Session() as session:
        session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
                )
            }
        )

        # 1. Εντοπισμός κουμπιού UpnetID (προσωρινό outage -> RuntimeError, όχι auth breaker)
        r1 = session.get(f"{BASE_URL}/main/login_form.php", timeout=15)
        r1.raise_for_status()
        soup1 = BeautifulSoup(r1.text, "lxml")

        sso_link = None
        for a in soup1.find_all("a", href=True):
            if (
                "upnetid" in a.get_text(" ", strip=True).lower()
                or "secure" in a["href"].lower()
                or "shib" in a["href"].lower()
            ):
                sso_link = urljoin(r1.url, a["href"])
                break

        if not sso_link:
            raise RuntimeError(
                "Could not find the UpnetID login link on eClass (site may be under maintenance)."
            )

        # 2. Φόρμα Shibboleth στο idp.upnet.gr
        r2 = session.get(sso_link, timeout=15)
        r2.raise_for_status()
        soup2 = BeautifulSoup(r2.text, "lxml")
        form = soup2.find("form")
        if not form:
            raise RuntimeError("Login form temporarily unavailable on idp.upnet.gr.")

        action_url = urljoin(r2.url, form.get("action", ""))
        payload = {
            inp.get("name"): inp.get("value", "")
            for inp in form.find_all("input")
            if inp.get("name")
        }

        if "j_username" in payload:
            payload["j_username"] = username
            payload["j_password"] = password
            payload["_eventId_proceed"] = ""
        else:
            for k in list(payload.keys()):
                kl = k.lower()
                if "user" in kl:
                    payload[k] = username
                elif "pass" in kl:
                    payload[k] = password

        # 3. Υποβολή στοιχείων & SAMLResponse
        r3 = session.post(action_url, data=payload, timeout=15)
        r3.raise_for_status()
        soup3 = BeautifulSoup(r3.text, "lxml")
        saml_form = soup3.find("form")

        if saml_form and saml_form.find("input", {"name": "SAMLResponse"}):
            saml_action = urljoin(r3.url, saml_form.get("action", ""))
            saml_data = {
                inp.get("name"): inp.get("value", "")
                for inp in saml_form.find_all("input")
                if inp.get("name")
            }
            r4 = session.post(saml_action, data=saml_data, timeout=15)
            r4.raise_for_status()
        else:
            # Εδώ απορρίφθηκαν τα στοιχεία από το IdP -> ενεργοποίηση circuit breaker
            raise EclassAuthError(
                "UpnetID authentication failed (check UPNET_USERNAME / UPNET_PASSWORD)."
            )

        # 4. Λήψη του .ics αρχείου απευθείας στη μνήμη
        ics_resp = session.get(ICAL_URL, timeout=20)
        ics_resp.raise_for_status()
        ics_text = ics_resp.content.decode("utf-8", errors="replace")

        if "BEGIN:VCALENDAR" not in ics_text:
            raise RuntimeError("eClass did not return a valid iCalendar (.ics) file.")

        return ics_text


def sync_eclass_calendar_daily(force: bool = False) -> dict:
    """
    Συγχρονίζει το ημερολόγιο του eClass αυστηρά 1 φορά την ημέρα (εκτός αν force=True).
    """
    today = now_local().strftime("%Y-%m-%d")
    last_sync = get_sync_state(SYNC_KEY)

    if not force and last_sync == today:
        return {
            "skipped_already_synced": True,
            "imported": 0,
            "new_items": [],
            "message": f"eClass calendar was already synced today ({today}).",
        }

    ics_text = _fetch_eclass_ics_text()
    result = import_ics_content(ics_text, source_name="eClass Live iCal")
    set_sync_state(SYNC_KEY, today)
    result["skipped_already_synced"] = False
    return result


@tool
def sync_eclass_calendar() -> str:
    """
    Manually triggers a sync with eClass personal calendar (.ics) to import any new
    assignments, exercises, and deadlines into the user's planner.
    """
    try:
        result = sync_eclass_calendar_daily(force=True)
        return result["message"]
    except EclassAuthError as e:
        return f"eClass calendar sync failed: {str(e)}"
    except Exception as e:
        return f"Error syncing eClass calendar: {str(e)}"
