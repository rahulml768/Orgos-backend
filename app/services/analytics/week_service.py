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


#: How recently an employee must have run a tool to be shown as working. A step's tool calls
#: come seconds apart, and an LLM turn between two of them is well under a minute; five
#: minutes of silence means the run has ended (or died), whatever any status column says.
LIVE_WINDOW = timedelta(minutes=5)
#: How far back the brief a running employee was handed is looked for - one long request.
_BRIEF_WINDOW = timedelta(hours=3)


def _team_of(company_id: str, depts: set[str] | None) -> dict[str, str]:
    """Employee name (casefolded) -> team name, for the teams this viewer can see."""
    try:
        teams = {d["id"]: d.get("name") for d in (supabase.table("departments").select("id, name")
                 .eq("company_id", company_id).execute().data or [])
                 if depts is None or str(d["id"]) in depts}
        if not teams:
            return {}
        people = (supabase.table("department_employees").select("name, department_id")
                  .in_("department_id", list(teams)).eq("is_active", True).execute().data or [])
        return {str(p["name"]).strip().casefold(): teams[p["department_id"]]
                for p in people if p.get("name") and p.get("department_id") in teams}
    except Exception as e:
        log.warning(f"week: team roster not read: {e}")
        return {}


def live_now(company_id: str, depts: set[str] | None, *, now: datetime | None = None) -> list[dict]:
    """Who is working this minute, and on what - from the tools they are running.

    A task's status cannot say this. Alex's delegations write their Work item only once the
    specialist has finished, as "in_progress" meaning "handed back, not closed yet" (the Work
    page reads it that way); a plan step's item is written after its run too. So "in_progress"
    had everyone who ever handed something back shown as "Working on: ..." for days. A tool
    call in `agent_runs` within the last few minutes is the one signal that someone is
    actually running."""
    now = now or datetime.now(timezone.utc)
    team_of = _team_of(company_id, depts)
    if not team_of:
        return []
    try:
        recent = (supabase.table("agent_runs").select("created_at, run_id, agent_role, agent_name, tool")
                  .eq("company_id", company_id).gte("created_at", (now - LIVE_WINDOW).isoformat())
                  .order("created_at", desc=True).limit(300).execute().data or [])
    except Exception as e:
        log.warning(f"week: live activity not read: {e}")
        return []
    latest: dict[str, dict] = {}
    for r in recent:                      # newest first: the first row per person is their latest
        key = str(r.get("agent_name") or "").strip().casefold()
        if key in team_of and key not in latest:
            latest[key] = r
    if not latest:
        return []
    briefs = _briefs(company_id, {r.get("run_id") for r in latest.values() if r.get("run_id")}, now)
    from app.agents.base import _tool_activity_label
    out = []
    for key, r in latest.items():
        brief = briefs.get((r.get("run_id"), str(r.get("agent_role") or "")))
        out.append({"who": r.get("agent_name"), "team": team_of[key], "since": r.get("created_at"),
                    "title": brief or "", "doing": _tool_activity_label(str(r.get("tool") or ""), {})})
    return out


def _briefs(company_id: str, run_ids: set[str], now: datetime) -> dict[tuple, str]:
    """(run_id, role) -> the brief that role was handed in that run, from the delegation row."""
    if not run_ids:
        return {}
    try:
        rows = (supabase.table("agent_runs").select("created_at, run_id, target_role, detail")
                .eq("company_id", company_id).in_("run_id", list(run_ids))
                .gte("created_at", (now - _BRIEF_WINDOW).isoformat())
                .order("created_at", desc=True).limit(200).execute().data or [])
    except Exception as e:
        log.warning(f"week: briefs not read: {e}")
        return {}
    out: dict[tuple, str] = {}
    for r in rows:
        if r.get("target_role") and r.get("detail"):
            out.setdefault((r.get("run_id"), str(r["target_role"])), str(r["detail"]).strip())
    return out


def worked_this_week(company_id: str, since: str, depts: set[str] | None) -> list[dict]:
    """What each person handed back since Monday: how many pieces, and the latest one.

    Counted from the Work items, each written once a piece of work came back - so the count
    is pieces delivered, whether or not the founder has closed them yet."""
    try:
        rows = (supabase.table("tasks").select("title, assigned_to, department_id, created_at, departments(name)")
                .eq("company_id", company_id).gte("created_at", since)
                .order("created_at", desc=True).limit(500).execute().data or [])
    except Exception as e:
        log.warning(f"week: work handed back not read: {e}")
        return []
    people: dict[tuple, dict] = {}
    for t in rows:
        if depts is not None and str(t.get("department_id") or "") not in depts:
            continue
        who = str(t.get("assigned_to") or "").strip()
        if not who:
            continue
        team = (t.get("departments") or {}).get("name")
        p = people.setdefault((who.casefold(), team), {"who": who, "team": team, "count": 0,
                                                       "last": t.get("title") or "", "at": t.get("created_at")})
        p["count"] += 1
    return list(people.values())


class WeekService:

    def get_week(self, company_id: str, *, rbac: dict | None = None) -> dict:
        start = week_start()
        since = start.isoformat()
        depts = None if not rbac or rbac.get("is_full_access") else {str(d) for d in rbac.get("department_ids") or []}

        def visible(rows: list[dict]) -> list[dict]:
            return rows if depts is None else [r for r in rows if str(r.get("department_id") or "") in depts]

        # Every read below is independent of the others, so they go out together: one page
        # load used to wait on nine round trips in a row (plus Analytics when its cache was
        # cold), and the week card was the last thing on the dashboard to appear.
        from concurrent.futures import ThreadPoolExecutor
        task_cols = "id, title, assigned_to, department_id, updated_at, departments(name)"
        with ThreadPoolExecutor(max_workers=8) as pool:
            f_done = pool.submit(self._rows, "tasks", task_cols, company_id, status="done",
                                 since_col="updated_at", since=since, limit=100)
            f_working = pool.submit(self._rows, "tasks", task_cols, company_id,
                                    status="in_progress", order="updated_at", limit=30)
            f_approved = pool.submit(
                self._rows, "approvals", "id, title, type, department_id, reviewed_at, departments(name)",
                company_id, status="approved", since_col="reviewed_at", since=since, limit=100)
            f_waiting = pool.submit(self._rows, "approvals", "id, department_id", company_id,
                                    status="pending", limit=200)
            # Leads belong to the company, not a department - only someone who sees
            # everything is shown the count.
            f_leads = (pool.submit(self._rows, "leads", "id", company_id, since_col="created_at",
                                   since=since, limit=1000) if depts is None else None)
            f_traffic = pool.submit(_traffic, company_id, start, depts is None)
            f_live = pool.submit(live_now, company_id, depts)
            f_worked = pool.submit(worked_this_week, company_id, since, depts)
        done_tasks = visible(f_done.result())
        working = visible(f_working.result())
        approved = visible(f_approved.result())
        waiting = visible(f_waiting.result())
        leads_new = len(f_leads.result()) if f_leads is not None else None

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
            "results": {**counts, **f_traffic.result()},
            "working": f_live.result(),
            "worked": f_worked.result(),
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
