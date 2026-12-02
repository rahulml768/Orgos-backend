"""Routine knobs, from the environment so each deployment can size its own workers."""
import os

#: Worker coroutines per process; processes can be added freely, leases keep them apart.
WORKERS = max(0, int(os.getenv("ROUTINE_WORKERS", "2")))
#: How long a claimed routine is held before another worker may take it over.
LEASE_SECONDS = max(120, int(os.getenv("ROUTINE_LEASE_SECONDS", "1200")))
#: How often an idle worker asks for due work.
POLL_SECONDS = max(5.0, float(os.getenv("ROUTINE_POLL_SECONDS", "30")))
#: Live routines (active or paused) one company may have.
MAX_ACTIVE = max(1, int(os.getenv("ROUTINE_MAX_ACTIVE", "10")))
TITLE_MAX = 120
BRIEF_MAX = 10000          # about 1,500 words; longer instructions belong in a document
