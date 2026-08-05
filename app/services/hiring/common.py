"""Shared pieces every hiring module needs: repository wiring and small pure helpers.

`HiringModule` is the composition root for this package. Each service takes its
repositories as constructor arguments and falls back to building its own, which is what
lets the facade construct all six around ONE set of repositories - and lets a test hand
in fakes without patching module globals or touching a database.

The rule for what lives here: something used by two or more modules, with no opinion of
its own about hiring. A helper that only one module calls belongs in that module, where
it can be read next to its caller.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from app.core.logger import get_logger
from app.repositories.requisition_repository import RequisitionRepository
from app.repositories.candidate_repository import CandidateRepository
from app.repositories.listing_repository import ListingRepository
from app.repositories.agent_repository import AgentRepository
from app.repositories.memory_repository import MemoryRepository
from app.db.client import supabase

log = get_logger(__name__)


class HiringModule:
    """Base for the hiring services: repositories in, nothing else.

    Every repository is optional and self-constructing. That is deliberate - a caller who
    just wants `CandidateService()` should not have to know which five repositories it
    happens to need today, while the facade and the tests can still inject their own.
    """

    def __init__(
        self,
        *,
        reqs: RequisitionRepository | None = None,
        cands: CandidateRepository | None = None,
        listings: ListingRepository | None = None,
        agents: AgentRepository | None = None,
        memory: MemoryRepository | None = None,
    ):
        self._reqs = reqs or RequisitionRepository()
        self._cands = cands or CandidateRepository()
        self._listings = listings or ListingRepository()
        self._agents = agents or AgentRepository()
        self._memory = memory or MemoryRepository()

    def _repos(self) -> dict:
        """This module's repositories, for handing to a sibling service.

        Read off the instance with `getattr` rather than from a stored copy, so a test
        that swaps `svc._cands` after construction is honoured by whatever it composes
        next, and one that never set `_agents` at all gets None and the default.
        """
        return {name: getattr(self, f"_{name}", None)
                for name in ("reqs", "cands", "listings", "agents", "memory")}


# ── Time ─────────────────────────────────────────────────────────────────────

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_dt(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    # Rows written before timezones were consistent would raise on comparison.
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ── Scorecard ────────────────────────────────────────────────────────────────

def merge_scorecard(cand: dict, key: str, value) -> dict:
    sc = dict(cand.get("scorecard") or {})
    sc[key] = value
    return sc


# ── Text ─────────────────────────────────────────────────────────────────────

def slugify_role(text: str) -> str:
    return "_".join((text or "").lower().split())[:60] or "specialist"


def role_match_key(title: str) -> str:
    """Normalize titles so 'SEO Analyst – Marketing' and 'Seo Analyst' collide."""
    t = (title or "").lower().replace("–", "-").replace("—", "-")
    t = re.sub(r"\s*-\s*marketing\s*$", "", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(t.split())


def norm_place(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


def norm_seniority(value: str | None) -> str:
    return " ".join((value or "").lower().split())


# ── Departments ──────────────────────────────────────────────────────────────

def dept_names(dept_ids: list) -> dict:
    """Team names for a batch of departments - one query, so a careers page with twenty
    roles doesn't make twenty round trips."""
    ids = [d for d in dict.fromkeys(dept_ids) if d]
    if not ids:
        return {}
    try:
        rows = supabase.table("departments").select("id,name").in_("id", ids).execute().data or []
        return {r["id"]: r.get("name") for r in rows}
    except Exception as e:
        log.info(f"department names lookup failed: {e}")
        return {}


def dept_name(dept_id: str) -> str:
    try:
        row = supabase.table("departments").select("name").eq("id", dept_id).maybe_single().execute()
        name = (row.data or {}).get("name") if row else None
        return name or "the target"
    except Exception:
        return "the target"
