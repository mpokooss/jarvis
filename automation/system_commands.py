import ctypes
import os
import subprocess
import time

import pyautogui
import pygetwindow as gw
from AppOpener import open as open_app
from langchain_core.tools import tool

# Προστασία από indirect prompt injection: αποκλεισμός shells και επικίνδυνων εργαλείων συστήματος
BLOCKED_APP_TOKENS = {
    "cmd",
    "command prompt",
    "powershell",
    "pwsh",
    "terminal",
    "windows terminal",
    "wt",
    "bash",
    "wsl",
    "regedit",
    "registry",
    "mshta",
    "wscript",
    "cscript",
    "rundll32",
    "diskpart",
    "schtasks",
    "netsh",
    "control panel",
}


def _is_blocked_app(app_name: str) -> bool:
    lowered = app_name.strip().lower()
    if lowered in BLOCKED_APP_TOKENS:
        return True
    words = set(lowered.replace(".exe", "").split())
    return any(
        token in words or (len(token) >= 4 and token in lowered)
        for token in BLOCKED_APP_TOKENS
    )


@tool
def launch_application(app_name: str) -> str:
    """
    Use this tool to open ANY normal desktop application on the computer by its name
    (e.g., Spotify, Calculator, Word, Chrome). System shells are restricted for security.
    """
    app_name = app_name.strip()
    if not app_name:
        return "Please specify an application name, Sir."

    if _is_blocked_app(app_name):
        return f"Security policy blocked launching restricted system tool '{app_name}', Sir."

    try:
        open_app(app_name, match_closest=True, output=False, throw_error=True)
        return f"Sir, I have launched {app_name}."
    except Exception as e:
        return f"I encountered an error trying to open '{app_name}': {str(e)}"


@tool
def control_volume(action: str, amount: int = 5) -> str:
    """
    Use this tool to change the system volume.
    Action can be ONLY 'up' or 'down'. Do not use this tool to mute.
    """
    try:
        normalized_action = action.strip().lower()
        if normalized_action not in {"up", "down"}:
            return "Invalid volume action. Use only 'up' or 'down'."

        steps = max(1, min(int(amount), 20))
        key = "volumeup" if normalized_action == "up" else "volumedown"
        for _ in range(steps):
            pyautogui.press(key)

        return f"Sir, the volume has been turned {normalized_action}."
    except Exception as e:
        return f"Error adjusting volume: {str(e)}"


@tool
def mute_system() -> str:
    """
    Use this tool to instantly mute or unmute the system volume.
    """
    try:
        pyautogui.press("volumemute")
        return "Sir, the system volume has been toggled (muted/unmuted)."
    except Exception as e:
        return f"Error toggling mute: {str(e)}"


@tool
def control_media(action: str) -> str:
    """
    Use this tool to control media playback in apps like Spotify, Chrome, or Media Players.
    Action must be strictly one of: 'playpause', 'nexttrack', or 'prevtrack'.
    """
    try:
        normalized_action = action.strip().lower()
        messages = {
            "playpause": "Sir, I have toggled the playback.",
            "nexttrack": "Sir, skipping to the next track.",
            "prevtrack": "Sir, returning to the previous track.",
        }
        if normalized_action not in messages:
            return "Unknown media command, Sir. Use 'playpause', 'nexttrack', or 'prevtrack'."

        pyautogui.press(normalized_action)
        return messages[normalized_action]
    except Exception as e:
        return f"Error controlling media: {str(e)}"


@tool
def press_shortcut(keys: str, target_window: str = "") -> str:
    """
    Use this tool to execute keyboard shortcuts in an application.
    Provide the keys separated by a plus sign (+).
    Examples: 'ctrl+t' (new tab), 'ctrl+w' (close tab), 'space' (play/pause video), 'enter'.
    Optionally pass target_window (e.g., 'Chrome', 'Spotify') to focus that window first.
    """
    try:
        allowed_keys = {
            "ctrl", "alt", "shift", "tab", "enter", "space", "esc",
            "escape", "backspace", "delete", "home", "end", "pageup", "pagedown",
            "up", "down", "left", "right", "a", "c", "v", "x", "z", "y", "s",
            "t", "w", "n", "r", "f", "p", "l",
        }
        key_list = [k.strip().lower() for k in keys.split("+") if k.strip()]

        if not key_list or any(key not in allowed_keys for key in key_list):
            return "Shortcut rejected. It contains unsupported or restricted keys."

        target_window = target_window.strip()
        if target_window:
            matches = [
                w for w in gw.getAllWindows()
                if target_window.lower() in w.title.lower()
                and "j.a.r.v.i.s" not in w.title.lower()
            ]
            if not matches:
                return f"Could not find an open window matching '{target_window}', Sir."
            win = matches[0]
            if win.isMinimized:
                win.restore()
            win.activate()
            time.sleep(0.25)
        else:
            active = gw.getActiveWindow()
            if active and "j.a.r.v.i.s" in active.title.lower():
                active.minimize()
                time.sleep(0.3)

        pyautogui.hotkey(*key_list)
        return f"Sir, I have executed the shortcut: {'+'.join(key_list)}."
    except Exception as e:
        return f"Error pressing shortcut: {str(e)}"


@tool
def play_youtube(search_query: str) -> str:
    """
    Use this tool to play any song, video, or playlist on YouTube.
    Provide the video name or artist as the search_query (e.g., 'drake hotline bling', 'lofi beats').
    """
    cleaned_query = search_query.strip()
    if not cleaned_query:
        return "Please provide a video or song name for YouTube, Sir."

    try:
        import pywhatkit

        pywhatkit.playonyt(cleaned_query)
        return f"Sir, I have searched for '{cleaned_query}' on YouTube. It should be playing now."
    except Exception as e:
        return f"I encountered an error trying to play '{cleaned_query}' on YouTube: {str(e)}"


@tool
def system_power(action: str) -> str:
    """
    Use this tool for system power commands.
    Action can be 'lock', 'sleep', or 'shutdown'.
    """
    try:
        normalized_action = action.strip().lower()
        if normalized_action not in {"lock", "sleep", "shutdown"}:
            return "Unknown power command, Sir. Use 'lock', 'sleep', or 'shutdown'."

        if normalized_action == "lock":
            subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"], check=True)
            return "The workstation has been locked, Sir."
        if normalized_action == "sleep":
            ok = ctypes.windll.powrprof.SetSuspendState(False, True, False)
            if not ok:
                return "Failed to enter sleep mode, Sir."
            return "Entering sleep mode, Sir."
        if normalized_action == "shutdown":
            subprocess.run(["shutdown", "/s", "/t", "0"], check=True)
            return "Shutting down the system. Goodbye, Sir."
        return "Unknown power command, Sir."
    except subprocess.CalledProcessError as e:
        return f"Failed to execute power command securely: {str(e)}"
    except Exception as e:
        return f"Error: {str(e)}"


@tool
def open_settings(setting_name: str) -> str:
    """
    Use this tool to instantly open specific Windows settings like 'bluetooth', 'wifi', or 'display'.
    """
    try:
        normalized = setting_name.strip().lower()
        settings_map = {
            "bluetooth": ("ms-settings:bluetooth", "Sir, the Bluetooth settings panel is now open on your screen."),
            "wifi": ("ms-settings:network-wifi", "Sir, I have opened the Wi-Fi settings."),
            "wi-fi": ("ms-settings:network-wifi", "Sir, I have opened the Wi-Fi settings."),
            "display": ("ms-settings:display", "Sir, the display settings are open."),
        }
        if normalized not in settings_map:
            return "I cannot find that setting panel, Sir. Supported: bluetooth, wifi, display."

        uri, message = settings_map[normalized]
        os.startfile(uri)
        return message
    except Exception as e:
        return f"Error opening settings: {str(e)}"
