from groq import Groq, AsyncGroq
from app.core.config import GROQ_API_KEY

_client: Groq | None = None
_async_client: AsyncGroq | None = None


def get_groq() -> Groq:
    global _client
    if _client is None:
        _client = Groq(api_key=GROQ_API_KEY)
    return _client


def get_async_groq() -> AsyncGroq:
    global _async_client
    if _async_client is None:
        _async_client = AsyncGroq(api_key=GROQ_API_KEY)
    return _async_client
