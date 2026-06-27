"""Workflow step kinds — executor reads these from DB definition JSON."""

from __future__ import annotations

STEP_AGENT = "agent"
STEP_PARALLEL = "parallel"
STEP_APPROVAL = "approval"

RUN_PENDING = "pending"
RUN_RUNNING = "running"
RUN_WAITING_APPROVAL = "waiting_approval"
RUN_COMPLETED = "completed"
RUN_FAILED = "failed"
RUN_CANCELLED = "cancelled"

STEP_PENDING = "pending"
STEP_RUNNING = "running"
STEP_DONE = "done"
STEP_SKIPPED = "skipped"
STEP_WAITING = "waiting_approval"
STEP_FAILED = "failed"
