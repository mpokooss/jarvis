from ddgs import DDGS
from langchain_core.tools import tool


@tool
def search_internet(query: str, search_type: str = "general") -> str:
    """
    Searches the internet for real-time information, news, and general/historical facts.
    Set search_type to 'news' for recent news, or 'general' for all other queries.
    """
    cleaned_query = query.strip()
    if not cleaned_query:
        return "Please provide a search query."

    mode = search_type.strip().lower()

    try:
        with DDGS() as ddgs:
            results = []
            if mode == "news":
                results = list(ddgs.news(cleaned_query, max_results=4, timelimit="w"))

            # Χρησιμοποιεί γενική αναζήτηση είτε αν ζητήθηκε 'general', είτε ως fallback αν δεν βρέθηκαν ειδήσεις
            if not results:
                results = list(ddgs.text(cleaned_query, max_results=4))

        if not results:
            return "No results found for this query."

        formatted_results = []
        for i, res in enumerate(results, 1):
            title = res.get("title", "Untitled")
            summary = res.get("body", "No summary available.")
            source = res.get("source") or res.get("href") or res.get("url", "Unknown source")
            formatted_results.append(
                f"Result {i}:\nTitle: {title}\nSummary: {summary}\nSource: {source}"
            )

        return "\n\n".join(formatted_results)
    except Exception as e:
        return f"Error occurred while searching: {str(e)}"