"""Marketing runs itself the way Sales does: its own numbers wake its director.

WHAT WAS WRONG. Marketing had hands and no head. A daily pass wrote content, a tick placed
it and raised approvals, and nothing ever asked whether any of it could go out. Measured on
a real workspace: sixty-one drafts, fifty-nine of them written in one day; ten approval
bundles waiting eight days, most of them the same launch post; not one thing ever published
- and no channel connected to publish on. Every part did its job and the department as a
whole was manufacturing a pile. A person in that seat stops and says "connect LinkedIn and
pick one of these ten"; nothing here could notice.

    watcher (queries, no model)      what is connected, what went out, what is waiting
        -> findings the director has not already decided about
        -> the director decides, FINDING BY FINDING: act | wait | ask Alex
        -> act is one thing: write this week's posts for a channel that is connected and
           quiet. It is run in an order code sets - the writer's own tool per post, then
           ONE approval for the week - and it is done when that approval exists.
        -> what needs someone else (an account to connect, a decision about what already
           waits) goes to Alex as a request, and nothing more is written meanwhile
    once a week, the same look happens whether or not anything was found, and the director
    takes a MISSION for the week: what will be true by Sunday, and who on the team does
    which part of it, on which day. Each part is a step of that week's plan, handed to its
    owner on its day and done when the work is there to open (see initiative_runner). Next
    Monday the director starts from what last week's mission actually led to.
    where the founder was shown a plan when they joined, that plan's week is where the
    mission comes from, and its first week starts the moment the plan is written - nobody
    is asked to start it (see founder_plan).

WHAT CODE DECIDES. Which channels can be acted on (connected ones the watcher called quiet),
how many posts a week, that nothing here publishes - the week goes to the founder as one
approval whatever the workspace's auto-publish setting - and that a finding already with
Alex is not raised again.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.services.departments.charters import Charter
from app.services.departments import mission
from app.services.departments.mission import (  # noqa: F401 - the week's own parts
    last_week_lines, member_named, team_of, week_days)

log = get_logger(__name__)

WATCH = "MARKETING_PIPELINE"
WEEKLY = "MARKETING_WEEKLY_REVIEW"
#: Sources that are marketing's own: someone raised their hand through something we put out.
OWN_LEAD_SOURCES = ("form", "social", "landing_page", "community", "website")
_SENT = ("approved", "executed", "sent", "published")
NO_CHANNEL, WAITING, UNMEASURED = "no_channel", "waiting", "unmeasured"


def _when(value) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _days(since: datetime | None, now: datetime) -> int | None:
    return None if since is None else max(0, int((now - since).total_seconds() // 86400))


def campaign_of(title: str | None) -> str:
    """An approval's campaign, without the wrapper the card adds - what makes two bundles
    the same piece of work."""
    text = re.sub(r"^\s*approve all:\s*", "", str(title or ""), flags=re.I)
    text = re.sub(r"\(\s*\d+\s*posts?\s*\)\s*$", "", text, flags=re.I)
    return " ".join(text.lower().replace("–", "-").split())


# ── what the watcher reads ──────────────────────────────────────────────────

def read_state(connected: list[str], items: list[dict], approvals: list[dict],
               leads: list[dict], now: datetime, owned: dict | None = None) -> dict:
    """Marketing's own position, counted off the rows. Pure - no model, no estimate.

    `owned` is what the department has besides social channels - the company's site,
    whether anything measures it, its landing pages. Shown the social numbers alone, a
    director with fifteen people planned nothing for any of them: a search specialist has
    work on a site that exists, but nothing in front of the director said there was one.
    """
    week, month = now - timedelta(days=7), now - timedelta(days=30)
    channels: dict[str, dict] = {p: {"published_7d": 0, "published_30d": 0,
                                     "last_published_days": None, "scheduled_ahead": 0,
                                     "waiting": 0} for p in connected}
    published_7d = published_ever = drafts = 0
    oldest_draft: datetime | None = None
    for it in items or []:
        platform = str(it.get("platform") or "").lower()
        status = str(it.get("status") or "")
        out = _when(it.get("published_at"))
        if status == "published" or out:
            published_ever += 1
            when = out or _when(it.get("updated_at"))
            if when and when >= week:
                published_7d += 1
            ch = channels.get(platform)
            if ch is not None and when:
                ch["published_7d"] += when >= week
                ch["published_30d"] += when >= month
                age = _days(when, now)
                if ch["last_published_days"] is None or age < ch["last_published_days"]:
                    ch["last_published_days"] = age
        elif status == "draft":
            drafts += 1
            made = _when(it.get("created_at"))
            if made and (oldest_draft is None or made < oldest_draft):
                oldest_draft = made
        elif status in ("scheduled", "approved"):
            due = _when(it.get("scheduled_at"))
            if platform in channels and due and due > now:
                channels[platform]["scheduled_ahead"] += 1

    pending = [a for a in approvals or [] if a.get("type") == "social_campaign"
               and a.get("status") == "pending"]
    waiting_posts, oldest_wait = 0, None
    for a in pending:
        posts = (a.get("payload") or {}).get("posts") or []
        waiting_posts += len(posts)
        for p in posts:
            ch = channels.get(str((p or {}).get("platform") or "").lower())
            if ch is not None:
                ch["waiting"] += 1
        made = _when(a.get("created_at"))
        if made and (oldest_wait is None or made < oldest_wait):
            oldest_wait = made
    names = [campaign_of(a.get("title")) for a in pending]
    turned_down = [{"campaign": campaign_of(a.get("title")), "on": str(a.get("reviewed_at") or "")[:10],
                    "founder_said": " ".join(str(a.get("feedback") or "").split())[:240]}
                   for a in approvals or [] if a.get("type") == "social_campaign"
                   and a.get("status") == "rejected"
                   and (_when(a.get("reviewed_at") or a.get("created_at")) or month) >= month]
    own = [l for l in leads or [] if str(l.get("source") or "") in OWN_LEAD_SOURCES
           and (_when(l.get("captured_at")) or month) >= week]
    return {
        "owned": owned or {},
        "connected": list(connected), "channels": channels,
        "published_7d": published_7d, "published_ever": published_ever,
        "drafts": drafts, "drafts_oldest_days": _days(oldest_draft, now),
        "waiting": {"bundles": len(pending), "posts": waiting_posts,
                    "oldest_days": _days(oldest_wait, now),
                    "distinct": len(set(names)), "campaigns": sorted(set(names))[:6]},
        "turned_down": turned_down[-5:], "leads_7d": len(own),
    }


def findings(state: dict, quiet_days: float, waiting_days: float) -> list[dict]:
    """What a person in the director's seat would stop at. Pure; ids are stable, so the
    same finding does not wake anyone twice."""
    out = []
    waiting = state["waiting"]
    if not state["connected"]:
        out.append({"id": NO_CHANNEL, "what": (
            "No channel to publish on is connected. Nothing Marketing writes can go out"
            + (f" - {state['drafts']} drafts and {waiting['bundles']} approval bundle(s) are "
               "already sitting with nowhere to go" if state["drafts"] or waiting["bundles"] else "")
            + ".")})
    if waiting["bundles"] and (waiting["oldest_days"] or 0) >= waiting_days:
        same = waiting["bundles"] - waiting["distinct"]
        out.append({"id": WAITING, "what": (
            f"{waiting['bundles']} approval bundle(s) ({waiting['posts']} posts) have waited "
            f"up to {waiting['oldest_days']} days for the founder"
            + (f"; {same} of them repeat a campaign already in the list" if same > 0 else "")
            + "."), "campaigns": waiting["campaigns"]})
    owned = state.get("owned") or {}
    if owned.get("website") and not owned.get("analytics") and not owned.get("search_console"):
        out.append({"id": UNMEASURED, "what": (
            f"Nothing measures {owned['website']}: neither analytics nor search console is "
            "connected, so nobody can say how the company is found or what visitors do.")})
    for platform, ch in state["channels"].items():
        last = ch["last_published_days"]
        if ((last is None or last >= quiet_days) and not ch["scheduled_ahead"]
                and not ch["waiting"]):
            out.append({"id": f"quiet:{platform}", "channel": platform, "what": (
                f"{platform} is connected and "
                + ("has never had anything published" if last is None
                   else f"has had nothing published for {last} days")
                + ", nothing is scheduled and nothing for it is waiting for approval.")})
    return out


def numbers_lines(state: dict) -> list[str]:
    """The department's week, as lines a person reads."""
    w = state["waiting"]
    lines = [
        ("Connected channels: " + ", ".join(state["connected"])) if state["connected"]
        else "Connected channels: none - nothing can be published",
        f"Published: {state['published_7d']} this week, {state['published_ever']} ever",
    ]
    for platform, ch in state["channels"].items():
        last = ("never published" if ch["last_published_days"] is None
                else f"last published {ch['last_published_days']} days ago")
        lines.append(f"{platform}: {ch['published_7d']} this week, {last}, "
                     f"{ch['scheduled_ahead']} scheduled, {ch['waiting']} waiting for your yes")
    lines.append(f"Waiting for your yes: {w['bundles']} bundle(s), {w['posts']} posts"
                 + (f", the oldest for {w['oldest_days']} days" if w["bundles"] else ""))
    lines.append(f"Drafts never placed: {state['drafts']}"
                 + (f", the oldest {state['drafts_oldest_days']} days old" if state["drafts"] else ""))
    lines.append(f"Leads through marketing's own channels this week: {state['leads_7d']}")
    owned = state.get("owned") or {}
    if owned:
        pages = owned.get("landing_pages") or {}
        lines.append(
            (f"Website: {owned['website']}" if owned.get("website") else "Website: none on file")
            + " - measured by "
            + (", ".join(n for n, on in (("analytics", owned.get("analytics")),
                                         ("search console", owned.get("search_console"))) if on)
               or "nothing")
            + f"; landing pages: {pages.get('published', 0)} live, {pages.get('draft', 0)} draft")
    return lines


# ── what code allows of the director's decision ─────────────────────────────

def validated_plan(raw: dict, found: list[dict], max_posts: int) -> dict:
    """The director's calls, held to what Marketing may do alone. Never raises.

    - a call for each finding; one it did not answer for is a wait, said so
    - only a quiet, connected channel can be acted on - "act" on anything else is a request
      to Alex, because the only move there belongs to someone else
    - posts only for channels being acted on, each with something to be about, at most
      `max_posts` in all; a channel acted on with no post planned is not acted on
    """
    from app.services.departments.loop import normalize_triage

    raw = raw if isinstance(raw, dict) else {}
    ids = [f["id"] for f in found]
    triage = normalize_triage({"leads": raw.get("findings"), "reason": raw.get("read"),
                               "question_for_alex": raw.get("question_for_alex")}, ids)
    by_id = {f["id"]: f for f in found}
    act, ask, wait = [], list(triage["ask"]), list(triage["wait"])
    whys = {str(i.get("id")): " ".join(str(i.get("why") or "").split())[:300]
            for i in (raw.get("findings") or []) if isinstance(i, dict)}
    for fid in triage["lead_ids"]:
        if by_id[fid].get("channel"):
            act.append(fid)
        else:
            ask.append({"id": fid, "why": whys.get(fid) or "needs a decision above Marketing"})
    channels = {by_id[i]["channel"] for i in act}
    posts = []
    for p in raw.get("posts") or []:
        if not isinstance(p, dict):
            continue
        channel = str(p.get("channel") or "").strip().lower()
        about = " ".join(str(p.get("about") or "").split())[:300]
        if channel in channels and len(about) >= 8 and len(posts) < max(0, max_posts):
            posts.append({"channel": channel, "about": about})
    planned = {p["channel"] for p in posts}
    for fid in list(act):
        if by_id[fid]["channel"] not in planned:
            act.remove(fid)
            wait.append({"id": fid, "why": (
                "this week's limit on posts is used" if max_posts <= 0
                else "nothing was planned to post there")})
    try:
        recheck = max(1.0, min(float(raw.get("recheck_in_days")), 14.0))
    except (TypeError, ValueError):
        recheck = 3.0
    return {"read": " ".join(str(raw.get("read") or "").split())[:900],
            "act": act, "ask": ask, "wait": wait, "posts": posts,
            "question": triage["question"][:600], "recheck_in_days": recheck}


WAITS_ON = ("nothing", "a_channel", "an_open_decision")


def validated_week(raw: dict, team: list[dict], days: list[str], max_items: int, *,
                   can_publish: bool = True, planned: dict | None = None) -> dict:
    """Marketing's week, held to the team and to what can be used (see mission.validated_week).

    Told "do not add to the pile", with sixty-one drafts unplaced and no channel connected,
    the director still opened the week with "write three fresh LinkedIn drafts ... for once
    a channel is connected". Asked instead to say, for each item, what its result waits on -
    nothing / a_channel / an_open_decision - it says so itself, and code holds what cannot
    be used yet. (The third option was first called "the_founder", and every item came back
    with it - each result would be READ by the founder. What it waits on is what has to
    happen before it is of use, not who reads it afterwards.)

    A task from the plan the founder was shown is not held at all (`planned`, see
    founder_plan): they are waiting to read that blog post or see that carousel, and with
    no channel connected - every new company - holding it would start the plan's first week
    with nothing of it. A plan written minutes ago starts today: the founder is there.
    """
    planned = planned or {}
    tasks = {t["id"]: t for t in (planned.get("this_week") or []) + (planned.get("earlier") or [])}
    return mission.validated_week(
        raw, team, days, max_items, options=WAITS_ON, plan_tasks=tasks,
        plan_day=(days[0] if planned.get("just_written") and days else None),
        plan_mission=(f"Week {planned.get('week')} of the founder's plan"
                      + (f": {planned['theme']}" if planned.get("theme") else "") if tasks else ""),
        holds={"an_open_decision": "a decision that is not Marketing's",
               **({} if can_publish else {"a_channel": "a channel to publish on"})})


def drafts_text(items: list[dict], budget: int = 5200, each: int = 420) -> str:
    """What is already written and unpublished, for whoever is given work on it.

    The department's drafts live in its calendar, and nobody on the team reads the calendar
    for old copy: handed "refine the sixty-one drafts into five", the writer asked the
    social manager for them, the social manager said they were not in anything she could
    reach, and the brand-voice specialist waited on both. So the drafts go with the work.
    The same post written three times is shown once; what does not fit is counted, not
    silently left out.

    What has ended is left out, and counted: a holding reply stored as a post, and a draft that names
    a date that has passed. Handed over as copy already written, an offer whose deadline had passed
    and a reply that was not a post were both taken as current by the next run.
    """
    from app.services.content.ended import is_refusal, passed_dates
    seen, lines, used, ended = set(), [], 0, 0
    drafts = [i for i in items or [] if i.get("status") == "draft" and str(i.get("body") or "").strip()]
    for item in drafts:
        body = " ".join(str(item["body"]).split())
        key = body[:120].lower()
        if key in seen:
            continue
        seen.add(key)
        if is_refusal(body) or passed_dates(body):
            ended += 1
            continue
        line = f"[{len(lines) + 1}] ({item.get('platform') or 'no channel'}) {body[:each]}"
        if used + len(line) > budget:
            continue
        lines.append(line)
        used += len(line)
    if not lines:
        return ""
    rest = len(seen) - len(lines) - ended
    return ("WHAT IS ALREADY WRITTEN AND UNPUBLISHED - the department's own drafts, quoted "
            "here because the team has no other way to read them"
            + (f" ({rest} more exist and did not fit)" if rest > 0 else "")
            + (f" ({ended} left out: an offer or date that has passed, or a reply that was not a post)"
               if ended else "")
            + ". They are earlier copy, not facts: an offer, price, date or delivery promise in one is "
              "repeated only when the company's facts state it today.\n"
            + "\n".join(lines))


def claims_in(unsourced) -> list[str]:
    """The sentences a writer's check could not source, whatever shape it reported them in."""
    out: list[str] = []
    for entry in unsourced or []:
        found = entry.get("claims") if isinstance(entry, dict) else [entry]
        for claim in found if isinstance(found, list) else [found]:
            text = " ".join(str(claim or "").split())
            if text and text not in out:
                out.append(text[:240])
    return out


def asked_of_alex(plan: dict, found: list[dict]) -> str:
    """What Marketing is asking, finding by finding - the request Alex reads."""
    by_id = {f["id"]: f for f in found}
    lines = [f"{(by_id.get(a['id']) or {}).get('what') or a['id']} {a['why']}".strip()
             for a in plan["ask"]]
    return ((plan["question"] + " - " if plan["question"] else "") + " | ".join(lines))[:1000]


def covered(channels: list[str], approvals: list[dict]) -> list[str]:
    """The channels acted on that have nothing waiting for the founder from this run."""
    waiting = {str((p or {}).get("platform") or "").lower()
               for a in approvals or [] if a.get("type") == "social_campaign"
               for p in ((a.get("payload") or {}).get("posts") or [])}
    return [c for c in channels if c not in waiting]


# ── the loop ────────────────────────────────────────────────────────────────

class MarketingLoop:

    def __init__(self, loop):
        self.loop = loop                     # the department loop: finds the director

    def run(self, company: dict, dept: dict, charter: Charter, guardrails: dict,
            now: datetime) -> str:
        from app.repositories.department_signal_repository import DepartmentSignalRepository
        from app.services.departments.loop import should_wake
        from app.services.departments.weekly import (
            weekly_due, week_opens, RETRY_AFTER, MAX_WEEKLY_ATTEMPTS,
        )

        company_id = company["id"]
        # A company still being set up has no week to plan yet - and a review held now,
        # minutes before Alex writes the founder their plan, takes this week's mission
        # without it. Then the plan arrives saying week one starts on its own, and it
        # cannot: the week is taken. So nothing until onboarding ends, and nothing while
        # the plan is being written (bounded - see founder_plan.being_written).
        if company.get("onboarding_completed") is False:
            return "onboarding"
        from app.services.departments import founder_plan
        shown = founder_plan.thread(company_id)
        if founder_plan.being_written(shown, now):
            return "waiting_for_plan"
        caps = {**{"max_wakes_per_day": 4, "max_posts_per_week": 5,
                   "max_work_items_per_week": 5},
                **(guardrails.get("department_autonomy") or {})}
        store = DepartmentSignalRepository()
        state = self.state(company_id, now)
        # A finding already with Alex is his move, exactly as a lead waiting on him is.
        with_alex = {i for r in store.open_requests(company_id)
                     if r.get("department") == dept["name"] for i in (r.get("acted_on") or [])}
        found = [f for f in findings(state,
                                     float(guardrails.get("marketing_quiet_after_days") or 7),
                                     float(guardrails.get("marketing_waiting_after_days") or 3))
                 if f["id"] not in with_alex]

        last_weekly = store.latest(company_id, dept["name"], WEEKLY)
        last_watch = store.latest(company_id, dept["name"], WATCH)
        last = max((r for r in (last_weekly, last_watch) if r),
                   key=lambda r: str(r.get("created_at") or ""), default=None)
        answer = None
        for kind in (WATCH, WEEKLY):
            try:
                got = store.answered(company_id, dept["name"], kind)
            except Exception as e:
                log.debug(f"[{dept['name']}] Alex's answers unavailable: {e}")
                got = None
            if got and (not answer or str(got.get("recheck_after")) > str(answer.get("recheck_after"))):
                answer = got

        weekly, why = weekly_due(last_weekly, now, company.get("timezone"), None)
        opens = week_opens(now, company.get("timezone"))
        reviewed = bool(last_weekly and (_when(last_weekly.get("created_at")) or now) >= opens)
        # The founder's plan, as the week this review would take from it (None when there
        # is none, or nothing of it is left for Marketing).
        planned = None
        if weekly or not reviewed:
            try:
                planned = founder_plan.for_department(
                    dept["name"], shown,
                    store.recent_of_kind(company_id, dept["name"], WEEKLY, limit=16), now, opens)
            except Exception as e:
                log.warning(f"[{dept['name']}] the founder's plan could not be read: {e}")
        if not weekly and not reviewed and planned and planned["just_written"]:
            # Outside the founder's day on purpose: they finished onboarding minutes ago
            # and are reading the plan this takes its week from.
            weekly, why = True, "the founder's plan was just written"
        # A failed review follows the bounded weekly retry schedule. Watch findings
        # must not bypass the cooldown and spend another model call every heartbeat.
        if (not weekly and last_weekly and last_weekly.get("outcome") == "failed"
                and (_when(last_weekly.get("created_at")) or now) >= week_opens(
                    now, company.get("timezone"))):
            return "retry_wait"
        if not weekly:
            wake, why = should_wake([f["id"] for f in found], last, now, answer)
            if not wake:
                return "quiet" if not found else "remembered"
        # Only the director's own wakes count against its daily cap - mission step results
        # and other runs are different work and must not spend it (see loop._department).
        if store.count_since(company_id, dept["name"], now - timedelta(days=1),
                             kinds=(WEEKLY, WATCH)) >= int(caps["max_wakes_per_day"]):
            return "wake_capped"
        director = self.loop._director(dept, charter)
        if not director:
            log.warning(f"[{dept['name']}] has no director to wake")
            return "no_director"

        week_ago = now - timedelta(days=7)
        used = sum(len((r.get("payload") or {}).get("posts") or [])
                   for r in store.recent_work(company_id, days=7, department=dept["name"])
                   if (_when(r.get("created_at")) or week_ago) >= week_ago)
        posts_left = int(caps["max_posts_per_week"]) - used
        log.info(f"[{dept['name']}] waking {director.get('name')}: {len(found)} finding(s) - {why}")
        try:
            earlier = self.results(company_id, store.recent_work(
                company_id, days=30, department=dept["name"]))
        except Exception as e:
            log.warning(f"[{dept['name']}] earlier results unavailable: {e}")
            earlier = []
        from app.repositories.agent_repository import AgentRepository
        from app.services.departments.weekly import _zone
        team = team_of(AgentRepository().get_by_department(dept["id"]) or [],
                       charter.director_role, company_id)
        days = week_days(now.astimezone(_zone(company.get("timezone"))).date())
        this_week = bool(last_weekly and (_when(last_weekly.get("created_at")) or now)
                         >= week_opens(now, company.get("timezone")))
        carried = (last_weekly.get("payload") or {}) if weekly and this_week else {}
        taken = bool(carried.get("mission") and carried.get("work"))
        try:
            attempt = int((last_weekly.get("payload") or {}).get("attempt", 1)) + 1 if this_week else 1
        except (TypeError, ValueError):
            attempt = MAX_WEEKLY_ATTEMPTS
        before = self._close_last_week(company_id, last_weekly) if weekly and not this_week else []
        planning = weekly and not taken             # the week's mission is taken once
        from app.services.departments import marketing_performance
        try:
            performance = marketing_performance.collect(company_id, company.get('website') or '') if planning else {}
        except Exception as exc:
            log.warning('Marketing performance read unavailable: %s', type(exc).__name__)
            performance = {'observations': [], 'limitations': ['Performance reports unavailable; no measured priority changes.']} if planning else {}
        if performance:
            state = {**state, 'weekly_performance': performance}
        raw = self._decide(company, dept, charter, director, state, found, earlier + before,
                           posts_left, answer, team=team if planning else None, days=days,
                           max_items=int(caps["max_work_items_per_week"]),
                           planned=planned if planning else None)
        if not isinstance(raw, dict) or not raw:
            store.record({
                "company_id": company_id, "department": dept["name"],
                "kind": WEEKLY if weekly else WATCH,
                "subject_ids": [f["id"] for f in found], "acted_on": [],
                "decision": "ignore", "outcome": "failed",
                "outcome_note": "The director returned no decision; review needs retrying.",
                "payload": {**carried, "attempt": attempt},
                "initiative_id": (last_weekly or {}).get("initiative_id") if taken else None,
                "recheck_after": (now + RETRY_AFTER).isoformat(),
            })
            return "failed"
        plan = validated_plan(raw, found, posts_left)
        priority_changes = marketing_performance.changes(raw, performance, planned) if planning else []
        review = {'evidence': performance, 'changes': priority_changes} if planning else carried.get('performance_review') or {}
        plan['performance_review'] = review
        week = ({"mission": carried["mission"], "work": carried["work"], "held": []}
                if taken else validated_week(raw, team, days, int(caps["max_work_items_per_week"]),
                               can_publish=bool(state["connected"]), planned=planned)
                if weekly else {"mission": "", "work": [], "held": []})
        ranks = {c['plan_task']: c['priority'] for c in priority_changes}
        if ranks:
            week['work'] = sorted(week['work'], key=lambda w: ranks.get(w.get('plan_task'), 100))
        # Which week of the founder's plan this was and what became of its tasks - what next
        # Monday counts from. A second look in the same week keeps the first one's.
        took = (founder_plan.progress(planned, week) if planning
                else carried.get("plan") if taken else None)

        # Recorded before any work starts, so a run cut short is not a second week of posts.
        noted = {"state": state, "found": found, "raw_decision": raw,
                 "posts": plan["posts"], "woke_because": why,
                 "director": director.get("name"), "mission": week["mission"],
                 "work": week["work"], "attempt": attempt,
                 "performance_review": review,
                 **({"plan": took} if took else {})}
        row = store.record({
            "company_id": company_id, "department": dept["name"],
            "kind": WEEKLY if weekly else WATCH,
            "subject_ids": [f["id"] for f in found], "acted_on": plan["act"],
            "payload": noted,
            "decision": ("existing" if plan["act"] or week["work"]
                         else "escalate" if plan["ask"] and not weekly else "ignore"),
            "reason": (asked_of_alex(plan, found) if plan["ask"] and not plan["act"] and not weekly
                       else plan["read"]) or None,
            "recheck_after": (now + timedelta(days=plan["recheck_in_days"])).isoformat()})
        if not row:
            return "not_recorded"
        if plan["ask"] and (plan["act"] or weekly):
            # Beside the work or the weekly review, a request of its own for Alex.
            try:
                store.record({
                    "company_id": company_id, "department": dept["name"], "kind": WATCH,
                    "subject_ids": [f["id"] for f in found],
                    "acted_on": [a["id"] for a in plan["ask"]],
                    "payload": {"beside": True, "found": found}, "decision": "escalate",
                    "reason": asked_of_alex(plan, found),
                    "recheck_after": (now + timedelta(days=plan["recheck_in_days"])).isoformat()})
            except Exception as e:
                log.warning(f"[{dept['name']}] request to Alex not recorded: {e}")
        elif plan["ask"] and row:
            store.amend(row["id"], company_id, {"acted_on": [a["id"] for a in plan["ask"]]})

        opened = None
        if week["work"] and row:
            # The mission becomes this week's plan: each part a step with its owner and its
            # day. From here the plan runs itself - nothing more is asked of anyone.
            if taken and last_weekly.get("initiative_id") and not carried.get("mission_open_error"):
                opened = {"initiative_id": last_weekly["initiative_id"], "why": ""}
            else:
                try:
                    opened = self._open_week(company, dept, week, now)
                except Exception as exc:
                    log.warning(f"[{dept['name']}] mission save failed: {exc}")
                    opened = {"why": f"The mission could not be saved: {str(exc)[:160]}"}
            noted["mission_open_error"] = (opened or {}).get("why") or (
                "The mission could not be saved." if not (opened or {}).get("initiative_id") else "")
            store.amend(row["id"], company_id, {
                "initiative_id": (opened or {}).get("initiative_id"),
                "payload": noted,
                "outcome": "failed" if noted["mission_open_error"] else "done",
                "outcome_note": noted["mission_open_error"] or None})
        work = None
        if plan["act"] and row:
            try:
                work = self._write_week(company, dept, charter, director, plan, found, now)
            except Exception as e:
                log.error(f"[{dept['name']}] writing the week failed: {e}")
                work = {"status": "blocked", "why": f"The run broke: {str(e)[:200]}",
                        "approvals": [], "written": [], "to_check": [], "missing": []}
            store.amend(row["id"], company_id, {
                "outcome": "failed" if noted.get("mission_open_error") else work["status"],
                "outcome_note": (noted.get("mission_open_error") or work.get("why") or "")[:1000] or None,
                "payload": {**noted, "approval_ids": [str(a.get("id")) for a in work["approvals"]]}})
        if weekly or work or plan["ask"]:
            self._tell(company, dept, charter, director, state, found, plan, work, weekly, now,
                       week=week, opened=opened, before=before)
        if planning and planned:
            # And in the plan's own thread, where the founder is: what became of each thing
            # they were shown.
            founder_plan.tell(company_id, dept["name"],
                              director.get("name") or f"{dept['name']}'s director",
                              planned, week, opened)
        return "weekly" if weekly else ("existing" if plan["act"] else
                                        "escalate" if plan["ask"] else "ignore")

    # ── the week ─────────────────────────────────────────────────────────────

    @staticmethod
    def _close_last_week(company_id: str, last_weekly: dict | None) -> list[str]:
        return mission.close_last_week(company_id, last_weekly)

    #: Who works from the unpublished drafts: the people who write, picture or check posts.
    DRAFT_READERS = frozenset({"social_media_manager", "content_writer", "creative_designer",
                               "brand_voice_specialist"})

    @staticmethod
    def _open_week(company: dict, dept: dict, week: dict, now: datetime) -> dict:
        """This week's plan, with the department's unpublished drafts going with the parts of the
        people who work from them: nobody on the team can read the calendar for old copy (see
        drafts_text), and nobody else needs it."""
        return mission.open_week(company, dept, week, now,
                                 on_file=MarketingLoop.drafts_on_file(company["id"]),
                                 on_file_for=set(MarketingLoop.DRAFT_READERS))

    # ── reading ──────────────────────────────────────────────────────────────

    @staticmethod
    def state(company_id: str, now: datetime) -> dict:
        from app.db.client import supabase
        from app.services.marketing_tick_service import MarketingTick

        connected = MarketingTick().connected_channels(company_id)
        items = (supabase.table("marketing_calendar_items")
                 .select("platform,status,published_at,scheduled_at,created_at,updated_at,content_type")
                 .eq("company_id", company_id).in_("content_type", ["post", "social_post"])
                 .order("created_at", desc=True).limit(1000).execute().data or [])
        approvals = (supabase.table("approvals")
                     .select("id,type,status,title,payload,feedback,created_at,reviewed_at")
                     .eq("company_id", company_id).eq("type", "social_campaign")
                     .order("created_at", desc=True).limit(200).execute().data or [])
        leads = (supabase.table("leads").select("source,captured_at")
                 .eq("company_id", company_id)
                 .gte("captured_at", (now - timedelta(days=8)).isoformat())
                 .limit(1000).execute().data or [])
        return read_state(connected, items, approvals, leads, now,
                          MarketingLoop.owned(company_id))

    @staticmethod
    def drafts_on_file(company_id: str) -> str:
        from app.db.client import supabase
        try:
            rows = (supabase.table("marketing_calendar_items").select("platform,status,body,created_at")
                    .eq("company_id", company_id).eq("status", "draft")
                    .in_("content_type", ["post", "social_post"])
                    .order("created_at", desc=True).limit(200).execute().data or [])
        except Exception as e:
            log.debug(f"drafts on file unreadable for {company_id}: {e}")
            return ""
        return drafts_text(rows)

    @staticmethod
    def owned(company_id: str) -> dict:
        """What Marketing has besides social channels. Facts only; unknown is said as such."""
        from app.db.client import supabase

        out: dict = {"website": None, "analytics": False, "search_console": False,
                     "landing_pages": {"published": 0, "draft": 0}}
        try:
            from app.repositories.company_repository import CompanyRepository
            out["website"] = (CompanyRepository().get_by_id(company_id) or {}).get("website") or None
            from app.repositories.integration_repository import IntegrationRepository
            from app.utils.provider_utils import is_provider_connected
            repo = IntegrationRepository()
            out["analytics"] = is_provider_connected(repo, company_id, "google_analytics")
            out["search_console"] = is_provider_connected(repo, company_id, "google_search_console")
            for page in (supabase.table("landing_pages").select("status")
                         .eq("company_id", company_id).limit(200).execute().data or []):
                key = "published" if page.get("status") == "published" else "draft"
                out["landing_pages"][key] += 1
        except Exception as e:
            log.debug(f"what marketing owns could not be fully read for {company_id}: {e}")
        return out

    @staticmethod
    def results(company_id: str, rows: list[dict]) -> list[str]:
        """What became of each week Marketing wrote: one line per run that made posts."""
        from app.db.client import supabase

        wanted = {i for r in rows for i in ((r.get("payload") or {}).get("approval_ids") or [])}
        if not wanted:
            return []
        got = {str(a["id"]): a for a in (supabase.table("approvals")
                                         .select("id,status,feedback,payload").eq("company_id", company_id)
                                         .in_("id", sorted(wanted)).execute().data or [])}
        lines = []
        for r in rows:
            for aid in (r.get("payload") or {}).get("approval_ids") or []:
                a = got.get(str(aid))
                posts = len(((a or {}).get("payload") or {}).get("posts") or [])
                status = (a or {}).get("status") or "gone"
                said = {"pending": "still waiting for the founder's yes",
                        "rejected": "turned down by the founder"
                                    + (f" - they said: {a['feedback'][:200]}" if (a or {}).get("feedback") else "")}
                lines.append(f"{str(r.get('created_at'))[:10]}: {posts} post(s) put to the founder - "
                             + said.get(status, "approved" if status in _SENT else status))
        return lines

    # ── the director's judgement ─────────────────────────────────────────────

    def _decide(self, company: dict, dept: dict, charter: Charter, director: dict,
                state: dict, found: list[dict], earlier: list[str], posts_left: int,
                answer: dict | None, *, team: list[dict] | None = None,
                days: list[str] | None = None, max_items: int = 5,
                planned: dict | None = None) -> dict:
        from app.services.departments import founder_plan
        name = director.get("name") or "the director"
        role = (director.get("role") or charter.director_role).replace("_", " ")
        the_plan = founder_plan.context(planned) if team is not None else None
        from app.services.departments.marketing_foundation import context as foundation_context
        from app.services.departments.marketing_foundation import being_written
        from app.services.ai_visibility.planner_context import for_planner as ai_visibility_context
        foundation = '\n\n'.join(x for x in (foundation_context(company.get('id') or ''),
                                              being_written(company.get('id') or ''),
                                              ai_visibility_context(company.get('id') or '')) if x)
        system = (
            f"You are {name}, {role} at {company.get('name') or 'the company'}.\n\n"
            f"{foundation}\n\n"
            f"{charter.text()}\n\n"
            "When weekly_performance has observations, use those measured changes to prioritise this week's "
            "remaining plan tasks. Return performance_changes with existing plan_task IDs, integer priority "
            "(1 is highest), rationale and exact evidence_ids from the observations. Do not invent a task ID, "
            "cancel completed work, change budgets or claim a causal explanation from a correlation. Missing "
            "reports, zero baselines or mismatched sites provide no growth conclusion. If no valid evidence "
            "supports a change, return an empty performance_changes list and keep the plan priorities.\n"
            "Nobody asked you to look at this. Below are your department's own numbers "
            "(counted from the rows - they are facts) and what a check of them found. Decide, "
            "for EACH finding, what Marketing does about it:\n"
            "- act: it is Marketing's move now, and one Marketing may make alone. The only "
            "such move here is writing this week's posts for a channel that is connected and "
            "quiet.\n"
            "- wait: not now. Say why.\n"
            "- ask_alex: what would fix it belongs to someone else - an account only the "
            "owner can connect, a decision about work already waiting for approval, money, "
            "what the company says about itself. Say exactly what has to be done or decided.\n"
            "More content is not progress when what is already written cannot go out. If "
            "nothing can be published, or finished work is already waiting for a yes, adding "
            "to the pile helps nobody - say what is in the way instead.\n"
            f"For each channel you act on, plan its posts for this week - at most "
            f"{max(posts_left, 0)} in all - and say what each one is about. A post is about "
            "something the company has said about itself below, or something the founder "
            "approved before; never a customer, a number, a price or a feature that is not "
            "written here. What the founder turned down tells you what not to repeat.\n"
            "Also give your read: two to four plain sentences on what the numbers show and "
            "what Marketing does this week. Only what the numbers show.\n"
            + (mission.week_brief(
                ground=(
                    "WHAT YOUR TEAM CAN DO WITH "
                    "NOTHING CONNECTED: read anything public, the company's own site included; "
                    "research; write; design; analyse what is already on file. What they cannot "
                    "do without an account: publish, send, spend, or see numbers that live "
                    "behind a tool nobody connected. Judge each remit against that, not against "
                    "what would be ideal. AND THERE ARE TWO KINDS OF WORK. Something to PUBLISH "
                    "needs somewhere to publish it. Something to KNOW - what is wrong with a "
                    "page, who actually buys, which of the things already written are the best, "
                    "what a competitor is doing - needs only a reader: the founder, Sales, you. "
                    "It is used the day it is read, it adds to no pile, and it is how a waiting "
                    "decision gets easier to take. With nowhere to publish, the first kind "
                    "stops and the second does not. Changing the company's existing pages - their "
                    "text, code or markup - is done by whoever runs the site: your team writes the "
                    "change, ready to paste in, and never says it made it. "),
                worth=(
                    "The work worth a day is work that moves one of your numbers above, or makes "
                    "a decision that is already waiting easier to take - for the founder, for "
                    "Sales, for you. A channel to publish on is one way your charter is met, not "
                    "the whole of it: your team also owns things that need no account and "
                    "nobody's permission to work on. Read each remit and ask what of it is worth "
                    "a day this week. What is waiting on someone else stops the work that "
                    "depends on it, not the rest.\n"),
                waits=[
                    ("nothing", "once it exists, somebody "
                                "(the founder, Sales, a teammate) can read it and act on it this "
                                "week as things stand"),
                    ("a_channel", "it is something to publish, and there is "
                                  "nowhere to publish it"),
                    ("an_open_decision", "it is only of use after "
                                         "something already asked for and not yet answered: an "
                                         "approval that is waiting, a question with Alex")],
                waits_like=(": a brief for posts that cannot go out waits on what the posts "
                            "wait on"),
                also=(
                    "Posts for a channel you are acting on go in `posts` and nowhere else: they "
                    "are written from that list and put to the founder as one approval. Giving "
                    "the same posts to somebody as work as well gets them written twice.\n"),
                never=("Nothing in the week spends money or "
                       "publishes: whatever would is prepared and waits for the founder."),
                max_items=max_items, planned=bool(the_plan))
               if team is not None else "")
            + 'Return ONLY JSON: {"read": "...", "findings": [{"id": "...", "action": '
            '"act|wait|ask_alex", "why": "..."}], "posts": [{"channel": "...", "about": '
            '"..."}], '
            + (mission.week_fields(WAITS_ON, planned=bool(the_plan)) if team is not None else "")
            + '"performance_changes": [{"plan_task":"existing id", "priority":1, "rationale":"", "evidence_ids":[]}], '
            + '"question_for_alex": "", "recheck_in_days": 3}'
        )
        context = {"your_numbers": state, "findings": found,
                   "what_your_earlier_weeks_led_to": earlier,
                   **({"your_team": team, "days_left_this_week": days}
                      if team is not None else {}),
                   **({"the_plan_the_founder_was_shown": the_plan} if the_plan else {}),
                   "what_the_company_says_about_itself": {
                       "description": str(company.get("description") or "")[:1500],
                       "from_its_site": str(company.get("knowledge") or "")[:2500]}}
        try:
            from app.repositories.department_signal_repository import DepartmentSignalRepository
            told = DepartmentSignalRepository().answers(company["id"], dept["name"])
        except Exception as e:
            log.debug(f"[{dept['name']}] Alex's earlier answers unavailable: {e}")
            told = [answer] if answer else []
        if told:
            context["what_alex_has_told_you"] = [
                {"you_asked": a.get("reason"), "alex_said": a.get("outcome_note"),
                 "on": str(a.get("created_at") or "")[:10]} for a in told]
        try:
            return mission.ask(system, json.dumps(context, ensure_ascii=False, default=str)[:30000])
        except Exception as e:
            log.warning(f"[{dept['name']}] decision call failed: {e}")
            return {}

    # ── the work ─────────────────────────────────────────────────────────────

    def _write_week(self, company: dict, dept: dict, charter: Charter, director: dict,
                    plan: dict, found: list[dict], now: datetime) -> dict:
        """The writer's own tool once per post, then ONE approval for the week.

        In an order code sets, for the reason the Sales play is: handed "write this week's
        posts and submit them", an agent wrote the posts and described submitting them. And
        one approval, not one per post - ten bundles waiting eight days is what one per
        piece turned into.
        """
        from app.agents.registry import agent_for
        from app.repositories.agent_repository import AgentRepository
        from app.services.company.initiative_runner import InitiativeRunner
        from app.services.departments.loop import PLAY_BUDGET

        company_id = company["id"]
        started = datetime.now(timezone.utc)
        team = {n.get("role"): n for n in AgentRepository().get_by_department(dept["id"]) or []}
        node = team.get(charter.outreach_role)
        out = {"status": "blocked", "why": "", "approvals": [], "written": [], "to_check": [],
               "missing": [], "writer": (node or {}).get("name")}
        if not node:
            return {**out, "why": f"Nobody in {dept['name']} writes posts ({charter.outreach_role})."}
        agent = agent_for(company_id, {k: v for k, v in node.items() if k != "department"})
        # Unattended: may prepare and ask, may not publish, may not reach outside Marketing.
        agent._restricted = True
        agent._drafts_allowed = True
        agent._human_departments = [str(dept["id"])]

        posts = []
        for planned in plan["posts"]:
            if datetime.now(timezone.utc) - started > PLAY_BUDGET:
                log.warning(f"[{dept['name']}] writing over its time budget - the rest waits")
                break
            # The tool reads the task for which channel was asked for; it is this post's.
            agent._task = f"{planned['about']} - for {planned['channel']}"
            try:
                result, action = agent._adapt_posts_for_platforms({
                    "source_topic": planned["about"], "platforms": [planned["channel"]]})
            except Exception as e:
                log.warning(f"[{dept['name']}] post not written ({planned['about'][:60]}): {e}")
                continue
            made = [p for p in ((action or {}).get("social_posts") or [])
                    if str(p.get("platform") or "").lower() == planned["channel"]
                    and str(p.get("copy") or "").strip()]
            if not made:
                continue
            post = {"platform": planned["channel"], "post_copy": made[0]["copy"],
                    "scheduled_at": "asap", "title": planned["about"][:120]}
            # A picture goes with the post only if it can actually be published. Measured: the
            # writer attached a picture whose file was never made, the approval step
            # skipped every post for it, and a week of five written posts came to nothing.
            # A post without its picture is still a post; one for a channel that cannot
            # take a text-only post is left for the approval step to say so.
            asset = str(made[0].get("asset_id") or "").strip()
            if asset and self._picture_is_there(company_id, asset):
                post["asset_id"] = asset
            posts.append(post)
            out["written"].append({"channel": planned["channel"], "about": planned["about"]})
            for claim in claims_in((result or {}).get("unsourced_claims")):
                out["to_check"].append((planned["about"][:80], claim))
        if not posts:
            return {**out, "why": "No post came back from the writer for this week."}

        agent._task = "This week's posts, put to the founder as one thing to approve"
        from app.services.departments.weekly import _zone, week_start
        today = now.astimezone(_zone(company.get("timezone"))).date()
        result, _ = agent._submit_campaign_for_approval({
            "campaign": f"{dept['name']} - week of {week_start(company, today):%d %b}",
            "posts": posts})
        approvals = [a for a in InitiativeRunner._approvals_since(company_id, started)
                     if a.get("type") == "social_campaign"]
        channels = sorted({p["channel"] for p in plan["posts"]})
        out["approvals"], out["missing"] = approvals, covered(channels, approvals)
        if out["missing"]:
            # Done is the week waiting for the founder, not the run having finished.
            return {**out, "why": ("Nothing is waiting for approval for: "
                                   + ", ".join(out["missing"])
                                   + (f" ({(result or {}).get('error')})" if (result or {}).get("error") else ""))}
        return {**out, "status": "done", "why": ""}

    @staticmethod
    def _picture_is_there(company_id: str, asset_id: str) -> bool:
        try:
            from app.services.content.social_media_upload import publishable_url
            return bool(publishable_url(company_id, asset_id).get("ok"))
        except Exception as e:
            log.debug(f"picture {asset_id} could not be checked: {e}")
            return False

    # ── telling the founder ──────────────────────────────────────────────────

    @staticmethod
    def _tell(company: dict, dept: dict, charter: Charter, director: dict, state: dict,
              found: list[dict], plan: dict, work: dict | None, weekly: bool,
              now: datetime, *, week: dict | None = None, opened: dict | None = None,
              before: list[str] | None = None) -> None:
        """One message, in the department's standing thread."""
        from app.repositories.agent_repository import AgentRepository
        from app.services.social.digest_delivery import deliver, is_new_company, titled

        team = {n.get("role"): n for n in AgentRepository().get_by_department(dept["id"]) or []}
        analyst = (team.get(charter.analyst_role) or {}).get("name")
        who = director.get("name") or f"{dept['name']} director"
        by_id = {f["id"]: f for f in found}
        from app.services.departments.weekly import _zone, week_start
        today = now.astimezone(_zone(company.get("timezone"))).date()
        monday = week_start(company, today)
        lines = [f"*{dept['name']} - week of {monday:%d %b}*" if weekly
                 else f"*{dept['name']} looked at its own numbers*",
                 (f"Counted by {analyst}" if analyst else "Counted") + " - rows, not estimates:"]
        lines += [f"- {l}" for l in numbers_lines(state)]
        if before:
            lines += [""] + before
        if plan["read"]:
            lines += ["", f"*{who}'s read:* {plan['read']}"]
        lines += mission.week_lines(week, opened, who, weekly)
        from app.services.departments.marketing_performance import lines as performance_lines
        lines += performance_lines(plan.get('performance_review') or {})
        if work:
            if work["approvals"]:
                lines += ["", "*This week's posts, waiting for your yes* - one approval, "
                              "nothing goes out until you give it:"]
                lines += [f"- {a.get('title')}" for a in work["approvals"][:4]]
                lines += [f"  - {w['channel']}: {w['about']}" for w in work["written"][:8]]
            if work["to_check"]:
                lines += ["", "*Check before you approve* - these say something nothing on "
                              "file supports:"]
                lines += [f"- {about}: \"{claim}\"" for about, claim in work["to_check"][:6]]
            if work["status"] != "done":
                lines += ["", f"*Not finished:* {work['why']}"]
        if plan["ask"]:
            lines += ["", "*Taken to Alex* - yours to settle:"]
            lines += [f"- {(by_id.get(a['id']) or {}).get('what') or a['id']} {a['why']}".strip()
                      for a in plan["ask"]]
        waits = [w for w in plan["wait"] if w.get("why") and w["id"] in by_id]
        if waits:
            lines += ["", "*Left for now:*"]
            lines += [f"- {by_id[w['id']]['what']} {w['why']}" for w in waits[:6]]
        short = "\n".join(lines)
        deliver(company["id"], company, short, header="",
                subject=titled(company, f"{dept['name']} - "
                                        + ("weekly report" if weekly else "update")),
                kind="department_report", subject_id=str(dept["id"]),
                chat_title=f"{dept['name']} - weekly", broadcast=False, chat_body=short,
                email=not is_new_company(company))
