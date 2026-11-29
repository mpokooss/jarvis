from datetime import datetime
from langchain_core.tools import tool


@tool
def get_time() -> str:
    """
    Returns the current date and time.
    ALWAYS call this tool when the user asks what time it is, what day it is, or for the current date.
    """
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")