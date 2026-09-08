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
import re
import time

log = get_logger(__name__)

#: Room for a reasoning model to think AND answer. Mirrors the floor _llm_call applies to
#: Cerebras, because it is the same gpt-oss on the other side.
_MIN_BUDGET = 2000
_BUDGET_BY_EFFORT = {"low": 2000, "medium": 6000, "high": 16000}

#: What Groq will actually accept for reasoning_effort. Anything else is a 400, checked
#: before quota - so a wrong value fails on a healthy account and reads like an outage.
_GROQ_EFFORTS = frozenset({"none", "default", "low", "medium", "high"})

#: What Groq last said it had left this minute, read from its own rate-limit headers.
_TPM = {"remaining": None, "reset_at": 0.0, "blocked_until": 0.0}


#: "5.527s", "1m12s", "35m40.992s" - Groq states waits in this shape in headers and in
#: rate-limit messages alike. Parsed with a regex rather than a character walk: the walk
#: version tripped over the full stop that ends a sentence ("...try again in 35m40.992s.")
#: and raised inside the error handler, turning a handled rate limit into a crash.
_DUR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([hms])")


def _seconds(text: str) -> float:
    """Total seconds in a duration string. 0.0 when there is nothing to read."""
    mult = {"h": 3600.0, "m": 60.0, "s": 1.0}
    return sum(float(n) * mult[u] for n, u in _DUR_RE.findall(str(text or "")))


def _note_headroom(headers) -> None:
    """Remember what Groq reported. Best-effort - never breaks a good response."""
    try:
        left = headers.get("x-ratelimit-remaining-tokens")
        if left is None:
            return
        _TPM["remaining"] = int(float(left))
        secs = _seconds(headers.get("x-ratelimit-reset-tokens"))
        _TPM["reset_at"] = time.time() + min(max(secs, 1.0), 60.0)
    except Exception:
        pass


def has_headroom() -> bool:
    """False when Groq would queue or refuse the next call rather than answer it."""
    if time.time() < _TPM.get("blocked_until", 0.0):
        return False                             # refused outright - see note_refusal
    left = _TPM.get("remaining")
    if left is None:
        return True                              # nothing measured yet - let it try
    if time.time() >= _TPM.get("reset_at", 0.0):
        return True                              # the minute rolled over
    return left >= _MIN_BUDGET


def note_refusal(exc: Exception) -> None:
    """Remember a rate-limit REFUSAL, which the per-minute headers do not predict.

    The free tier has a daily ceiling as well as a per-minute one, and the daily one gives
    no warning: the headers still report tokens remaining this minute right up until the
    call comes back 429 for the rest of the day. Every caller then pays a failed round trip
    before its own fallback runs, on every call, for hours.

    Groq states when it will free up ("try again in 35m40.992s"), so that is used rather
    than guessed at - and capped, because a caller should retry Groq eventually even if the
    message ever changes shape.
    """
    text = str(exc)
    if "rate_limit" not in text and "429" not in text:
        return
    secs = _seconds(text.split("try again in")[-1][:40]) if "try again in" in text else 0.0
    _TPM["blocked_until"] = time.time() + min(max(secs, 60.0), 3600.0)
    log.warning(f"groq refused (rate limit) - standing aside for "
                f"{int(_TPM['blocked_until'] - time.time())}s")


def _prepare(kwargs: dict) -> dict:
    """Give a reasoning model room to think, without changing what the caller asked for."""
    from app.agents.ceo.agent import GROQ_MODEL          # lazy: ceo_agent imports us
    kwargs.setdefault("model", GROQ_MODEL)
    # Guarded on the family, not applied unconditionally: a non-reasoning model rejects
    # reasoning_effort outright, and someone will point GROQ_MODEL back at one.
    if "gpt-oss" in str(kwargs.get("model", "")):
        # Groq accepts none/default/low/medium/high and 400s on anything else - and it
        # validates the parameter before it checks quota, so an unsupported value fails
        # even on a healthy account. The agent's tool-picking turn asks for "minimal",
        # which is a real level on other providers and not one here, so every streaming
        # turn returned "I'm having trouble right now" with no tool call and no clue why.
        # Mapped rather than rejected: the caller wanted the cheapest thinking there is,
        # and "low" is what that means on this provider.
        effort = str(kwargs.get("reasoning_effort") or "low").lower()
        kwargs["reasoning_effort"] = effort if effort in _GROQ_EFFORTS else "low"
        floor = _BUDGET_BY_EFFORT.get(str(kwargs["reasoning_effort"]).lower(), _MIN_BUDGET)
        if (kwargs.get("max_tokens") or 0) < floor:
            kwargs["max_tokens"] = floor
    return kwargs


def _stand_in(kwargs: dict):
    """The configured primary, when Groq has nothing left. None if there isn't one at all.

    Returns a response in Groq's own shape - it is the same OpenAI schema, and the same
    gpt-oss-120b on Cerebras, so the caller cannot tell and does not need to.

    ANY configured primary is allowed to answer, not only a reasoning one. This used to
    refuse unless LLM_PROVIDER was in _REASONING_PROVIDERS, and that set exists to size a
    token budget - it was never a list of who may stand in. Measured consequence: with
    Groq's daily quota gone and a perfectly healthy Gemini configured as the primary,
    every routing call raised instead of asking Gemini, and the router fell back to
    keyword matching that sends "build a 5-email onboarding sequence" to chat. A weaker
    model answering is worse than the best model answering and enormously better than an
    exception, which is what the caller actually got.

    The one provider still refused is Groq itself: standing in for Groq with Groq is the
    call that just failed.
    """
    try:
        from app.agents.ceo.agent import (_llm_call, LLM_PROVIDER,
                                          _REASONING_PROVIDERS, _fallback_chain)
        provider = LLM_PROVIDER
        if provider == "groq":
            # STANDING IN FOR ITSELF IS NOT A FALLBACK - BUT RETURNING NOTHING IS WORSE.
            # This returned None here, and the caller's own comment says what happened
            # next: "else fall through and let Groq queue" - a call the breaker had just
            # proved cannot succeed. Measured across ten messages: 458 failed round-trips
            # to Groq and ten answers from it, with every one of those failures paid for
            # in front of a founder.
            #
            # `LLM_FALLBACKS` has been in the config the whole time and every caller walks
            # it manually AFTER paying for the failure. Walked here instead, the failure
            # is not paid for at all.
            provider = next((p for p in _fallback_chain() if p != "groq"), "")
            if not provider:
                return None                      # nothing configured to stand in
        kwargs.pop("model", None)
        if provider not in _REASONING_PROVIDERS:
            # _prepare adds reasoning_effort for gpt-oss, and its own comment says a
            # non-reasoning model rejects it outright - which is exactly what happened
            # the first time this stood in with Gemini: a 400 on every agent turn, so
            # widening the stand-in had swapped one dead path for another.
            kwargs.pop("reasoning_effort", None)
            # Worth saying out loud - the answer may be shaped differently from what a
            # reasoning model would have returned, and this line is what explains it.
            log.info(f"groq unavailable - standing in with {provider} "
                     f"(not a reasoning model)")
        else:
            log.info(f"groq out of tokens this minute - using {provider}")
        # NAMED, NOT INFERRED. Left as the default this re-read LLM_PROVIDER and called
        # groq again, which is the whole failure this function exists to avoid.
        return _llm_call(True, None, provider_override=provider, **kwargs)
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
        try:
            raw = self._inner.with_raw_response.create(**kwargs)
        except Exception as e:
            note_refusal(e)
            resp = _stand_in(dict(kwargs))
            if resp is not None:
                return resp
            raise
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
