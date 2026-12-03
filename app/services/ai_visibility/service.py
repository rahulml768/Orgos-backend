"""What the API offers for AI visibility: the status and trend, starting tracking, editing it."""
from __future__ import annotations

import threading

from app.services.ai_visibility import questions as q, scoring, settings
from app.services.ai_visibility.report import fixes
from app.services.ai_visibility.repository import VisibilityRepository


class VisibilityError(ValueError):
    """A request that cannot be done as asked; the message says why."""


class VisibilityService:
    def __init__(self, repo: VisibilityRepository | None = None, engines=None, load_company=None,
                 write_questions=None, start_scan=None):
        self._repo = repo or VisibilityRepository()
        self._engines = engines or _engines
        self._load_company = load_company or _company
        self._write_questions = write_questions or q.buyer_questions
        self._start_scan = start_scan or _scan_in_background

    def status(self, company_id: str) -> dict:
        """Tracking, the weekly trend oldest first, this week against last, and any scan in flight."""
        on, off = self._engines()
        tracking = self._repo.tracking(company_id)
        history = self._repo.history(company_id, settings.HISTORY_WEEKS)
        latest_two = self._repo.history(company_id, 2, with_answers=True)
        latest = latest_two[0] if latest_two else None
        in_flight = self._repo.latest_any(company_id)
        return {
            "tracking": _view(tracking),
            "engines": {"connected": on, "not_connected": off},
            "history": [{"week_start": h.get("week_start"), "score": _num(h.get("score")),
                         "engines": {e: s.get("visible_rate") for e, s in (h.get("engines") or {}).items()}}
                        for h in reversed(history)],
            "latest": None if not latest else {
                "week_start": latest.get("week_start"), "score": _num(latest.get("score")),
                "engines": latest.get("engines") or {}, "share_of_voice": latest.get("share_of_voice") or {},
                "gaps": (latest.get("gaps") or [])[:8], "top_cited_sites": (latest.get("top_cited_sites") or [])[:8],
                "brand_rates": _brand_rates(latest), "insights": latest.get("insights") or {},
                "fixes": fixes(latest.get("insights") or {})},
            "change": scoring.compare(latest, latest_two[1] if len(latest_two) > 1 else None) if latest else None,
            "scan": in_flight if in_flight and in_flight.get("status") != "done" else None,
        }

    def start(self, company_id: str) -> dict:
        """Turn weekly tracking on; the first questions are written once, and the baseline scan starts now."""
        if not self._engines()[0]:
            raise VisibilityError("No AI engine is connected yet - add an engine key (ChatGPT, Gemini, "
                                  "Perplexity, Claude, Grok or DeepSeek) on the server first.")
        tracking = self._repo.tracking(company_id)
        if tracking and tracking.get("questions"):
            self._repo.update_tracking(company_id, {"enabled": True})
        else:
            company = self._load_company(company_id) or {}
            competitors = q.competitors_on_file(company_id, settings.MAX_COMPETITORS)
            asked = self._write_questions(company, competitors, settings.QUESTIONS)
            if not asked:
                raise VisibilityError("Nothing on file says what the company sells, so there are no buyer "
                                      "questions to ask. Add a description in Settings first.")
            self._repo.save_tracking(company_id, questions=asked, competitors=competitors)
        self._start_scan(company_id)
        return self.status(company_id)

    def update(self, company_id: str, *, questions: list[str] | None = None,
               competitors: list[str] | None = None, enabled: bool | None = None) -> dict:
        """Edit the tracked set; a changed question list starts a new baseline next week."""
        if not self._repo.tracking(company_id):
            raise VisibilityError("AI visibility tracking has not been started for this workspace.")
        fields: dict = {}
        if questions is not None:
            name = str((self._load_company(company_id) or {}).get("name") or "").strip().lower()
            cleaned = _unique([" ".join(str(x).split()) for x in questions], 30)
            cleaned = [x for x in cleaned if not (name and name in x.lower())]
            if len(cleaned) < 3:
                raise VisibilityError("Keep at least 3 questions - and none may name the company itself.")
            fields["questions"] = cleaned
        if competitors is not None:
            fields["competitors"] = _unique([" ".join(str(x).split()) for x in competitors], settings.MAX_COMPETITORS)
        if enabled is not None:
            fields["enabled"] = bool(enabled)
        if fields:
            self._repo.update_tracking(company_id, fields)
        return self.status(company_id)


def _brand_rates(scan: dict) -> dict:
    """Each brand's own rate, counted from the stored answers - so older scans have it too."""
    answers = scan.get("answers") or []
    brands = list((scan.get("share_of_voice") or {}).keys())
    if not answers:
        return {}
    return {b: round(100 * sum(1 for a in answers if b in (a.get("named") or [])) / len(answers)) for b in brands}


def _view(tracking: dict | None) -> dict | None:
    if not tracking:
        return None
    return {"questions": tracking.get("questions") or [], "competitors": tracking.get("competitors") or [],
            "enabled": bool(tracking.get("enabled")), "since": tracking.get("created_at")}


def _unique(items: list[str], limit: int) -> list[str]:
    seen, out = set(), []
    for item in items:
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out[:limit]


def _num(value):
    return float(value) if value is not None else None


def _engines() -> tuple[list[str], list[str]]:
    from app.services.seo.ai_visibility_service import connected_engines
    return connected_engines()


def _company(company_id: str) -> dict | None:
    from app.repositories.company_repository import CompanyRepository
    return CompanyRepository().find_one(id=company_id)


def _scan_in_background(company_id: str) -> None:
    """Claimed in the request (so the answer already says "running"), scanned off it - a scan takes minutes."""
    from app.services.ai_visibility.tracker import VisibilityTracker
    tracker = VisibilityTracker()
    tracking, scan = tracker.claim_now(company_id)
    if scan:
        threading.Thread(target=tracker.scan, args=(tracking, scan), daemon=True,
                         name=f"ai-visibility-{company_id[:8]}").start()
