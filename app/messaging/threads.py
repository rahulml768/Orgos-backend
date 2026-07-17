"""
Short-lived conversation state for chat platforms.

Two things live here, both keyed by the platform's own ids and both deliberately
in-process:

  ThreadMemory — the turns of a conversation, so a thread is a real dialogue ("make it
  shorter" means something) instead of a series of strangers. A thread is a working
  session, not a record: the durable output of any turn (tasks, drafts, memory) is already
  persisted by the agent, so losing this on a restart costs continuity in an open thread,
  never work. That's what makes it safe to keep in memory and skip a migration.

  seen_event() — chat platforms redeliver a webhook if the ack was slow, and the same
  message arriving twice would run the work twice (two tasks, two posts). Dropping repeats
  by the platform's event id is the only thing standing between a retry and a double-post.
"""

from __future__ import annotations

import threading
import time

# A thread goes cold long before this; the TTL only bounds memory growth.
_TTL_SECONDS = 6 * 60 * 60
# Turns kept per thread. Alex re-summarises anything longer anyway, and a chat thread
# that runs past this is a new topic in practice.
_MAX_TURNS = 16
_MAX_THREADS = 500
_EVENT_TTL_SECONDS = 10 * 60


class _Expiring:
    """A dict with a TTL and a cap, safe across threads."""

    def __init__(self, ttl: float, cap: int):
        self._ttl = ttl
        self._cap = cap
        self._lock = threading.Lock()
        self._data: dict[str, tuple[float, object]] = {}

    def get(self, key: str, default=None):
        with self._lock:
            row = self._data.get(key)
            if not row:
                return default
            stamped, value = row
            if time.time() - stamped > self._ttl:
                self._data.pop(key, None)
                return default
            return value

    def put(self, key: str, value) -> None:
        with self._lock:
            self._data[key] = (time.time(), value)
            self._evict_locked()

    def claim(self, key: str) -> bool:
        """Take `key` if it is free. True on the first call, False afterwards. Test and
        set happen under one lock so concurrent callers can't both win."""
        with self._lock:
            row = self._data.get(key)
            fresh = row is not None and time.time() - row[0] <= self._ttl
            self._data[key] = (time.time(), True)
            self._evict_locked()
            return not fresh

    def _evict_locked(self) -> None:
        now = time.time()
        stale = [k for k, (t, _) in self._data.items() if now - t > self._ttl]
        for k in stale:
            self._data.pop(k, None)
        # Hard cap as a backstop: drop least-recently-written first.
        if len(self._data) > self._cap:
            ordered = sorted(self._data.items(), key=lambda kv: kv[1][0])
            for k, _ in ordered[: len(self._data) - self._cap]:
                self._data.pop(k, None)


_threads = _Expiring(_TTL_SECONDS, _MAX_THREADS)
_events = _Expiring(_EVENT_TTL_SECONDS, 5000)


def _key(platform: str, thread_id: str) -> str:
    return f"{platform}:{thread_id}"


def history(platform: str, thread_id: str) -> list[dict]:
    """The conversation so far, in the {role, content} shape the agent takes."""
    if not thread_id:
        return []
    return list(_threads.get(_key(platform, thread_id), []) or [])


def remember(platform: str, thread_id: str, user_text: str, reply_text: str) -> None:
    """Append one exchange to the thread."""
    if not thread_id:
        return
    k = _key(platform, thread_id)
    turns = list(_threads.get(k, []) or [])
    turns.append({"role": "user", "content": user_text})
    turns.append({"role": "assistant", "content": reply_text})
    _threads.put(k, turns[-_MAX_TURNS:])


def seen_event(platform: str, event_id: str) -> bool:
    """True if this exact delivery was already handled. Marks it seen as a side effect,
    so the check and the claim are one step and two concurrent retries can't both win."""
    if not event_id:
        return False
    return not _events.claim(_key(platform, event_id))
