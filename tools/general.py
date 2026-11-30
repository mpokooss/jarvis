from langchain_core.tools import tool

from brain.time_utils import get_timezone_name, now_local


@tool
def get_time() -> str:
    """
    Returns the current local date and time.
    ALWAYS call this tool when the user asks what time it is, what day it is, or for the current date.
    """
    return f"{now_local().strftime('%Y-%m-%d %H:%M:%S')} ({get_timezone_name()})"
