"""A director's week: a mission, and who on the team does which part of it.

A watcher wakes a director about one thing, and a director who is only ever woken is a
dispatcher. Once a week they look at the whole department, go through their team one person
at a time, and take a mission: one sentence for what the week will have made true, and the
pieces of work that make it so, each with whose it is, its day and what done means.

The mission becomes that week's plan - an initiative whose steps the plan runner already
runs on their day and checks for delivered work. The next week starts from what the last one
led to, and closes it.

What is the same for every department lives here: who is on the team, the days left, what
code allows of the director's answer, the plan it becomes, and the part of the prompt that
asks for it. What differs is said by the department: what its team can do as things stand,
what its standing work already covers, and what a piece of work can be waiting on.

WHAT CODE HOLDS. The director says, for each item, what has to happen before its result is
of any use - a named choice, not a paragraph - and code holds whatever cannot be used yet.
Told in prose "do not add to the pile", a director opened the week with three more drafts
for a channel that was not connected; asked what each item waits on, she said so herself.

The same holds for work that already runs. Told which work happens without her asking and
that it is "never an item", a director gave her team exactly that work, 3 runs of 3 - find
the contacts, write the first emails, count the pipeline. Asked in the abstract whether an
item "happens anyway", she got the follow-ups right and the contact lookup wrong, 2 of 2:
the lookup is retried on a booked day, which nothing in the question named. Given the jobs
by name and asked which one "already does" an item, she answered with the NEAREST job, 3 of
3 - "find out why the lookup failed" came back as the lookup's. So it is two answers: the
nearest standing job, and whether the item's output is what that job makes anyway or
something it never makes. Code does not hand out the first kind.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from app.core.logger import get_logger

log = get_logger(__name__)

#: The answer every department offers: the result is of use the day it exists.
NOTHING = "nothing"
#: And the one an unreadable answer is taken as - the safe reading.
OPEN_DECISION = "an_open_decision"
#: The answer for an item no standing job is near.
NONE = "none"
#: An item next to a standing job: what that job makes anyway, or what it never makes.
SAME, NEW = "same_as_that_job", "something_that_job_never_makes"


# ── who is on the team ──────────────────────────────────────────────────────

def _remit(prompt: str, role: str) -> str:
    """What a teammate's own brief says they do, past the line that only names them.

    The first sentence of every brief is "You are Morgan, the Account Executive" - their
    name and role, which the director is already shown. Read as the remit, it told her
    nothing about what any of them does.
    """
    said = [s.strip() for s in re.split(r"(?<=[.!?])\s+", " ".join(str(prompt or "").split()))
            if s.strip()]
    if len(said) > 1 and re.match(r"(?i)you are\b", said[0]):
        said = said[1:]
    out = ""
    for sentence in said[:2]:
        if out and len(out) + len(sentence) > 240:
            break
        out = f"{out} {sentence}".strip()
    return out[:240] or role.replace("_", " ")


#: Roles that lead a team of their own. The director plans the lead's work as one piece and
#: the lead splits it, so the people under a lead are not on the director's list: asked to
#: plan a department of twenty a person at a time she plans worse, and two channels' worth of
#: the same work were handed out as two separate jobs.
LEAD_ROLES = frozenset({"social_lead", "seo_lead", "content_lead", "campaign_manager"})


def _team_remit(lead: dict, reports: list[dict]) -> str:
    """What a lead owns, said as the people under them - so it follows who is installed."""
    people = ", ".join(
        f"{r.get('name') or str(r.get('role') or '').replace('_', ' ')} "
        f"({str(r.get('field') or str(r.get('role') or '').replace('_', ' ')).split(' - ')[-1]})"
        for r in reports)
    return (f"{_remit(lead.get('system_prompt'), str(lead.get('role') or ''))} Leads {people}. "
            "Give the lead this team's work as ONE item and it splits it across them.")[:420]


def team_of(nodes: list[dict], director_role: str, company_id: str | None = None) -> list[dict]:
    """Who is on the team and what each of them owns - from what is installed.

    In plain words, never their tools' names. Shown each teammate's tools, the director
    wrote the week as tools - "qualify leads analysis", "pipeline health review", "design
    outreach cadence" - and the person given "qualify leads analysis" ran the tool of that
    name, which scores fit from what is on file and needed data nobody gathered, so the day
    ended in a list of what was still missing. Shown only what each person owns, she wrote
    the work the pipeline needed: why three first emails never queued, where the nine
    accounts with no address publish a way in. 3 runs of 3 each way.
    (`company_id` is accepted and unused, so callers need not change.)
    """
    nodes = list(nodes or [])
    leads = {n["id"]: n for n in nodes
             if n.get("id") and str(n.get("role") or "").lower() in LEAD_ROLES}
    out = []
    for n in nodes:
        role = str(n.get("role") or "").lower()
        if not role or role == director_role or "director" in role:
            continue
        if n.get("parent_id") in leads:
            continue                      # their lead is given the work, and splits it
        owns = _remit(n.get("system_prompt"), role)
        reports = [r for r in nodes if n.get("id") and r.get("parent_id") == n["id"]]
        entry = {"name": n.get("name") or role.replace("_", " ").title(), "role": role,
                 "owns": owns}
        if role in LEAD_ROLES and reports:
            entry["owns"] = _team_remit(n, reports)
            # Who the lead covers, by name and role: the founder's plan and last week's
            # work name people, and a person under a lead is not on this list.
            entry["covers"] = [
                {"name": r.get("name") or str(r.get("role") or "").replace("_", " ").title(),
                 "role": str(r.get("role") or "").lower()} for r in reports]
        out.append(entry)
    return out


def member_named(who: str, team: list[dict]) -> dict | None:
    """The teammate a piece of work was given to, however they were written down.

    Asked for a role, the director wrote "Blake, content_writer" - and an exact match on
    either half found nobody, so a week of five real pieces of work was dropped whole and
    reported as "no work planned". A role anywhere in what was written decides it; a name
    decides it only when exactly one person has that name (two Morgans are not one person).
    """
    text = " ".join(re.sub(r"[^a-z0-9]+", " ", str(who or "").lower()).split())
    if not text:
        return None
    words = f" {text} "
    # Everyone who can be named, and who the work goes to if they are: a person on the list
    # is their own target; a person a lead covers (the founder's plan names "Blake" and
    # "Jordan", who are no longer on this list) goes to the lead, who gives it to them.
    people = [(t, t) for t in team] + [(c, lead) for lead in team for c in lead.get("covers") or []]
    by_role = [e for e in people if f" {e[0]['role'].replace('_', ' ')} " in words]
    if len(by_role) == 1:
        return by_role[0][1]
    by_name = [e for e in people if f" {str(e[0]['name']).lower()} " in words]
    pool = [e for e in by_role if e in by_name] or (by_name if not by_role else [])
    if len(pool) > 1:
        # One person, several rows: a skill carries its host's name (modules.ABSORBED), so
        # "Sterling, Brand voice & messaging" is Sterling - the plan's step was dropped as
        # "nobody on the team was named for it". The row the words fit best does it.
        from app.services.departments.modules import ABSORBED
        roles = [str(e[0].get("role") or "").lower() for e in pool]
        if len({ABSORBED.get(r, r) for r in roles}) == 1:
            def fit(e: tuple) -> tuple[int, bool]:
                role = str(e[0].get("role") or "").lower()
                hits = sum(1 for w in role.split("_")
                           if w not in ("specialist", "manager") and f" {w} " in words)
                return hits, role not in ABSORBED
            return max(pool, key=fit)[1]
    return pool[0][1] if len(pool) == 1 else None


def week_days(today, through_sunday: bool = True) -> list[str]:
    """Today to Sunday, as dates to choose from - a day is looked up, never worked out."""
    last = today + timedelta(days=(6 - today.weekday()) if through_sunday else 0)
    return [(today + timedelta(days=i)).isoformat()
            for i in range((last - today).days + 1)]


# ── what code allows of the director's week ─────────────────────────────────

def validated_week(raw: dict, team: list[dict], days: list[str], max_items: int, *,
                   options: tuple[str, ...], holds: dict[str, str],
                   standing: tuple[str, ...] = (), plan_tasks: dict | None = None,
                   plan_day: str | None = None, plan_mission: str = "") -> dict:
    """The director's mission and who does what, held to the team that exists.

    - work goes only to someone on the team, named by role or by name; the director does
      not assign to themselves, to another department or to someone who is not installed
    - each item says what will exist when it is done - one that does not is not an item
    - a day is one of the days left in this week; anything else is the first of them
    - at most `max_items`, and no mission without work to carry it
    - work whose result waits on something that is not there is HELD, not started.
      `options` are the answers this department offers for what an item waits on, and
      `holds` the ones that cannot go ahead as things stand, each with how to say it. An
      item with no answer, or one that is not on the list, is treated as waiting on an open
      decision: the safe reading.
    - `standing` names the department's standing work. Each item says which job is nearest
      it, or "none", and whether its output is what that job makes anyway. What the job
      makes anyway is not handed out (`already`); neither is an item with no answer or one
      that is not on the list - handing out work twice is the cost to avoid.
    - `plan_tasks` are the tasks the founder's own plan gives this team now, by id (see
      founder_plan). They are answered one by one in `plan`, before the people, and they
      come first: each is work for the person the director names - carrying its id, so the
      founder can be told what became of each thing they were shown - or it is
      `not_started` with her reason. They are not held for what a result "waits on": the
      founder is waiting to read them, and a draft with nowhere to publish it is still the
      thing they were promised. `plan_day`, when given, is the day every one of them gets
      (a plan written minutes ago starts today); `plan_mission` is the week's mission when
      the director took the plan's work and wrote no sentence for it.
    """
    raw = raw if isinstance(raw, dict) else {}
    plan_tasks = plan_tasks or {}
    work, held, already, seen, not_started = [], [], [], set(), {}
    answered = set()
    for entry in raw.get("plan") or [] if plan_tasks else []:
        if not isinstance(entry, dict):
            continue
        task = str(entry.get("plan_task") or "").strip().lower()
        if task not in plan_tasks or task in answered:
            continue
        answered.add(task)
        why = " ".join(str(entry.get("why") or "").split())[:240]
        if str(entry.get("start") or "").strip().lower() == "cannot_be_made_yet":
            not_started[task] = why
            continue
        member = member_named(entry.get("who"), team)
        what = " ".join(str(entry.get("what") or "").split())[:300] or str(
            (plan_tasks[task] or {}).get("task") or "")[:300]
        if not member or len(what) < 12:
            not_started[task] = why or ("nobody on the team was named for it" if not member else "")
            continue
        if len(work) >= max(0, max_items):
            not_started[task] = "this week is already full - it comes first next week"
            continue
        seen.add((member["role"], what.lower()))
        day = plan_day or str(entry.get("day") or "")[:10]
        work.append({
            "who": member["name"], "role": member["role"], "what": what,
            "done_when": (" ".join(str(entry.get("done_when") or "").split())[:300]
                          or "the finished work is there to read, in full"),
            "day": day if day in days else (days[0] if days else ""), "plan_task": task})
    given_by_the_plan = {w["role"] for w in work}
    for item in raw.get("work") or []:
        if not isinstance(item, dict) or len(work) >= max(0, max_items):
            continue
        if str(item.get("this_week") or "work").strip().lower() == "nothing":
            continue                  # the director looked at this remit and chose not to
        member = member_named(item.get("who"), team)
        what = " ".join(str(item.get("what") or "").split())[:300]
        done = " ".join(str(item.get("done_when") or "").split())[:300]
        key = (member or {}).get("role"), what.lower()
        if not member or len(what) < 12 or not done or key in seen:
            continue
        if member["role"] in given_by_the_plan:
            # Their week is the plan's task. Asked to answer for every person, the director
            # wrote that same task out again here - "finish the blog post draft" beside the
            # plan's "write the blog post" - and it became a second step for the same work.
            continue
        seen.add(key)
        if standing:
            near = str(item.get("nearest_standing_job") or "").strip().lower()
            makes = str(item.get("its_output") or "").strip().lower()
            if near != NONE and (near not in standing or makes != NEW):
                already.append({"who": member["name"], "what": what,
                                "by": near.replace("_", " ") if near in standing else ""})
                continue
        waits = str(item.get("waits_on") or "").strip().lower()
        waits = waits if waits in options else OPEN_DECISION
        if waits in holds:
            held.append({"who": member["name"], "what": what, "waits_on": holds[waits]})
            continue
        day = str(item.get("day") or "")[:10]
        work.append({"who": member["name"], "role": member["role"], "what": what,
                     "done_when": done, "day": day if day in days else (days[0] if days else "")})
    mission = " ".join(str(raw.get("mission") or "").split())[:300]
    if not mission and any(w.get("plan_task") for w in work):
        mission = plan_mission[:300]   # the plan's work is not dropped for want of a sentence
    out = {"mission": mission if work else "", "work": work if mission else [],
           "held": held, **({"already": already} if standing else {})}
    if plan_tasks:
        out["not_started"] = [{"plan_task": task, "why": why} for task, why in not_started.items()]
    return out


# ── asking for it ───────────────────────────────────────────────────────────

def ask(system: str, user: str, max_tokens: int = 4000) -> dict:
    """The director's answer for the week, with room to finish it.

    The shared `_ask` allows 1500 tokens - sized for looking up one contact. A week is
    answered for every person on the team, an entry each, by design; for a team of fifteen
    that alone is most of 1500, and with the plan's tasks answered as well the reply was cut
    off mid-object. A reply that does not parse is an empty decision: the review recorded
    "the director returned no decision" three times and the week was never planned, with
    nothing anywhere saying the model had answered and been cut short.
    """
    import json
    from app.agents.ceo.agent import GROQ_MODEL, _llm_call_resilient

    resp = _llm_call_resilient(
        model=GROQ_MODEL, grok_fast=True, temperature=0, max_tokens=max_tokens,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    raw = (resp.choices[0].message.content or "").strip()
    start, end = raw.find("{"), raw.rfind("}")
    try:
        value = json.loads(raw[start:end + 1]) if 0 <= start < end else {}
    except ValueError:
        log.warning(f"a director's weekly answer did not parse ({len(raw)} characters) - "
                    "it reads as no decision")
        value = {}
    return value if isinstance(value, dict) else {}


#: Said to a director whose team has tasks in the plan the founder was shown.
#:
#: Measured without it: Alex's plan closed "say 'start week 1'", the founder never typed
#: it, and for two weeks the department ran missions of its own beside a plan nobody had
#: started. The plan is where the week comes from; what the department's numbers show is
#: what it adds to that, never what replaces it.
#:
#: The plan's tasks are answered in a list of their own, one entry per TASK. Asked for as
#: part of the per-person list, a person named for two tasks got one of them (the list has
#: an entry for each person), and the task left over was explained away - "drafting the
#: blog post requires a publishing channel".
PLAN_FIRST = (
    "THE FOUNDER HAS ALREADY BEEN SHOWN A PLAN. When they joined, Alex wrote them a plan "
    "for their first weeks and they have read it; your team's part of it is below "
    "(the_plan_the_founder_was_shown). Nobody has to ask for it to start - the week you are "
    "planning IS that plan's week, and tasks listed as not yet started from earlier weeks "
    "are still owed. So BEFORE the people, answer for the plan in `plan`: one entry for "
    "EVERY task shown to you, by its id. Each is work this week for the person it names "
    "(where it names you, or someone who is not on your list, the teammate whose remit it "
    "falls in) - `who`, `what` and `done_when` in your own words, and a `day`. One person "
    "may be given more than one of them. `start` is \"this_week\" unless NOTHING of the task "
    "can be made as things stand. Having nowhere to publish is not that: the founder is "
    "waiting to read what they were shown, so it is written, designed or built in full "
    "and put in front of them. Where part of a task can be made - a draft of it, a version "
    "that does without a missing account - that part is this week's work, and `done_when` "
    "says what is still missing. `start` is \"cannot_be_made_yet\" only when none of it can "
    "be made without something that is not there - an account only the owner can connect, "
    "an answer nobody has given - and then `why` says, in a few plain words the founder can "
    "act on, what has to be there first and whose move that is. If the plan says the "
    "founder is reading it now, they are watching for the first of it: what can start "
    "today is given today. "
    "THEN the people, as below - for what your numbers show that the plan could not have "
    "known. Someone the plan already gave work to this week needs nothing more; never use "
    "that list to replace a task of the plan. ")


def week_brief(*, ground: str, worth: str, waits: list[tuple[str, str]], waits_like: str = "",
               also: str = "", never: str, max_items: int,
               standing: list[tuple[str, str]] | None = None, planned: bool = False) -> str:
    """The part of a director's weekly prompt that asks for the week.

    The frame is the same for every department: answer for everyone, an item is a day of one
    person's work with something to read at the end, say what each waits on, and take the
    mission last - from the items, not before them. Asked first, the mission was a wish and
    the items were bent to fit it. The department supplies `ground` (what its team can do as
    things stand), `worth` (what work is worth a day here), the `waits` its items can have,
    `standing` (the work that runs without being asked, by name, if it has any), `also`
    (where else an item belongs) and `never` (what no item in the week does).
    """
    offered = "; ".join(f'"{name}" - {means}' for name, means in waits)
    return (
        "IT IS THE START OF THE WEEK, so plan it. GO THROUGH YOUR TEAM ONE PERSON AT "
        "A TIME and answer for EVERY one of them - their remits are below, and the "
        "list you return has an entry for each person. "
        + (PLAN_FIRST if planned else "")
        + ((
            "WHAT ALREADY RUNS WITHOUT YOU ASKING - your department's standing work, which "
            "happens whether or not you plan anything:\n"
            + "".join(f"- {name}: {means}\n" for name, means in standing)
            + "None of it is anybody's work for the week: handed out, it is done twice. "
              "Where the standing work tried something and it did not work (the pipeline "
              "below says so), doing the same thing again by hand is not new work - finding "
              "out why it did not work, or what would, can be.\n")
           if standing else "")
        + ground
        # Measured: the same page audit was planned three weeks out of four, each time after
        # the last one was marked done, and it came back with the same recommendations.
        + "WORK ALREADY DONE IS NOT PLANNED AGAIN. A part shown as done in this or earlier weeks, or a report "
        "already on file, is finished: an item that does it again is work only when it names "
        "what has changed since that makes the earlier one out of date. Building on it - acting "
        "on what it found - is new work; repeating it is not.\n"
        + "For each person, decide whether "
        "something in THEIR remit is worth a day this week as things stand: "
        "this_week is \"work\" with what it is, or \"nothing\" when it honestly is "
        "not - a person given nothing is a decision, not an oversight, and filling a "
        "week with work nobody needs is worse. Put the people whose work matters "
        "most first. Each piece of work is something that person can finish on "
        "their own in a day and has a day from the list below. done_when is what "
        "will exist to READ when it is finished: the complete work written out in "
        "the reply, or a report file the person's tools actually produce. Native "
        "research reports can be HTML or Markdown; tables may also have spreadsheet "
        "exports. For written work you plan yourself, define completion by its content, "
        "coverage and evidence, in the reply or those native reports. Do not add a "
        "PDF, Word/Doc or Google Docs requirement merely to make a brief sound finished: "
        "only require a specific export when that person's actual tools can produce it "
        "or a human explicitly requested that format. A format explicitly requested "
        "by a human stays required; if its exporter or connected tool is unavailable, "
        "hold the item for that dependency and ask Alex. Another format cannot satisfy "
        "the human's request. A file name or a note that a document exists is not the "
        "work: the complete content must actually be returned.\n"
        + worth
        + "For each item say what has to happen BEFORE its result is of any use - "
        "not who will read it afterwards: " + offered + ". That the founder will read a "
        "piece of work "
        "does not make it wait. An item that only prepares for another item takes "
        "that item's "
        "answer" + waits_like + ". Work that only adds to a pile is not work.\n"
        + ((
            "And for each item compare it with the standing work above, in two steps. "
            "nearest_standing_job: the job above closest to it, or \"none\" when no job is "
            "near it. its_output, when one is: \"" + SAME + "\" - left off this list, that "
            "job would produce it anyway, for the same leads, however it is worded; \""
            + NEW + "\" - it follows from that job but produces what the job itself never "
            "does, such as a finding about the job or a change to how it is done. Answer for "
            "the output, not for how much you want it done.\n")
           if standing else "")
        + also
        + "THEN take the mission, last: one sentence saying what the items that wait "
        "on nothing will have made true by Sunday - your team's own work, never "
        "something only somebody else can do; what you need from the founder is a "
        "request to Alex, not a mission. If no item waits on nothing, the mission "
        "is empty - say why in your read. " + never + " At most "
        f"{max_items} people get work this week - the rest of the list is "
        "\"nothing\", each with its reason.\n")


def week_fields(options: tuple[str, ...], standing: tuple[str, ...] = (),
                planned: bool = False) -> str:
    """The week's part of the JSON a director returns."""
    return (('"plan": [{"plan_task": "its id", "start": "this_week|cannot_be_made_yet", '
             '"who": "their role, exactly as listed", "what": "...", "done_when": "...", '
             '"day": "YYYY-MM-DD", "why": "only when it cannot be made yet"}], '
             if planned else "")
            + '"work": [{"who": "their role, exactly as listed", "this_week": "work|nothing", "what": '
            '"...", "done_when": "...", "waits_on": "' + "|".join(options) + '", '
            + (f'"nearest_standing_job": "{"|".join(standing)}|{NONE}", '
               f'"its_output": "{SAME}|{NEW}", ' if standing else "")
            + '"day": "YYYY-MM-DD"}], "mission": "...", ')


# ── last week, and this one ─────────────────────────────────────────────────

def last_week_lines(initiative: dict | None, steps: list[dict]) -> list[str]:
    """What last week's mission led to, step by step - what the director starts from."""
    if not initiative:
        return []
    done = [s for s in steps if s.get("status") == "done"]
    lines = [f"Last week's mission: {initiative.get('outcome') or initiative.get('name')} - "
             f"{len(done)} of {len(steps)} part(s) done"]
    for s in steps:
        state = {"done": "done", "blocked": "stuck", "in_progress": "still running",
                 "pending": "never started"}.get(str(s.get("status")), str(s.get("status")))
        lines.append(f"- {s.get('title')}: {state}"
                     + (f" - {str(s['blocked_reason'])[:200]}" if s.get("blocked_reason") else ""))
    return lines


def done_before(company_id: str, team: str, *, skip: str | None = None, weeks: int = 6) -> list[str]:
    """The parts this team finished in earlier weeks' plans, so a new week does not plan them again."""
    from datetime import datetime, timedelta, timezone
    from app.db.client import supabase
    from app.repositories.initiative_repository import InitiativeRepository

    since = (datetime.now(timezone.utc) - timedelta(weeks=weeks)).isoformat()
    try:
        plans = (supabase.table("initiatives").select("id").eq("company_id", company_id)
                 .gte("created_at", since).execute().data or [])
        ids = [str(p["id"]) for p in plans if str(p["id"]) != str(skip or "")]
        steps = InitiativeRepository().steps_for(ids)
    except Exception as e:
        log.warning(f"earlier weeks' plans could not be read: {e}")
        return []
    done = sorted((s for rows in steps.values() for s in rows
                   if s.get("status") == "done"
                   and str(s.get("owner") or "").strip().casefold() == str(team or "").strip().casefold()),
                  key=lambda s: str(s.get("updated_at") or ""), reverse=True)
    lines = [f"- {s.get('title')} (done {str(s.get('updated_at') or '')[:10]})" for s in done[:15]]
    return ["Done in earlier weeks:"] + lines if lines else []


def close_last_week(company_id: str, last_weekly: dict | None) -> list[str]:
    """Read what last week's mission led to, and close it: the week is over, and what it
    did not finish is something the director decides about again - not a plan left open to
    be run a week late."""
    from app.repositories.initiative_repository import InitiativeRepository

    initiative_id = (last_weekly or {}).get("initiative_id")
    if not initiative_id:
        return []
    try:
        repo = InitiativeRepository()
        steps = repo.steps_for([str(initiative_id)]).get(str(initiative_id), [])
        current = next((i for i in repo.active(company_id, limit=20)
                        if str(i["id"]) == str(initiative_id)), None)
        lines = last_week_lines(current or {"name": "last week's plan",
                                            "outcome": (last_weekly.get("payload") or {}).get("mission")},
                                steps)
        if current:
            # Done only when every part is. Closed as "done" with all five parts stuck - and a
            # sales week with its three follow-ups blocked - each week read as finished in
            # every review after it. "incomplete" is still closed: the director decides about
            # the rest again, it is just not called done.
            finished = bool(steps) and all(s.get("status") == "done" for s in steps)
            repo.set_status(str(initiative_id), company_id, "done" if finished else "incomplete")
        team = str((last_weekly or {}).get("department") or "")
        return lines + (done_before(company_id, team, skip=str(initiative_id)) if team else [])
    except Exception as e:
        log.warning(f"last week's plan could not be read: {e}")
        return []


def open_week(company: dict, dept: dict, week: dict, now: datetime, *, on_file: str = "",
              on_file_for: set[str] | None = None) -> dict:
    """This week's plan: the mission as its outcome, each part a step owned by the
    department, due on its day, with a brief that names whose it is and what done means.

    `on_file` is whatever the team needs to read and has no way to reach on its own; it goes
    with every part, or, given `on_file_for`, with the parts of those roles only: a site audit
    was handed every unpublished social draft, thirteen of them, to read before it began.
    """
    from app.repositories.initiative_repository import MAX_ACTIVE, InitiativeRepository
    from app.services.departments.weekly import _zone, week_start

    repo = InitiativeRepository()
    company_id = company["id"]
    today = now.astimezone(_zone(company.get("timezone"))).date()
    name = f"{dept['name']} - week of {week_start(company, today):%d %b}"
    existing = repo.find_by_name(company_id, name)
    if not existing and len(repo.active(company_id, limit=MAX_ACTIVE * 2)) >= MAX_ACTIVE:
        return {"why": f"{MAX_ACTIVE} plans are already running, so this week's was not "
                       "opened. Close one and it will be."}
    steps = [{"title": w["what"], "owner": dept["name"], "due_date": w["day"],
              "brief": (f"This part of the week is {w['who']}'s ({w['role'].replace('_', ' ')}) - "
                        f"hand it to them.\nWhat: {w['what']}\nDone when: {w['done_when']}\n"
                        f"It serves this week's mission: {week['mission']}"
                        + (f"\n\n{on_file}" if on_file and (on_file_for is None
                                                             or str(w.get("role") or "") in on_file_for)
                           else ""))}
             for w in week["work"]]
    initiative = existing or repo.create(
        company_id, name=name, outcome=week["mission"],
        target_date=(today + timedelta(days=6 - today.weekday())).isoformat())
    if not initiative:
        return {"why": "This week's plan could not be recorded."}
    have = {str(s.get("title")) for s in repo.steps_for([str(initiative["id"])]).get(str(initiative["id"]), [])}
    fresh = [s for s in steps if s["title"] not in have]
    if fresh and not repo.add_steps(str(initiative["id"]), company_id, fresh):
        return {"initiative_id": str(initiative["id"]), "why": "Its steps could not be recorded."}
    return {"initiative_id": str(initiative["id"]), "name": name, "why": ""}


# ── telling the founder ─────────────────────────────────────────────────────

def week_lines(week: dict | None, opened: dict | None, who: str, weekly: bool = True) -> list[str]:
    """The mission and who does what, as the founder reads it."""
    lines: list[str] = []
    if week and week.get("work"):
        lines += ["", f"*This week's mission:* {week['mission']}",
                  "Who does what - each part runs on its day, and you are told as it "
                  "lands:"]
        lines += [f"- {w['day']} - {w['who']}: {w['what']} _(done when: {w['done_when']})_"
                  for w in week["work"]]
        if opened and opened.get("why"):
            lines += [f"*Not started:* {opened['why']}"]
    elif weekly:
        lines += ["", f"*This week's mission:* none taken - {who} planned no work "
                      "that can be used as things stand."]
    if week and week.get("held"):
        lines += ["", "*Planned but not started* - the result could not be used yet:"]
        lines += [f"- {h['who']}: {h['what']} _(waits on {h['waits_on']})_"
                  for h in week["held"][:6]]
    if week and week.get("already"):
        lines += ["", "*Not handed out* - it already runs without anyone asking:"]
        lines += [f"- {a['who']}: {a['what']}" + (f" _(done by: {a['by']})_" if a.get("by") else "")
                  for a in week["already"][:6]]
    return lines
