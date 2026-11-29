import os
from dotenv import load_dotenv
from langchain_groq import ChatGroq

load_dotenv()

DEFAULT_MODEL = "openai/gpt-oss-120b"


def get_llm():
    """Φορτώνει το μοντέλο μέσω του δικτύου της Groq."""
    api_key = os.getenv("GROQ_API_KEY")

    if not api_key:
        raise ValueError("Δεν βρέθηκε το GROQ_API_KEY. Σιγουρέψου ότι υπάρχει στο αρχείο .env")

    model_name = os.getenv("GROQ_MODEL", DEFAULT_MODEL)

    llm = ChatGroq(
        api_key=api_key,
        model=model_name,
        temperature=0.1,
        max_retries=2,
        timeout=30,
    )

    return llm