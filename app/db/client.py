"""
Supabase client - thread-local.

The supabase/postgrest sync client talks HTTP/2 over a single connection whose
state is NOT thread-safe (concurrent access raises 'deque mutated during
iteration' / ConnectionTerminated). Under load - multiple concurrent requests,
or our own thread pools - sharing one client corrupts in-flight requests.

So we give every thread its own client (its own connection). Construction is
cheap (no network), thread pools are bounded, and `supabase` stays a drop-in:
`supabase.table(...)`, `.rpc(...)`, `.auth` all resolve to the calling thread's
client transparently.
"""

import threading
from supabase import create_client, Client
from app.core.config import SUPABASE_URL, SUPABASE_KEY

_local = threading.local()


def _client() -> Client:
    c = getattr(_local, "client", None)
    if c is None:
        c = create_client(SUPABASE_URL, SUPABASE_KEY)
        _local.client = c
    return c


class _SupabaseProxy:
    """Forwards every attribute access to the current thread's client."""
    def __getattr__(self, name):
        return getattr(_client(), name)


supabase: Client = _SupabaseProxy()  # type: ignore[assignment]
