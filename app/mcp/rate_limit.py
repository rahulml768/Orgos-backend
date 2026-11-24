"""Per-IP request limits on the connector's sign-in endpoints.

/register, /authorize, /token and /revoke answer without a signed-in user - that is how
OAuth works - so nothing else stops one address from registering clients or opening
consent requests in a loop. This caps each address per endpoint, in a sliding window.

Two kinds of caller, two kinds of limit. /authorize is the person's own browser, so its
limit is tight. /register and /token come from the assistant's servers - every Claude user
arrives from Anthropic's small range of addresses - so their limits are wide: tight enough
to stop a loop from one machine, loose enough that a busy day for Claude is not a
throttled day for our users. Storage is bounded separately by the purge job.

In memory and per process, which matches how the backend runs (one uvicorn process).
"""

from __future__ import annotations

import json
import time
from collections import OrderedDict, deque

from app.core.logger import get_logger

log = get_logger(__name__)

#: path -> (requests allowed, per this many seconds), per client address.
RULES: dict[str, tuple[int, int]] = {
    "/authorize": (30, 600),
    "/register": (300, 3600),
    "/token": (1200, 600),
    "/revoke": (300, 600),
}
_MAX_KEYS = 50_000


def client_ip(scope) -> str:
    """The caller's address as nginx saw it. X-Real-IP is set by our proxy; the socket
    address is the proxy itself, so it is only the fallback for direct (local) calls."""
    headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers") or []}
    real = headers.get("x-real-ip") or (headers.get("x-forwarded-for") or "").split(",")[0]
    if real.strip():
        return real.strip()
    client = scope.get("client")
    return client[0] if client else "unknown"


class SignInRateLimit:
    """ASGI middleware: 429 with Retry-After once an address passes a path's limit."""

    def __init__(self, app, rules: dict[str, tuple[int, int]] | None = None, *, clock=time.monotonic):
        self.app = app
        self.rules = rules if rules is not None else RULES
        self.clock = clock
        self._hits: OrderedDict[tuple[str, str], deque] = OrderedDict()

    async def __call__(self, scope, receive, send):
        rule = self.rules.get(scope.get("path", "")) if scope.get("type") == "http" else None
        if rule is None:
            return await self.app(scope, receive, send)
        limit, window = rule
        key = (scope["path"], client_ip(scope))
        now = self.clock()
        hits = self._hits.pop(key, None) or deque()
        while hits and now - hits[0] >= window:
            hits.popleft()
        if len(hits) >= limit:
            self._hits[key] = hits
            retry = max(1, int(window - (now - hits[0])))
            log.warning(f"mcp rate limit: {key[1]} over {limit}/{window}s on {key[0]}")
            body = json.dumps({"error": "rate_limited",
                               "error_description": "Too many requests. Try again later."}).encode()
            await send({"type": "http.response.start", "status": 429,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"retry-after", str(retry).encode())]})
            return await send({"type": "http.response.body", "body": body})
        hits.append(now)
        self._hits[key] = hits
        while len(self._hits) > _MAX_KEYS:
            self._hits.popitem(last=False)
        return await self.app(scope, receive, send)
