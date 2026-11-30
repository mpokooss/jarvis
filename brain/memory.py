import copy
import json
import logging
import os
import threading
from pathlib import Path

from langchain_core.tools import tool

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROFILE_FILE = PROJECT_ROOT / "profile.json"
_memory_lock = threading.Lock()

SCALAR_CATEGORIES = {"Name", "Age", "Location", "Occupation"}
LIST_CATEGORIES = {
    "Interests",
    "Facts",
    "Hobbies",
    "Skills",
    "Preferences",
    "Goals",
    "Achievements",
    "Languages",
    "Education",
    "Family",
    "Friends",
    "Pets",
    "Health",
    "Favorites",
    "Experiences",
    "Personality Traits",
    "Values",
    "Beliefs",
    "Cultural Background",
}
ALLOWED_CATEGORIES = SCALAR_CATEGORIES | LIST_CATEGORIES
CATEGORY_LOOKUP = {cat.lower(): cat for cat in ALLOWED_CATEGORIES}

DEFAULT_PROFILE = {
    "Name": "Unknown",
    "Interests": [],
    "Facts": [],
    "Age": None,
    "Location": None,
    "Occupation": None,
    "Hobbies": [],
    "Skills": [],
    "Preferences": [],
    "Goals": [],
    "Achievements": [],
    "Languages": [],
    "Education": [],
    "Family": [],
    "Friends": [],
    "Pets": [],
    "Health": [],
    "Favorites": [],
    "Experiences": [],
    "Personality Traits": [],
    "Values": [],
    "Beliefs": [],
    "Cultural Background": [],
}


def load_profile() -> dict:
    """Loads the user profile safely. Falls back to defaults if missing or corrupted."""
    with _memory_lock:
        profile = copy.deepcopy(DEFAULT_PROFILE)

        if PROFILE_FILE.exists():
            try:
                with open(PROFILE_FILE, "r", encoding="utf-8") as f:
                    saved_profile = json.load(f)
                if isinstance(saved_profile, dict):
                    profile.update(saved_profile)
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Could not read profile.json (%s). Using defaults.", e)

        for category in LIST_CATEGORIES:
            value = profile.get(category)
            if value is None:
                profile[category] = []
            elif not isinstance(value, list):
                profile[category] = [str(value)]

        return profile


@tool
def update_memory(category: str, information: str) -> str:
    """
    Use this tool ALWAYS when the user tells you something important about themselves
    (e.g., their name, their job, what they like) to save it permanently in your memory.
    Accepted categories: 'Name', 'Interests', 'Facts', 'Age', 'Location', 'Occupation',
    'Hobbies', 'Skills', 'Preferences', 'Goals', 'Achievements', 'Languages', 'Education',
    'Family', 'Friends', 'Pets', 'Health', 'Favorites', 'Experiences', 'Personality Traits',
    'Values', 'Beliefs', 'Cultural Background'.
    """
    canonical_category = CATEGORY_LOOKUP.get(category.strip().lower())
    information = information.strip()

    if not canonical_category:
        return (
            f"Memory update rejected. Accepted categories are: "
            f"{', '.join(sorted(ALLOWED_CATEGORIES))}."
        )

    if not information:
        return "Memory update rejected. Information cannot be empty."

    logger.info("Memory update -> Category: %s | Info: %s", canonical_category, information)

    with _memory_lock:
        profile = copy.deepcopy(DEFAULT_PROFILE)
        if PROFILE_FILE.exists():
            try:
                with open(PROFILE_FILE, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if isinstance(saved, dict):
                    profile.update(saved)
            except (json.JSONDecodeError, OSError):
                pass

        for cat in LIST_CATEGORIES:
            val = profile.get(cat)
            if val is None:
                profile[cat] = []
            elif not isinstance(val, list):
                profile[cat] = [str(val)]

        if canonical_category in SCALAR_CATEGORIES:
            profile[canonical_category] = information
        elif canonical_category in LIST_CATEGORIES:
            if information not in profile[canonical_category]:
                profile[canonical_category].append(information)

        # Atomic write ώστε να μην καταστραφεί το profile.json σε απότομο crash
        tmp_path = PROFILE_FILE.with_suffix(".json.tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(profile, f, ensure_ascii=False, indent=4)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, PROFILE_FILE)
        except OSError as e:
            return f"Failed to save memory to disk: {str(e)}"

    return "The information was successfully saved to permanent memory."
