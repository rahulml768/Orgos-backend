from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


#: The order a candidate moves through. These numbers are what "a stage that never
#: happened" means, and they are the only reason the guard below can say anything useful.
STAGE_ORDER: dict[str, int] = {
    "sourced": 0,
    "screened": 1,
    "interviewed": 2,
    "offer": 3,
    "hired": 4,
    "deployed": 5,
    "onboarded": 6,
}

#: Ends of the road, reachable from anywhere. People withdraw and get rejected at every
#: stage, and a vendor's agent can fail its test the moment it is switched on.
TERMINAL_STAGES = frozenset({"rejected", "withdrawn"})

#: Kinds the ordering does not describe. A native agent is BUILT to a spec, not selected
#: from a field - there is no pool to source it from and no interview that would tell you
#: anything its own spec does not. Its path really is add → offer → deploy, so holding it
#: to a pipeline meant for candidates being compared would refuse a correct sequence.
UNASSESSED_KINDS = frozenset({"native_agent"})


def stage_refusal(current: str | None, target: str, *, kind: str | None = None) -> str | None:
    """Why this move is not allowed, or None if it is.

    One rule: a candidate cannot jump forward over a stage that never happened. An offer to
    someone nobody interviewed is not a fast pipeline, it is a record of a decision that was
    never made - and once it is written, no report built on it can be corrected, because
    nobody can see which step is missing.

    Moving backwards is allowed on purpose: an offer gets pulled back for another round, a
    reference falls over. So is rejecting or withdrawing from anywhere.
    """
    if target in TERMINAL_STAGES:
        return None
    if target not in STAGE_ORDER:
        return f"unknown stage '{target}'"
    if kind in UNASSESSED_KINDS:
        return None
    now = STAGE_ORDER.get(current or "sourced", 0)
    if current in TERMINAL_STAGES:
        now = 0                  # reconsidering someone starts them over, not mid-pipeline
    if STAGE_ORDER[target] > now + 1:
        missing = sorted({s for s, i in STAGE_ORDER.items() if now < i < STAGE_ORDER[target]},
                         key=lambda s: STAGE_ORDER[s])
        return (f"cannot move from '{current or 'sourced'}' to '{target}' - "
                f"{' then '.join(missing) or 'a stage'} never happened")
    return None


class CandidateRepository(BaseRepository):
    """A candidate = a listing/person being run through one requisition's pipeline."""

    def __init__(self):
        super().__init__("candidates")

    def create_candidate(self, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Candidate create failed: {e}")
            return None

    def list_for_requisition(self, requisition_id: str, stage: str | None = None) -> list:
        try:
            q = self._db.table(self._table).select("*").eq("requisition_id", requisition_id)
            if stage:
                q = q.eq("stage", stage)
            return q.order("created_at", desc=True).execute().data or []
        except Exception as e:
            log.warning(f"Candidate list failed: {e}")
            return []

    def list_for_listing(self, listing_id: str) -> list:
        """Every application this person has ever made - the pool record is what ties
        their separate candidate rows together."""
        try:
            return (self._db.table(self._table).select("*")
                    .eq("listing_id", listing_id)
                    .order("created_at", desc=True).execute().data) or []
        except Exception as e:
            log.warning(f"Candidate history lookup failed: {e}")
            return []

    def list_for_listings(self, listing_ids: list) -> list:
        """History for a batch of people at once - a pipeline board asks about every
        candidate on it, and that should not be one query each."""
        ids = [i for i in dict.fromkeys(listing_ids) if i]
        if not ids:
            return []
        try:
            return (self._db.table(self._table).select("id,listing_id,requisition_id,stage")
                    .in_("listing_id", ids).execute().data) or []
        except Exception as e:
            log.warning(f"Candidate batch history lookup failed: {e}")
            return []

    def list_for_company(self, company_id: str, limit: int = 2000) -> list:
        """Every candidate in the workspace, newest first.

        Only the columns the board's headline numbers are counted from. Résumé text lives
        in `profile` and would make this the heaviest query on the page for data no
        counter reads.
        """
        try:
            return (self._db.table(self._table)
                    .select("id,requisition_id,stage,kind,source,created_at,updated_at,"
                            "screen_score,interview_score,scorecard")
                    .eq("company_id", company_id)
                    .order("created_at", desc=True).limit(limit).execute().data) or []
        except Exception as e:
            log.warning(f"Candidate company list failed: {e}")
            return []

    def stage_counts_for_requisitions(self, requisition_ids: list) -> dict:
        """{requisition_id: {"total": n, "by_stage": {...}}} in one round trip.

        The board shows a candidate count on every requisition card. One query per card
        is how a list of twenty roles turns into twenty round trips.
        """
        ids = [i for i in dict.fromkeys(requisition_ids) if i]
        if not ids:
            return {}
        try:
            rows = (self._db.table(self._table).select("requisition_id,stage")
                    .in_("requisition_id", ids).execute().data) or []
        except Exception as e:
            log.warning(f"Candidate count lookup failed: {e}")
            return {}
        out: dict[str, dict] = {}
        for row in rows:
            bucket = out.setdefault(row["requisition_id"], {"total": 0, "by_stage": {}})
            stage = row.get("stage") or "sourced"
            bucket["total"] += 1
            bucket["by_stage"][stage] = bucket["by_stage"].get(stage, 0) + 1
        return out

    def companies_with_waiting(self, stages: tuple) -> list:
        """Which companies have anyone sitting at these stages - one round trip.

        The scheduled pass used to ask every company in turn whether it had work, which
        on a link where a single query costs most of a second meant nine round trips to
        learn that eight companies had nothing. The candidates already know which
        companies matter, so they are asked once instead.
        """
        try:
            rows = (self._db.table(self._table).select("company_id")
                    .in_("stage", list(stages)).execute().data) or []
        except Exception as e:
            log.warning(f"Candidate waiting-company lookup failed: {e}")
            return []
        return list(dict.fromkeys(r["company_id"] for r in rows if r.get("company_id")))

    def waiting_at(self, company_id: str, stage: str, limit: int = 50) -> list:
        """Candidates sitting at one stage, longest-waiting first.

        Oldest first is the whole point: whoever applied on Friday should be looked at
        before whoever applied this morning. Newest-first - the order every other listing
        here uses, because a person browsing wants the latest - would quietly starve the
        exact candidate who has been waiting longest.
        """
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("stage", stage)
                    .order("created_at", desc=False).limit(limit).execute().data) or []
        except Exception as e:
            log.warning(f"Candidate stage lookup failed: {e}")
            return []

    def patch(self, candidate_id: str, data: dict) -> dict | None:
        # Every stage write in the product goes through here, which is the point: a guard
        # any caller can route around only guards the callers that remember it, and the
        # ones written next year will not. Callers that want to explain the refusal check
        # stage_refusal themselves first - this is the backstop underneath them.
        if "stage" in data:
            row = self.get_by_id(candidate_id) or {}
            why = stage_refusal(row.get("stage"), data["stage"], kind=row.get("kind"))
            if why:
                log.warning(f"stage refused for candidate {candidate_id}: {why}")
                return None
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        try:
            res = self._db.table(self._table).update(data).eq("id", candidate_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Candidate patch failed: {e}")
            return None
