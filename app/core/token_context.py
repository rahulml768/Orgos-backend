"""
ContextVar that carries (company_id, agent_id, department_id, model) through
each async/sync call stack without threading risk.

Set at agent run() start → read inside _llm_call → cleared automatically
when the async context exits (each request is its own context in FastAPI).
"""

from __future__ import annotations
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class AgentCallContext:
    company_id: str
    agent_id: str | None = None
    department_id: str | None = None


_ctx: ContextVar[AgentCallContext | None] = ContextVar("agent_call_ctx", default=None)


def set_agent_ctx(
    company_id: str,
    agent_id: str | None = None,
    department_id: str | None = None,
) -> None:
    _ctx.set(AgentCallContext(
        company_id=company_id,
        agent_id=agent_id,
        department_id=department_id,
    ))


def get_agent_ctx() -> AgentCallContext | None:
    return _ctx.get()


def clear_agent_ctx() -> None:
    _ctx.set(None)
