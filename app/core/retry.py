"""Shared retry helper - one bounded-retry policy for the whole backend.

Workflow-step execution and integration-action calls each used to hand-roll
their own ad-hoc retry loop. This gives every caller the same behavior instead:
retry a failing operation up to `max_retries` times (2 by default - 3 attempts
total), with a short linear backoff between attempts, and an optional
`should_retry` predicate so callers can skip retrying errors that will never
succeed on a second try (e.g. "integration not connected").
"""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, TypeVar

from app.core.logger import get_logger

log = get_logger(__name__)

T = TypeVar("T")

DEFAULT_MAX_RETRIES = 2
DEFAULT_BACKOFF_SECONDS = 2.0


def run_with_retries(
    fn: Callable[[], T],
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
    should_retry: Callable[[Exception], bool] | None = None,
    label: str = "operation",
) -> T:
    """Call fn(), retrying on exception up to max_retries times.

    should_retry(exc) - return False to raise immediately without retrying
    (e.g. a permanent "not connected" failure). Defaults to retrying any
    exception.
    """
    attempt = 0
    while True:
        try:
            return fn()
        except Exception as e:
            if should_retry is not None and not should_retry(e):
                raise
            if attempt >= max_retries:
                log.warning(f"{label}: giving up after {attempt + 1} attempt(s) - {e}")
                raise
            attempt += 1
            log.warning(f"{label}: attempt {attempt} failed ({e}) - retrying…")
            if backoff_seconds:
                time.sleep(backoff_seconds * attempt)


async def arun_with_retries(
    fn: Callable[[], Awaitable[T]],
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
    should_retry: Callable[[Exception], bool] | None = None,
    label: str = "operation",
) -> T:
    """Async twin of run_with_retries - same policy, non-blocking backoff
    (asyncio.sleep) so it doesn't stall the event loop while waiting."""
    attempt = 0
    while True:
        try:
            return await fn()
        except Exception as e:
            if should_retry is not None and not should_retry(e):
                raise
            if attempt >= max_retries:
                log.warning(f"{label}: giving up after {attempt + 1} attempt(s) - {e}")
                raise
            attempt += 1
            log.warning(f"{label}: attempt {attempt} failed ({e}) - retrying…")
            if backoff_seconds:
                await asyncio.sleep(backoff_seconds * attempt)
