"""What a step DOES when a candidate enters or leaves it.

A process that only describes itself is a diagram. The steps already say what runs and in
what order; these are the hooks that make the order actually move work - a task appears for
whoever owns the round, the write-ups a panel owes are asked for, the candidate hears back.

Three rules hold this together, and each one exists because of a specific way this kind of
feature rots:

  * **Only actions that exist can be written.** The allowlist below is the whole vocabulary,
    and a step naming anything else fails validation rather than saving. Config that
    references a capability nobody built is worse than no config: it reads as automation,
    behaves as silence, and the first person to notice is a candidate who was never
    contacted.

  * **Anything the candidate can see needs a human first.** Internal actions (a task, a
    reminder) run immediately - the cost of a wrong one is a task somebody closes.
    Candidate-facing ones raise an approval and run only when it is approved, because the
    cost of a wrong one is a real message to a real person about their job application,
    and that cannot be recalled.

  * **A hook can never break the pipeline.** Every action runs inside its own try, and the
    outcome - ran, refused, failed - is written to the candidate's record. A stage move
    that fails because a notification failed would be the automation deciding who gets
    hired.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from app.core.logger import get_logger
from app.services.hiring.common import now_iso

log = get_logger(__name__)


@dataclass(frozen=True)
class StepAction:
    """One thing a step can do, and what it costs if it is wrong."""
    key: str
    label: str
    #: Where it makes sense. An action offered at the wrong hook is a config error the
    #: owner cannot see the effect of, so it is refused at save time.
    hooks: tuple[str, ...]
    #: True when a person outside the company would see the result. Gated behind approval.
    candidate_facing: bool
    run: Callable[["ActionContext"], dict]


@dataclass(frozen=True)
class ActionContext:
    company_id: str
    candidate: dict
    requisition: dict
    step: dict
    hook: str
    by: str | None = None


# ── The actions themselves ───────────────────────────────────────────────────
# Each one is a thin call onto a service that already exists. Nothing here invents a time,
# a name, or a message - where a real value is missing, the action says so and leaves the
# work visible for a person instead of filling the gap in.

def _owner_label(step: dict) -> str:
    owner = step.get("owner") or {}
    return (owner.get("human_role") or owner.get("agent_role")
            or ("an AI agent" if owner.get("type") == "agent" else "the hiring team"))


def _task(ctx: ActionContext, title: str, description: str) -> dict:
    """An internal to-do, on the board where work is already tracked.

    Deliberately a task and not a notification: a notification is read once and gone, and
    the thing being recorded here is that somebody owes the candidate something.
    """
    from app.services.workflow.task_service import TaskService

    try:
        row = TaskService().create_task(ctx.company_id, {
            "title": title[:200],
            "description": description[:2000],
            "status": "pending",
            "department_id": ctx.requisition.get("hr_department_id"),
            "source": "hiring_process",
        })
        return {"ran": True, "task_id": (row or {}).get("id")}
    except Exception as e:
        log.warning(f"hiring automation task failed: {e}")
        return {"ran": False, "error": str(e)[:200]}


def _notify_owner(ctx: ActionContext) -> dict:
    return _task(
        ctx,
        f"{ctx.step.get('name')} — {ctx.candidate.get('name')}",
        f"{ctx.candidate.get('name')} has reached '{ctx.step.get('name')}' for "
        f"{ctx.requisition.get('title') or 'the role'}. Owner: {_owner_label(ctx.step)}.",
    )


def _offer_interview_times(ctx: ActionContext) -> dict:
    """Propose real times to the candidate - from hours the company recorded.

    This is the automatic half of scheduling, and it only exists because the times are no
    longer guessed: a company that has said when it works can have slots generated,
    filtered against what it already has booked, and sent. A company that has not said
    falls back to asking a person, with the reason attached - never to a plausible Tuesday.

    Candidate-facing, so it reaches here only after a human approved it.
    """
    from app.services.hiring.scheduling import HiringSchedulingService
    from app.services.hiring.interview_invite_service import InterviewInviteService

    interview = ctx.step.get("interview") or {}
    minutes = int(interview.get("duration_minutes") or 45)
    proposed = HiringSchedulingService().propose_slots(
        ctx.company_id, duration_minutes=minutes)
    if proposed.get("error"):
        # Not a failure to hide: the owner asked for this to be automatic, and the reason
        # it could not be is a thing they can fix in one screen.
        fallback = _request_interview_slots(ctx)
        return {**fallback, "auto": False, "reason": proposed["error"],
                "code": proposed.get("code")}

    result = InterviewInviteService().offer(
        ctx.company_id, ctx.candidate.get("id"), times=proposed["slots"],
        duration_minutes=minutes,
        note=interview.get("focus") or ctx.step.get("description") or "",
        created_by=ctx.by or "hiring process")
    if result.get("error"):
        fallback = _request_interview_slots(ctx)
        return {**fallback, "auto": False, "reason": result["error"]}
    if not result.get("sent"):
        # Times reserved, candidate not told. Reported as a task rather than as a
        # success, because "offered" that nobody received is the state where a stage
        # sits at `screened` and looks like scheduling is under way.
        fallback = _request_interview_slots(ctx)
        return {**fallback, "auto": False, "offered": result.get("offered"),
                "path": result.get("path"),
                "reason": "the times are reserved but the invitation did not send - "
                          "send them the link"}
    return {"ran": True, "auto": True, "sent": True,
            "offered": result.get("offered"),
            "path": result.get("path"), "timezone": proposed.get("timezone")}


def _request_interview_slots(ctx: ActionContext) -> dict:
    """Ask for times to be offered - it does not invent them.

    Proposing slots would mean choosing a working day and a time zone for a company that
    may have stated neither, and a candidate receiving 3am options learns something true
    about how much attention was paid to them. The times come from a person or from the
    existing scheduling flow; this makes sure somebody is actually asked.
    """
    interview = ctx.step.get("interview") or {}
    minutes = interview.get("duration_minutes") or 45
    return _task(
        ctx,
        f"Offer interview times — {ctx.candidate.get('name')} ({ctx.step.get('name')})",
        f"{ctx.step.get('name')} needs a booked slot ({minutes} min). Send times to "
        f"{ctx.candidate.get('name')} for {ctx.requisition.get('title') or 'the role'}. "
        f"Runs with: {_owner_label(ctx.step)}."
        + (f" Focus: {interview['focus']}" if interview.get("focus") else ""),
    )


def _request_scorecards(ctx: ActionContext) -> dict:
    """Chase the write-ups the round is not complete without."""
    from app.services.hiring.interview_service import InterviewService

    interview = ctx.step.get("interview") or {}
    wanted = int(interview.get("required_reviewers") or 0)
    if wanted <= 0:
        return {"ran": False, "reason": "this round asks for no separate write-ups"}
    try:
        # Counted for THIS round. `list_feedback` returns a report object, not a list -
        # measuring it with len() gave the number of keys in that report and would have
        # told a three-person panel it was already finished.
        filed = InterviewService().count_feedback(
            ctx.company_id, ctx.candidate.get("id"),
            round_name=ctx.step.get("key") or ctx.step.get("name"))
    except Exception as e:
        log.info(f"feedback lookup failed: {e}")
        filed = 0
    if filed >= wanted:
        return {"ran": False, "reason": f"{filed} of {wanted} write-ups already filed"}
    return _task(
        ctx,
        f"Interview write-up — {ctx.candidate.get('name')} ({ctx.step.get('name')})",
        f"{ctx.step.get('name')} needs {wanted} independent write-up(s); {filed} filed. "
        "A panel whose notes are written by one person is one opinion under several names.",
    )


def _notify_candidate(ctx: ActionContext) -> dict:
    """Send the person what this stage owes them. Sends once; says so when it owes nothing."""
    from app.services.hiring.candidate_notice_service import CandidateNoticeService

    try:
        return {"ran": True, **CandidateNoticeService().notify(
            ctx.candidate, ctx.candidate.get("stage") or ctx.step.get("stage") or "")}
    except Exception as e:
        log.warning(f"candidate notice failed: {e}")
        return {"ran": False, "error": str(e)[:200]}


#: The whole vocabulary. A step may name these and nothing else.
STEP_ACTIONS: dict[str, StepAction] = {
    a.key: a for a in (
        StepAction("notify_owner", "Tell whoever runs this step",
                   ("on_enter",), False, _notify_owner),
        StepAction("request_interview_slots", "Ask for interview times to be offered",
                   ("on_enter",), False, _request_interview_slots),
        # Candidate-facing, so it waits for a person - and it falls back to the task above
        # when the company has not recorded when it works.
        StepAction("offer_interview_times", "Send the candidate times to pick from",
                   ("on_enter",), True, _offer_interview_times),
        StepAction("request_scorecards", "Chase the write-ups this round needs",
                   ("on_exit",), False, _request_scorecards),
        StepAction("notify_candidate", "Tell the candidate where they stand",
                   ("on_enter", "on_exit"), True, _notify_candidate),
    )
}

HOOKS: tuple[str, ...] = ("on_enter", "on_exit")


def action_catalog() -> list[dict]:
    """What a UI may offer, with the fact that decides how it is treated."""
    return [{"key": a.key, "label": a.label, "hooks": list(a.hooks),
             "needs_approval": a.candidate_facing} for a in STEP_ACTIONS.values()]


def validate_actions(raw, hook: str, step_name: str, errors: list) -> list[str]:
    """Keep the actions this hook can actually run; complain about the rest.

    An unknown action is an error rather than a silent drop. The owner who typed it
    believes something will happen, and the only moment that belief can still be corrected
    cheaply is here.
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        errors.append(f"'{step_name}': {hook} must be a list of actions")
        return []
    out: list[str] = []
    for item in raw:
        key = str(item or "").strip().lower()
        if not key:
            continue
        action = STEP_ACTIONS.get(key)
        if not action:
            errors.append(
                f"'{step_name}': there is no '{key}' action. Available at {hook}: "
                + ", ".join(a.key for a in STEP_ACTIONS.values() if hook in a.hooks))
            continue
        if hook not in action.hooks:
            errors.append(f"'{step_name}': '{key}' cannot run at {hook} "
                          f"(it runs at {' or '.join(action.hooks)})")
            continue
        if key not in out:
            out.append(key)
    return out


# ── Running them ─────────────────────────────────────────────────────────────

class HiringAutomation:
    """Fires a step's hooks, records what happened, and never raises at the caller."""

    def __init__(self, *, cands=None):
        from app.repositories.candidate_repository import CandidateRepository

        self._cands = cands or CandidateRepository()

    def fire(self, hook: str, *, company_id: str, candidate: dict, requisition: dict,
             step: dict, by: str | None = None) -> list[dict]:
        keys = [k for k in (step.get(hook) or []) if k in STEP_ACTIONS]
        if not keys:
            return []
        results = []
        for key in keys:
            action = STEP_ACTIONS[key]
            ctx = ActionContext(company_id=company_id, candidate=candidate,
                                requisition=requisition, step=step, hook=hook, by=by)
            try:
                if action.candidate_facing:
                    outcome = self._gate(action, ctx)
                else:
                    outcome = action.run(ctx)
            except Exception as e:
                # A pipeline that stops moving because a hook threw is a hook deciding
                # who gets hired.
                log.warning(f"step action {key} failed: {e}")
                outcome = {"ran": False, "error": str(e)[:200]}
            results.append({"action": key, "hook": hook, "at": now_iso(), **outcome})
        self._record(candidate, results)
        return results

    def _gate(self, action: StepAction, ctx: ActionContext) -> dict:
        """Raise an approval instead of acting. The candidate hears from a person's decision."""
        from app.services.workflow.approval_service import ApprovalService

        approval = ApprovalService().request_approval(
            company_id=ctx.company_id,
            title=f"{action.label}: {ctx.candidate.get('name')} — {ctx.step.get('name')}",
            type="hiring_step_action",
            payload={"action": action.key, "candidate_id": ctx.candidate.get("id"),
                     "requisition_id": ctx.requisition.get("id"),
                     "step_key": ctx.step.get("key"), "hook": ctx.hook},
            department_id=ctx.requisition.get("hr_department_id"),
            risk_level="medium",
            created_by=ctx.by or "hiring process",
        )
        return {"ran": False, "awaiting_approval": True,
                "approval_id": (approval or {}).get("id")}

    def _record(self, candidate: dict, results: list) -> None:
        """Keep the log on the candidate, where anyone asking "was he ever contacted?" looks."""
        try:
            scorecard = dict(candidate.get("scorecard") or {})
            log_rows = list(scorecard.get("automation") or [])
            scorecard["automation"] = (log_rows + results)[-40:]
            self._cands.patch(candidate["id"], {"scorecard": scorecard})
        except Exception as e:
            log.info(f"automation log not written for {candidate.get('id')}: {e}")

    def execute_approved(self, payload: dict) -> dict:
        """Run a gated action now that a human has approved it."""
        from app.services.hiring.process import HiringProcessService

        action = STEP_ACTIONS.get(str(payload.get("action") or ""))
        if not action:
            return {"status": "error", "message": "unknown hiring action"}
        cand = self._cands.get_by_id(payload.get("candidate_id"))
        if not cand:
            return {"status": "error", "message": "candidate not found"}
        from app.repositories.requisition_repository import RequisitionRepository

        req = RequisitionRepository().get_by_id(cand.get("requisition_id")) or {}
        _, step = HiringProcessService.find_step(req, payload.get("step_key") or "")
        ctx = ActionContext(company_id=cand.get("company_id"), candidate=cand,
                            requisition=req, step=step or {},
                            hook=payload.get("hook") or "on_enter", by="approved")
        result = action.run(ctx)
        self._record(cand, [{"action": action.key, "hook": ctx.hook, "at": now_iso(),
                             "approved": True, **result}])
        return {"status": "hiring_action_executed", **result}
