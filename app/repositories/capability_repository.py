"""
Capability Registry (Phase 1) — tracks how well each agent performs per capability.

Scores are an exponential moving average on a 0–10 scale, seeded at a neutral 5.0.
Each task outcome (approval accepted / rejected, workflow completed) nudges the
score for the relevant capability tag. Routing does NOT consume this yet — it
exists so data starts accumulating before there are multiple same-role agents.
"""

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

# EMA weight for each new outcome. 0.3 → recent results matter but one bad task
# can't tank an otherwise-strong agent.
_ALPHA = 0.3
_SEED = 5.0

# Outcome → target value the score moves toward.
_OUTCOME_TARGET = {
    "accepted": 10.0,
    "completed": 7.0,   # finished, but no explicit human approval signal
    "rejected": 0.0,
}


class CapabilityRepository(BaseRepository):

    def __init__(self):
        super().__init__("agent_capabilities")

    def record_outcome(
        self,
        company_id: str,
        agent_id: str,
        capability_tag: str,
        outcome: str,
        *,
        department_id: str | None = None,
    ) -> dict | None:
        """Fold one task outcome into the agent's EMA score for a capability tag.
        Best-effort: never raises into the caller's hot path."""
        tag = (capability_tag or "").strip().lower().replace(" ", "_")
        if not agent_id or not tag or outcome not in _OUTCOME_TARGET:
            return None

        target = _OUTCOME_TARGET[outcome]
        try:
            existing = (
                self._db.table(self._table)
                .select("id, score, sample_count")
                .eq("agent_id", agent_id)
                .eq("capability_tag", tag)
                .limit(1)
                .execute()
                .data
            )
        except Exception as e:
            log.warning(f"capability lookup failed: {e}")
            return None

        if existing:
            row = existing[0]
            old = float(row.get("score") or _SEED)
            new_score = old + _ALPHA * (target - old)
            patch = {
                "score": round(new_score, 2),
                "sample_count": int(row.get("sample_count") or 0) + 1,
                "last_outcome": outcome,
                "updated_at": "now()",
            }
            try:
                res = self._db.table(self._table).update(patch).eq("id", row["id"]).execute()
                return res.data[0] if res.data else None
            except Exception as e:
                log.warning(f"capability update failed: {e}")
                return None

        # First outcome for this (agent, tag): blend the seed with the target.
        first_score = _SEED + _ALPHA * (target - _SEED)
        record = {
            "company_id": company_id,
            "agent_id": agent_id,
            "capability_tag": tag,
            "score": round(first_score, 2),
            "sample_count": 1,
            "last_outcome": outcome,
        }
        if department_id:
            record["department_id"] = department_id
        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"capability insert failed: {e}")
            return None

    # ── Read side (for future routing — unused for now) ───────────────────────

    def best_for_tag(
        self, company_id: str, capability_tag: str, *, min_samples: int = 3,
    ) -> dict | None:
        """Highest-scoring agent for a tag, once it has enough samples to trust.
        Returns None when no agent meets the confidence bar — caller should then
        fall back to plain role routing."""
        tag = (capability_tag or "").strip().lower().replace(" ", "_")
        if not tag:
            return None
        try:
            rows = (
                self._db.table(self._table)
                .select("agent_id, score, sample_count")
                .eq("company_id", company_id)
                .eq("capability_tag", tag)
                .gte("sample_count", min_samples)
                .order("score", desc=True)
                .limit(1)
                .execute()
                .data
            )
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"best_for_tag failed: {e}")
            return None

    def tags_for_company(self, company_id: str, limit: int = 40) -> list[str]:
        """Distinct capability tags already in use for this company — used to keep
        LLM-derived tags consistent over time (reuse before coining new ones)."""
        try:
            rows = (
                self._db.table(self._table)
                .select("capability_tag")
                .eq("company_id", company_id)
                .order("updated_at", desc=True)
                .limit(200)
                .execute()
                .data or []
            )
            seen: list[str] = []
            for r in rows:
                t = (r.get("capability_tag") or "").strip()
                if t and t not in seen:
                    seen.append(t)
                if len(seen) >= limit:
                    break
            return seen
        except Exception as e:
            log.warning(f"tags_for_company failed: {e}")
            return []

    def for_agent(self, agent_id: str) -> list:
        """All capability scores for one agent (e.g. for a profile/debug view)."""
        if not agent_id:
            return []
        try:
            return (
                self._db.table(self._table)
                .select("capability_tag, score, sample_count, last_outcome, updated_at")
                .eq("agent_id", agent_id)
                .order("score", desc=True)
                .execute()
                .data or []
            )
        except Exception as e:
            log.warning(f"for_agent failed: {e}")
            return []
