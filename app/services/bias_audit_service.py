"""Adverse-impact audit of the automatic screen.

NYC Local Law 144 requires a yearly bias audit of any tool that automatically screens
job applicants, published before the tool keeps being used; the EU AI Act puts hiring
systems in its high-risk tier with a monitoring duty attached. Both want the same
arithmetic, and it is arithmetic this pipeline can already do, because every automatic
decision was written down with its own timestamp and author.

The measure is the selection rate: of the people in a group who reached a decision point,
what share got through. Compared across groups it gives the impact ratio, and the
four-fifths rule - a ratio under 0.8 against the best-performing group - is the threshold
regulators and courts have used since 1978. A ratio is not a verdict. It is the number
that says which question to ask next.

Three refusals are built in, and they matter more than the formula:

  * **It refuses small samples.** A selection rate over eleven people is noise wearing a
    percentage sign, and it will be quoted long after the caveat is forgotten. Groups
    under the threshold are reported as counts with no rate at all.
  * **It never invents a category.** People who did not answer are `unknown` and are
    counted, never redistributed, never dropped - a response rate is itself a finding.
  * **It measures the machine, not the company.** The decision points here are the ones
    software made on its own. A hiring manager's choices are a different audit; folding
    them together would let a human bias hide behind an automated one, or the reverse.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.repositories.candidate_repository import CandidateRepository
from app.repositories.requisition_repository import RequisitionRepository
from app.db.client import supabase

log = get_logger(__name__)

#: Below this, a group's selection rate is not reported. Chosen to match the EEOC's own
#: caution about small samples: under thirty, one person moving changes the rate by more
#: than the four-fifths threshold itself, so the number could not support the conclusion
#: anyone would draw from it.
MIN_GROUP_FOR_RATE = 30

#: The four-fifths rule. A group selected at less than 80% of the best group's rate is
#: the long-standing trigger for a closer look.
IMPACT_RATIO_FLOOR = 0.8

#: The categories an audit reports on. Which ones are legally required varies, so the
#: caller picks; these are the keys the self-identification form writes.
CATEGORIES = ("gender", "race_ethnicity")

#: Answers that are present but decline to state. Kept distinct from never-asked.
_DECLINED = "declined"
_UNKNOWN = "unknown"

_HIRED_STAGES = ("hired", "deployed", "onboarded")


class BiasAuditService:
    """Selection rates by group at each point where software decided something."""

    def __init__(self):
        self._cands = CandidateRepository()
        self._reqs = RequisitionRepository()

    # ── Public ────────────────────────────────────────────────────────────────

    def report(self, company_id: str, *, days: int = 365,
               requisition_id: str | None = None) -> dict:
        """The audit. `days` is the look-back window - a year by default, which is the
        period LL144 asks about."""
        since = datetime.now(timezone.utc) - timedelta(days=days)
        candidates = [c for c in self._cands.list_for_company(company_id)
                      if _dt(c.get("created_at")) and _dt(c.get("created_at")) >= since
                      and (not requisition_id or c.get("requisition_id") == requisition_id)]

        demographics = self._demographics_for(company_id)
        rows = [{**c, "_groups": demographics.get(c["id"], {})} for c in candidates]

        points = [
            self._decision_point(
                rows, "ats_gate",
                "Skills checklist",
                "Of applicants whose résumé was checked against the role's must-have "
                "skills, how many cleared it.",
                eligible=_ats_ran, selected=_ats_passed),
            self._decision_point(
                rows, "auto_screen",
                "Automatic AI screen",
                "Of applicants the automatic screen read, how many it passed rather than "
                "holding for a person.",
                eligible=_screened_by_machine, selected=_screen_advanced),
            self._decision_point(
                rows, "reached_interview",
                "Reached interview",
                "Of everyone who applied, how many got as far as an interview. Includes "
                "human decisions - shown for context, not as a measure of the software.",
                eligible=lambda c: True, selected=_reached_interview,
                automated=False),
            self._decision_point(
                rows, "hired",
                "Hired",
                "Of everyone who applied, how many were hired. Human decision.",
                eligible=lambda c: True, selected=_hired, automated=False),
        ]

        flagged = [
            {"decision_point": p["key"], "category": g["category"], "group": g["group"],
             "impact_ratio": g["impact_ratio"], "selection_rate_pct": g["selection_rate_pct"]}
            for p in points for g in p["flagged"]
        ]

        answered = sum(1 for r in rows if r["_groups"])
        return {
            "window_days": days,
            "requisition_id": requisition_id,
            "applicants": len(rows),
            "self_identified": answered,
            "self_identification_rate_pct": _pct(answered, len(rows)),
            "minimum_group_for_rate": MIN_GROUP_FOR_RATE,
            "impact_ratio_floor": IMPACT_RATIO_FLOOR,
            "decision_points": points,
            "flagged": flagged,
            "reportable": any(p["reportable"] for p in points),
            "note": _headline_note(rows, answered, flagged),
        }

    # ── One decision point ────────────────────────────────────────────────────

    def _decision_point(self, rows: list[dict], key: str, title: str, description: str,
                        *, eligible, selected, automated: bool = True) -> dict:
        pool = [r for r in rows if eligible(r)]
        categories = []
        flagged: list[dict] = []
        for category in CATEGORIES:
            result = _rates_for_category(pool, category, selected)
            categories.append(result)
            for group in result["groups"]:
                if group.get("flagged"):
                    flagged.append({**group, "category": category})
        return {
            "key": key,
            "title": title,
            "description": description,
            "automated": automated,
            "eligible": len(pool),
            "selected": sum(1 for r in pool if selected(r)),
            "selection_rate_pct": _pct(sum(1 for r in pool if selected(r)), len(pool)),
            "categories": categories,
            "flagged": flagged,
            "reportable": any(c["reportable"] for c in categories),
        }

    # ── Data ──────────────────────────────────────────────────────────────────

    def _demographics_for(self, company_id: str) -> dict:
        """Self-identification answers, joined in only here.

        This is the one place the two tables meet, and it is a read: nothing in this
        service writes back onto a candidate, so no screening path can ever pick these
        values up from a row it was already loading.
        """
        try:
            rows = (supabase.table("candidate_demographics").select("*")
                    .eq("company_id", company_id).execute().data) or []
        except Exception as e:
            log.warning(f"demographics lookup failed: {e}")
            return {}
        out = {}
        for row in rows:
            out[row["candidate_id"]] = {
                c: (row.get(c) or "").strip().lower() or None for c in CATEGORIES
            }
        return out


# ── Rate arithmetic ──────────────────────────────────────────────────────────

def _rates_for_category(pool: list[dict], category: str, selected) -> dict:
    buckets: dict[str, dict] = {}
    for row in pool:
        value = (row["_groups"] or {}).get(category) or _UNKNOWN
        bucket = buckets.setdefault(value, {"group": value, "eligible": 0, "selected": 0})
        bucket["eligible"] += 1
        if selected(row):
            bucket["selected"] += 1

    for bucket in buckets.values():
        big_enough = bucket["eligible"] >= MIN_GROUP_FOR_RATE
        bucket["selection_rate_pct"] = (
            _pct(bucket["selected"], bucket["eligible"]) if big_enough else None)
        bucket["reportable"] = big_enough
        # Said out loud rather than left as a blank cell, because a blank reads as zero.
        bucket["note"] = None if big_enough else (
            f"{bucket['eligible']} applicant{'s' if bucket['eligible'] != 1 else ''} - too "
            f"few for a rate that would mean anything (needs {MIN_GROUP_FOR_RATE}).")

    # The comparison group is the reportable group with the highest rate, which is what
    # the four-fifths rule compares against. Groups that opted out of answering are
    # counted but never used as the benchmark - they are not a demographic.
    comparable = [b for b in buckets.values()
                  if b["reportable"] and b["group"] not in (_UNKNOWN, _DECLINED)]
    best = max((b["selection_rate_pct"] for b in comparable), default=None)

    for bucket in buckets.values():
        ratio = None
        if (best and bucket["reportable"] and bucket["selection_rate_pct"] is not None
                and bucket["group"] not in (_UNKNOWN, _DECLINED)):
            ratio = round(bucket["selection_rate_pct"] / best, 2)
        bucket["impact_ratio"] = ratio
        bucket["flagged"] = bool(ratio is not None and ratio < IMPACT_RATIO_FLOOR)

    groups = sorted(buckets.values(), key=lambda b: (-b["eligible"], b["group"]))
    return {
        "category": category,
        "groups": groups,
        "benchmark_rate_pct": best,
        "reportable": bool(comparable),
        "note": (None if comparable else
                 "No group is large enough to report a rate for. The counts below are "
                 "exact; the rates are withheld on purpose."),
    }


def _headline_note(rows: list[dict], answered: int, flagged: list[dict]) -> str:
    if not rows:
        return "No applicants in this window, so there is nothing to audit yet."
    if not answered:
        return ("No applicant has answered the voluntary self-identification questions, "
                "so selection rates cannot be broken down at all. The counts are still "
                "exact. An audit needs the questions to be asked on the application form.")
    if flagged:
        points = ", ".join(sorted({f["decision_point"] for f in flagged}))
        return (f"{len(flagged)} group/decision combination"
                f"{'s' if len(flagged) != 1 else ''} fell below the four-fifths "
                f"threshold ({points}). That is a signal to investigate, not proof of "
                f"discrimination - check the sample sizes and the roles behind it before "
                f"acting.")
    return ("No group fell below the four-fifths threshold at any decision point in this "
            "window, among groups large enough to measure.")


# ── Predicates: what "eligible" and "selected" mean at each point ────────────

def _scorecard(c: dict) -> dict:
    sc = c.get("scorecard")
    return sc if isinstance(sc, dict) else {}


def _ats_ran(c: dict) -> bool:
    ats = _scorecard(c).get("ats")
    return isinstance(ats, dict) and bool(ats) and not ats.get("skipped")


def _ats_passed(c: dict) -> bool:
    ats = _scorecard(c).get("ats")
    return bool(isinstance(ats, dict) and ats.get("passed"))


def _screened_by_machine(c: dict) -> bool:
    screen = _scorecard(c).get("screen")
    return bool(isinstance(screen, dict) and screen.get("by") in ("tick", "agent"))


def _screen_advanced(c: dict) -> bool:
    """Passed the automatic screen rather than being held or stopped by it."""
    screen = _scorecard(c).get("screen")
    if not isinstance(screen, dict) or not screen:
        return False
    return not screen.get("awaiting_human") and c.get("stage") != "sourced"


def _reached_interview(c: dict) -> bool:
    return bool(_scorecard(c).get("interview")) or c.get("stage") in (
        "interviewed", "offer") + _HIRED_STAGES


def _hired(c: dict) -> bool:
    return c.get("stage") in _HIRED_STAGES


# ── helpers ──────────────────────────────────────────────────────────────────

def _dt(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _pct(part: int, whole: int) -> float | None:
    if not whole:
        return None
    return round(part * 100 / whole, 1)
