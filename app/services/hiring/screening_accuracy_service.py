"""Was the automatic screening any good?

The tick reads every applicant within half an hour and gives each a score. Nothing has
ever checked those scores against what actually happened, so the claim that it helps has
been resting on the two examples used to build it. That is not evidence, and the failure
it hides is the one that matters: a filter that quietly scores good people low does not
look broken from the inside. It looks like a quiet week.

The evidence already exists. Every automatic screen is stored with who gave it, and every
candidate eventually reaches a decision a person made. Comparing the two is arithmetic.

The number this is really for is the one in the bottom-left: people the pass scored LOW
and the company hired anyway. A false positive costs a human ten minutes reading a CV. A
false negative costs a hire, and nobody ever finds out - which is why it is the only one
worth designing the report around.

And it refuses to answer early. A percentage computed from three decisions is not a small
sample, it is a wrong answer with a decimal point on it, and it will be quoted long after
the caveat is forgotten.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.repositories.candidate_repository import CandidateRepository
from app.repositories.requisition_repository import RequisitionRepository

log = get_logger(__name__)

#: Stages that mean the company decided it wanted this person.
WANTED = frozenset({"offer", "hired", "deployed", "onboarded"})
#: And the one that means it did not.
NOT_WANTED = frozenset({"rejected"})

#: Below this, the split is reported as counts and no rate is given. Ten is not a
#: statistically satisfying number - it is the point at which a rate stops being actively
#: misleading, and it is chosen to be honest about that rather than to look rigorous.
MIN_DECISIONS = 10


class ScreeningAccuracyService:

    def __init__(self) -> None:
        self._cands = CandidateRepository()
        self._reqs = RequisitionRepository()

    def review(self, company_id: str) -> dict:
        rows = self._all_candidates(company_id)

        judged, missed, agreed_out, agreed_in, over = [], [], [], [], []
        pending = 0
        for c in rows:
            screen = (c.get("scorecard") or {}).get("screen") or {}
            if screen.get("by") != "tick":
                continue                       # a person's own screen proves nothing here
            judged.append(c)

            stage = c.get("stage")
            passed = not screen.get("awaiting_human")
            if stage in WANTED:
                (agreed_in if passed else missed).append(c)
            elif stage in NOT_WANTED:
                (over if passed else agreed_out).append(c)
            else:
                pending += 1

        decided = len(agreed_in) + len(agreed_out) + len(missed) + len(over)
        out = {
            "screened_automatically": len(judged),
            "still_open": pending,
            "decided": decided,
            "agreed": len(agreed_in) + len(agreed_out),
            "passed_and_wanted": len(agreed_in),
            "held_and_rejected": len(agreed_out),
            "passed_but_rejected": len(over),
            "held_but_hired": len(missed),
            "missed_people": [self._describe(c) for c in missed[:10]],
        }

        if decided < MIN_DECISIONS:
            out["verdict"] = (
                f"Not enough to judge yet - {decided} decision(s) have been made about "
                f"candidates this screened, and a rate from that many would be a guess "
                f"with a decimal point on it. Ask again after about {MIN_DECISIONS}.")
            out["rate"] = None
            return out

        out["rate"] = round(out["agreed"] / decided, 2)
        if missed:
            out["verdict"] = (
                f"{len(missed)} person(s) this pass scored low were hired anyway. That is "
                f"the expensive direction: nobody finds out about the ones it filters out, "
                f"so this number is the one to watch. Read the names below and see whether "
                f"the reasoning was wrong or the role spec was.")
        else:
            out["verdict"] = (
                f"Agreed with the human decision on {out['agreed']} of {decided}, and it has "
                f"not yet scored low anyone the company went on to want.")
        return out

    # ── Pieces ───────────────────────────────────────────────────────────────

    def _all_candidates(self, company_id: str) -> list:
        rows = []
        for req in self._reqs.list_for_company(company_id, limit=200) or []:
            rows.extend(self._cands.list_for_requisition(req["id"]))
        return rows

    def _describe(self, cand: dict) -> dict:
        """Enough to go and look, not a summary that replaces looking."""
        screen = (cand.get("scorecard") or {}).get("screen") or {}
        return {
            "candidate_id": cand.get("id"),
            "name": cand.get("name"),
            "stage": cand.get("stage"),
            "screen_score": screen.get("score"),
            "screen_said": (screen.get("notes") or "")[:300],
        }
