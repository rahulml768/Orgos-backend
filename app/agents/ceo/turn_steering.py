"""The corrections applied to a tool call before it runs - written once, for both paths.

WHY THIS IS A FILE AND NOT TWO BLOCKS. `CeoAgent.run` and `CeoAgent.run_stream` answer the
same message; one streams and one does not, and that is the ONLY thing that should differ
between them. Everything else - which tool the router insisted on, when a specialist call
is really department work, who owns a landing page - was written out twice, once in each,
and then drifted:

    fast delegate .............. streaming only
    coordinate redirect ........ sync only
    hire-UI terminal ........... streaming only

So the same sentence, typed into the app or asked over the API, took different routes -
and a fix applied to one path silently left the other alone. Measured on the day this was
extracted: 13 of 16 steering concerns existed in both copies, 3 in only one.

Nothing here decides anything new. It is the decisions that already existed, in one place,
so there is one thing to read when a request goes somewhere surprising - and one place to
change when it goes somewhere wrong.
"""

from __future__ import annotations

from app.agents.brief_checks import (
    LANDING_PAGE_FORBIDDEN_ROLES,
    LANDING_PAGE_OWNER_ROLE,
    landing_page_request,
)
from app.core.logger import get_logger

log = get_logger(__name__)

#: Tools that START THE TEAM'S WORK. The router picks one of these when it decides a
#: message is work rather than conversation, so a turn that was routed to one of them and
#: called something else has escaped into research or drafting instead of delegating.
DELEGATE_TOOLS = frozenset({
    "delegate_to_specialist", "delegate_to_department", "coordinate_departments",
    "propose_workflow",
})

#: Router actions that mean "hand this to the team".
_WORK_ACTIONS = ("delegate", "propose_workflow", "coordinate", "provision_agent")


def _departments_for(route, fallback: str | None = None) -> list[str]:
    """Every team the router named, plus the one the model picked, without duplicates."""
    depts = list(getattr(route, "departments", None) or [])
    one = getattr(route, "department", None) or fallback
    if one and one not in depts:
        depts.append(one)
    return depts


def _args_for(tool: str, route, user_message: str) -> dict:
    """The arguments the router's own decision implies for a tool it forced."""
    dept = getattr(route, "department", None) or "Marketing"
    task = getattr(route, "task", None) or user_message
    if tool == "delegate_to_specialist":
        return {"department": dept,
                "role": getattr(route, "role", None) or "content_writer",
                "task": task}
    if tool == "delegate_to_department":
        return {"department": dept, "task": task}
    if tool == "propose_workflow":
        return {"department": dept, "goal": task, "inputs": {}}
    if tool == "coordinate_departments":
        return {"task": task, "departments": _departments_for(route) or ["Marketing"]}
    return {}


def needs_a_lookup(message: str) -> bool:
    """Can this be answered by thinking, or does the turn have to reach for a tool?

    Two ways it has to: something must be READ, or something must be DONE. The second half
    was missing and it cost the commonest action there is - "arrange a coffee meeting with
    <address>" needs no lookup, so this said no, the turn kept the small chat toolset, and
    the only thing in reach that resembled the request was `remember`. Alex recorded a
    follow-up and answered "noted"; nobody was written to. Measured four times in a row,
    it offered times once.

    The last gap, and the only one a prompt could not close. Everything upstream decides
    WHO should answer; none of it stops Alex answering a question about the founder's own
    account from memory when the turn is classified as chat. Measured across 25 real
    messages: twelve failures, and ten of them were the same event - not one tool ran, so
    the reply was written from nothing.

    Four separate prompt-level attempts moved that number and none of it closed it, which
    is what an unreliable judgement looks like when it is applied as an instruction. Asked
    as its OWN question, with nothing else to weigh, the same judgement is reliable enough
    to act on - and here it decides a boundary rather than offering advice: yes means the
    turn MUST call a tool.

    Kept deliberately short. A longer version of this prompt, tried on the sibling check in
    agent.py, classified worse - the model read past the question.
    """
    text = (message or "").strip()
    from app.agents.intent_router import _chat_verdict_is_safe_to_cache, _extract_json, _json_bool
    if not text or _chat_verdict_is_safe_to_cache(text):
        return False
    try:
        from app.agents.ceo.agent import _llm_call_resilient, GROQ_MODEL

        resp = _llm_call_resilient(
            model=GROQ_MODEL, temperature=0, max_tokens=60,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content":
                "Someone is asking their assistant something.\n"
                "Would satisfying this take more than talking - either OPENING one of "
                "the company's own systems (ad account, analytics, inbox, calendar, "
                "records) and reading it, or MAKING something happen outside this "
                "conversation (writing to somebody, arranging a meeting, booking, "
                "publishing, changing a setting)?\n"
                "False for advice, opinions, how-to, and anything answerable from "
                "general knowledge.\n"
                'JSON only: {"needs_tool": true|false}'},
                {"role": "user", "content": text[:600]}],
        )
        raw = (resp.choices[0].message.content or "").strip()
        data = _extract_json(raw, require_key="needs_tool") or {}
        return _json_bool(data.get("needs_tool"))
    except Exception as e:
        # A failed check must not force a tool call. Getting no answer is the status quo;
        # forcing a tool on a turn nobody judged would be a new failure of its own.
        log.debug(f"lookup check skipped: {e}")
        return False


def _norm(role) -> str:
    """Role names as they are compared everywhere else - the repository match uses the
    same shape, so a hyphen or a space must not read as a different person."""
    return str(role or "").strip().lower().replace("-", "_").replace(" ", "_")


def _role_exists(company_id: str, department: str | None, role: str) -> bool:
    """Is this role actually on that team? Unknown counts as no.

    A lookup that fails must not silently rewrite a delegation to somebody who was never
    hired - the model's own choice is at least a real member of the roster.
    """
    if not company_id or not department or not role:
        return False
    try:
        from app.repositories.agent_repository import AgentRepository
        from app.repositories.department_repository import DepartmentRepository

        dept = next((d for d in DepartmentRepository().get_by_company(company_id)
                     if (d.get("name") or "").strip().lower()
                     == department.strip().lower()), None)
        if not dept:
            return False
        return any(_norm(e.get("role")) == _norm(role)
                   for e in AgentRepository().get_by_department(dept["id"]))
    except Exception as e:
        log.debug(f"roster check skipped: {e}")
        return False


def correct_tool_call(
    fn_name: str,
    fn_args: dict,
    *,
    route,
    user_message: str,
    iteration: int,
    force_first_tool: bool,
    routed_tool: str | None,
    company_id: str = "",
    label: str = "CeoAgent",
) -> tuple[str, dict]:
    """The tool this call should actually be, and its arguments.

    Three corrections, in the order they have to happen - each one narrows what the next
    is looking at, so reordering them changes the answer:

      1. TOO NARROW FOR THE WORK. The router judged the job needs several teams, or a
         department rather than one person, and the model reached for a single specialist
         anyway. A specialist handed cross-team work does not refuse it - they return
         something confident that is missing everybody else's half.
      2. NOT THE WORK AT ALL. The router forced a delegation and the model called
         write_deliverable or a research tool instead - a turn that looks busy and starts
         nothing. Only on the first iteration, where the forcing applied.
      3. THE WRONG PERSON FOR A PAGE. Landing pages have one owner; the roles that get
         picked instead produce image mocks and slide decks, which is a different artefact
         wearing the right words.

    Returns the pair unchanged when nothing applies, which is the common case.
    """
    action = getattr(route, "action", None) if route is not None else None

    # 1. the work is wider than the tool that was called
    if action == "coordinate" and fn_name in ("delegate_to_specialist",
                                              "delegate_to_department"):
        depts = _departments_for(route, fn_args.get("department"))
        if len(depts) >= 2:
            log.info(f"{label}: router classified this as multi-team coordination - "
                     "redirecting single-team call to coordinate_departments")
            fn_name = "coordinate_departments"
            fn_args = {"task": fn_args.get("task") or getattr(route, "task", None) or "",
                       "departments": depts}
    elif (fn_name == "delegate_to_specialist" and action == "delegate"
            and not getattr(route, "role", None)):
        log.info(f"{label}: router classified this as department work (role=null) - "
                 "redirecting specialist call to delegate_to_department")
        fn_args = {"department": (getattr(route, "department", None)
                                  or fn_args.get("department") or "Marketing"),
                   "task": fn_args.get("task") or getattr(route, "task", None) or ""}
        fn_name = "delegate_to_department"

    # 1b. right tool, wrong person
    elif (fn_name == "delegate_to_specialist" and action == "delegate"
            and getattr(route, "role", None)
            and (_norm(fn_args.get("role")) != _norm(route.role)
                 or (getattr(route, "department", None)
                     and _norm(fn_args.get("department")) != _norm(route.department)))):
        # THE ROUTER ALREADY DECIDED THIS, and it decided it by reading the message with a
        # prompt built for exactly that question. Alex then picks the role again from
        # memory of a fifty-tool system prompt, and sometimes picks differently - measured
        # on the same sentence twice: "google ads account ka health check karo" went to
        # google_ads_manager on one run and demand_gen_specialist on the next. The second
        # one has no Google Ads tools at all, so it asked the founder to send a CSV export
        # of an account the product is already connected to.
        #
        # The nudge names the role in plain words and is disagreed with anyway, which is
        # the same finding `forced_tool_name` records one layer up: an instruction is
        # something a model can argue with, an argument it never chose is not. Pinning the
        # tool while leaving its arguments free left exactly half the decision unbound.
        #
        # Only when that role really exists on the team, because a routed role nobody has
        # hired is a worse answer than the model's own pick.
        if _role_exists(company_id, getattr(route, "department", None), route.role):
            log.info(f"{label}: router routed to {route.role}, model called "
                     f"{fn_args.get('role')!r} - using the router's")
            fn_args = {**fn_args, "role": route.role,
                       "department": getattr(route, "department", None)
                       or fn_args.get("department")}

    # 2. routed to the team, went somewhere else entirely
    if (iteration == 0 and force_first_tool and routed_tool
            and action in _WORK_ACTIONS and fn_name not in DELEGATE_TOOLS):
        log.info(f"{label}: router forced {routed_tool} but model called {fn_name} - redirecting")
        fn_name = routed_tool
        fn_args = _args_for(fn_name, route, user_message) or fn_args

    # 3. a landing page handed to somebody who does not make pages
    if fn_name == "delegate_to_specialist":
        role = (fn_args.get("role") or "").strip().lower().replace("-", "_").replace(" ", "_")
        if landing_page_request(fn_args.get("task") or "") and role in LANDING_PAGE_FORBIDDEN_ROLES:
            log.info(f"{label}: landing-page role rewrite {role} -> {LANDING_PAGE_OWNER_ROLE}")
            fn_args = {**fn_args, "role": LANDING_PAGE_OWNER_ROLE, "department": "Marketing"}

    return fn_name, fn_args


#: The one question a periodic report needs before anything can run. Deterministic, so the
#: turn ends here rather than wandering into the tool loop with a half-formed brief.
REPORT_WINDOW_QUESTION = (
    "Which window would you like for the report — last 30 days, 90 days, "
    "12 months, or a custom date range?"
)


def report_window_question(route) -> str | None:
    """The window question, when the router judged a report was asked for without one."""
    return REPORT_WINDOW_QUESTION if getattr(route, "ask_report_window", False) else None


def dated_outcome_brief(route, company_id: str | None,
                        teams: list[str] | None = None) -> str | None:
    """What a turn is told when the router read the message as an outcome due by a date.

    The standing rule lives in the prompt (A DATE IS THE BRIEF). This carries the three
    things only the turn knows. One is that the router judged THIS message to be such an
    outcome - without that, the same prompt read the same sentence as a fact to file and
    answered it with three questions. Another is the calendar: the days are listed so
    each step's date is looked up, not counted, because a model working back from "next
    week" lands on plausible wrong days and nothing downstream can tell them from right
    ones. In the company's own timezone, for the reason company_clock gives. The third is
    who the teams are: a step's owner has to be one of these names exactly, or the runner
    that hands steps to their teams has nobody to hand it to.
    """
    if not getattr(route, "dated_outcome", False):
        return None
    from datetime import datetime, timedelta, timezone

    try:
        from app.services.company.company_clock import local_now
        now = local_now(company_id) if company_id else datetime.now(timezone.utc)
    except Exception as e:
        log.warning(f"company clock unavailable for the dated calendar: {e}")
        now = datetime.now(timezone.utc)
    days = [f"{now + timedelta(days=n):%A %Y-%m-%d}" for n in range(22)]
    names = ", ".join(t for t in (teams or []) if t) or "none installed"
    return (
        "[SYSTEM - A DATE IS THE BRIEF: SET IT RUNNING THIS TURN] They named an outcome and "
        "when it is due. Record it with initiative, action=start: the date, and every real "
        "step between today and then. Each step gets the day it is due - counted back from "
        "the deadline, leaving them a day to look at anything that needs their yes before "
        "it has to go out - and its owner. An owner is the exact name of one of your teams "
        f"({names}) or 'founder' for what only they can do; every part of the work that a "
        "team can do belongs to that team, not just the first one that comes to mind.\n"
        "That is all the starting it needs. A team's step is handed to that team "
        "automatically on its date, today's begins the moment the plan is recorded, and "
        "each result is posted in this conversation. So do NOT call a delegate tool for "
        "those steps in this turn: the work would be done twice, and they would sit "
        "waiting for it instead of reading the plan.\n"
        "If they gave a window rather than a day, the deadline is the last working day in "
        "that window - the reading that leaves the work the most room, and one they can "
        "pull in - and you say that you chose it. What the company profile and memory "
        "already hold is never the question; at most one question, beside the plan and "
        "never instead of it.\n"
        f"TODAY is {days[0]}. The days that follow - read dates from this list rather than "
        "working them out:\n" + "\n".join(days[1:])
    )


def plan_card(initiative: dict, steps: list[dict]) -> str:
    """The plan exactly as it was recorded, written by code.

    Asked to restate it, the model shortened it: one run listed five steps of six, another
    left the owners out, and a third gave a date to a step that had none. The record is
    right there, so the founder is shown the record - every step, its day and who has it -
    and the model is left to say only what the record cannot (see dated_outcome_reply).
    Labels are kept to dates and names so it reads the same in any language.
    """
    from datetime import date

    def day(value) -> str:
        try:
            return f"{date.fromisoformat(str(value)[:10]):%a %d %b}"
        except (ValueError, TypeError):
            return ""

    head = f"**{(initiative.get('name') or 'Plan').strip()}**"
    target = day(initiative.get("target_date"))
    if target:
        head += f" - {target}"
    lines = [head]
    if (initiative.get("outcome") or "").strip():
        lines.append(initiative["outcome"].strip())
    lines.append("")
    for step in sorted(steps or [], key=lambda s: (str(s.get("due_date") or "9999"),
                                                   s.get("position") or 0)):
        when = day(step.get("due_date")) or "-"
        who = (step.get("owner") or "").strip() or "-"
        lines.append(f"- **{when}** | {step.get('title')} | {who}")
    return "\n".join(lines)


def dated_outcome_reply(route, actions: list[dict], *, plan_shown: bool = False) -> str | None:
    """How the closing reply of a dated-outcome turn is shaped.

    Left to the ordinary hand-back rule - a department finished, show its output, keep it
    short - the reply to "I have to launch next week" was one LinkedIn post and a Connect
    button, with the plan itself nowhere in it.

    `plan_shown` means the recorded plan is already on screen (plan_card). Then the model
    adds only what a record cannot hold: how the plan moves, what was assumed, and the one
    question. Measured before that split: a short reply kept the plan and the question and
    dropped the assumptions - including that the launch day itself had been its own pick.
    """
    if not getattr(route, "dated_outcome", False):
        return None
    if any(a.get("type") == "needs_clarification" for a in actions):
        return None
    grounding = (
        "Nothing here may be a fact the tool calls and results above do not contain. Name "
        "things the way the founder would say them: never an internal id, a file format "
        "list or a storage path."
    )
    if plan_shown:
        return (
            "[SYSTEM - AFTER THE PLAN] The plan is already on their screen exactly as "
            "recorded - every step, its day and its owner. Do NOT list it again, and do not "
            "restate its dates: a date you do mention is copied exactly as the card writes "
            "it, never with a weekday you worked out yourself. Write only what the card "
            "cannot say, in this order, in their language, and leave none of the three "
            "out:\n"
            "1. HOW IT MOVES, in a sentence or two: each team's step starts by itself on "
            "its day and its result arrives in this conversation; whatever would publish, "
            "send or spend waits for their yes. What has begun today is exactly what the "
            "tool result lists under started_today - name those, or say that nothing "
            "starts today when it is empty. A step owned by the founder never starts by "
            "itself: name those as theirs to do.\n"
            "2. WHAT YOU ASSUMED in order to start, each one marked as an assumption they "
            "can overturn. If they gave a window rather than a day and you chose the day, "
            "that is the first one.\n"
            "3. At most ONE question - the single unknown that would change the plan "
            "most.\n" + grounding
        )
    return (
        "[SYSTEM - THE PLAN IS THE REPLY] This turn was about an outcome with a date, so "
        "the founder needs the whole picture, not one deliverable. In this order, leaving "
        "none of it out:\n"
        "1. THE PLAN AS IT NOW STANDS - the date, then every step with the day it is due "
        "and who has it. A step nobody has started is still part of the plan: list it as "
        "not started rather than dropping it. A step with no date on record has none.\n"
        "2. WHAT EXISTS NOW - one line for each piece a team actually produced this turn. "
        "If nothing was produced, say so plainly.\n"
        "3. WHAT YOU ASSUMED in order to start, each marked as an assumption they can "
        "overturn - and at most one question, the one whose answer would change the plan "
        "most.\n" + grounding + " This replaces the instruction to keep the reply short."
    )


def opening_move(route, user_message: str) -> tuple[str, dict] | None:
    """The tool this turn should START with, decided before the model is asked anything.

    Some routes are not a suggestion to the model - they ARE the turn. A message the router
    read as multi-team coordination, a full pipeline, or work for a named specialist has
    already been classified by something built for classifying; asking the model to
    rediscover that costs a round trip and sometimes disagrees.

    Returns (tool, args) or None when the turn should just run the normal loop. The CALLER
    executes it - the streaming path narrates while it runs and the sync path does not, and
    that difference is the only thing the two should not share. Both used to decide this
    for themselves, and the streaming copy grew a fast-delegate branch its sibling never
    got, so the same request delegated in chat and went through the tool loop over the API.
    """
    action = getattr(route, "action", None)
    task = getattr(route, "task", None) or user_message
    dept = getattr(route, "department", None)

    if action == "coordinate":
        depts = _departments_for(route)
        if len(depts) >= 2:
            return "coordinate_departments", {"task": task, "departments": depts}
        return None
    if action == "propose_workflow" and dept:
        return "propose_workflow", {"department": dept, "goal": task, "inputs": {}}
    if action == "delegate" and dept:
        role = getattr(route, "role", None)
        if role:
            return "delegate_to_specialist", {"department": dept, "role": role, "task": task}
        return "delegate_to_department", {"department": dept, "task": task}
    return None


def is_a_stall(route, *, has_text: bool, actions_ran: bool, already_retried: bool) -> bool:
    """Did this turn promise work instead of doing it?

    THE QUESTION MOVED, and that is the whole fix. It used to be asked of the REPLY - 93
    phrases matching "I've delegated", "Blake is working on it", "stand by" - which is the
    model's wording and therefore endless: every new way of saying it needed a new entry,
    and the phrasings that actually shipped kept being ones nobody had thought of.

    It is now asked of the MESSAGE, before any wording exists. `needs_tools` is the router's
    judgement that an honest answer requires a tool; `actions_ran` is a fact about what
    happened. Together: the answer needed a tool, and no tool ran. That is a stall in any
    language, and prose is the correct reply whenever it is false - including when Alex is
    asking the founder a question, which the old version needed a second list to excuse.
    """
    return bool(has_text) and not actions_ran and not already_retried         and bool(getattr(route, "needs_tools", False))
