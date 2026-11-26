"""A provider that has just refused for credit or quota is left alone for a while.

Measured in production: Cerebras answered 402 ("payment required") and the 0G router 429
("credit limit exceeded") on every call, and every call still asked both - first Cerebras, then
0G, which takes about eight seconds to refuse - before reaching Groq. Ten seconds of dead air on
each step of a chat turn, each mail verdict, each briefing. A refusal like that does not clear in
a second; asking again on the next call is waiting for an answer that is known.

So a billing refusal benches the provider for fifteen minutes, and a benched provider fails at
once with an error the fallback chain already treats as billing - the next provider answers
without the wait. A plain rate limit does NOT bench it: that refusal is quick and clears in
seconds, and benching would send a minute of calls to the slowest provider instead. Gemini and
Grok carry their own version of this; this is the shared one for the rest.
"""

from __future__ import annotations

import time

from app.core.logger import get_logger

log = get_logger(__name__)

REST_BILLING_S = 900

_until: dict[str, float] = {}


def _billing(status: int, body: str) -> bool:
    text = (body or "").lower()
    return status == 402 or any(w in text for w in ("payment", "credit", "billing", "insufficient"))


def note_refusal(provider: str, status: int, body: str) -> None:
    """Bench `provider` when it refused for credit; any other error is left to the caller."""
    if status not in (400, 402, 403, 429) or not _billing(status, body):
        return
    now = time.monotonic()
    if now >= _until.get(provider, 0.0):
        log.error(f"{provider} refused ({status}, out of credit) - standing aside for "
                  f"{REST_BILLING_S}s; the next provider answers until then")
    _until[provider] = now + REST_BILLING_S


def refuse_if_resting(provider: str) -> None:
    """Raise at once while `provider` is benched - worded so the fallback chain moves on."""
    left = _until.get(provider, 0.0) - time.monotonic()
    if left > 0:
        raise RuntimeError(f"402 Payment Required - {provider} standing aside {int(left)}s "
                           f"after a billing refusal")


def is_resting(provider: str) -> bool:
    return _until.get(provider, 0.0) > time.monotonic()


def clear(provider: str | None = None) -> None:
    """Forget the bench (tests, or a key that was just topped up)."""
    if provider is None:
        _until.clear()
    else:
        _until.pop(provider, None)
