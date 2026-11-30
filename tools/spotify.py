import difflib
import logging
import os
import re
import sys
import unicodedata
from pathlib import Path

import spotipy
from dotenv import load_dotenv
from langchain_core.tools import tool
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOAuth

load_dotenv()
logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CACHE_PATH = PROJECT_ROOT / ".spotify_cache"
SCOPES = "user-read-playback-state user-modify-playback-state user-read-currently-playing user-library-modify"

DEVICE_TYPE_ALIASES = {
    "tv": "tv",
    "television": "tv",
    "τηλεοραση": "tv",
    "τηλεόραση": "tv",
    "pc": "computer",
    "computer": "computer",
    "laptop": "computer",
    "desktop": "computer",
    "υπολογιστη": "computer",
    "υπολογιστή": "computer",
    "υπολογιστης": "computer",
    "phone": "smartphone",
    "mobile": "smartphone",
    "smartphone": "smartphone",
    "κινητο": "smartphone",
    "κινητό": "smartphone",
    "speaker": "speaker",
    "ηχειο": "speaker",
    "ηχείο": "speaker",
}


def _normalize_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.strip().lower())
    without_accents = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"[\s_\-]+", " ", without_accents).strip()


def _is_headless() -> bool:
    env_flag = os.getenv("HEADLESS", "").strip().lower() in {"1", "true", "yes"}
    no_tty = not sys.stdin or not sys.stdin.isatty()
    return env_flag or no_tty


def _get_spotify_client() -> spotipy.Spotify:
    client_id = os.getenv("SPOTIPY_CLIENT_ID")
    client_secret = os.getenv("SPOTIPY_CLIENT_SECRET")
    redirect_uri = os.getenv("SPOTIPY_REDIRECT_URI", "http://127.0.0.1:8888/callback")

    if not client_id or not client_secret:
        raise ValueError(
            "Missing SPOTIPY_CLIENT_ID or SPOTIPY_CLIENT_SECRET in .env file."
        )

    headless = _is_headless()
    auth_manager = SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scope=SCOPES,
        cache_path=str(CACHE_PATH),
        open_browser=not headless,
    )

    # Σε headless server δεν επιτρέπουμε να παγώσει περιμένοντας interactive OAuth input()
    if headless and not auth_manager.cache_handler.get_cached_token():
        raise RuntimeError(
            "Spotify cache (.spotify_cache) is missing on this headless server. "
            "Authenticate once on your PC and copy '.spotify_cache' to the server."
        )

    return spotipy.Spotify(auth_manager=auth_manager)


def _find_device(sp: spotipy.Spotify, device_name: str = ""):
    devices = (sp.devices() or {}).get("devices", [])
    if not devices:
        return None, []

    query = _normalize_text(device_name)
    if query:
        for dev in devices:
            if query in _normalize_text(dev["name"]):
                return dev, devices

        tokens = query.split()
        for token in tokens:
            mapped_type = DEVICE_TYPE_ALIASES.get(token)
            if mapped_type:
                for dev in devices:
                    if (
                        dev["type"].lower() == mapped_type
                        or mapped_type in _normalize_text(dev["name"])
                    ):
                        return dev, devices

        for token in tokens:
            if len(token) >= 3:
                for dev in devices:
                    if token in _normalize_text(dev["name"]):
                        return dev, devices

        return None, devices

    for dev in devices:
        if dev.get("is_active"):
            return dev, devices
    return devices[0], devices


def _format_devices(devices: list) -> str:
    if not devices:
        return "No active Spotify Connect devices found."
    return ", ".join(
        f"{d['name']} ({d['type']}{', active' if d.get('is_active') else ''})"
        for d in devices
    )


def _score_spotify_item(
    item: dict, idx: int, total: int, query: str, artist: str = ""
) -> float:
    title = _normalize_text(item.get("name", ""))
    artists_str = " ".join(
        _normalize_text(a.get("name", "")) for a in item.get("artists") or []
    )
    combined = f"{title} {artists_str}".strip()

    norm_query = _normalize_text(query)
    norm_artist = _normalize_text(artist)

    score = 0.0
    if norm_query == title:
        score += 100.0
    elif norm_query in title:
        score += 50.0

    query_tokens = set(norm_query.split())
    combined_tokens = set(combined.split())
    if query_tokens:
        overlap = len(query_tokens & combined_tokens) / len(query_tokens)
        score += overlap * 40.0

    if norm_artist and norm_artist in artists_str:
        score += 30.0

    score += difflib.SequenceMatcher(None, norm_query, title).ratio() * 20.0
    score += item.get("popularity", 0) * 0.1
    score += (total - idx) * 0.5
    return score


@tool
def get_spotify_devices() -> str:
    """
    Use this tool to list all currently available Spotify Connect devices
    (e.g., PC, TV, smartphone, speakers).
    """
    try:
        sp = _get_spotify_client()
        devices = (sp.devices() or {}).get("devices", [])
        if not devices:
            return (
                "No available Spotify Connect devices were found. "
                "Please open the Spotify app on the target device (PC, TV, or phone) first."
            )
        return f"Available Spotify devices: {_format_devices(devices)}"
    except Exception as e:
        return f"Error fetching Spotify devices: {str(e)}"


@tool
def play_spotify(
    query: str,
    artist: str = "",
    content_type: str = "track",
    device_name: str = "",
) -> str:
    """
    Use this tool to search and play music on Spotify via the official Spotify API.
    - query: song title, artist name, album name, or playlist name.
    - artist: optional artist name when searching for a specific track or album (e.g., 'The Weeknd').
    - content_type: one of 'track', 'artist', 'album', or 'playlist' (default 'track').
    - device_name: optional target device name or type (e.g., 'TV', 'PC', 'DIMITRIS_LAPTOP', 'phone').
    """
    cleaned_query = query.strip()
    cleaned_artist = artist.strip()
    if not cleaned_query:
        return "Please provide a song, artist, album, or playlist name."

    search_type = content_type.strip().lower()
    if search_type not in {"track", "artist", "album", "playlist"}:
        search_type = "track"

    try:
        sp = _get_spotify_client()
        target_device, all_devices = _find_device(sp, device_name)

        if not all_devices:
            return (
                "No active Spotify devices found. Please open the Spotify app on your PC, TV, "
                "or phone first so Spotify Connect can detect it."
            )

        if target_device is None:
            return (
                f"Could not find a Spotify device matching '{device_name}'. "
                f"Available devices: {_format_devices(all_devices)}"
            )

        safe_q = cleaned_query.replace('"', "")
        safe_a = cleaned_artist.replace('"', "")

        queries_to_try = []
        if search_type == "track":
            if safe_a:
                queries_to_try.append(f'track:"{safe_q}" artist:"{safe_a}"')
                queries_to_try.append(f"{safe_q} {safe_a}")
            else:
                queries_to_try.append(f'track:"{safe_q}"')
                queries_to_try.append(safe_q)
        else:
            full_q = f"{safe_q} {safe_a}".strip()
            queries_to_try.append(full_q)

        items = []
        for q in queries_to_try:
            results = sp.search(q=q, type=search_type, limit=10) or {}
            raw_items = results.get(f"{search_type}s", {}).get("items", [])
            found = [it for it in raw_items if it]
            if found:
                items = found
                break

        if not items:
            return f"No {search_type} found on Spotify for '{cleaned_query}'."

        preview = [
            f"{it.get('name')} - {', '.join(a.get('name', '') for a in it.get('artists', []))}"
            for it in items[:5]
        ]
        logger.info("[SPOTIFY SEARCH]: %s", preview)

        item = max(
            enumerate(items),
            key=lambda pair: _score_spotify_item(
                pair[1], pair[0], len(items), cleaned_query, cleaned_artist
            ),
        )[1]

        uri = item["uri"]
        item_name = item["name"]

        if search_type == "track":
            artists = ", ".join(a["name"] for a in item.get("artists") or [])
            display_title = f"{item_name} by {artists}" if artists else item_name
            sp.start_playback(device_id=target_device["id"], uris=[uri])
        else:
            display_title = item_name
            sp.start_playback(device_id=target_device["id"], context_uri=uri)

        return f"Now playing '{display_title}' on '{target_device['name']}'."
    except SpotifyException as e:
        if e.http_status == 403:
            return "Spotify rejected playback control (Premium subscription is required)."
        if e.http_status == 404:
            return "Spotify could not reach the target device. Make sure the Spotify app is open on it."
        return f"Spotify API error: {e.msg}"
    except Exception as e:
        return f"Error controlling Spotify: {str(e)}"


@tool
def transfer_spotify_playback(device_name: str, auto_play: bool = True) -> str:
    """
    Use this tool to transfer current Spotify playback to another Spotify Connect device
    (e.g., from PC to TV, or from TV to phone).
    """
    cleaned_device = device_name.strip()
    if not cleaned_device:
        return "Please specify which device to transfer playback to."

    try:
        sp = _get_spotify_client()
        target_device, all_devices = _find_device(sp, cleaned_device)

        if not all_devices:
            return "No Spotify Connect devices are currently online."

        if target_device is None:
            return (
                f"Could not find a device matching '{cleaned_device}'. "
                f"Available devices: {_format_devices(all_devices)}"
            )

        sp.transfer_playback(device_id=target_device["id"], force_play=auto_play)
        return f"Playback successfully transferred to '{target_device['name']}'."
    except SpotifyException as e:
        if e.http_status == 403:
            return "Spotify rejected playback transfer (Premium subscription is required)."
        return f"Spotify API error: {e.msg}"
    except Exception as e:
        return f"Error transferring Spotify playback: {str(e)}"

@tool
def control_spotify_playback(
    action: str,
    volume_percent: int = -1,
    device_name: str = "",
) -> str:
    """
    Use this tool to control current Spotify playback.
    - action: one of 'pause', 'resume', 'next', 'previous', 'volume', 'shuffle_on', 'shuffle_off'.
    - volume_percent: integer 0-100 (required only when action is 'volume').
    - device_name: optional target device name or type.
    """
    act = action.strip().lower()
    try:
        sp = _get_spotify_client()
        target_device, all_devices = _find_device(sp, device_name)
        if not all_devices or target_device is None:
            return "No active Spotify device found."

        dev_id = target_device["id"]
        if act == "pause":
            sp.pause_playback(device_id=dev_id)
            return f"Paused Spotify on '{target_device['name']}'."
        if act == "resume":
            sp.start_playback(device_id=dev_id)
            return f"Resumed Spotify on '{target_device['name']}'."
        if act == "next":
            sp.next_track(device_id=dev_id)
            return "Skipped to the next track."
        if act == "previous":
            sp.previous_track(device_id=dev_id)
            return "Went back to the previous track."
        if act == "volume":
            vol = max(0, min(100, int(volume_percent)))
            sp.volume(vol, device_id=dev_id)
            return f"Set Spotify volume to {vol}% on '{target_device['name']}'."
        if act == "shuffle_on":
            sp.shuffle(True, device_id=dev_id)
            return "Shuffle enabled."
        if act == "shuffle_off":
            sp.shuffle(False, device_id=dev_id)
            return "Shuffle disabled."

        return f"Unsupported action '{action}'."
    except SpotifyException as e:
        return f"Spotify API error: {e.msg}"
    except Exception as e:
        return f"Error controlling Spotify: {str(e)}"


@tool
def add_to_spotify_queue(
    query: str,
    artist: str = "",
    device_name: str = "",
) -> str:
    """
    Use this tool to search for a track and add it to the Spotify playback queue.
    """
    cleaned_query = query.strip()
    cleaned_artist = artist.strip()
    if not cleaned_query:
        return "Please provide a song title to add to the queue."

    try:
        sp = _get_spotify_client()
        target_device, all_devices = _find_device(sp, device_name)
        if not all_devices or target_device is None:
            return "No active Spotify device found to add to queue."

        q = f"{cleaned_query} {cleaned_artist}".strip()
        results = sp.search(q=q, type="track", limit=5) or {}
        items = [it for it in results.get("tracks", {}).get("items", []) if it]
        if not items:
            return f"No track found on Spotify for '{cleaned_query}'."

        item = max(
            enumerate(items),
            key=lambda pair: _score_spotify_item(
                pair[1], pair[0], len(items), cleaned_query, cleaned_artist
            ),
        )[1]

        sp.add_to_queue(item["uri"], device_id=target_device["id"])
        artists = ", ".join(a["name"] for a in item.get("artists") or [])
        return f"Added '{item['name']}' by {artists} to the Spotify queue."
    except SpotifyException as e:
        return f"Spotify API error: {e.msg}"
    except Exception as e:
        return f"Error adding to Spotify queue: {str(e)}"


@tool
def get_spotify_now_playing() -> str:
    """
    Use this tool to check what song is currently playing on Spotify.
    """
    try:
        sp = _get_spotify_client()
        current = sp.current_playback()
        if not current or not current.get("item"):
            return "Nothing is currently playing on Spotify."

        item = current["item"]
        title = item.get("name", "Unknown")
        artists = ", ".join(a["name"] for a in item.get("artists") or [])
        device = (current.get("device") or {}).get("name", "Unknown device")
        state = "Playing" if current.get("is_playing") else "Paused"
        return f"{state}: '{title}' by {artists} on '{device}'."
    except Exception as e:
        return f"Error checking Spotify playback: {str(e)}"


@tool
def save_current_spotify_track() -> str:
    """
    Use this tool to save (like) the currently playing Spotify track to the user's Liked Songs.
    """
    try:
        sp = _get_spotify_client()
        current = sp.current_playback()
        if not current or not current.get("item"):
            return "Nothing is currently playing on Spotify to save."

        item = current["item"]
        sp.current_user_saved_tracks_add([item["id"]])
        artists = ", ".join(a["name"] for a in item.get("artists") or [])
        return f"Saved '{item['name']}' by {artists} to your Liked Songs."
    except SpotifyException as e:
        return f"Spotify API error: {e.msg}"
    except Exception as e:
        return f"Error saving track: {str(e)}"
