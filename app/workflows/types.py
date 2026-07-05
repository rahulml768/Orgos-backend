"""Workflow step kinds — executor reads these from DB definition JSON."""

from __future__ import annotations

STEP_AGENT = "agent"
STEP_PARALLEL = "parallel"
STEP_APPROVAL = "approval"
STEP_DISCUSSION = "discussion"  # roundtable: agents propose, a lead synthesises one approach
STEP_REVIEW = "review"          # critique loop: a reviewer critiques, the worker revises
STEP_HUMAN_TASK = "human_task"  # a real teammate (not an AI agent) does the work manually
STEP_SPLIT_TASK = "split_task"  # divisible bulk work shared across AI + real teammates

RUN_PENDING = "pending"
RUN_RUNNING = "running"
RUN_WAITING_APPROVAL = "waiting_approval"
RUN_WAITING_TASK = "waiting_task"
RUN_COMPLETED = "completed"
RUN_FAILED = "failed"
RUN_CANCELLED = "cancelled"

STEP_PENDING = "pending"
STEP_RUNNING = "running"
STEP_DONE = "done"
STEP_SKIPPED = "skipped"
STEP_WAITING = "waiting_approval"
STEP_FAILED = "failed"
STEP_TAKEN_OVER = "taken_over"

RUN_TAKEN_OVER = "taken_over"

# Terminal run statuses — nothing should advance a run in one of these states.
RUN_TERMINAL = frozenset({RUN_COMPLETED, RUN_FAILED, RUN_CANCELLED, RUN_TAKEN_OVER})
