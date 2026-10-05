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


def crafts(nodes: list[dict], company_id: str) -> dict[str, list[str]]:
    """What each teammate can actually produce: their own tools, by name.

    A director plans from what is in front of her, and a role's title is not what the person
    holding it can do. Tools everybody on the team has are left out - they are how the work
    is done, not what it is. Never raises: a teammate whose tools cannot be read is planned
    for from their remit alone.
    """
    from app.agents.registry import agent_for

    have: dict[str, list[str]] = {}
    for n in nodes or []:
        try:
            agent = agent_for(company_id, {k: v for k, v in n.items() if k != "department"})
            names = [str((t.get("function") or t).get("name") or "") for t in agent._tools()]
        except Exception as e:
            log.debug(f"tools of {n.get('role')} unavailable: {e}")
            names = []
        have[str(n.get("role") or "").lower()] = [x for x in names if x]
    shared = (set.intersection(*(set(v) for v in have.values()))
              if len(have) > 1 else set())
    return {role: [x.replace("_", " ") for x in names if x not in shared][:14]
            for role, names in have.items()}


def team_of(nodes: list[dict], director_role: str, company_id: str | None = None) -> list[dict]:
    """Who is on the team, what each of them owns and can produce - from what is installed."""
    people = [n for n in nodes or []
              if (role := str(n.get("role") or "").lower()) and role != director_role
              and "director" not in role]
    can = crafts(people, company_id) if company_id else {}
    out = []
    for n in people:
        role = str(n.get("role") or "").lower()
        member = {"name": n.get("name") or role.replace("_", " ").title(), "role": role,
                  "owns": _remit(n.get("system_prompt"), role)}
        if can.get(role):
            member["can_produce"] = can[role]
        out.append(member)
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
    by_role = [t for t in team if f" {t['role'].replace('_', ' ')} " in words]
    if len(by_role) == 1:
        return by_role[0]
    by_name = [t for t in team if f" {str(t['name']).lower()} " in words]
    pool = [t for t in by_role if t in by_name] or (by_name if not by_role else [])
    return pool[0] if len(pool) == 1 else None


def week_days(today, through_sunday: bool = True) -> list[str]:
    """Today to Sunday, as dates to choose from - a day is looked up, never worked out."""
    last = today + timedelta(days=(6 - today.weekday()) if through_sunday else 0)
    return [(today + timedelta(days=i)).isoformat()
            for i in range((last - today).days + 1)]


# ── what code allows of the director's week ─────────────────────────────────

def validated_week(raw: dict, team: list[dict], days: list[str], max_items: int, *,
                   options: tuple[str, ...], holds: dict[str, str],
                   standing: tuple[str, ...] = ()) -> dict:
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
    - an item that only names one of the person's tools is not an item. Shown what each
      teammate can produce, a director wrote "research prospect" and "write cold email
      sequence" as the week's work - which says what kind of thing, and nothing about what.
    - `standing` names the department's standing work. Each item says which job is nearest
      it, or "none", and whether its output is what that job makes anyway. What the job
      makes anyway is not handed out (`already`); neither is an item with no answer or one
      that is not on the list - handing out work twice is the cost to avoid.
    """
    raw = raw if isinstance(raw, dict) else {}
    work, held, already, seen = [], [], [], set()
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
        if what.lower().rstrip(".") in {str(c).lower() for c in member.get("can_produce") or []}:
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
    return {"mission": mission if work else "", "work": work if mission else [],
            "held": held, **({"already": already} if standing else {})}


# ── asking for it ───────────────────────────────────────────────────────────

def week_brief(*, ground: str, worth: str, waits: list[tuple[str, str]], waits_like: str = "",
               also: str = "", never: str, max_items: int,
               standing: list[tuple[str, str]] | None = None) -> str:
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
        + "For each person, decide whether "
        "something in THEIR remit is worth a day this week as things stand: "
        "this_week is \"work\" with what it is, or \"nothing\" when it honestly is "
        "not - a person given nothing is a decision, not an oversight, and filling a "
        "week with work nobody needs is worse. Put the people whose work matters "
        "most first. Each piece of work is something that person can finish on "
        "their own in a day and has a day from the list below. done_when is what "
        "will exist to READ when it is finished - their work comes back written "
        "out; there is no drive, folder, dashboard or file store to put it in.\n"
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


def week_fields(options: tuple[str, ...], standing: tuple[str, ...] = ()) -> str:
    """The week's part of the JSON a director returns."""
    return ('"work": [{"who": "their role, exactly as listed", "this_week": "work|nothing", "what": '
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
            repo.set_status(str(initiative_id), company_id, "done")
        return lines
    except Exception as e:
        log.warning(f"last week's plan could not be read: {e}")
        return []


def open_week(company: dict, dept: dict, week: dict, now: datetime, *, on_file: str = "") -> dict:
    """This week's plan: the mission as its outcome, each part a step owned by the
    department, due on its day, with a brief that names whose it is and what done means.

    `on_file` is whatever the team needs to read and has no way to reach on its own; it goes
    with every part.
    """
    from app.repositories.initiative_repository import MAX_ACTIVE, InitiativeRepository
    from app.services.departments.weekly import _zone

    repo = InitiativeRepository()
    company_id = company["id"]
    today = now.astimezone(_zone(company.get("timezone"))).date()
    name = f"{dept['name']} - week of {today - timedelta(days=today.weekday()):%d %b}"
    existing = repo.find_by_name(company_id, name)
    if not existing and len(repo.active(company_id, limit=MAX_ACTIVE * 2)) >= MAX_ACTIVE:
        return {"why": f"{MAX_ACTIVE} plans are already running, so this week's was not "
                       "opened. Close one and it will be."}
    steps = [{"title": w["what"], "owner": dept["name"], "due_date": w["day"],
              "brief": (f"This part of the week is {w['who']}'s ({w['role'].replace('_', ' ')}) - "
                        f"hand it to them.\nWhat: {w['what']}\nDone when: {w['done_when']}\n"
                        f"It serves this week's mission: {week['mission']}"
                        + (f"\n\n{on_file}" if on_file else ""))}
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
