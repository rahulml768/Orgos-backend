"""Calling an async function from sync code that may or may not be inside a loop.

Most of this product is sync services, and the integrations layer is async. Bridging the
two with `asyncio.run` works from a background sweep and RAISES from a request handler,
because FastAPI's handlers are already running inside a loop:

    RuntimeError: asyncio.run() cannot be called from a running event loop

Which makes the bug shape specific and nasty: the code works everywhere it is tested from a
script, and fails only on the path a user actually takes. It cost a working Gmail
connection - identification ran from an async endpoint, raised, was caught as "could not
identify", and the account was marked expired on the strength of a failure that had nothing
to do with the account.

Three copies of this dance already existed - ads platform, approvals, the CEO agent - and a
fourth was about to be written. It belongs in one place, where the next caller finds it
instead of reinventing the half of it they happen to need.
"""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, TypeVar

T = TypeVar("T")


def run_async(coro: Awaitable[T]) -> T:
    """Run `coro` to completion and return its result, from anywhere.

    Outside a loop this is `asyncio.run`. Inside one it runs on a worker thread with a loop
    of its own, because the calling thread's loop cannot be re-entered and the caller is
    sync - there is nothing to await with.

    The thread is the cost, and it is worth it: the alternative is every call site deciding
    for itself, getting it right where it was tested and wrong where it runs.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)  # type: ignore[arg-type]

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()  # type: ignore[arg-type]


def run_async_safe(coro: Awaitable[T], default: Any = None, *, label: str = "") -> Any:
    """Same, but a failure is a value rather than an exception.

    For the callers where not being able to reach a vendor is a normal answer - "we could
    not identify this account right now" - and must not become an error the founder sees.
    """
    from app.core.logger import get_logger

    try:
        return run_async(coro)
    except Exception as e:
        get_logger(__name__).warning(f"async call failed{f' [{label}]' if label else ''}: {e}")
        return default
