"""
Shared, connection-pooled HTTP client.

Reusing one client keeps connections alive (keep-alive), so repeat requests to the
same host skip the TLS handshake (~100-300ms saved each). Big win for the website
crawler (many pages, one domain), Tavily searches and RSS fetches.

httpx.Client is thread-safe for concurrent requests, so it's safe to share across
the thread pools the agents use.
"""

import httpx

_client: httpx.Client | None = None

_LIMITS = httpx.Limits(max_keepalive_connections=20, max_connections=50, keepalive_expiry=30)
_DEFAULT_TIMEOUT = 20.0


def get_client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            timeout=_DEFAULT_TIMEOUT,
            follow_redirects=True,
            limits=_LIMITS,
            headers={"User-Agent": "Agentra/1.0"},
        )
    return _client


def close_client() -> None:
    global _client
    if _client is not None:
        try:
            _client.close()
        finally:
            _client = None
