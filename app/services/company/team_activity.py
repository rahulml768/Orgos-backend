"""What the teams are working on, and what they did on their own - one read, from the records.

"What missions are running, what is Sales doing, what happened today" had no single place to
be answered from. Alex reached for the task list, which is a different thing: tasks are
filed by hand and closed by hand, so a mission whose five steps had all landed still read
as five things "in progress", and the morning's own work - prospects found, a first email
sent by the heartbeat - was in none of them. Measured: asked exactly that, Alex reported
"nothing completed today" on a day Sales had found two companies and emailed one.

The answer lives in three records the departments already keep: the missions (initiatives
and their steps), what each department's own loop decided and did (department_signals), and
what actually left the building (direct sales emails). This reads them, nothing more. No
model call, nothing written. Times are given in the company's own timezone with a spoken
day ("today 16:35"), so nobody downstream has to convert a UTC stamp in their head.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

# What each department run was, in words a founder would use. Display only - nothing
# branches on these, and an unknown kind is shown as itself rather than dropped.
_RUN_LABELS = {
    "SALES_WEEKLY_REVIEW": "weekly review - set the week's mission",
    "SALES_PROSPECT_DISCOVERY": "looked for new prospect companies",
    "SALES_PROSPECT_BACKLOG": "worked researched prospects toward a first email",
    "MARKETING_WEEKLY_REVIEW": "weekly review - set the week's mission",
    "MARKETING_PIPELINE": "checked the content pipeline",
    "INITIATIVE_STEP_RESULT": "returned work on a mission step",
    "DEPARTMENT_BLOCKER": "hit the same wall again and asked the founder",
    "SALES_PIPELINE_STALE": "looked at leads gone quiet and decided who to follow up",
    "SALES_OWNER_OUTREACH": "worked on outreach the founder asked for",
}


def _label(kind) -> str:
    """A run's kind in words. An unlisted kind reads as words too - never as KIND_NAME,
    which is how 'SALES_OWNER_OUTREACH' reached a founder's morning briefing."""
    return _RUN_LABELS.get(kind) or str(kind or "work").replace("_", " ").lower()
_QUIET = {"superseded"}
_HOW_AUTOMATIC = "automatically, by the heartbeat"


def _how_started(payload: dict) -> str:
    """In words, so "was this automatic" is read off the record rather than guessed."""
    trigger = (payload or {}).get("trigger")
    if trigger == "scheduled":
        return _HOW_AUTOMATIC
    if trigger:
        return "on request"
    return "not recorded"


def _zone(name: str | None):
    try:
        return ZoneInfo(name or "UTC")
    except Exception:
        return timezone.utc


def _when(value) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _spoken(value, tz, today) -> str | None:
    moment = _when(value)
    if not moment:
        return None
    local = moment.astimezone(tz)
    days = (today - local.date()).days
    day = ("today" if days == 0 else "yesterday" if days == 1
           else f"{days} days ago" if 1 < days < 7 else local.strftime("%a %d %b"))
    return f"{day} {local.strftime('%H:%M')}"


def _days_since(value, now: datetime) -> int | None:
    moment = _when(value)
    return max((now - moment).days, 0) if moment else None


def _grouped_approvals(approvals: list[dict], now: datetime) -> list[dict]:
    """Pending approvals oldest first, those whose titles differ only by a number as one ("Email 1", "Email 2")."""
    groups: dict[tuple, dict] = {}
    for a in approvals:
        title = _short(a.get("title"), 90) or "Approval"
        key = (a.get("type"), re.sub(r"\d+", "#", title))
        group = groups.setdefault(key, {"titles": [], "type": a.get("type"), "count": 0,
                                        "waiting_days": _days_since(a.get("created_at"), now)})
        group["titles"].append(title)
        group["count"] += 1
    return [{"title": _one_title(g.pop("titles")), **g} for g in groups.values()][:8]


def _one_title(titles: list[str]) -> str:
    """"Email 1", "Email 2", "Email 3" read as "Email 1/2/3": one thing, so it is said once."""
    parts = [re.split(r"(\d+)", t) for t in titles]
    return "".join("/".join(dict.fromkeys(p[i] for p in parts)) for i in range(len(parts[0])))


def _chat_url(payload, frontend_url: str) -> str | None:
    session = ((((payload or {}).get("delivery") or {}).get("refs") or {}).get("chat") or {}).get("session_id")
    return f"{frontend_url.rstrip('/')}/chat/{session}" if session else None


def _only_waiting_approvals(request: dict) -> bool:
    """A question that only says approvals are waiting: its count froze the day it was asked; the live list says it."""
    from app.services.departments.marketing import WAITING
    about = set(request.get("acted_on") or []) | set(request.get("subject_ids") or [])
    return about == {WAITING}


def _short(text, n: int = 220) -> str | None:
    text = " ".join(str(text or "").split())
    return (text[:n - 1] + "…") if len(text) > n else (text or None)


def team_activity(company_id: str, *, days: int = 7, department: str | None = None) -> dict:
    db = supabase
    company = (db.table("companies").select("timezone").eq("id", company_id)
               .execute().data or [{}])[0]
    tz = _zone(company.get("timezone"))
    now = datetime.now(timezone.utc)
    today = now.astimezone(tz).date()
    window = max(1, min(int(days or 7), 30))
    since = (now - timedelta(days=window)).isoformat()
    wanted = (department or "").strip().lower() or None

    def for_team(name) -> bool:
        return not wanted or str(name or "").strip().lower() == wanted

    # ── missions: live ones, plus any closed inside the window ──────────────────────
    inits = [i for i in (db.table("initiatives").select("*").eq("company_id", company_id)
                         .neq("status", "dropped").order("created_at", desc=True)
                         .limit(25).execute().data or [])
             if i.get("status") == "active" or (i.get("updated_at") or "") >= since]
    steps_by = defaultdict(list)
    if inits:
        for s in (db.table("initiative_steps").select("*")
                  .in_("initiative_id", [i["id"] for i in inits])
                  .eq("company_id", company_id)
                  .order("position").execute().data or []):
            steps_by[s["initiative_id"]].append(s)

    signals = (db.table("department_signals")
               .select("id,department,kind,decision,outcome,outcome_note,reason,payload,"
                       "subject_ids,created_at")
               .eq("company_id", company_id).gte("created_at", since)
               .order("created_at", desc=True).limit(300).execute().data or [])

    # The newest returned result per step - what the team handed back for it.
    returned: dict[str, dict] = {}
    for sig in signals:
        if sig.get("kind") != "INITIATIVE_STEP_RESULT" or sig.get("outcome") in _QUIET:
            continue
        if (sig.get('payload') or {}).get('live_test'):
            continue
        for sid in sig.get("subject_ids") or []:
            returned.setdefault(str(sid), sig)

    missions = []
    for init in inits:
        steps = []
        for s in steps_by.get(init["id"], []):
            if not for_team(s.get("owner")) and wanted:
                continue
            # A finished step needs only enough title to be recognised; the room goes to
            # what is still open, which is what a founder can still act on.
            row = {"title": _short(s.get("title"), 100 if s.get("status") == "done" else 160),
                   "owner": s.get("owner"),
                   "status": s.get("status"), "due": str(s.get("due_date") or "")[:10] or None}
            if s.get("blocked_reason"):
                row["stuck_because"] = str(s["blocked_reason"])
            sig = returned.get(str(s["id"]))
            if sig:
                result = (sig.get("payload") or {}).get("result") or {}
                team = result.get("team") or {}
                from app.services.departments.marketing_evidence import file_links
                from app.core.config import FRONTEND_URL
                row["returned"] = {
                    "at": sig.get("created_at"),
                    "when": _spoken(sig.get("created_at"), tz, today),
                    "summary": _short(result.get("summary"), 220),
                    "files": list(dict.fromkeys(f.get("title") or f.get("name")
                                                for f in team.get("files") or []))[:3],
                    "made_by": team.get("makers") or None,
                    "needs_founder": _short(result.get("needs_founder"), 200),
                    "file_links": file_links(company_id, team.get('files') or [], FRONTEND_URL),
                    "approval_ids": [a['id'] for a in (sig.get('payload') or {}).get('approvals') or [] if a.get('id')],
                    # Where the team's reply was posted: work written into it has no file to link.
                    "chat_url": _chat_url(sig.get("payload"), FRONTEND_URL),
                }
            steps.append(row)
        if wanted and not steps:
            continue
        done = sum(1 for s in steps if s["status"] == "done")
        missions.append({
            "name": init.get("name"),
            "status": "on hold" if init.get("status") == "live_test_hold" else init.get("status"),
            "target_date": init.get("target_date"),
            "outcome": _short(init.get("outcome"), 260),
            "progress": f"{done}/{len(steps)} steps done",
            "steps": steps,
        })

    # ── what each department did on its own ─────────────────────────────────────────
    teams: dict[str, dict] = {}
    said: set = set()
    for sig in signals:
        name = sig.get("department") or "?"
        if not for_team(name):
            continue
        team = teams.setdefault(name, {"last_ran": None, "runs": []})
        team["last_ran"] = team["last_ran"] or _spoken(sig.get("created_at"), tz, today)
        if sig.get("outcome") in _QUIET or sig.get("kind") == "INITIATIVE_STEP_RESULT":
            continue
        payload = sig.get("payload") or {}
        prospecting = payload.get("prospecting") if isinstance(payload.get("prospecting"), dict) else {}
        open_outcome = ("waiting on the founder" if sig.get("decision") == "escalate"
                        else "still running")
        run = {"at": sig.get("created_at"), "when": _spoken(sig.get("created_at"), tz, today),
               "what": _label(sig.get("kind")),
               "outcome": sig.get("outcome") or open_outcome,
               "note": _short(sig.get("reason"), 200)}
        # Whether the department started this itself or was asked to. "What did the
        # heartbeat run today" is a different question from "what happened today", and
        # the record knows the difference even when the outcome looks the same.
        run["started"] = _how_started(payload)
        # A reason repeated word for word on every run of a kind is the code's label for
        # the job, not anyone's judgement - say it once.
        if (sig.get("kind"), run["note"]) in said:
            run.pop("note")
        said.add((sig.get("kind"), run.get("note")))
        # The outcome's own explanation, when it is prose rather than a stored result blob.
        why = str(sig.get("outcome_note") or "").strip()
        if why and not why.startswith(("{", "[")):
            # The note can carry a whole report after its first line ("## From Jordan ...");
            # the reason is the first line.
            run["why"] = _short(why.split("\n")[0].split("##")[0], 200)
        if prospecting:
            if sig.get("kind") == "SALES_PROSPECT_DISCOVERY":
                run["companies_considered"] = prospecting.get("listed") or 0
            run["found"] = [f.get("company") for f in prospecting.get("found") or []
                            if isinstance(f, dict) and f.get("company")][:5] or None
            run["set_aside"] = [f"{w.get('company')}: {_short(w.get('why'), 140)}"
                                for w in prospecting.get("left") or [] if isinstance(w, dict)][:4] or None
            play = prospecting.get("play") if isinstance(prospecting.get("play"), dict) else {}
            if play.get("why"):
                run.setdefault("why", _short(play["why"], 200))
            if prospecting.get("error"):
                run["error"] = _short(prospecting["error"], 200)
        run = {k: v for k, v in run.items() if v not in (None, "", [])}
        runs = teams[name]["runs"]
        # The same run with the same result, back to back, is one fact said several times.
        same = ("what", "outcome", "why", "error", "found", "started")
        if runs and all(runs[-1].get(k) == run.get(k) for k in same):
            runs[-1]["times"] = runs[-1].get("times", 1) + 1
            runs[-1]["earliest"] = run["when"]
        elif len(runs) < 4:
            runs.append(run)

    # ── what actually left: first emails Sales sent itself ──────────────────────────
    try:
        from app.services.outreach.sales_delivery_service import delivery_receipts
        receipts = delivery_receipts(company_id, since=since)
    except Exception as e:
        log.warning(f"team_activity: delivery receipts unreadable: {e}")
        receipts = []
    lead_ids = list({str((r.get("payload") or {}).get("lead_id")) for r in receipts
                     if (r.get("payload") or {}).get("lead_id")})
    leads = {}
    if lead_ids:
        leads = {str(l["id"]): l for l in
                 db.table("leads").select("*").in_("id", lead_ids).execute().data or []}
    from app.services.outreach.sales_work import internal_test
    emails = []
    for r in receipts:
        payload = r.get("payload") or {}
        lead = leads.get(str(payload.get("lead_id"))) or {}
        # Our own delivery self-tests are not outreach; counting them as emails sent
        # would tell the founder Sales wrote to people it never wrote to.
        if lead and internal_test(lead):
            continue
        bounce = (lead.get("qualification") or {}).get("bounce") or {}
        dead = str(bounce.get("address") or "").lower() == str(payload.get("to") or "").lower()
        emails.append({"at": r.get("created_at"), "when": _spoken(r.get("created_at"), tz, today),
                       "to": payload.get("to"), "company": lead.get("company_name"),
                       "subject": payload.get("subject"), "sent_by": payload.get("sent_by"),
                       # A send the mail system later refused did not reach anyone.
                       "status": "bounced - address does not exist" if dead else r.get("status")})
    if emails and for_team("Sales"):
        sales = teams.setdefault("Sales", {"last_ran": None, "runs": []})
        sales["emails_sent"] = emails[:10]
        # Counted here, over every send in the window, not left to whoever reads the list:
        # a deck once put "5 emails sent this week" on a slide - the all-time count of
        # companies written to - beside a list of seven emails.
        bounced = sum(e["status"].startswith("bounced") for e in emails
                      if isinstance(e.get("status"), str))
        sales["email_counts"] = {
            "window": f"the last {window} days",
            "emails_sent": len(emails), "bounced": bounced,
            "companies_written_to": len({str(e.get("company") or e.get("to")).lower()
                                         for e in emails}),
        }

    # ── today, across the whole company, in order ───────────────────────────────────
    # Built from the same records but never narrowed by `department`: "what happened
    # today" and "what did the heartbeat run" are company questions, and a model that
    # passes one team's name for them must still see the rest. Each line carries how it
    # started, in words, so nobody has to infer "automatic" from a field being present.
    step_names = {str(s["id"]): (s.get("title"), init.get("name"))
                  for init in inits for s in steps_by.get(init["id"], [])}
    events = []
    for sig in signals:
        moment = _when(sig.get("created_at"))
        if not moment or moment.astimezone(tz).date() != today or sig.get("outcome") in _QUIET:
            continue
        payload = sig.get("payload") or {}
        dept = sig.get("department") or "?"
        if sig.get("kind") == "INITIATIVE_STEP_RESULT":
            sid = str((payload.get("step") or {}).get("id") or (sig.get("subject_ids") or [""])[0])
            title, mission = step_names.get(sid, ((payload.get("step") or {}).get("title"), None))
            text = (f"{dept} handed back work on the mission step "
                    f"'{_short(title, 80)}'" + (f" ({mission})" if mission else ""))
        else:
            label = _label(sig.get("kind"))
            outcome = sig.get("outcome") or "still running"
            text = f"{dept} {label} -> {outcome}"
        events.append((moment, text, _how_started(payload)))
    for e in emails:
        moment = _when(e["at"])
        if moment and moment.astimezone(tz).date() == today:
            events.append((moment, f"Sales emailed {e['company'] or e['to']} ({e['to']}): "
                                   f"'{_short(e['subject'], 80)}' - {e['status']}", None))
    # "Did the heartbeat run today" asked of the lines above was answered three ways in
    # three runs - hand-backs that record no starter were called automatic, then not. So
    # the answer is counted here and handed over, not left to be inferred.
    hows = [how for _, _, how in events if how]
    scheduled = [s for s in signals if (s.get("payload") or {}).get("trigger") == "scheduled"
                 and s.get("outcome") not in _QUIET]
    latest = scheduled[0] if scheduled else None
    if latest is None:
        # "When did it last act on its own" must not depend on how far back this call
        # looked - a one-day window would report a working heartbeat as silent.
        latest = next((s for s in db.table("department_signals")
                       .select("department,kind,outcome,payload,created_at")
                       .eq("company_id", company_id).order("created_at", desc=True)
                       .limit(200).execute().data or []
                       if (s.get("payload") or {}).get("trigger") == "scheduled"
                       and s.get("outcome") not in _QUIET), None)
    heartbeat = {
        "runs_it_started_today": hows.count(_HOW_AUTOMATIC),
        "runs_on_request_today": hows.count("on request"),
        "runs_that_do_not_record_who_started_them_today": hows.count("not recorded"),
        "last_run_it_started": (
            f"{_spoken(latest.get('created_at'), tz, today)} - {latest.get('department')} "
            f"{_label(latest.get('kind'))} -> "
            f"{latest.get('outcome') or 'still running'}") if latest else "none on record",
    }
    today_lines: list[str] = []
    last, repeat = None, 0
    for moment, text, how in sorted(events, key=lambda ev: ev[0]):
        line = text + (f" - started: {how}" if how else "")
        if line == last:
            repeat += 1
            today_lines[-1] = f"{today_lines[-1].split(' (x')[0]} (x{repeat + 1})"
            continue
        last, repeat = line, 0
        today_lines.append(f"{moment.astimezone(tz).strftime('%H:%M')} {line}")

    # ── what is waiting on the founder ──────────────────────────────────────────────
    approvals = (db.table("approvals").select("id,type,title,created_at")
                 .eq("company_id", company_id).eq("status", "pending")
                 .order("created_at").limit(200).execute().data or [])
    by_type = defaultdict(int)
    pending_by_id = {a['id']: a.get('title') for a in approvals if a.get('id')}
    for mission in missions:
        for step in mission['steps']:
            back = step.get('returned')
            if back:
                back['approvals'] = [pending_by_id[i] for i in back.pop('approval_ids', []) if pending_by_id.get(i)]
    for a in approvals:
        by_type[a.get("type") or "other"] += 1
    try:
        from app.repositories.department_signal_repository import DepartmentSignalRepository
        asks = DepartmentSignalRepository().open_requests(company_id)
    except Exception:
        asks = []

    # Small and decisive first: a reader that cuts this short (chat turns pass the model
    # 8000 characters) should lose old runs, never what is waiting on the founder.
    return {
        "as_of": _spoken(now.isoformat(), tz, today),
        "timezone": str(tz),
        "window_days": window,
        "how_this_runs": ("The heartbeat wakes every 30 minutes and is how departments start "
                          "work on their own. Each run says how it started ('on request' = "
                          "the founder or a test asked for it); only one marked "
                          f"'{_HOW_AUTOMATIC}' came from the heartbeat. Do not call anything "
                          "else automatic."),
        "heartbeat": heartbeat,
        "today": today_lines[-25:] or ["nothing recorded yet today"],
        "waiting_on_founder": {
            "approvals_pending": len(approvals),
            "approvals_by_type": dict(by_type),
            "oldest_approval": _spoken(approvals[0]["created_at"], tz, today) if approvals else None,
            # Each by name and age, oldest first: a count let the briefing name one and call the rest overdue work.
            "approvals": _grouped_approvals(approvals, now),
            "department_questions": [{"department": a.get("department"),
                                      "asks": _short(a.get("reason"), 240),
                                      "since": _spoken(a.get("created_at"), tz, today)}
                                     for a in asks if not _only_waiting_approvals(a)][:5],
        },
        "missions": missions,
        "departments": teams,
        "outreach_so_far": _outreach_so_far(company_id),
    }


def _outreach_so_far(company_id: str) -> dict:
    """Who answered Sales' emails, grouped - so 'did anyone reply' has a counted answer."""
    try:
        from app.services.departments.learning import outreach_record
        record = outreach_record(company_id)
    except Exception as e:
        log.warning(f"team_activity: outreach record unavailable: {e}")
        return {}
    kept = {k: record[k] for k in ("emailed", "answered", "by_kind_of_company",
                                   "by_kind_of_address", "note") if k in record}
    if kept:
        kept["counts_are"] = ("companies, since Sales began - not emails, and not this "
                              "window; emails in the window are each department's "
                              "email_counts")
    return kept
