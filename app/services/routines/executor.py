"""One run of one routine: Alex hands it to the team, the work is checked, and what it raised goes out."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from app.core.logger import get_logger
from app.core.standing_approval import Standing, held
from app.services.routines import release as releasing

log = get_logger(__name__)

ROUTINE_BRIEF = """[A ROUTINE IS DUE - the founder approved this repeating work once; nobody asked just now]
You are Alex. This is one scheduled run of it. Get it done now by the team it belongs to,
with ONE delegate_to_department call, briefed the way you would in chat: what has to exist
when they finish and what it is for. Use what the company profile and memory hold; do not
ask the founder anything.

Nobody reviews this run. Whatever the team raises to publish or send goes out right after it,
exactly as written - so it must be finished: the real copy, the real picture, nothing left to
fill in later. Anything that spends money still waits for the founder.

Every run is new work. What the last run made is below: build on it, never repeat it.
Nothing in the work may be invented - a person, a figure, a customer or a result that did not
come from something the team actually read is left out. What comes back has to BE the work:
the copy written out, the list, the document - in the reply, a file or an item to publish.

Then reply with ONLY a JSON object:
{"status": "done" | "blocked", "summary": "one or two sentences: what now exists",
 "needs_founder": "what only they can do next, or empty"}
"""


@dataclass
class RunOutcome:
    status: str                                       # done | blocked | failed
    summary: str = ""
    needs_founder: str = ""
    team: dict = field(default_factory=dict)
    went_out: list = field(default_factory=list)      # released under the standing approval
    held: list = field(default_factory=list)          # waiting for the founder (money, or the routine stopped)


class RoutineExecutor:
    """Runs a routine's work; holds no state between runs, so one instance serves every worker."""

    def run(self, routine: dict, company: dict, *, run_id: str, previous: dict | None = None,
            still_on: Callable[[], bool] = lambda: True) -> RunOutcome:
        started = datetime.now(timezone.utc)
        standing = Standing(company_id=str(routine["company_id"]), run_id=str(run_id),
                            title=str(routine.get("title") or ""))
        with held(standing):
            reply, actions = self._ask_alex(routine, company, previous, standing)
        from app.services.company.promise_work import team_work
        team = team_work(actions)
        parsed = _json_object(reply)
        raised = releasing.raised_by(routine["company_id"], run_id)
        if not team.get("sections") and not team.get("files") and not raised:
            outcome = RunOutcome("blocked", summary=str(parsed.get("summary") or "")
                                 or "The team produced nothing for this run.",
                                 needs_founder=str(parsed.get("needs_founder") or ""), team=team)
        else:
            outcome = self._checked(routine, team, raised, parsed, started)
        if still_on():
            outcome.went_out, outcome.held = releasing.release(routine["company_id"], run_id,
                                                               standing.title)
        else:
            outcome.held = [{"id": r.get("id"), "title": r.get("title"), "type": r.get("type")}
                            for r in raised]               # stopped mid-run: nothing goes out unasked
        return outcome

    def _ask_alex(self, routine: dict, company: dict, previous: dict | None, standing: Standing):
        from app.agents.ceo.agent import CeoAgent
        from app.services.company.initiative_runner import STEP_TOOLS
        agent = CeoAgent(routine["company_id"])
        agent._response_contract = ROUTINE_BRIEF
        agent._tools_override = STEP_TOOLS
        agent._drafts_allowed = True
        agent._hold_sends = True                 # the team raises items; release decides what goes out
        agent._standing = standing               # carried to every teammate the run reaches
        agent._max_iterations_override = 6
        agent._max_autonomous_actions = 0
        agent._max_delegations = 1
        brief = {
            "routine": routine.get("title"),
            "what_to_do_each_time": routine.get("brief"),
            "team": routine.get("team") or "the team whose work this is",
            "last_run": ({"when": previous.get("started_at"), "made": previous.get("summary")}
                         if previous else "this is the first run"),
        }
        prompt = ROUTINE_BRIEF + "\nTHE ROUTINE (JSON):\n" + json.dumps(brief, ensure_ascii=False, default=str)
        return agent.run(company, history=[], user_message=prompt)

    def _checked(self, routine: dict, team: dict, raised: list, parsed: dict,
                 started: datetime) -> RunOutcome:
        """The delivery check plan steps use: done means the work is there to open."""
        from app.services.company.initiative_runner import InitiativeRunner, what_was_delivered
        step = {"title": routine.get("title"), "brief": routine.get("brief"),
                "initiative_name": f"Routine: {routine.get('title')}",
                "company_id": routine["company_id"]}
        verdict = what_was_delivered(step, team, raised,
                                     InitiativeRunner._made_since(routine["company_id"], started))
        summary = str(parsed.get("summary") or "").strip()
        needs = str(parsed.get("needs_founder") or "").strip()
        missing = "; ".join(verdict.get("missing") or []) or "the work the routine asked for"
        if verdict.get("unchecked"):                       # an unavailable check certifies nothing
            return RunOutcome("blocked", summary=(summary + " " if summary else "")
                              + "The check that it is all there could not run - open it to confirm.",
                              needs_founder=needs, team=team)
        if verdict.get("delivered") == "the_work":
            return RunOutcome("done", summary=summary, needs_founder=needs, team=team)
        if verdict.get("delivered") == "could_not":
            return RunOutcome("blocked", summary=f"Could not be done: {missing}.",
                              needs_founder=needs or missing, team=team)
        return RunOutcome("blocked", summary=f"Came back short - still missing: {missing}.",
                          needs_founder=needs, team=team)


def _json_object(text: str) -> dict:
    from app.services.company.initiative_runner import _json_object as parse
    return parse(text) or {}
