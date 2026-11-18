"""The dashboard's week: one goal, what is waiting, what got done, what it led to, who is on what.

Every number here is counted from rows - tasks marked done, approvals someone reviewed,
leads that arrived - since Monday. The goal Alex sets is only allowed to aim at those same
counts, so its progress bar can never be a figure somebody typed in. Anything we cannot
count (traffic without an analytics connection) is reported as not connected, never as 0.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger(__name__)

#: What a weekly target may aim at - each one is a count this service makes.
METRICS = {
    "tasks_done": "work finished",
    "approved": "items you approved",
    "leads_new": "new leads",
}
_GOAL_MEMORY = "weekly_goal"


def week_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    monday = now - timedelta(days=now.weekday())
    return monday.replace(hour=0, minute=0, second=0, microsecond=0)


def week_key(start: datetime) -> str:
    year, week, _ = start.isocalendar()
    return f"{year}-W{week:02d}"


_ACRONYMS = {"seo", "sdr", "hr", "ai", "pr", "ppc", "geo"}


#: Visitors are read from Google Analytics at most this often per company: the dashboard asks on
#: every load, and each read is two Google calls.
_VISITORS_TTL_S = 15 * 60
_visitors: dict[str, tuple[float, int | None, str]] = {}


def _traffic(company_id: str, start: datetime, full: bool) -> dict:
    if not full:
        return {"traffic": None}
    value, note = week_visitors(company_id, start)
    return {"traffic": value, **({"traffic_note": note} if note else {})}


def week_visitors(company_id: str, start: datetime) -> tuple[int | None, str]:
    """People on the company's site since Monday, from its connected Google Analytics.

    (visitors, note). None with no note: Analytics is not connected, and the tile offers to
    connect it. None with a note: connected but unreadable - the note says why, because "Connect
    Analytics" to a founder who just had was the only thing this tile ever said.
    """
    import time
    now = time.monotonic()
    hit = _visitors.get(company_id)
    if hit and now - hit[0] < _VISITORS_TTL_S:
        return hit[1], hit[2]
    value, note = None, ""
    try:
        import asyncio
        from app.services.analytics.analytics_reports_service import AnalyticsReportsService
        days = max(1, (datetime.now(timezone.utc).date() - start.date()).days + 1)
        company = (supabase.table("companies").select("website").eq("id", company_id)
                   .limit(1).execute().data or [{}])[0]
        rep = asyncio.run(AnalyticsReportsService().ga4_report(
            company_id, days=days, metrics=["activeUsers"], dimensions=[],
            site_hint=company.get("website")))
        if rep.get("connected") and rep.get("failure") == "no_property":
            note = "No Analytics property for your site in the connected Google account"
        elif rep.get("connected") and rep.get("error"):
            note = "Analytics is connected but could not be read right now"
        elif rep.get("connected") and rep.get("resolved", True):
            report = rep.get("report") if isinstance(rep.get("report"), dict) else rep
            total = (report.get("totals") or {}).get("activeUsers")
            if total is None and report.get("rows"):
                total = (report["rows"][0] or {}).get("activeUsers")
            value = int(float(total)) if total is not None else 0
    except Exception as e:
        log.warning(f"week visitors not read for {company_id[:8]}: {type(e).__name__}")
    _visitors[company_id] = (now, value, note)
    return value, note


def _role_name(slug: str | None) -> str:
    words = (slug or "").replace("_", " ").split()
    return " ".join(w.upper() if w.lower() in _ACRONYMS else w.capitalize() for w in words)


class WeekService:

    def get_week(self, company_id: str, *, rbac: dict | None = None) -> dict:
        start = week_start()
        since = start.isoformat()
        depts = None if not rbac or rbac.get("is_full_access") else {str(d) for d in rbac.get("department_ids") or []}

        def visible(rows: list[dict]) -> list[dict]:
            return rows if depts is None else [r for r in rows if str(r.get("department_id") or "") in depts]

        done_tasks = visible(self._rows(
            "tasks", "id, title, assigned_to, department_id, updated_at, departments(name)",
            company_id, status="done", since_col="updated_at", since=since, limit=100))
        working = visible(self._rows(
            "tasks", "id, title, assigned_to, department_id, updated_at, departments(name)",
            company_id, status="in_progress", order="updated_at", limit=30))
        approved = visible(self._rows(
            "approvals", "id, title, type, department_id, reviewed_at, departments(name)",
            company_id, status="approved", since_col="reviewed_at", since=since, limit=100))
        waiting = visible(self._rows("approvals", "id, department_id", company_id, status="pending", limit=200))
        # Leads belong to the company, not a department - only someone who sees everything
        # is shown the count.
        leads_new = len(self._rows("leads", "id", company_id, since_col="created_at", since=since,
                                   limit=1000)) if depts is None else None

        counts = {"tasks_done": len(done_tasks), "approved": len(approved), "leads_new": leads_new}
        done = sorted(
            [{"kind": "task", "title": t["title"], "who": _role_name(t.get("assigned_to")),
              "team": (t.get("departments") or {}).get("name"), "at": t.get("updated_at")} for t in done_tasks]
            + [{"kind": "approved", "title": a["title"], "who": "You",
                "team": (a.get("departments") or {}).get("name"), "at": a.get("reviewed_at")} for a in approved],
            key=lambda d: d["at"] or "", reverse=True)

        return {
            "week": week_key(start),
            "week_start": since,
            "goal": self._goal(company_id, start, counts, [t["title"] for t in working], full=depts is None),
            "waiting": len(waiting),
            "done": done[:8],
            "results": {**counts, **_traffic(company_id, start, depts is None)},
            "working": [{"title": t["title"], "who": _role_name(t.get("assigned_to")),
                         "team": (t.get("departments") or {}).get("name"), "since": t.get("updated_at")}
                        for t in working[:6]],
        }

    @staticmethod
    def _rows(table: str, cols: str, company_id: str, *, status: str | None = None,
              since_col: str | None = None, since: str | None = None, order: str | None = None,
              limit: int = 100) -> list[dict]:
        try:
            q = supabase.table(table).select(cols).eq("company_id", company_id)
            if status:
                q = q.eq("status", status)
            if since_col and since:
                q = q.gte(since_col, since)
            if order or since_col:
                q = q.order(order or since_col, desc=True)
            return q.limit(limit).execute().data or []
        except Exception as e:
            log.warning(f"week: reading {table} failed: {e}")
            return []

    # ── The goal ────────────────────────────────────────────────────────────────

    def _goal(self, company_id: str, start: datetime, counts: dict, open_work: list[str],
              *, full: bool) -> dict | None:
        key = week_key(start)
        goal = self._saved_goal(company_id, key)
        if goal is None and full:
            goal = self._write_goal(company_id, key, open_work)
        if not goal:
            return None
        targets = []
        for t in goal.get("targets") or []:
            current = counts.get(t["metric"])
            if current is None:
                continue
            targets.append({**t, "current": current,
                            "pct": min(100, round(100 * current / t["target"])) if t["target"] else 0})
        return {"headline": goal.get("headline") or "", "targets": targets, "set_by": "Alex"}

    @staticmethod
    def _saved_goal(company_id: str, key: str) -> dict | None:
        from app.repositories.memory_repository import MemoryRepository
        for row in MemoryRepository().get_by_type(company_id, _GOAL_MEMORY, limit=3):
            content = str(row.get("content") or "")
            prefix = f"Weekly goal {key}: "
            if content.startswith(prefix):
                try:
                    return _clean_goal(json.loads(content[len(prefix):]))
                except Exception:
                    return None
        return None

    def _write_goal(self, company_id: str, key: str, open_work: list[str]) -> dict | None:
        from app.repositories.memory_repository import MemoryRepository
        from app.services.departments.marketing_setup import ask_json
        company = self._company(company_id)
        metrics = "\n".join(f'- "{m}": {label}' for m, label in METRICS.items())
        prompt = (
            "You are Alex, chief of staff of a small company's AI team. Set ONE goal for this "
            "week that the team can actually move.\n\n"
            f"Company: {company.get('name') or ''}\nWebsite: {company.get('website') or ''}\n"
            f"About: {str(company.get('description') or company.get('industry') or '')[:500]}\n"
            f"Work already open: {'; '.join(open_work[:15]) or 'nothing yet'}\n\n"
            "Return JSON:\n"
            '{"headline": "the outcome this week works toward, under 14 words, plain words",\n'
            ' "targets": [{"metric": "<one of the metrics below>", "target": <whole number>, '
            '"label": "what it counts, under 6 words"}]}\n\n'
            f"Two or three targets, each a different metric from this list only:\n{metrics}\n"
            "Targets a small team reaches in a week: work finished 3-15, items approved 2-10, "
            "new leads 1-25. No numbers or claims in the headline."
        )
        try:
            goal = _clean_goal(ask_json(prompt, tokens=600) or {})
        except Exception as e:
            log.warning(f"week: goal not written for {company_id}: {e}")
            return None
        if not goal:
            return None
        try:
            MemoryRepository().save(company_id=company_id, memory_type=_GOAL_MEMORY,
                                    title=f"Weekly goal {key}", content=json.dumps(goal),
                                    source="agent:alex")
        except Exception as e:
            log.warning(f"week: goal not saved for {company_id}: {e}")
        return goal

    @staticmethod
    def _company(company_id: str) -> dict:
        try:
            rows = supabase.table("companies").select("*").eq("id", company_id).limit(1).execute().data
            return rows[0] if rows else {}
        except Exception:
            return {}


def _clean_goal(raw: dict) -> dict | None:
    """Only targets on metrics we count, as sane whole numbers, one per metric."""
    if not isinstance(raw, dict):
        return None
    targets, seen = [], set()
    for t in raw.get("targets") or []:
        if not isinstance(t, dict) or t.get("metric") not in METRICS or t["metric"] in seen:
            continue
        try:
            n = int(t.get("target"))
        except (TypeError, ValueError):
            continue
        if not 1 <= n <= 100:
            continue
        seen.add(t["metric"])
        targets.append({"metric": t["metric"], "target": n,
                        "label": str(t.get("label") or METRICS[t["metric"]]).strip()[:40]})
    headline = str(raw.get("headline") or "").strip()[:120]
    if not headline or not targets:
        return None
    return {"headline": headline, "targets": targets[:3]}
