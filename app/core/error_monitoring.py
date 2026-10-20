"""Error reporting to Sentry, on when SENTRY_DSN is set and a no-op otherwise.

Until now a crash or a provider refusal reached us only if someone read the logs. With a DSN
set, unhandled exceptions and ERROR-level log lines (the 402 from Gemini, the 432 from Tavily,
a failed agent step) arrive as alerts instead.
"""

from __future__ import annotations

import os

from app.core.logger import get_logger

log = get_logger(__name__)

# What a report must never carry: a founder's message, a customer's address, a token.
_SCRUB = ("authorization", "cookie", "x-api-key", "api_key", "access_token", "refresh_token",
          "password", "secret", "token")


def _scrub(event: dict, _hint) -> dict:
    """Drop request bodies and credential-looking fields before an event leaves the server."""
    req = event.get("request") or {}
    req.pop("data", None)
    req.pop("cookies", None)
    for bag in ("headers", "query_string"):
        value = req.get(bag)
        if isinstance(value, dict):
            req[bag] = {k: ("[removed]" if any(s in k.lower() for s in _SCRUB) else v)
                        for k, v in value.items()}
        elif bag == "query_string":
            req.pop(bag, None)
    return event


def init() -> bool:
    """Start Sentry if configured. True when it is on."""
    dsn = (os.getenv("SENTRY_DSN") or "").strip()
    if not dsn:
        return False
    try:
        import sentry_sdk
        sentry_sdk.init(
            dsn=dsn,
            environment=os.getenv("SENTRY_ENVIRONMENT") or os.getenv("RENDER_SERVICE_NAME") or "production",
            release=(os.getenv("RENDER_GIT_COMMIT") or "")[:12] or None,
            send_default_pii=False,
            traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE") or 0),
            before_send=_scrub,
        )
        log.info("Sentry error reporting is on")
        return True
    except Exception as e:
        log.warning(f"Sentry could not start: {e}")
        return False
