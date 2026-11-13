"""Once a week a department looks at all of itself - not only at what a watcher flagged.

A watcher catches one kind of thing. A week in which nothing stalled but nothing entered the
pipeline either trips no watcher, and that is the week a pipeline runs dry. So on the first
tick after the week opens (Monday morning, the company's own time):

    the analyst    counts the pipeline. Code, not a model: what moved, what stalled, which
                   emails were answered, and what the company's own conversion history says
                   the open pipeline will turn into.
    the director   reads it, says what the department will do, and decides whether the
                   pipeline needs new prospects - and which kind, taken from what the company
                   says about who it sells to. If that is not written down, they ask Alex.
    the researcher finds them. Only companies that are in what he actually read reach the
                   pipeline (build_lead_list drops the rest), up to a weekly limit.
    the director   chooses which of those are worth writing to now.
    the researcher finds who to write to at each.
    the writer     sends the first email under the workspace's Sales delivery policy.
    the director   takes a mission for the week and gives each person on the team their
                   part of it - the work nobody is doing because the standing work above
                   runs without it (see mission.py and sales_week.py). Each part is a step
                   of that week's plan, run on its day.

One report goes to the founder, in the department's own standing thread.

WHAT IS COUNTED AND WHAT IS JUDGED. Every number in the report comes from rows: a lead's own
trail, an approval's status. The forecast is arithmetic over the company's own history, in
leads and meetings - not money, because no deal size is on file and a guessed one would make
the forecast confidently wrong. The director's read is a model's and is shown beside the
numbers it is about, so it can be checked against them.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.services.departments.charters import Charter
from app.services.departments.watchers import lead_facts, quiet_leads
from app.services.departments.outcomes import outreach_sent
from app.services.outreach.sales_work import business_leads, internal_test, queue_priority, save_work, work_due

log = get_logger(__name__)

WEEKLY_REVIEW = "SALES_WEEKLY_REVIEW"
#: The local hour the week opens. A report that lands at midnight is one the founder mutes.
OPENS_AT_HOUR = 8
#: And the hour after which a review that is due waits for the next morning.
CLOSES_AT_HOUR = 20
#: Fewer leads than this through a stage, and a rate worked out from them is noise.
MIN_HISTORY = 5
MAX_WEEKLY_ATTEMPTS = 3
RETRY_AFTER = timedelta(minutes=30)
FUNNEL = ("researched", "qualified", "contacted", "replied", "meeting", "proposal")
_WON, _GONE = ("won", "converted"), ("lost", "disqualified")


def _when(value) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _zone(name: str | None):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name) if name else timezone.utc
    except Exception:
        return timezone.utc


def week_start(company: dict, today):
    """The day a department's week is counted from: Monday, except in a company's first week.

    A company that signs up on a Thursday does not have a week that began on Monday - labelling its
    first plan "week of <Monday>" put a start date on the page from before the company existed.
    Its first week starts the day it did.
    """
    from datetime import datetime as _dt, timedelta as _td
    monday = today - _td(days=today.weekday())
    raw = str((company or {}).get("created_at") or "")
    try:
        born = _dt.fromisoformat(raw.replace("Z", "+00:00")).astimezone(_zone((company or {}).get("timezone"))).date()
    except Exception:
        return monday
    return max(monday, born) if born <= today else monday


# ── when ────────────────────────────────────────────────────────────────────

def week_opens(now: datetime, zone: str | None = None) -> datetime:
    """Monday 08:00 in the company's own time, for the week `now` falls in."""
    local = now.astimezone(_zone(zone))
    monday = (local - timedelta(days=local.weekday())).replace(
        hour=OPENS_AT_HOUR, minute=0, second=0, microsecond=0)
    if local < monday:                       # Monday before eight still belongs to last week
        monday -= timedelta(days=7)
    return monday.astimezone(timezone.utc)


def weekly_due(last: dict | None, now: datetime, zone: str | None = None,
               answer: dict | None = None) -> tuple[bool, str]:
    """Has this department looked at itself since the week opened?

    Only in the founder's day. Without that, the first review ever ran the minute it was
    deployed - half past two at night - and again at eight when the new week opened: two
    reports in six hours, one of them to a sleeping phone. An answer from Alex is the
    exception: someone is awake and has just said something, and acting on it at once is
    the point.
    """
    last_at = _when((last or {}).get("created_at"))
    answered_at = _when((answer or {}).get("recheck_after"))
    if last_at and answered_at and answered_at > last_at:
        return True, "Alex answered what they raised"
    if last_at and last_at >= week_opens(now, zone):
        payload = (last or {}).get("payload") or {}
        incomplete = ((last or {}).get("outcome") == "failed"
                      or payload.get("mission_status") in ("pending", "failed")
                      or (bool(payload.get("mission") and payload.get("work"))
                          and not (last or {}).get("initiative_id"))
                      or ((last or {}).get("decision") == "existing"
                          and not (last or {}).get("outcome")))
        attempts = payload.get("attempt", 1)
        try:
            attempts = int(attempts)
        except (TypeError, ValueError):
            attempts = MAX_WEEKLY_ATTEMPTS
        if (incomplete and now - last_at >= RETRY_AFTER and attempts < MAX_WEEKLY_ATTEMPTS
                and OPENS_AT_HOUR <= now.astimezone(_zone(zone)).hour < CLOSES_AT_HOUR):
            return True, "retrying unfinished weekly work"
        return False, "already reviewed this week"
    if not OPENS_AT_HOUR <= now.astimezone(_zone(zone)).hour < CLOSES_AT_HOUR:
        return False, "waiting for the founder's morning"
    return True, "a new week" if last_at else "first weekly review"


# ── what the analyst counts ─────────────────────────────────────────────────

def week_numbers(leads: list[dict], approvals: list[dict], now: datetime,
                 after_days: float, *, days: int = 7) -> dict:
    """The pipeline's week, counted off the rows. Pure - no model, no estimate."""
    from app.repositories.lead_repository import STAGE_ORDER

    test_ids = {str(l.get("id")) for l in leads if internal_test(l)}
    leads = business_leads(leads)
    approvals = [a for a in approvals or []
                 if str((a.get("payload") or {}).get("lead_id") or "") not in test_ids]
    since = now - timedelta(days=days)

    def trail(lead):
        return [e for e in (lead.get("pipeline") or []) if isinstance(e, dict)]

    def this_week(entry):
        at = _when(entry.get("at"))
        return bool(at and at >= since)

    open_leads = [l for l in leads if (l.get("status") or "new") not in _WON + _GONE
                  and not l.get("do_not_contact")]
    at_stage = {s: 0 for s in FUNNEL}
    for l in open_leads:
        stage = l.get("status") or "new"
        stage = "researched" if stage == "new" else stage
        if stage in at_stage:
            at_stage[stage] += 1

    # Reached, from each lead's own trail - a lead that replied was also contacted, and one
    # that ended somewhere still got as far as it got.
    reached = {s: 0 for s in FUNNEL}
    for l in leads:
        seen = {e.get("stage") for e in trail(l)}
        status = l.get("status") or "new"
        here = FUNNEL.index(status) if status in FUNNEL else -1
        for i, s in enumerate(FUNNEL):
            if (s == "qualified" and "qualified" not in seen and status != "qualified"
                    and any(e.get("qualification_pending") for e in trail(l))):
                continue
            if s in seen or here >= i:
                reached[s] += 1

    sent_to: dict[str, list[dict]] = {}
    for a in sorted(approvals or [], key=lambda a: str(a.get("created_at") or "")):
        lead_id = str((a.get("payload") or {}).get("lead_id") or "")
        if a.get("type") == "outreach_email" and outreach_sent(a) and lead_id:
            sent_to.setdefault(lead_id, []).append(a)

    week = {"new": 0, "moved_forward": 0, "replied": 0, "meetings": 0, "won": 0, "lost": 0}
    answered = []
    for l in leads:
        steps = trail(l)
        captured = _when(l.get("captured_at"))
        if captured and captured >= since:
            week["new"] += 1
        stages = {e.get("stage") for e in steps if this_week(e)}
        # Forward: a step this week that ranks above everything before it. Arriving in the
        # pipeline is "new", not a move.
        forward, best = False, 0
        for e in steps:
            rank = STAGE_ORDER.get(e.get("stage"))
            if rank is None:
                continue
            if this_week(e) and rank > best:
                forward = True
            best = max(best, rank)
        week["moved_forward"] += forward
        week["meetings"] += "meeting" in stages
        week["won"] += bool(stages & set(_WON))
        week["lost"] += bool(stages & set(_GONE))
        if "replied" in stages:
            week["replied"] += 1
            last = (sent_to.get(str(l.get("id"))) or [None])[-1]
            answered.append({"company": l.get("company_name") or l.get("target_domain") or "",
                             "to": ((last or {}).get("payload") or {}).get("subject") or ""})

    emails = {"sent": 0, "turned_down": 0, "waiting": 0}
    for a in approvals or []:
        if a.get("type") != "outreach_email":
            continue
        made = _when(a.get("created_at"))
        if not made or made < since:
            continue
        status = a.get("status")
        key = ("sent" if outreach_sent(a) else "turned_down" if status == "rejected"
               else "waiting" if status == "pending" else None)
        if key:
            emails[key] += 1

    stalled = quiet_leads(leads, now, after_days)
    reply_rate = (reached["replied"] / reached["contacted"]
                  if reached["contacted"] >= MIN_HISTORY else None)
    meeting_rate = (reached["meeting"] / reached["replied"]
                    if reached["replied"] >= MIN_HISTORY else None)
    replies = at_stage["contacted"] * reply_rate if reply_rate is not None else None
    if meeting_rate is None:
        meetings = None
    else:
        # Leads who already replied, plus the replies still expected from those contacted.
        meetings = (at_stage["replied"] + (replies or 0)) * meeting_rate
    return {
        "open": len(open_leads), "at_stage": at_stage, "this_week": week,
        "answered": answered[:8], "emails": emails,
        "now": {"stalled": len(stalled), "stalled_names": [s["company"] for s in stalled[:5]],
                "no_address": sum(1 for l in open_leads if not l.get("email")),
                "never_written_to": at_stage["researched"] + at_stage["qualified"],
                "waiting_for_founder": sum(1 for a in approvals or []
                                           if a.get("status") == "pending")},
        "forecast": {"contacted_ever": reached["contacted"], "replied_ever": reached["replied"],
                     "meetings_ever": reached["meeting"], "reply_rate": reply_rate,
                     "meeting_rate": meeting_rate, "expected_replies": replies,
                     "expected_meetings": meetings},
    }


def _n(count: float, one: str, many: str | None = None) -> str:
    return f"{count:g} {one if count == 1 else (many or one + 's')}"


def numbers_lines(n: dict, after_days: float) -> list[str]:
    """The counted week, as lines a person reads."""
    w, e, now, f = n["this_week"], n["emails"], n["now"], n["forecast"]
    stages = ", ".join(f"{c} {s}" for s, c in n["at_stage"].items() if c)
    lines = [
        f"Pipeline: {_n(n['open'], 'open lead')}" + (f" - {stages}" if stages else ""),
        f"This week: {w['new']} new, {w['moved_forward']} moved forward, {w['replied']} "
        f"replied, {_n(w['meetings'], 'meeting')} booked, {w['won']} won, {w['lost']} lost",
        f"Emails this week: {e['sent']} sent, {e['turned_down']} turned down, "
        f"{e['waiting']} waiting for you",
        f"Right now: {now['stalled']} quiet for {after_days:g}+ days"
        + (f" ({', '.join(x for x in now['stalled_names'] if x)})" if now["stalled_names"] else "")
        + f", {now['no_address']} with no address, {now['waiting_for_founder']} waiting "
          "for your yes",
    ]
    if n["answered"]:
        lines.append("Answered this week: " + "; ".join(
            a["company"] + (f' (to "{a["to"]}")' if a["to"] else "") for a in n["answered"]))
    if f["reply_rate"] is None:
        lines.append(f"Forecast: too little history to forecast from - "
                     f"{_n(f['contacted_ever'], 'lead')} contacted so far, and a rate off "
                     f"fewer than {MIN_HISTORY} is noise.")
    else:
        said = (f"Forecast: about {f['expected_replies']:.1f} more replies from the leads "
                f"now contacted ({f['replied_ever']} of {f['contacted_ever']} contacted have "
                "replied so far)")
        if f["expected_meetings"] is not None:
            said += (f", and about {f['expected_meetings']:.1f} meetings "
                     f"({f['meetings_ever']} of {f['replied_ever']} who replied went on to one)")
        lines.append(said + ". In leads, not money - no deal size is on file.")
    return lines


# ── what code allows of the director's weekly decision ──────────────────────

def validated_weekly(raw: dict, limit_left: int) -> dict:
    """The director's weekly call, held to the limit. Never raises."""
    raw = raw if isinstance(raw, dict) else {}
    out = {"read": " ".join(str(raw.get("read") or "").split())[:900],
           "question": " ".join(str(raw.get("question_for_alex") or "").split())[:600],
           "prospect": None, "limit_reached": False, "needs_buyer": False}
    # What the team's own emails taught it. When the director says there is enough of it
    # to act on and names a change, that change is the founder's to make - so it goes to
    # Alex as a question, carrying the numbers, rather than being acted on or dropped.
    lesson = raw.get("outreach_lesson") if isinstance(raw.get("outreach_lesson"), dict) else {}
    change = " ".join(str(lesson.get("change_to_propose") or "").split())[:300]
    if lesson:
        out["lesson"] = {k: " ".join(str(lesson.get(k) or "").split())[:300]
                         for k in ("answered_most", "silent_most")}
    if lesson.get("enough_to_act") is True and change and not out["question"]:
        out["question"] = (f"{change} - from our own emails: answered most: "
                           f"{out['lesson']['answered_most']}; silent: "
                           f"{out['lesson']['silent_most']}.")[:600]
    wanted = raw.get("prospect") if isinstance(raw.get("prospect"), dict) else None
    segment = " ".join(str((wanted or {}).get("segment") or "").split())[:140]
    if not wanted or not segment:
        return out
    # A search needs to know what the buyers ARE. Measured: the company's site says its
    # audience is "businesses that want AI employees", the director searched for exactly
    # that, and every company found was a competitor selling the same thing. Told the
    # principle in the prompt, it searched for it anyway, 3/3; asked to say what the line
    # on file does, as a named choice, it says so - and code holds the search until
    # someone has said who the buyers are.
    who = raw.get("who_we_sell_to") if isinstance(raw.get("who_we_sell_to"), dict) else {}
    says = str(who.get("says") or "").strip().lower()
    if says != "what_they_are":
        on_file = " ".join(str(who.get("on_file") or "").split())[:240]
        out["question"] = out["question"] or (
            "Who do we go after? "
            + (f"All that is on file is: \"{on_file}\" - that describes buyers by wanting "
               "what we sell, and a search for it finds the companies selling the same "
               "thing. " if on_file else "Nothing on file says who buys from us. ")
            + "Which businesses, by what they are - their business, their size, the "
              "situation they are in?")
        out["needs_buyer"] = True
        return out
    if limit_left <= 0:
        out["limit_reached"] = True
        return out
    try:
        how_many = int(wanted.get("how_many"))
    except (TypeError, ValueError):
        how_many = limit_left
    out["prospect"] = {"segment": segment, "how_many": max(1, min(how_many, limit_left)),
                       "why": " ".join(str(wanted.get("why") or "").split())[:300]}
    return out


# ── the review ──────────────────────────────────────────────────────────────

class WeeklyReview:

    def __init__(self, loop):
        self.loop = loop                     # the department loop: its team, its play

    def due(self, store, company: dict, dept: dict, now: datetime):
        last = store.latest(company["id"], dept["name"], WEEKLY_REVIEW, exclude_escalations=True)
        try:
            answer = store.answered(company["id"], dept["name"], WEEKLY_REVIEW)
        except Exception as e:
            log.debug(f"[{dept['name']}] weekly: Alex's answers unavailable: {e}")
            answer = None
        ok, why = weekly_due(last, now, company.get("timezone"), answer)
        return ok, why, answer

    def run(self, company: dict, dept: dict, charter: Charter, guardrails: dict,
            now: datetime, why: str, answer: dict | None = None) -> str:
        from app.repositories.department_signal_repository import DepartmentSignalRepository
        from app.repositories.lead_repository import LeadRepository

        company_id = company["id"]
        director = self.loop._director(dept, charter)
        if not director:
            log.warning(f"[{dept['name']}] weekly: no director to run it")
            return "no_director"
        caps = {**{"max_new_prospects_per_week": 15, "max_leads_per_recovery": 10},
                **(guardrails.get("department_autonomy") or {})}
        after_days = float(guardrails.get("sales_stale_after_days") or 5)
        opens = week_opens(now, company.get("timezone"))

        leads = LeadRepository().list_for_company(company_id, limit=2000)
        numbers = week_numbers(leads, self._approvals(company_id, dept), now, after_days)
        found_this_week = sum(
            1 for l in leads if str(l.get("source_detail") or "").startswith("lead list:")
            and (_when(l.get("captured_at")) or now - timedelta(days=3650)) >= opens)
        limit_left = int(caps["max_new_prospects_per_week"]) - found_this_week

        store = DepartmentSignalRepository()
        last = store.latest(company_id, dept["name"], WEEKLY_REVIEW, exclude_escalations=True)
        last_at = _when((last or {}).get("created_at"))
        try:
            attempt = int(((last or {}).get("payload") or {}).get("attempt", 1)) + 1 if (
                last_at and last_at >= opens) else 1
        except (TypeError, ValueError):
            attempt = MAX_WEEKLY_ATTEMPTS
        try:
            from app.services.departments.loop import measure, results_line
            recent = [results_line(r) for r in
                      measure(company_id, store.recent_work(company_id, department=dept["name"]))]
        except Exception as e:
            log.warning(f"[{dept['name']}] weekly: earlier results unavailable: {e}")
            recent = []
        # The week's mission is taken once. A second look in the same week - a retry, or
        # Alex answering - carries the one already taken; asked again it would open a second
        # set of work for the same people. And only an EARLIER week's plan is closed: the
        # latest review is this week's own on a second look.
        from app.repositories.agent_repository import AgentRepository
        from app.services.departments import mission, sales_week
        this_week = bool(last_at and last_at >= opens)
        carried = ((last or {}).get("payload") or {}) if this_week else {}
        taken = bool(carried.get("mission"))
        mission_pending = bool(taken and carried.get("work") and (
            not (last or {}).get("initiative_id")
            or carried.get("mission_status") in ("pending", "failed")))
        # An opening retry is about saving the work already chosen. A completed search
        # must not be run again just because its mission or some steps failed to save.
        saved_mission_retry = bool(mission_pending and why == "retrying unfinished weekly work")
        mission_only_retry = bool(saved_mission_retry
                                  and carried.get("prospecting_outcome") not in ("pending", "failed"))
        max_items = int(caps.get("max_work_items_per_week") or 5)
        team = [] if taken else mission.team_of(
            AgentRepository().get_by_department(dept["id"]) or [], charter.director_role,
            company_id)
        # Read where the refill and the retries read it (prospect_discovery, resume_prospects),
        # so the director is told what will actually run.
        delivery_on = ((company.get("guardrails") or {}).get("sales_delivery") or {}).get(
            "enabled") is True
        standing = sales_week.standing_work(delivery_on, after_days, charter, team)
        team = sales_week.with_standing(team, charter, delivery_on)
        days = mission.week_days(now.astimezone(_zone(company.get("timezone"))).date())
        before = [] if this_week else mission.close_last_week(company_id, last)
        log.info(f"[{dept['name']}] weekly review - {why}")
        on_file = sales_week.pipeline_on_file(leads, now) if not taken or mission_pending else ""
        if saved_mission_retry:
            raw = carried.get("raw_decision") or {
                "read": (last or {}).get("reason") or "Saving this week's mission."}
        else:
            raw = self._decide(company, dept, charter, director, numbers, recent + before,
                               limit_left, answer, team=None if taken else team, days=days,
                               max_items=max_items, on_file=on_file, standing=standing)
        if not isinstance(raw, dict) or not raw:
            store.record({
                "company_id": company_id, "department": dept["name"], "kind": WEEKLY_REVIEW,
                **({"initiative_id": last["initiative_id"]}
                   if this_week and (last or {}).get("initiative_id") else {}),
                "subject_ids": ((last or {}).get("subject_ids") or []) if this_week else [],
                "acted_on": ((last or {}).get("acted_on") or []) if this_week else [],
                "decision": "ignore", "outcome": "failed",
                "outcome_note": "The director returned no decision; weekly review needs retrying.",
                "payload": {**carried, "numbers": numbers, "attempt": attempt},
                "recheck_after": (now + RETRY_AFTER).isoformat()})
            return "failed"
        decision = validated_weekly(raw, limit_left)
        if mission_only_retry:
            decision["prospect"] = None
        week = ({"mission": carried["mission"], "work": carried.get("work") or [], "held": []}
                if taken else sales_week.validated(raw, team, days, max_items, numbers, standing))
        needs_opening = bool(week["work"] and (not taken or mission_pending))
        noted = {**carried, "numbers": numbers, "raw_decision": raw, "woke_because": why,
                 "director": director.get("name"), "attempt": attempt,
                 "mission": week["mission"], "work": week["work"],
                 **({"mission_status": "pending"} if needs_opening else {}),
                 **({"prospecting_outcome": "pending"} if decision["prospect"] else {})}

        # Recorded before any work starts: a run that is cut short must not be a run that
        # happens again on the next tick, finding another fifteen companies.
        row = store.record({
            "company_id": company_id, "department": dept["name"], "kind": WEEKLY_REVIEW,
            **({"initiative_id": last["initiative_id"]}
               if taken and (last or {}).get("initiative_id") else {}),
            "subject_ids": ((last or {}).get("subject_ids") or []) if mission_only_retry else [],
            "acted_on": ((last or {}).get("acted_on") or []) if mission_only_retry else [],
            "payload": noted,
            "decision": "existing" if decision["prospect"] else "ignore",
            "outcome": None if decision["prospect"] or needs_opening else "done",
            "reason": decision["read"] or None,
            "recheck_after": (opens + timedelta(days=7)).isoformat()})
        if not row:
            log.warning(f"[{dept['name']}] weekly: signal not stored; no work started")
            return "not_recorded"
        if decision["question"]:
            try:
                store.record({
                    "company_id": company_id, "department": dept["name"],
                    "kind": WEEKLY_REVIEW, "subject_ids": [], "acted_on": [],
                    "payload": {"beside": True}, "decision": "escalate",
                    "reason": decision["question"],
                    "recheck_after": (opens + timedelta(days=7)).isoformat()})
            except Exception as e:
                log.warning(f"[{dept['name']}] weekly: question for Alex not recorded: {e}")

        # The mission becomes this week's plan: each part a step with its owner and its
        # day, run by the plan runner. Opened before prospecting, which can take the whole
        # tick - a week whose search ran long still has its plan.
        opened = None
        if taken and (last or {}).get("initiative_id"):
            store.amend(row["id"], company_id, {"initiative_id": (last or {}).get("initiative_id")})
        mission_failed = False
        if needs_opening:
            try:
                opened = mission.open_week(company, dept, week, now, on_file=on_file)
            except Exception as e:
                log.error(f"[{dept['name']}] weekly: this week's plan was not opened: {e}")
                opened = {"why": f"This week's plan could not be opened: {str(e)[:160]}"}
            opened = opened or {"why": "This week's plan could not be recorded."}
            if opened.get("initiative_id"):
                store.amend(row["id"], company_id, {"initiative_id": opened["initiative_id"]})
            mission_failed = bool(not opened.get("initiative_id") or opened.get("why"))
            noted = {**noted, "mission_status": "failed" if mission_failed else "opened",
                     "mission_error": opened.get("why") or (
                         "This week's plan could not be recorded." if mission_failed else "")}
            store.amend(row["id"], company_id, {
                "payload": noted,
                "outcome": "failed" if mission_failed else (None if decision["prospect"] else "done"),
                "outcome_note": noted["mission_error"] or None})

        prospecting = None
        if decision["prospect"] and row:
            try:
                prospecting = self._prospect(company, dept, charter, director,
                                             decision["prospect"], caps, now)
            except Exception as e:
                log.error(f"[{dept['name']}] weekly: prospecting failed: {e}")
                prospecting = {"segment": decision["prospect"]["segment"],
                               "error": f"The search broke before it finished: {str(e)[:160]}"}
            play = prospecting.get("play") or {}
            prospecting_outcome = play.get("status") or ("failed" if prospecting.get("error") else "done")
            store.amend(row["id"], company_id, {
                "acted_on": prospecting.get("approached") or [],
                "payload": {**noted,
                            "prospecting_outcome": prospecting_outcome,
                            "found": prospecting.get("found") or [],
                            "prospecting": {k: prospecting.get(k) for k in (
                                "segment", "asked", "listed", "new", "already_known", "error")}},
                "outcome": "failed" if mission_failed else prospecting_outcome,
                "outcome_note": (noted.get("mission_error") or play.get("why")
                                 or prospecting.get("error") or "")[:1000] or None})

        self._report(company, dept, charter, director, numbers, decision, prospecting,
                     after_days, opens, week=week if not taken or needs_opening else None, opened=opened,
                     before=before)
        return "weekly"

    # ── the pieces ───────────────────────────────────────────────────────────

    @staticmethod
    def _approvals(company_id: str, dept: dict) -> list[dict]:
        """What Sales has put in front of the founder: its emails, replies and offers."""
        from app.db.client import supabase

        rows = (supabase.table("approvals")
                .select("type,status,payload,department_id,created_at,reviewed_at,title")
                .eq("company_id", company_id)
                .in_("type", ["outreach_email", "inbound_reply", "scheduling_offer"])
                .order("created_at", desc=True).limit(500).execute().data or [])
        from app.services.outreach.sales_delivery_service import delivery_receipts
        return [r for r in rows if r.get("type") == "outreach_email"
                or str(r.get("department_id") or "") == str(dept["id"])] + delivery_receipts(company_id)

    def _decide(self, company: dict, dept: dict, charter: Charter, director: dict,
                numbers: dict, recent: list[str], limit_left: int,
                answer: dict | None, *, team: list[dict] | None = None,
                days: list[str] | None = None, max_items: int = 5,
                on_file: str = "", standing: list[tuple[str, str]] | None = None) -> dict:
        from app.services.departments import sales_week
        name = director.get("name") or "the director"
        role = (director.get("role") or charter.director_role).replace("_", " ")
        system = (
            f"You are {name}, {role} at {company.get('name') or 'the company'}.\n\n"
            f"{charter.text()}\n\n"
            "It is the start of the week. Nobody asked for this: looking at your whole "
            "department once a week is yours to do, because some problems trip no alarm - a "
            "week where nothing stalled and nothing entered the pipeline either. Below are "
            "your pipeline's numbers (counted from the rows - they are facts), what your "
            "earlier moves led to, and what the company says about itself.\n"
            "Decide two things.\n"
            "1. Your read: in two to four plain sentences, what moved, what is stuck, and "
            "what Sales does about it this week. Say only what the numbers below show.\n"
            "2. Whether the pipeline needs new prospects this week. It does when too few "
            "open leads are left to work or too few are coming in; it does not when the team "
            "already has reachable leads ready for first contact. "
            "Missing-contact or deferred leads do not provide reachable first-contact "
            "coverage; when that coverage is low, fresh discovery can proceed alongside "
            "contact research. If numbers.refill is present, use its coverage rather than "
            "treating every open record as ready for outreach. "
            "If new prospects are needed, say what kind of company to look for and how "
            "many - taken only from what the company says about "
            "who it sells to, or from what Alex has told you. A segment a search can use "
            "says what the BUYER is: their business, their size, the situation they are in. "
            "\"Businesses that want what we sell\" does not say who they are - it describes "
            "them by our product, and a search for it finds the companies that sell the "
            "same thing, which are our competitors. If that is all that is written about "
            "who buys, or nothing is, you do not know who to go after: leave prospect null "
            "and ask Alex which businesses, by what they are. Do not narrow it down "
            "yourself - that is the company's decision, not a guess to search with.\n"
            "Before deciding, write down what you are going on: in who_we_sell_to, quote "
            "what is written below about who buys - the company's own words, or what Alex "
            "told you - and say what that quote does: \"what_they_are\" (it says what kind "
            "of business they are), \"only_that_they_want_what_we_sell\" (it describes them "
            "only by wanting our product), or \"nothing\" (nothing is written).\n"
            "What your team's own emails have led to so far is below (what_our_outreach_"
            "led_to), by the kind of company each was found as and the kind of address it "
            "went to. Say in your read what it showed. Each group says itself whether there is "
            "enough to judge it (enough_to_judge) - take that, do not re-judge it; "
            "enough_to_act is true when the groups you compare both have enough. Who the "
            "company goes after is still its decision, so you do not "
            "switch on your own: when your results point at a kind of company or address the "
            "company has not chosen (one kind answering, another silent with enough of it to "
            "mean something), keep this week to what is on file and put the change to Alex in "
            "question_for_alex, with the numbers it rests on.\n"
            f"At most {max(limit_left, 0)} new companies may be found this week. Everything "
            "your team sends follows the workspace Sales delivery policy.\n"
            # The week's mission - asked only on the first look of a week (see run).
            + (sales_week.brief(max_items, standing) if team is not None else "")
            # The lesson is asked first and as its own fields: told in prose to weigh what
            # our emails led to, the director restated the pipeline counts and never
            # mentioned a kind of company answering 5 of 10 against another's 0 of 12.
            + 'Return ONLY JSON: {"outreach_lesson": {"answered_most": "which kind of '
              'company or address answered most, with its numbers, or none", '
              '"silent_most": "which stayed silent, with its numbers, or none", '
              '"enough_to_act": true|false, "change_to_propose": "the change to who we go '
              'after that the founder should decide, or empty"}, '
              '"read": "...", "who_we_sell_to": {"on_file": "...", '
            '"says": "what_they_are|only_that_they_want_what_we_sell|nothing"}, '
            '"prospect": {"segment": "...", "how_many": 10, "why": "..."}, '
            + (sales_week.fields(standing) if team is not None else "")
            + '"question_for_alex": ""} - prospect is null when none are needed.'
        )
        try:
            from app.services.departments.learning import outreach_record
            learned = outreach_record(company["id"])
        except Exception as e:
            log.warning(f"[{dept['name']}] outreach record unavailable: {e}")
            learned = {}
        context = {"numbers": numbers, "what_your_earlier_moves_led_to": recent,
                   "what_our_outreach_led_to": learned,
                   # The rows themselves, not only their count: a week planned from "9
                   # researched" cannot say anything about which nine or what they are.
                   **({"your_team": team, "days_left_this_week": days,
                       "your_pipeline": on_file}
                      if team is not None else {}),
                   "what_the_company_says_about_itself": {
                       "description": str(company.get("description") or "")[:1500],
                       "industry": company.get("industry"),
                       "from_its_site": str(company.get("knowledge") or "")[:2500]}}
        # Everything Alex has answered for this department, not only the latest: "who do we
        # go after" is asked once, and the answer has to be there every Monday after.
        try:
            from app.repositories.department_signal_repository import DepartmentSignalRepository
            told = DepartmentSignalRepository().answers(company["id"], dept["name"])
        except Exception as e:
            log.debug(f"[{dept['name']}] weekly: Alex's earlier answers unavailable: {e}")
            told = [answer] if answer else []
        if told:
            context["what_alex_has_told_you"] = [
                {"you_asked": a.get("reason"), "alex_said": a.get("outcome_note"),
                 "on": str(a.get("created_at") or "")[:10]} for a in told]
        try:
            from app.services.outreach.public_contacts import _ask
            return _ask(system, json.dumps(context, ensure_ascii=False, default=str)[:30000])
        except Exception as e:
            log.warning(f"[{dept['name']}] weekly decision call failed: {e}")
            return {}

    def _prospect(self, company: dict, dept: dict, charter: Charter, director: dict,
                  wanted: dict, caps: dict, now: datetime, *, existing: list | None = None) -> dict:
        """Find accounts, let the director choose fit, research contacts, then hand off."""
        from app.agents.registry import agent_for
        from app.repositories.agent_repository import AgentRepository
        from app.repositories.lead_repository import LeadRepository

        company_id = company["id"]
        team = {n.get("role"): n for n in AgentRepository().get_by_department(dept["id"]) or []}
        node = team.get(charter.research_role)
        out = {"segment": wanted["segment"], "asked": wanted["how_many"],
               "researcher": (node or {}).get("name")}
        if not node:
            return {**out, "error": f"Nobody in {dept['name']} researches prospects "
                                    f"({charter.research_role})."}
        agent = agent_for(company_id, {k: v for k, v in node.items() if k != "department"})
        agent._restricted = True
        agent._drafts_allowed = True
        agent._human_departments = [str(dept["id"])]

        repo = LeadRepository()
        if existing is None:
            known_rows = repo.list_for_company(company_id, limit=2000)
            known = {str(l["id"]) for l in known_rows}
            lookup = {"segment": wanted["segment"], "count": wanted["how_many"]}
            domains = [l["target_domain"] for l in known_rows if l.get("target_domain")]
            if domains:
                lookup["exclude_domains"] = domains
            result, _ = agent._build_lead_list(lookup)
            new = [l for l in repo.list_for_company(company_id, limit=2000)
                   if str(l["id"]) not in known][:wanted["how_many"]]
        else:
            new = existing
            result = {"success": True, "lead_count": 0, "already_known": len(new)}
        out.update(listed=result.get("lead_count") or 0, new=len(new) if existing is None else 0,
                   already_known=result.get("already_known") or 0,
                   error=None if result.get("success") else result.get("error"))
        if not new:
            return out

        # Search lists and name-based domain lookups can select an unrelated business.
        # The confirmed buyer segment must be evidenced on its actual website before
        # contact enrichment or email writing can begin.
        # The competitor question is asked of every new account, segment or not: whatever a
        # search returned, nobody is emailed a pitch for the thing they sell themselves.
        buyer = ((company.get("guardrails") or {}).get("sales_delivery") or {}).get("buyer_segment")
        we_sell = " ".join(str(company.get(k) or "") for k in ("description", "industry")).strip()
        try:
            from app.services.memory.contextual_search import ContextualSearch
            rivals = ContextualSearch().profile(company_id).get("competitors") or []
        except Exception:
            rivals = []
        identity_wait = []
        if buyer or we_sell:
            from app.services.outreach.prospect_identity import check_buyer_site
            verified = []
            for row in new:
                try:
                    check = check_buyer_site(row.get("company_name"), row.get("target_domain"),
                                             buyer, we_sell=we_sell, competitors=rivals)
                except Exception as exc:
                    check = {"confirmed": False, "reason": f"Buyer identity check failed: {str(exc)[:160]}"}
                if check["confirmed"]:
                    qualification = {**(row.get("qualification") or {}),
                                     "buyer_identity": {**check, "checked_at": now.isoformat()}}
                    if not repo.update(row["id"], company_id, {"qualification": qualification}):
                        raise RuntimeError("Could not persist verified buyer identity")
                    row["qualification"] = qualification
                    verified.append(row)
                else:
                    reason = "Buyer identity check: " + check["reason"]
                    save_work(repo, company_id, row, state="fit_deferred",
                              owner=charter.research_role, reason=reason, now=now)
                    # Deferred comes back for another look in a week; a competitor never
                    # becomes a buyer by waiting, so it leaves the pipeline instead.
                    if check.get("competitor"):
                        repo.update(row["id"], company_id, {"status": "disqualified"})
                    identity_wait.append({"id": str(row["id"]), "company": row.get("company_name"),
                                          "why": reason})
            new = verified
            if not new:
                return {**out, "left": identity_wait, "approached": [], "found": []}

        facts = [lead_facts(l, now) for l in new]
        chosen, left = self._choose(company, charter, director, facts,
                                    int(caps["max_leads_per_recovery"]))
        by_id = {f["id"]: f for f in facts}
        rows_by_id = {str(l["id"]): l for l in new}
        out["left"] = identity_wait + [{"id": w["id"], "company": by_id[w["id"]]["company"],
                        "why": w["why"]} for w in left]
        for wait in left:
            save_work(repo, company_id, rows_by_id[wait["id"]], state="fit_deferred",
                      owner=charter.director_role, reason=wait["why"], now=now)
        if not chosen:
            return {**out, "approached": [], "found": []}

        # Who to write to, per company - the tool, called, not asked for.
        general: list[str] = []
        lookup_errors: dict[str, str] = {}
        for lead_id in chosen:
            try:
                if by_id[lead_id]["email"]:
                    continue
                looked, _ = agent._find_contacts({"company": by_id[lead_id]["company"],
                                                  "limit": 1})
            except Exception as e:
                lookup_errors[lead_id] = str(e)[:300]
                log.warning(f"[{dept['name']}] weekly: contact lookup failed for "
                            f"{by_id[lead_id]['company']}: {e}")
                continue
            if self._use_general_inbox(repo, company_id, lead_id, by_id[lead_id], looked):
                general.append(by_id[lead_id]["company"])
        out["general_inbox"] = general
        fresh_rows = {str(l["id"]): l
                      for l in repo.list_for_company(company_id, limit=2000)
                      if str(l["id"]) in set(chosen)}
        for lead_id in chosen:
            row = fresh_rows.get(lead_id) or rows_by_id[lead_id]
            has_address = bool(row.get("email")) and row.get("email_verified") is not False
            save_work(repo, company_id, row,
                      state="outreach_pending" if has_address else "contact_missing",
                      owner=charter.outreach_role if has_address else charter.research_role,
                      reason="First email is due" if has_address else
                             (lookup_errors.get(lead_id) or
                              "No usable public contact email found; retry contact research later."),
                      now=now)
        found = [lead_facts(fresh_rows.get(i) or rows_by_id[i], now) for i in chosen]
        play = self.loop._play(
            company, dept, charter, found, chosen,
            f"{director.get('name')}, your director, chose these new prospects to approach: "
            f"{wanted['why'] or 'the pipeline needs new companies to work'}",
            self.loop.FIRST_EMAIL, email="first email")
        for row in repo.list_for_company(company_id, limit=2000):
            if str(row["id"]) not in chosen:
                continue
            if row.get("status") == "contacted":
                save_work(repo, company_id, row, state="contacted", owner=charter.outreach_role,
                          reason="First email delivered; follow-up waits for reply or cooldown.", now=now)
            elif row.get("email") and row.get("email_verified") is not False:
                save_work(repo, company_id, row, state="outreach_blocked", owner=charter.outreach_role,
                          reason=play.get("why") or "First-email delivery is not confirmed; review delivery evidence.",
                          now=now)
        return {**out, "approached": chosen, "found": found, "play": play}

    def resume_prospects(self, company, dept, charter, guardrails, now):
        """Finish yesterday's research without waiting for another Monday review."""
        from app.repositories.agent_repository import AgentRepository
        from app.repositories.department_signal_repository import DepartmentSignalRepository
        from app.repositories.lead_repository import LeadRepository
        policy = (company.get("guardrails") or {}).get("sales_delivery") or {}
        if not charter.research_role:
            return None
        store = DepartmentSignalRepository()
        kind = "SALES_PROSPECT_BACKLOG"
        last = store.latest(company["id"], dept["name"], kind)
        if ((last or {}).get("payload") or {}).get("report_status") == "pending":
            self._publish_backlog(store, company, dept, last)
        if policy.get("enabled") is not True:
            return None
        # Match the review's working hours, in the company's own timezone.
        local = now.astimezone(_zone(company.get("timezone")))
        if not 8 <= local.hour < 20:
            return None
        at = _when((last or {}).get("created_at"))
        requested = _when(policy.get("resume_requested_at"))
        forced = bool(requested and timedelta(0) <= now - requested < timedelta(days=1)
                      and (not at or requested > at))
        if at and now - at < timedelta(days=1) and not forced:
            return None
        leads = [l for l in business_leads(LeadRepository().list_for_company(company["id"], limit=2000))
                 if l.get("status") in ("researched", "qualified")
                 and not l.get("do_not_contact") and l.get("email_verified") is not False
                 and (work_due(l, now) or forced)]
        if forced and isinstance(policy.get("resume_lead_ids"), list):
            requested_ids = set(str(i) for i in policy["resume_lead_ids"])
            leads = [lead for lead in leads if str(lead["id"]) in requested_ids]
        if not leads:
            return None
        leads = sorted(leads, key=queue_priority)[:3]
        director = next((n for n in AgentRepository().get_by_department(dept["id"]) or []
                         if n.get("role") == charter.director_role), None)
        if not director:
            return None
        ids = [str(l["id"]) for l in leads]
        claim = {}
        if forced:
            from uuid import NAMESPACE_URL, uuid5
            claim["id"] = str(uuid5(NAMESPACE_URL, f"sales-resume:{company['id']}:{dept['id']}:{requested.isoformat()}"))
        try:
            signal = store.record({**claim, "company_id": company["id"],
                               "department": dept["name"], "kind": kind,
                               "decision": "new", "reason": "Finish researched prospects awaiting first contact",
                               "subject_ids": ids, "acted_on": ids,
                               "payload": {"attempt": 1, "trigger": "owner_retry" if forced else "scheduled",
                                           "found": [lead_facts(l, now) for l in leads]}})
        except Exception as exc:
            if forced and getattr(exc, "code", None) == "23505":
                return "prospects_claimed"
            raise
        if not signal:
            return "failed"
        try:
            result = self._prospect(company, dept, charter, director,
                                    {"segment": "saved target buyers", "how_many": len(leads),
                                     "why": "These researched companies have not received their first email."},
                                    {"max_leads_per_recovery": 3}, now, existing=leads)
            payload = {"attempt": 1, "trigger": "owner_retry" if forced else "scheduled",
                       "found": result.get("found") or [], "left": result.get("left") or [],
                       "prospecting": result, "director": director, "report_status": "pending"}
            store.amend(signal["id"], company["id"], {
                "acted_on": result.get("approached") or [],
                "payload": payload})
            status = (result.get("play") or {}).get("status") or ("failed" if result.get("error") else "done")
            store.set_outcome(signal["id"], company["id"], status,
                              json.dumps(result, default=str)[:1000])
            # Reporting failure must not replay a successful or ambiguous email attempt.
            self._publish_backlog(store, company, dept, {**signal, "payload": payload})
            from app.services.departments.blockers import STUCK, raise_if_repeating
            if status in STUCK:
                try:
                    raise_if_repeating(company, dept, charter, director, kind)
                except Exception as e:     # asking must never fail the run itself
                    log.warning(f"[{dept['name']}] blocker check failed: {e}")
            return "prospects_" + status
        except Exception as exc:
            store.set_outcome(signal["id"], company["id"], "failed", str(exc))
            payload = {"attempt": 1, "trigger": "owner_retry" if forced else "scheduled",
                       "director": director, "prospecting": {"error": str(exc)},
                       "report_status": "pending"}
            store.amend(signal["id"], company["id"], {"payload": payload})
            self._publish_backlog(store, company, dept, {**signal, "payload": payload})
            raise

    @staticmethod
    def _publish_backlog(store, company, dept, signal):
        from app.services.departments.sales_reporting import publish_backlog
        payload = signal.get("payload") or {}
        try:
            refs = publish_backlog(company, dept, payload.get("director") or {},
                                   signal["id"], payload.get("prospecting") or {})
            store.amend(signal["id"], company["id"], {
                "payload": {**payload, "report_status": "posted", "chat": refs}})
        except Exception as exc:
            log.warning(f"Sales backlog report pending for {signal['id']}: {exc}")

    @staticmethod
    def _use_general_inbox(repo, company_id: str, lead_id: str, facts: dict,
                           looked: dict) -> bool:
        """No person's address is published - write to the inbox their own site prints.

        Without a contact database, a company's pages usually name people and print one
        shared address. That address was read on their own site, on their own domain, so
        it is a real way to reach them and not a guess - but it is not a person's, and
        the lead says so, so whoever approves the email knows where it is going.
        """
        from app.repositories.lead_repository import _domain_of
        from app.services.outreach.prospect_enrichment_service import usable_email

        lead = next((l for l in repo.list_for_company(company_id, limit=2000)
                     if str(l["id"]) == str(lead_id)), None)
        if not lead or lead.get("email") or not facts.get("domain"):
            return False
        for row in (looked or {}).get("company_addresses") or []:
            address = str(row[1] if isinstance(row, (list, tuple)) and len(row) > 1 else "").strip()
            source = str(row[2] if isinstance(row, (list, tuple)) and len(row) > 2 else "")
            # A published privacy, security or jobs inbox is not a sales contact.
            import re
            local_parts = set(re.split(r"[._+\-]", address.split("@")[0].lower()))
            if local_parts & {"privacy", "legal", "dpo", "abuse", "security", "press", "media",
                              "careers", "jobs", "billing", "support", "help", "noreply", "unsubscribe"}:
                continue
            # Their own domain only: a page can print a partner's or an agency's address.
            if usable_email(address) and _domain_of(address) == _domain_of(facts["domain"]):
                note = (f"Address is the company's general inbox, printed on their own site"
                        + (f" ({source})" if source else "") + " - not a named person's.")
                saved = repo.update(lead_id, company_id, {
                    "email": address, "email_verified": None,
                    "notes": (str(lead.get("notes") or "") + "\n" + note).strip()[-1500:]})
                return bool(saved and saved.get("email") == address)
        return False

    def _choose(self, company: dict, charter: Charter, director: dict, facts: list[dict],
                max_leads: int) -> tuple[list[str], list[dict]]:
        """Which of the companies found are worth a first email now - the director's call."""
        from app.services.departments.loop import normalize_triage

        name = director.get("name") or "the director"
        system = (
            f"You are {name}, running Sales at {company.get('name') or 'the company'}.\n\n"
            f"{charter.text()}\n\n"
            "Your researcher found these companies for the kind you asked for. Choose which "
            "ones Sales writes to now. For EACH: act - worth a first email now; or wait - not "
            f"now, and why. At most {max_leads} may be approached. Judge only from what is "
            "written about each one and what the company says about itself. Fit means this "
            "company could use what we sell in its own business - not that its product "
            "resembles ours: a company in a different line of business from ours is the "
            "ordinary customer, so 'unrelated to our product' is never a reason to wait. A "
            "company whose fit the facts do not show is a wait, and so is one that sells what we sell - "
            "that is a competitor, not a customer. A company whose own product does any one "
            "of the main jobs ours does is a competitor for that job and will not buy it from "
            "us - go job by job through what the workspace's documented product does, not by "
            "the department name Sales. Sharing only the buyer segment is not competition. If fit or "
            "product overlap is unknown, say which evidence is missing; do not label the "
            "account a competitor from its industry alone. Selling to the same target "
            "market is not product overlap. Recheck the facts independently of old work "
            "decisions. First identify the workspace's core product from its description, "
            "then compare each prospect's product before deciding. Verified buyer_identity "
            "contains current own-site product evidence; use it ahead of a directory "
            "ranking in old notes. A first discovery email does not require proof of "
            "purchase intent; judge a plausible use case within the confirmed segment.\n"
            'Return ONLY JSON: {"workspace_core_product": "...", "leads": '
            '[{"id": "...", "prospect_core_product": "...", "action": "act|wait", "why": "..."}]}'
        )
        context = {"companies_found": [{"id": f["id"], "company": f["company"],
                                        "site": f["domain"], "why_it_fits": f["notes"],
                                        "buyer_identity": f.get("buyer_identity"),
                                        "previous_work": {k: v for k, v in (f.get("sales_work") or {}).items()
                                                          if k != "reason"}}
                                       for f in facts],
                   "what_the_company_says_about_itself":
                       str(company.get("description") or "")[:1500]}
        try:
            from app.services.outreach.public_contacts import _ask
            raw = _ask(system, json.dumps(context, ensure_ascii=False, default=str)[:20000])
        except Exception as e:
            log.warning(f"weekly: choice call failed: {e}")
            raw = {}
        triage = normalize_triage(raw, [f["id"] for f in facts])
        return triage["lead_ids"][:max(1, max_leads)], triage["wait"]

    @staticmethod
    def _report(company: dict, dept: dict, charter: Charter, director: dict, numbers: dict,
                decision: dict, prospecting: dict | None, after_days: float,
                opens: datetime, *, week: dict | None = None, opened: dict | None = None,
                before: list[str] | None = None) -> None:
        """One message, in the department's standing weekly thread."""
        from app.repositories.agent_repository import AgentRepository
        from app.services.social.digest_delivery import deliver, is_new_company, titled

        team = {n.get("role"): n for n in AgentRepository().get_by_department(dept["id"]) or []}
        analyst = (team.get(charter.analyst_role) or {}).get("name")
        who = director.get("name") or f"{dept['name']} director"
        first_day = week_start(company, opens.astimezone(_zone(company.get("timezone"))).date())
        lines = [f"*{dept['name']} - week of {first_day:%d %b}*",
                 (f"Counted by {analyst} from the pipeline" if analyst
                  else "Counted from the pipeline") + " - rows, not estimates:"]
        lines += [f"- {l}" for l in numbers_lines(numbers, after_days)]
        if before:
            lines += [""] + before
        if decision["read"]:
            lines += ["", f"*{who}'s read:* {decision['read']}"]
        if week is not None:
            from app.services.departments.mission import week_lines
            lines += week_lines(week, opened, who)

        p = prospecting
        if p:
            finder = p.get("researcher") or "The team"
            lines += ["", f"*New prospects* - {finder} looked for: {p['segment']}"]
            if p.get("error") and not p.get("new"):
                lines.append(f"- Nothing reached the pipeline: {p['error']}")
            else:
                lines.append(f"- {p.get('listed', 0)} found in what was actually read; "
                             f"{p.get('new', 0)} new to the pipeline, "
                             f"{p.get('already_known', 0)} already there")
            play = p.get("play") or {}
            if p.get("approached"):
                names = [f["company"] for f in p.get("found") or []]
                lines.append(f"- {who} chose {len(names)} to approach: {', '.join(names)}")
            if play.get("approvals"):
                for a in play["approvals"][:12]:
                    from app.services.departments.outcomes import follow_up_state
                    mail_payload = a.get("payload") or {}
                    lines.append(f"- First email to {mail_payload.get('to')}: {follow_up_state(a)}")
            if play.get("to_check"):
                lines += ["", "*Check before you approve* - these say something about our "
                              "product that nothing on file supports:"]
                lines += [f"- {name}: " + "; ".join(f'"{w}"' for w in what)
                          for name, what in play["to_check"]]
            if p.get("general_inbox"):
                lines += ["", "*Going to a general inbox* - their site prints no person's "
                              "address, so these go to the shared one it does print: "
                              + ", ".join(p["general_inbox"])]
            if play.get("missing"):
                lines += ["", "*No first email prepared for:* " + ", ".join(play["missing"])
                          + " - no address was found for them, or the draft was not queued."]
            if p.get("left"):
                lines += ["", "*Left for now:*"]
                lines += [f"- {w['company']}: {w['why']}" for w in p["left"][:10] if w.get("why")]
        elif decision["limit_reached"]:
            lines += ["", "*New prospects:* this week's limit on new companies is already "
                          "used, so none were looked for."]
        elif not decision["question"]:
            lines += ["", f"*New prospects:* {who} decided the pipeline does not need new "
                          "companies this week."]
        if decision["question"]:
            lines += ["", f"*Taken to Alex:* {decision['question']}"]

        short = "\n".join(lines)
        output = ((prospecting or {}).get("play") or {}).get("output") or ""
        deliver(company["id"], company, short, header="",
                subject=titled(company, f"{dept['name']} - weekly report"),
                kind="department_report", subject_id=str(dept["id"]),
                chat_title=f"{dept['name']} - weekly", broadcast=False,
                email=not is_new_company(company),
                chat_body=short + (f"\n\n{output}" if output else ""))
