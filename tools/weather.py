from urllib.parse import quote
import requests
from langchain_core.tools import tool


@tool
def get_weather(location: str) -> str:
    """
    Use this tool EXCLUSIVELY to get the CURRENT weather for a specific location.
    It does NOT provide multi-day forecasts.
    Pass only the name of the city as the location argument.
    """
    cleaned_location = location.strip()
    if not cleaned_location:
        return "Please provide a location for the weather forecast."

    try:
        safe_location = quote(cleaned_location)
        response = requests.get(
            f"https://wttr.in/{safe_location}?format=3",
            headers={"User-Agent": "curl/8.0"},
            timeout=10,
        )
        response.raise_for_status()
        result = response.text.strip()

        if not result or "unknown location" in result.lower() or "<html" in result.lower():
            return f"Could not find weather data for '{cleaned_location}'."

        return result
    except requests.RequestException:
        return "Weather service unavailable."
