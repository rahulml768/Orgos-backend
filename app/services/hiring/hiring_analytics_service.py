"""
Hiring funnel analytics - where candidates fall out, how long a hire takes, and which
sources actually produce hires.

Everything here is computed from what the pipeline recorded, never from what it could
plausibly have been. Two rules follow from that, and they are the reason this file is
not simply a set of averages:

  * A duration is only measured when both of its endpoints were actually timestamped.
    Rows that were not are counted and reported as `not_measurable`, so a median built
    from four of forty candidates can never read as if it described all forty.
  * A rate is always returned beside the counts it came from. "50% of applicants get
    hired" is a very different statement when it is one of two.

Median rather than mean throughout: one candidate who sat in a pipeline for eight months
should not move the number everyone reads.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.repositories.requisition_repository import RequisitionRepository
from app.repositories.candidate_repository import CandidateRepository
from app.core.logger import get_logger

log = get_logger(__name__)

# The funnel in order. Each step is defined by something the pipeline WROTE, not by the
# stage a candidate happens to be sitting in - a hired candidate was screened, and a
# rejected one still went through whatever stages happened before the rejection.
_HIRED_STAGES = ("hired", "deployed", "onboarded")
_POST_OFFER_STAGES = ("offer",) + _HIRED_STAGES


class HiringAnalyticsService:

    def __init__(self):
        self._reqs = RequisitionRepository()
        self._cands = CandidateRepository()

    # ── Public ────────────────────────────────────────────────────────────────

    def report(self, company_id: str, requisition_id: str | None = None) -> dict:
        reqs = self._reqs.list_for_company(company_id, limit=200)
        if requisition_id:
            reqs = [r for r in reqs if r.get("id") == requisition_id]

        candidates: list[dict] = []
        for r in reqs:
            for c in self._cands.list_for_requisition(r["id"]):
                candidates.append({**c, "_req": r})

        return {
            "requisitions": len(reqs),
            "candidates": len(candidates),
            "funnel": self._funnel(candidates),
            "time_to_hire": self._time_to_hire(candidates),
            "sources": self._sources(candidates),
            "stalls": self._stalls(reqs, candidates),
        }

    # ── Funnel ────────────────────────────────────────────────────────────────

    def _funnel(self, candidates: list[dict]) -> dict:
        applied = len(candidates)
        screened = sum(1 for c in candidates if _scorecard(c).get("screen"))
        interviewed = sum(1 for c in candidates if _scorecard(c).get("interview"))
        offered = sum(1 for c in candidates
                      if _scorecard(c).get("offer") or c.get("stage") in _POST_OFFER_STAGES)
        hired = sum(1 for c in candidates if c.get("stage") in _HIRED_STAGES)

        steps = [("applied", applied), ("screened", screened), ("interviewed", interviewed),
                 ("offered", offered), ("hired", hired)]
        out = []
        for i, (name, count) in enumerate(steps):
            previous = steps[i - 1][1] if i else None
            out.append({
                "stage": name,
                "count": count,
                # Conversion from the step before, not from the top: "how many of the
                # people we interviewed got an offer" is the question a recruiter fixes.
                "from_previous_pct": _pct(count, previous) if previous else None,
                "from_applied_pct": _pct(count, applied) if i else None,
            })
        return {
            "steps": out,
            "rejected": sum(1 for c in candidates if c.get("stage") == "rejected"),
            "withdrawn": sum(1 for c in candidates if c.get("stage") == "withdrawn"),
            # The biggest single drop, which is the only part of a funnel worth acting on.
            "biggest_drop": _biggest_drop(steps),
        }

    # ── Time to hire ──────────────────────────────────────────────────────────

    def _time_to_hire(self, candidates: list[dict]) -> dict:
        """Days from a candidate entering the pipeline to being hired, plus how long each
        leg took. A leg is skipped, not guessed, when either end was never timestamped."""
        overall: list[float] = []
        legs: dict[str, list[float]] = {"to_screen": [], "to_interview": [],
                                        "to_offer": [], "to_hire": []}
        not_measurable = 0

        for c in candidates:
            if c.get("stage") not in _HIRED_STAGES:
                continue
            sc = _scorecard(c)
            applied_at = _dt(c.get("created_at"))
            hired_at = _dt((sc.get("deploy") or {}).get("at")) or _dt((sc.get("onboard") or {}).get("at"))
            if not applied_at or not hired_at:
                # Pipelines that ran before deploy was timestamped land here. Counting
                # them with a made-up endpoint is exactly the error this file exists to
                # avoid, so they are declared instead.
                not_measurable += 1
                continue
            overall.append(_days(applied_at, hired_at))

            screen_at = _dt((sc.get("screen") or {}).get("at"))
            interview_at = _dt((sc.get("interview") or {}).get("at"))
            offer_at = _dt((sc.get("offer") or {}).get("at"))
            _leg(legs["to_screen"], applied_at, screen_at)
            _leg(legs["to_interview"], screen_at, interview_at)
            _leg(legs["to_offer"], interview_at, offer_at)
            _leg(legs["to_hire"], offer_at, hired_at)

        return {
            "median_days": _median(overall),
            "fastest_days": round(min(overall), 1) if overall else None,
            "slowest_days": round(max(overall), 1) if overall else None,
            "measured_hires": len(overall),
            "not_measurable": not_measurable,
            "stages": {name: {"median_days": _median(values), "measured": len(values)}
                       for name, values in legs.items()},
        }

    # ── Source effectiveness ──────────────────────────────────────────────────

    def _sources(self, candidates: list[dict]) -> list:
        """Which channels produce hires, not just applications. A source with a hundred
        applicants and no hires is a cost, and only this view shows it."""
        buckets: dict[str, dict] = {}
        for c in candidates:
            key = (c.get("source") or "unknown").strip() or "unknown"
            b = buckets.setdefault(key, {"source": key, "applied": 0, "screened": 0,
                                         "interviewed": 0, "hired": 0})
            sc = _scorecard(c)
            b["applied"] += 1
            b["screened"] += 1 if sc.get("screen") else 0
            b["interviewed"] += 1 if sc.get("interview") else 0
            b["hired"] += 1 if c.get("stage") in _HIRED_STAGES else 0

        out = list(buckets.values())
        for b in out:
            b["hire_rate_pct"] = _pct(b["hired"], b["applied"])
        # Most hires first; applications break the tie, so a source that has produced
        # nothing yet never outranks one that has.
        out.sort(key=lambda b: (b["hired"], b["applied"]), reverse=True)
        return out

    # ── Stalls ────────────────────────────────────────────────────────────────

    def _stalls(self, reqs: list[dict], candidates: list[dict], days: int = 14) -> list:
        """Open requisitions nothing has happened on. The most common way a hire is lost
        is not a bad decision - it is no decision, on a req everyone stopped looking at."""
        now = datetime.now(timezone.utc)
        by_req: dict[str, list[dict]] = {}
        for c in candidates:
            by_req.setdefault(c.get("requisition_id"), []).append(c)

        out = []
        for r in reqs:
            if r.get("status") in ("filled", "closed", "cancelled", "draft"):
                continue
            rows = by_req.get(r["id"], [])
            touched = [_dt(c.get("updated_at")) or _dt(c.get("created_at")) for c in rows]
            last = max([t for t in touched if t], default=_dt(r.get("created_at")))
            if not last:
                continue
            idle = _days(last, now)
            if idle >= days:
                out.append({"requisition_id": r["id"], "title": r.get("title"),
                            "status": r.get("status"), "candidates": len(rows),
                            "idle_days": round(idle, 1)})
        out.sort(key=lambda s: s["idle_days"], reverse=True)
        return out


# ── helpers ──────────────────────────────────────────────────────────────────

def _scorecard(c: dict) -> dict:
    sc = c.get("scorecard")
    return sc if isinstance(sc, dict) else {}


def _dt(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    # Rows written before timezones were consistent would otherwise raise on subtraction.
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _days(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 86400


def _leg(bucket: list, start: datetime | None, end: datetime | None) -> None:
    """Record a leg only when both ends exist and time ran forwards."""
    if start and end and end >= start:
        bucket.append(_days(start, end))


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    value = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    return round(value, 1)


def _pct(part: int, whole: int | None) -> float | None:
    if not whole:
        return None
    return round(part * 100 / whole, 1)


def _biggest_drop(steps: list[tuple]) -> dict | None:
    worst = None
    for i in range(1, len(steps)):
        before_name, before = steps[i - 1]
        after_name, after = steps[i]
        if not before:
            continue
        lost = before - after
        if lost <= 0:
            continue
        if worst is None or lost > worst["lost"]:
            worst = {"from": before_name, "to": after_name, "lost": lost,
                     "drop_pct": _pct(lost, before)}
    return worst
