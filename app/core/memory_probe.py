"""Where the memory actually goes, measured in the process that runs out of it.

A hosted process that keeps growing gets diagnosed by guessing: someone reads the code,
picks the scariest-looking cache, caps it, redeploys, and finds out a day later whether
it was the one. This reports the two numbers that settle it instead - resident size, and
which lines of our own code are holding the most - from inside the running dyno, so the
answer arrives in the logs rather than from a theory.

Always on: the RSS line, which costs a file read every thirty minutes.

Opt-in (MEMORY_PROBE=1): tracemalloc, which records where each allocation came from.
It is off by default because it is not free - roughly 10-30% slower and a few tens of MB
of its own - and a diagnostic that makes the problem worse is the wrong default. Turn it
on when you are hunting, and off again once the line is found.

Reading the output:

  * RSS climbing tick after tick, never falling: something is retained. The tracemalloc
    delta names the file and line holding it.
  * RSS spiking to a peak and coming down: not a leak. A browser launch or an image
    render (both spike by hundreds of MB) landed on top of the baseline.
  * RSS climbing then flattening well above where it started: allocator fragmentation,
    normal for long-lived Python serving large short-lived strings. Restarting fixes it;
    so does keeping the biggest transients out of this process.
"""

import gc
import os
import threading
import tracemalloc

from app.core.logger import get_logger

log = get_logger(__name__)

PROBE_ENABLED = (os.getenv("MEMORY_PROBE", "") or "").strip().lower() in (
    "1", "true", "yes", "on",
)

#: Growth between two ticks worth naming names about, in MB.
GROWTH_MB_TO_REPORT = 25.0

_last_rss: float | None = None
_baseline: "tracemalloc.Snapshot | None" = None
_lock = threading.Lock()


def rss_mb() -> float | None:
    """Resident size of this process in MB, or None where it cannot be read."""
    try:  # Linux (Render, Docker, CI)
        with open("/proc/self/status", "r") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except Exception:
        pass
    try:  # Windows (local dev)
        import ctypes
        from ctypes import wintypes

        class _Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.windll.kernel32
        # Declared, not assumed: ctypes defaults a return type to C int, which truncates
        # the 64-bit pseudo-handle and makes the call fail silently with a zero reading.
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        read = kernel32.K32GetProcessMemoryInfo
        read.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
        read.restype = wintypes.BOOL

        counters = _Counters()
        counters.cb = ctypes.sizeof(_Counters)
        if read(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return counters.WorkingSetSize / (1024.0 * 1024.0)
    except Exception:
        pass
    return None


def start() -> None:
    """Begin recording allocations, if the probe is switched on."""
    global _baseline
    if not PROBE_ENABLED:
        log.info(f"memory probe: RSS only (set MEMORY_PROBE=1 for allocation traces). "
                 f"rss={_fmt(rss_mb())}")
        return
    try:
        tracemalloc.start(8)
        with _lock:
            _baseline = tracemalloc.take_snapshot()
        log.info(f"memory probe: tracing allocations. rss={_fmt(rss_mb())}")
    except Exception as e:
        log.warning(f"memory probe could not start tracing: {e}")


def _fmt(value: float | None) -> str:
    return f"{value:.1f}MB" if value is not None else "unknown"


def tick(label: str = "heartbeat") -> None:
    """One line per pass, and the top holders whenever it grew meaningfully.

    Never raises and never blocks the caller: a diagnostic that can break the thing it
    measures is worse than no diagnostic.
    """
    global _last_rss
    try:
        rss = rss_mb()
        grew = None if (rss is None or _last_rss is None) else rss - _last_rss
        log.info(
            f"[memory] {label} rss={_fmt(rss)}"
            + (f" change={grew:+.1f}MB" if grew is not None else "")
            + f" threads={threading.active_count()}"
            + f" gc_objects={len(gc.get_objects())}"
        )
        if rss is not None:
            _last_rss = rss
        if not PROBE_ENABLED or grew is None or grew < GROWTH_MB_TO_REPORT:
            return
        _report_growth(grew)
    except Exception as e:
        log.debug(f"memory probe tick failed: {e}")


def _report_growth(grew: float) -> None:
    """Name the lines of code holding the new memory, against the first snapshot."""
    with _lock:
        base = _baseline
    if base is None:
        return
    try:
        current = tracemalloc.take_snapshot()
    except Exception as e:
        log.debug(f"memory probe snapshot failed: {e}")
        return
    try:
        diff = current.compare_to(base, "lineno")
    except Exception as e:
        log.debug(f"memory probe compare failed: {e}")
        return
    log.warning(f"[memory] grew {grew:+.1f}MB since the last pass - biggest holders:")
    for stat in diff[:8]:
        frame = stat.traceback[0] if stat.traceback else None
        where = f"{frame.filename}:{frame.lineno}" if frame else "?"
        log.warning(f"[memory]   {stat.size_diff / 1048576:+.1f}MB "
                    f"({stat.count_diff:+d} objects) {where}")
