"""The plan the founder was shown is the plan the team works to.

WHAT WAS WRONG. A new company ended onboarding with two plans. Alex wrote the founder a
four-week growth plan - where they stand, who does what each week - and closed it "Say
'start week 1' and I'll hand these to the team", so nothing in it moved until they typed
that. Meanwhile Marketing's director, at her first weekly review, took a mission of her own
from the department's numbers, knowing nothing of the plan. A founder who had just read
"Week 1: Blake writes the founder post, Jordan designs the carousel" found Marketing
working on something else, and the plan they were shown waiting on a sentence.

WHAT THIS DOES. The plan's weeks are where the director's missions come from.

  - The moment the plan is written, a department that takes it (TAKES_THE_PLAN) holds its
    weekly review - the founder has just finished onboarding and is there to read it - and
    the parts due today start without waiting for the next tick (`begin`).
  - At each weekly review the director is shown that week of the plan: her team's tasks,
    and the earlier ones not yet started. Her items are taken from them (mission.py asks
    for it, task by task), each naming the task it carries out, and code keeps count of
    which tasks have been started - a task is offered again every week until it has been.
  - What she took is said in the plan's own thread, where the founder is, with what was
    left and why.

WHAT IT DOES NOT DO. It does not hand the plan to Sales. The plan is Alex's proposal, shown
to the founder and never answered; it names an audience, and Sales acts on who the buyer is
by writing to them. Who the company sells to stays the company's own words or the founder's
answer (see weekly.validated_weekly). A department takes the plan only when everything it
does with it is prepared work that waits for the founder's yes.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: Departments whose weekly mission is taken from the founder's plan (lower case).
TAKES_THE_PLAN = ("marketing",)

#: For this long after the plan is written the first review may run at any hour: the
#: founder has just finished onboarding and is reading. After it, the review keeps to their
#: day like every other (weekly.weekly_due).
JUST_WRITTEN = timedelta(hours=2)

#: How long a department waits for a plan that is being written before taking a week
#: without it. The writer waits six minutes for research and may be retried once; a note
#: older than this is a plan that is not coming.
STILL_WRITING = timedelta(minutes=30)

#: Weeks after the plan's last in which its unstarted tasks are still offered.
CATCH_UP_WEEKS = 2


def _when(value) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ── reading the plan ────────────────────────────────────────────────────────

def thread(company_id: str) -> dict:
    """The plan's thread as it stands: the plan and when it was written, or that it is
    still being written, or that writing it failed. Never raises - no thread and an
    unreadable one both read as "no plan"."""
    out = {"session_id": None, "plan": None, "written_at": None,
           "pending_since": None, "failed": False}
    try:
        from app.repositories.chat_repository import (
            ChatMessageRepository, ChatSessionRepository,
        )
        # One plan per company, on one thread: the reference growth_plan_service files it under.
        from app.services.company.growth_plan_service import _REF

        session = ChatSessionRepository().find_by_external_ref(company_id, _REF)
        if not session:
            return out
        out["session_id"] = session.get("id")
        for m in ChatMessageRepository().get_by_session(session["id"]):
            meta = m.get("metadata") or {}
            plan = meta.get("growth_plan")
            if isinstance(plan, dict) and plan.get("weeks"):
                out["plan"], out["written_at"] = plan, _when(m.get("created_at"))
            elif meta.get("growth_plan_pending"):
                out["pending_since"] = _when(m.get("created_at"))
            elif meta.get("growth_plan_failed"):
                out["failed"] = True
    except Exception as e:
        log.debug(f"founder's plan unreadable for {company_id}: {e}")
    return out


def being_written(shown: dict, now: datetime) -> bool:
    """A plan is on its way and worth waiting for."""
    since = (shown or {}).get("pending_since")
    return bool((shown or {}).get("session_id") and not shown.get("plan")
                and not shown.get("failed") and since and now - since < STILL_WRITING)


def tasks_of(plan: dict, department: str) -> list[dict]:
    """The plan's tasks that are this department's, each with the id it keeps for good.

    The id is the task's place in the plan (week 2, third task: "w2.3"). The plan is written
    once and never edited, so a place is a name - and it is what lets a task that could not
    start in its own week still be owed the week after.
    """
    wanted = (department or "").strip().lower()
    out = []
    for w, week in enumerate((plan or {}).get("weeks") or [], start=1):
        for k, task in enumerate((week or {}).get("tasks") or [], start=1):
            what = " ".join(str((task or {}).get("task") or "").split())
            if not what or str(task.get("department") or "").strip().lower() != wanted:
                continue
            owner = str(task.get("owner") or "").strip()
            role = str(task.get("role") or "").strip()
            out.append({
                "id": f"w{w}.{k}", "week": w, "task": what[:400],
                "for": f"{owner} ({role})" if owner and role else owner or role,
                "why": " ".join(str(task.get("why") or "").split())[:300],
                "shown_to_the_founder_before_it_goes_out": bool(task.get("needs_approval")),
            })
    return out


def for_department(department: str, shown: dict, rows: list[dict], now: datetime,
                   opens: datetime) -> dict | None:
    """This department's part of the plan for the week being planned, or None when the plan
    has nothing (left) for it.

    `rows` are the department's own weekly reviews, any order; each that took a plan week
    recorded it (see `progress`). The week is the one after the last a PREVIOUS week took -
    a second look in the same week is the same plan week, not the next - and a task counts
    as started once any review put it to work.
    """
    plan = (shown or {}).get("plan")
    if not plan or (department or "").strip().lower() not in TAKES_THE_PLAN:
        return None
    mine = tasks_of(plan, department)
    total = len(plan.get("weeks") or [])
    if not mine or not total:
        return None
    seen, same_week, settled = 0, 0, set()
    for row in rows or []:
        noted = (row.get("payload") or {}).get("plan")
        if not isinstance(noted, dict):
            continue
        try:
            n = int(noted.get("week") or 0)
        except (TypeError, ValueError):
            continue
        settled.update(str(i) for i in noted.get("settled") or [])
        if (_when(row.get("created_at")) or now) >= opens:
            same_week = max(same_week, n)
        else:
            seen = max(seen, n)
    week = same_week or seen + 1
    still_open = [t for t in mine if t["id"] not in settled]
    if week > total + CATCH_UP_WEEKS or (week > total and not still_open):
        return None
    this_week = [t for t in still_open if t["week"] == week]
    earlier = [t for t in still_open if t["week"] < week]
    others = []
    if week <= total:
        for task in (plan["weeks"][week - 1] or {}).get("tasks") or []:
            dept = str((task or {}).get("department") or "").strip()
            if dept and dept.lower() != department.strip().lower() and task.get("task"):
                owner, role = str(task.get("owner") or "").strip(), str(task.get("role") or "").strip()
                others.append({"department": dept, "task": " ".join(str(task["task"]).split())[:300],
                               "for": f"{owner} ({role})" if owner and role else owner or role})
    written = shown.get("written_at")
    return {
        "week": week, "of": total,
        "theme": (str((plan["weeks"][week - 1] or {}).get("theme") or "").strip()
                  if week <= total else ""),
        "headline": str(plan.get("headline") or "").strip(),
        "focus": plan.get("focus") if isinstance(plan.get("focus"), dict) else {},
        "this_week": this_week, "earlier": earlier, "others": others,
        "ids": {t["id"] for t in this_week + earlier},
        "session_id": shown.get("session_id"),
        # Nobody has taken any of it and it was written moments ago: the founder is there.
        "just_written": bool(not seen and not same_week and written
                             and timedelta(0) <= now - written < JUST_WRITTEN),
    }


def context(planned: dict | None) -> dict | None:
    """What the director is shown of the plan, or None when it has nothing for her now."""
    if not planned or not planned.get("ids"):
        return None

    def shown(task: dict) -> dict:
        return {k: task[k] for k in ("id", "task", "for", "why",
                                     "shown_to_the_founder_before_it_goes_out")}
    out = {
        "what_this_is": ("Alex wrote the founder a plan for their first weeks when they "
                         "joined, and they have read it. This is your team's part of it."),
        **({"the_founder_is_reading_it_now": ("They finished setting up a few minutes ago "
                                              "and are reading this plan as you decide.")}
           if planned.get("just_written") else {}),
        "the_plan_in_one_line": planned.get("headline") or "",
        "what_it_is_for": planned.get("focus") or {},
    }
    if planned["this_week"]:
        out["this_week_of_the_plan"] = {
            "week": planned["week"], "of": planned["of"], "theme": planned.get("theme") or "",
            "tasks": [shown(t) for t in planned["this_week"]]}
    if planned["earlier"]:
        out["from_earlier_weeks_not_yet_started"] = [shown(t) for t in planned["earlier"]]
    return out


def progress(planned: dict | None, week: dict | None) -> dict | None:
    """What this review did with the plan, to be recorded with it: which plan week it was
    and which of its tasks were put to work. A task that is not in `settled` is still owed."""
    if not planned:
        return None
    ids = planned.get("ids") or set()
    return {"week": planned["week"],
            "settled": sorted({str(w.get("plan_task")) for w in (week or {}).get("work") or []
                               if w.get("plan_task") in ids})}


# ── telling the founder, where the plan is ──────────────────────────────────

def said(department: str, who: str, planned: dict, week: dict, opened: dict | None) -> str:
    """What the department did with this week of the plan, as the founder reads it."""
    by_id = {t["id"]: t for t in planned["this_week"] + planned["earlier"]}
    week = week or {}
    work = week.get("work") or []
    started = [w for w in work if w.get("plan_task") in by_id]
    extra = [w for w in work if w.get("plan_task") not in by_id]
    touched = {i["plan_task"] for i in started}
    left = [t for t in planned["this_week"] + planned["earlier"] if t["id"] not in touched]
    reasons = {n.get("plan_task"): n.get("why") for n in week.get("not_started") or []}
    not_opened = bool(opened and opened.get("why"))

    under_way = bool(started and not not_opened)
    lines = [f"*Week {planned['week']} of your plan - "
             + (f"nothing in it is {department}'s*" if not by_id
                else f"{department} has started*" if under_way
                else f"{department} cannot start it yet*")]
    # The mission is said as the plan's only when the plan's own work is in it: a week whose
    # plan tasks all wait, carried by other work, is not "the plan, taken as a mission".
    if week.get("mission") and under_way:
        lines.append(f"{who} took it as this week's mission: {week['mission']}")
    if started:
        lines += ["", "*From your plan, under way* - each on its day:"]
        lines += [f"- {w['day']} - {w['who']}: {by_id[w['plan_task']]['task']}" for w in started]
    if left:
        lines += ["", f"*From your plan, not started yet* - with {who}'s reason:"]
        lines += [f"- {t['for']}: {t['task']}"
                  + (f" _({reasons[t['id']]})_" if reasons.get(t["id"]) else " _(no reason given)_")
                  for t in left]
    if extra:
        lines += ["", ("*Also this week, not in your plan*" if started else "*Meanwhile, this week*")
                      + " - from what the department's own numbers show:"]
        lines += [f"- {w['day']} - {w['who']}: {w['what']}" for w in extra]
    if not_opened:
        lines += ["", f"*Not started:* {opened['why']}"]
    elif started or extra:
        where = f"\"{opened['name']}\"" if opened and opened.get("name") else "its own thread"
        lines += ["", f"Each part lands in {where} as it is finished. Anything a customer "
                      "would see waits for your OK."]
    if planned.get("others"):
        lines += ["", f"*In this week of the plan, not {department}'s:*"]
        lines += [f"- {o['for']} ({o['department']}): {o['task']}" for o in planned["others"]]
        lines += ["Say the word and I'll hand these over."]
    return "\n".join(lines)


def tell(company_id: str, department: str, who: str, planned: dict | None, week: dict,
         opened: dict | None) -> bool:
    """One message in the plan's thread per department per plan week. Best effort."""
    if not planned or not planned.get("session_id") or not (
            planned.get("ids") or planned.get("others")):
        return False
    try:
        from app.repositories.chat_repository import ChatMessageRepository
        messages = ChatMessageRepository()
        mark = {"growth_plan_week": planned["week"], "department": department}
        for m in messages.get_by_session(planned["session_id"]):
            meta = m.get("metadata") or {}
            if all(meta.get(k) == v for k, v in mark.items()):
                return False                      # a second look in the same week
        messages.add(planned["session_id"], "assistant",
                     said(department, who, planned, week, opened),
                     metadata={"proactive": True, **mark})
        return True
    except Exception as e:
        log.warning(f"[{department}] plan thread not told for {company_id}: {e}")
        return False


def closing(plan: dict) -> str:
    """The plan's last line: what happens next, said as it is.

    It used to end "Say 'start week 1' and I'll hand these to the team" - a first step the
    founder had to be told to take, for work that only prepares and waits for their yes
    anyway. It starts on its own now, for the teams that take the plan; what belongs to
    another team is still handed over when they ask, and the line says which is which.
    """
    first = ((plan or {}).get("weeks") or [{}])[0] or {}
    teams = [str((t or {}).get("department") or "").strip() for t in first.get("tasks") or []]
    takers = sorted({t for t in teams if t.lower() in TAKES_THE_PLAN})
    rest = sorted({t for t in teams if t and t.lower() not in TAKES_THE_PLAN})
    tail = (" Anything a customer would see still waits for your OK. Want to change something "
            "first? Just tell me - the plan is yours.")
    if not takers:
        return ("**Say “start week 1” and I'll hand these to the team.**" + tail)
    who = " and ".join(takers)
    if rest:
        return (f"**{who}'s part of week 1 starts on its own - you don't need to ask.** "
                f"I'll post here what they took on. For {' and '.join(rest)}'s part, say "
                "“start week 1” and I'll hand it over." + tail)
    return ("**Week 1 starts on its own - you don't need to ask.** "
            f"{who} takes it as this week's work and I'll post here what they took on." + tail)


# ── the first week, started ─────────────────────────────────────────────────

def kick(company_id: str) -> None:
    """Start `begin` in a thread of its own and return at once.

    The caller is the plan's writer, which has just finished and holds the claim on the
    plan's thread; a weekly review and the first parts of the week are minutes of model
    calls it should not sit under. A daemon thread, so a restart is never held up by it -
    whatever it leaves undone, the next tick finds the same fresh plan and takes it.
    """
    import threading

    def _go():
        try:
            begin(company_id)
        except Exception as e:
            log.warning(f"plan kickoff failed for {company_id}: {e}")

    threading.Thread(target=_go, name="plan-kickoff", daemon=True).start()


def begin(company_id: str) -> dict:
    """The plan has just been written: the departments that take it hold their weekly
    review now, and the parts due today start.

    Called from the plan's own writer thread. Both halves run under the tick's
    never-twice-at-once rule (company_fanout.run_one_now): if the heartbeat is already
    reviewing this company's departments it will find the same fresh plan and take it, and
    a second review alongside would be a second mission for the same people.
    """
    from app.core.company_fanout import run_one_now

    def review() -> dict:
        from app.repositories.company_repository import CompanyRepository
        from app.repositories.department_repository import DepartmentRepository
        from app.services.company.guardrail_service import GuardrailService
        from app.services.departments.charters import charter_for
        from app.services.departments.loop import DepartmentLoop
        from app.services.departments.marketing import MarketingLoop

        guardrails = GuardrailService().get_guardrails(company_id)
        company = CompanyRepository().get_by_id(company_id)
        if not company or not guardrails.get("monitoring_enabled", True):
            return {"skipped": 1}
        now, counts = datetime.now(timezone.utc), {}
        for dept in DepartmentRepository().get_by_company(company_id) or []:
            charter = charter_for(dept.get("name"))
            if (not charter or charter.department.lower() not in TAKES_THE_PLAN
                    or dept.get("is_temporary") or dept.get("status", "active") != "active"):
                continue
            # Marketing is the only department that takes the plan, and this is its review.
            result = MarketingLoop(DepartmentLoop()).run(company, dept, charter, guardrails, now)
            counts[result] = counts.get(result, 0) + 1
        return counts

    def steps() -> dict:
        from app.services.company.initiative_runner import (
            MAX_STEPS_AT_KICKOFF, InitiativeRunner,
        )
        return InitiativeRunner().run_for_company(company_id, limit=MAX_STEPS_AT_KICKOFF)

    out: dict = {}
    for label, call in (("department loop", review), ("initiative steps", steps)):
        try:
            out[label] = run_one_now(label, company_id, call)
            if out[label] is None:
                log.info(f"plan kickoff for {company_id[:8]}: {label} is already running "
                         "on the tick - left to it")
        except Exception as e:
            out[label] = {"failed": 1}
            log.warning(f"plan kickoff for {company_id[:8]}: {label} failed: {e}")
    log.info(f"plan kickoff for {company_id[:8]}: {out}")
    return out
