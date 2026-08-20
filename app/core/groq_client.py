"""The Groq client, with the two guards that every caller needs and none of them can see.

Both exist because of the same event: Groq retired the llama models this codebase was built
on. Everything it still serves that can call a tool is a REASONING model on an 8,000
tokens-per-minute free tier, and that breaks two assumptions that are spread across ~50 call
sites in a dozen files - too many to fix one at a time, and each new call site would arrive
with the same two bugs already in it.

    1. A reasoning model spends max_tokens THINKING before it writes. Callers that budgeted
       for the answer alone - correct for llama, and the natural thing to write - get an
       empty string back. They read that as "the model gave me no JSON" and fall through to
       a keyword guess, so an outage looks like bad judgement.

    2. At 8,000 TPM the budget is gone after four calls, and Groq then HOLDS the fifth
       rather than refusing it: measured 8-16s for a reply the same model returns in ~1s on
       Cerebras. Nothing in the failover chain reads success-after-fifteen-seconds as a
       failure, so it just makes the product slow for a reason no log explains.

So the guards live here, wrapped around the client itself, and every caller gets them by
doing nothing - including the fourteen that call this client directly instead of going
through ceo_agent._llm_call.
"""

from groq import Groq, AsyncGroq
from app.core.config import GROQ_API_KEY
from app.core.logger import get_logger
import time

log = get_logger(__name__)

#: Room for a reasoning model to think AND answer. Mirrors the floor _llm_call applies to
#: Cerebras, because it is the same gpt-oss on the other side.
_MIN_BUDGET = 2000
_BUDGET_BY_EFFORT = {"low": 2000, "medium": 6000, "high": 16000}

#: What Groq last said it had left this minute, read from its own rate-limit headers.
_TPM = {"remaining": None, "reset_at": 0.0}


def _note_headroom(headers) -> None:
    """Remember what Groq reported. Best-effort - never breaks a good response."""
    try:
        left = headers.get("x-ratelimit-remaining-tokens")
        if left is None:
            return
        _TPM["remaining"] = int(float(left))
        # Reset arrives as "5.527s" or "1m12s"; a coarse parse is enough, because all it
        # decides is when to trust Groq again.
        secs, num = 0.0, ""
        for ch in str(headers.get("x-ratelimit-reset-tokens") or ""):
            if ch.isdigit() or ch == ".":
                num += ch
            elif num:
                secs += float(num) * (60 if ch == "m" else 1)
                num = ""
        _TPM["reset_at"] = time.time() + min(max(secs, 1.0), 60.0)
    except Exception:
        pass


def has_headroom() -> bool:
    """False when Groq would queue the next call rather than answer it."""
    left = _TPM.get("remaining")
    if left is None:
        return True                              # nothing measured yet - let it try
    if time.time() >= _TPM.get("reset_at", 0.0):
        return True                              # the minute rolled over
    return left >= _MIN_BUDGET


def _prepare(kwargs: dict) -> dict:
    """Give a reasoning model room to think, without changing what the caller asked for."""
    from app.agents.ceo_agent import GROQ_MODEL          # lazy: ceo_agent imports us
    kwargs.setdefault("model", GROQ_MODEL)
    # Guarded on the family, not applied unconditionally: a non-reasoning model rejects
    # reasoning_effort outright, and someone will point GROQ_MODEL back at one.
    if "gpt-oss" in str(kwargs.get("model", "")):
        kwargs["reasoning_effort"] = kwargs.get("reasoning_effort") or "low"
        floor = _BUDGET_BY_EFFORT.get(str(kwargs["reasoning_effort"]).lower(), _MIN_BUDGET)
        if (kwargs.get("max_tokens") or 0) < floor:
            kwargs["max_tokens"] = floor
    return kwargs


def _stand_in(kwargs: dict):
    """The configured primary, when Groq has nothing left. None if there isn't a real one.

    Returns a response in Groq's own shape - it is the same OpenAI schema, and the same
    gpt-oss-120b on Cerebras, so the caller cannot tell and does not need to.
    """
    try:
        from app.agents.ceo_agent import _llm_call, LLM_PROVIDER, _REASONING_PROVIDERS
        if LLM_PROVIDER == "groq" or LLM_PROVIDER not in _REASONING_PROVIDERS:
            return None                          # no comparable stand-in configured
        kwargs.pop("model", None)
        log.info(f"groq out of tokens this minute - using {LLM_PROVIDER}")
        return _llm_call(True, None, **kwargs)
    except Exception as e:
        log.debug(f"stand-in provider unavailable: {e}")
        return None


class _Completions:
    def __init__(self, inner):
        self._inner = inner

    def create(self, **kwargs):
        kwargs = _prepare(kwargs)
        if not has_headroom():
            resp = _stand_in(dict(kwargs))
            if resp is not None:
                return resp                      # else fall through and let Groq queue
        raw = self._inner.with_raw_response.create(**kwargs)
        _note_headroom(raw.headers)
        return raw.parse()

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _AsyncCompletions:
    """The floor, but deliberately not the reroute.

    Both async Groq call sites are the LAST rung of a provider chain that has already tried
    the primary - reaching them means the primary just failed. Standing in with it there
    would retry something known to be down, so the async path takes the wait rather than
    the wrong provider. The floor still applies: an empty reply is wrong at any speed.
    """

    def __init__(self, inner):
        self._inner = inner

    async def create(self, **kwargs):
        kwargs = _prepare(kwargs)
        raw = await self._inner.with_raw_response.create(**kwargs)
        _note_headroom(raw.headers)
        return raw.parse()

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _Chat:
    def __init__(self, inner, is_async: bool):
        self._inner = inner
        self.completions = (_AsyncCompletions if is_async else _Completions)(inner.completions)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _Guarded:
    """Everything the real client does, with chat.completions.create guarded."""

    def __init__(self, inner, is_async: bool = False):
        self._inner = inner
        self.chat = _Chat(inner.chat, is_async)

    def __getattr__(self, name):
        return getattr(self._inner, name)


_client: _Guarded | None = None
_async_client: _Guarded | None = None


def get_groq() -> Groq:
    global _client
    if _client is None:
        _client = _Guarded(Groq(api_key=GROQ_API_KEY))
    return _client


def get_async_groq() -> AsyncGroq:
    global _async_client
    if _async_client is None:
        _async_client = _Guarded(AsyncGroq(api_key=GROQ_API_KEY), is_async=True)
    return _async_client
