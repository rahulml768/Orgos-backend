"""The hiring process a company runs, expressed against a spine that never moves.

Every company hires differently and every company hires the same. The differences are
real - a take-home before any call, three panels, a founder chat, a reference check that
gates the offer - and until now the product had nowhere to put them: the pipeline stages
WERE the process, so "interviewed" had to mean a phone screen at one company and a
four-hour panel day at another, and the board could never say which.

The fix is not to make the stages configurable. Reporting, the adverse-impact audit, the
funnel, the stage guard and the careers page are all built on that ordering, and a
company that renames "screened" to "vibe check" must not quietly break its own compliance
report. So the ordering is fixed, and the STEPS on top of it are theirs:

    SPINE   sourced → screened → interviewed → offer → hired → onboarded    (ours, fixed)
    STEPS   every step names one spine stage it belongs to                  (theirs)

Three interview rounds are three steps that all declare `interviewed`. The candidate's
`stage` still says how far along the spine they are - so nothing downstream changes - and
`process_step_key` says which of the company's own steps they are actually sitting in,
which is the question a recruiter was really asking every time they looked at the board.

Two things follow from the spine being canonical rather than decorative:

  * **A stage the process never uses is not a skipped stage.** A company that goes straight
    from application to offer has no `interviewed` step, and the stage guard must not tell
    them an interview "never happened" - it never existed. `stages_in_use` is what makes
    that distinction, and it is why the guard takes the process into account instead of
    assuming all seven stages always apply.
  * **A requisition keeps the process it started with.** The company's saved process is a
    template; what a requisition carries is a SNAPSHOT taken when the owner confirmed it.
    Editing the template later must not move candidates between steps that did not exist
    when they applied.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from app.core.logger import get_logger
from app.repositories.candidate_repository import STAGE_ORDER, process_stages
from app.repositories.hiring_process_repository import HiringProcessRepository
from app.services.hiring.automation import HOOKS, HiringAutomation, validate_actions
from app.services.hiring.common import HiringModule, now_iso, parse_dt

log = get_logger(__name__)

#: The canonical spine, in order. This is the same ordering the candidate repository
#: enforces - imported from there rather than restated, so there is one definition of
#: "forward" in the system and not two that can drift.
SPINE: tuple[str, ...] = tuple(sorted(STAGE_ORDER, key=lambda s: STAGE_ORDER[s]))

#: Stages a company step may be placed on. `hired` and `deployed` are excluded on purpose:
#: they are not work anyone does, they are what has happened once the last step passed.
#: Putting a step there would invite "Hired ✅" as a task somebody has to tick.
CONFIGURABLE_STAGES: tuple[str, ...] = ("sourced", "screened", "interviewed", "offer",
                                        "onboarded")

#: Offered to the owner as interview formats. Nothing branches on the value - it is
#: recorded and displayed - so an unrecognised one is kept as written rather than mapped
#: onto the nearest known word.
INTERVIEW_MODES: tuple[str, ...] = ("Live call", "Async / recorded", "Take-home",
                                    "Panel", "Work sample", "In person")

#: Who runs a step. A type alone ("ai") was enough to render a chip and useless for
#: anything else: the moment a step is to be executed, "an AI does it" does not say WHICH
#: agent, and "a human does it" does not say which of them is waiting on it. So the owner
#: is a small object - a type, plus the identity of whoever actually holds the step.
STEP_OWNER_TYPES: tuple[str, ...] = ("agent", "human", "hybrid")

#: Kept because the first version of the form wrote these strings, and processes saved
#: through it must keep working. "ai" is the same answer as "agent" in different words -
#: not an inference about intent, just the older spelling.
_LEGACY_OWNERS = {"ai": "agent", "agent": "agent", "human": "human", "hybrid": "hybrid"}

#: Where a failed step may send someone other than the next step. Withdrawn is not here:
#: nobody withdraws on our behalf.
TERMINAL_TARGETS: tuple[str, ...] = ("rejected",)

MAX_STEPS = 14


def spine_index(stage: str) -> int:
    return STAGE_ORDER.get((stage or "").strip().lower(), -1)


def step_key(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")
    return slug[:40] or "step"


def normalize_steps(raw) -> dict:
    """Clean an owner-submitted step list into something the pipeline can run.

    Returns {steps, errors, reordered}. Two decisions worth naming:

    **Out-of-order steps are sorted, not rejected.** Somebody dragging an interview round
    above the screen means "run it earlier", and a form that answers that with a red error
    teaches them to stop editing their own process. Sorting is stable, so the order they
    chose inside a stage is exactly the order they get, and `reordered` says it happened
    rather than letting it look like the form ignored them.

    **A step with no stage is an error, not a guess.** The stage is the only thing tying a
    step to everything downstream; picking one for them is how a take-home ends up counted
    as an offer in the funnel.
    """
    errors: list[str] = []
    if not isinstance(raw, list):
        return {"steps": [], "errors": ["steps must be a list"], "reordered": False}

    cleaned: list[dict] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            errors.append(f"step {i + 1} is not an object")
            continue
        name = str(item.get("name") or item.get("label") or "").strip()
        stage = str(item.get("stage") or "").strip().lower()
        if not name:
            errors.append(f"step {i + 1} has no name")
            continue
        if stage not in CONFIGURABLE_STAGES:
            errors.append(
                f"'{name}' must sit on one of: {', '.join(CONFIGURABLE_STAGES)} "
                f"(got '{stage or 'nothing'}')")
            continue

        key = str(item.get("key") or "").strip().lower() or step_key(name)
        key = re.sub(r"[^a-z0-9_]+", "_", key)[:40] or "step"
        base, n = key, 2
        while key in seen:
            key = f"{base}_{n}"
            n += 1
        seen.add(key)

        step = {
            "key": key,
            "name": name[:80],
            "stage": stage,
            "owner": _clean_owner(item.get("owner")),
            "required": bool(item.get("required", True)),
        }
        description = item.get("description")
        if isinstance(description, str) and description.strip():
            step["description"] = description.strip()[:400]
        try:
            sla = int(item.get("sla_days"))
            if sla > 0:
                step["sla_days"] = min(sla, 120)
        except (TypeError, ValueError):
            pass

        for hook in HOOKS:
            actions = validate_actions(item.get(hook), hook, name, errors)
            if actions:
                step[hook] = actions

        interview = item.get("interview")
        if stage == "interviewed" and isinstance(interview, dict):
            step["interview"] = _clean_interview(interview)
        # Resolved after the whole list is known - a transition can only be checked
        # against steps that exist.
        for field in ("on_pass", "on_fail"):
            target = item.get(field)
            if isinstance(target, str) and target.strip():
                step[field] = target.strip().lower()[:40]
        cleaned.append(step)

    if len(cleaned) > MAX_STEPS:
        errors.append(f"a hiring process of more than {MAX_STEPS} steps is a process nobody "
                      f"finishes - trim it to the ones you actually run")
        cleaned = cleaned[:MAX_STEPS]

    ordered = sorted(cleaned, key=lambda s: spine_index(s["stage"]))
    reordered = [s["key"] for s in ordered] != [s["key"] for s in cleaned]
    _resolve_transitions(ordered, errors)
    return {"steps": ordered, "errors": errors, "reordered": reordered}


def _resolve_transitions(steps: list, errors: list) -> None:
    """Check the branches, in place.

    The ordered list already IS the pass path, so a transition is only worth writing where
    it differs from it: a failure that does not end the application, or a pass that skips
    ahead. Both are checked against steps that exist, and a forward-only rule applies to
    `on_pass` - a pass that points backwards is a loop with no exit, and the person inside
    it is a candidate waiting to hear back.
    """
    keys = [s["key"] for s in steps]
    for i, step in enumerate(steps):
        target = step.get("on_fail")
        if target and target not in TERMINAL_TARGETS and target not in keys:
            errors.append(f"'{step['name']}': on_fail points at '{target}', which is not a "
                          f"step in this process")
            step.pop("on_fail")
        target = step.get("on_pass")
        if not target:
            continue
        if target not in keys:
            errors.append(f"'{step['name']}': on_pass points at '{target}', which is not a "
                          f"step in this process")
            step.pop("on_pass")
        elif keys.index(target) <= i:
            errors.append(f"'{step['name']}': on_pass must point forward - '{target}' runs "
                          f"before it, so passing would loop")
            step.pop("on_pass")


def _clean_owner(raw) -> dict:
    """Who actually executes this step - a type plus, where known, an identity.

    Accepts the old plain string too. Storing only "ai" was a label a UI could print and
    nothing else could act on: to run a step you need the agent, and to chase a step you
    need the person. Both are optional because the owner may genuinely not have decided
    yet, and a blank field says that honestly where a guessed one would not.
    """
    if isinstance(raw, str):
        return {"type": _LEGACY_OWNERS.get(raw.strip().lower(), "human")}
    if not isinstance(raw, dict):
        return {"type": "human"}
    kind = str(raw.get("type") or raw.get("owner_type") or "").strip().lower()
    out = {"type": _LEGACY_OWNERS.get(kind, "human")}
    for src, dest in (("agent_id", "agent_id"), ("owner_id", "agent_id"),
                      ("agent_role", "agent_role"), ("owner_role", "human_role"),
                      ("human_role", "human_role")):
        val = raw.get(src)
        if isinstance(val, str) and val.strip() and dest not in out:
            out[dest] = val.strip()[:80]
    return out


def _clean_interview(raw: dict) -> dict:
    """What this round is, who runs it, and what it is meant to find out."""
    out: dict = {}
    mode = str(raw.get("mode") or "").strip()
    if mode:
        out["mode"] = mode[:60]
    try:
        minutes = int(raw.get("duration_minutes"))
        if minutes > 0:
            out["duration_minutes"] = min(minutes, 8 * 60)
    except (TypeError, ValueError):
        pass
    panel = raw.get("panel")
    if isinstance(panel, str):
        panel = [p.strip() for p in panel.split(",")]
    if isinstance(panel, list):
        names = [str(p).strip()[:80] for p in panel if str(p).strip()][:8]
        if names:
            out["panel"] = names
    for field in ("focus", "scoring"):
        val = raw.get(field)
        if isinstance(val, str) and val.strip():
            out[field] = val.strip()[:600]
    # How many independent assessments this round is not complete without. A panel of
    # three that one person writes up is one opinion wearing three names, and the number
    # is the only thing that can tell the difference later.
    try:
        reviewers = int(raw.get("required_reviewers"))
        if reviewers > 0:
            out["required_reviewers"] = min(reviewers, 10)
    except (TypeError, ValueError):
        pass
    # Whether this round needs a slot booked. A take-home does not; a panel does, and the
    # difference decides whether "waiting on the candidate" or "waiting on us" is true.
    if raw.get("calendar_required") is not None:
        out["calendar_required"] = bool(raw.get("calendar_required"))
    return out


#: The spine stages a process visits. Defined next to the stage guard it feeds, in the
#: candidate repository, and re-exported here because this is where people will look for
#: it - two copies of "which stages does this process use" is one copy too many.
stages_in_use = process_stages


class HiringProcessService(HiringModule):
    """Read, write, attach and walk the steps a company hires through."""

    def __init__(self, *, processes: HiringProcessRepository | None = None, **kwargs):
        super().__init__(**kwargs)
        self._processes = processes or HiringProcessRepository()

    # ── The company's saved processes ─────────────────────────────────────────

    def list_processes(self, company_id: str) -> list:
        return self._processes.list_for_company(company_id)

    def default_process(self, company_id: str, *, hire_type: str | None = None,
                        department_id: str | None = None) -> dict | None:
        return self._processes.find_default(company_id, hire_type=hire_type,
                                            department_id=department_id)

    def save_process(self, company_id: str, *, name: str, steps: list,
                     hire_type: str | None = None, department_id: str | None = None,
                     process_id: str | None = None, make_default: bool = True,
                     created_by: str | None = None) -> dict:
        """Create or update a reusable process. Errors come back as data, not exceptions."""
        result = normalize_steps(steps)
        if not result["steps"]:
            return {"error": "a hiring process needs at least one step",
                    "errors": result["errors"]}
        payload = {
            "company_id": company_id,
            "name": (name or "").strip()[:120] or "Our hiring process",
            "hire_type": hire_type if hire_type in ("human", "agent", "paid_external_agent") else None,
            "department_id": department_id or None,
            "steps": result["steps"],
            "is_default": bool(make_default),
        }
        self.verify_owner_agents(company_id, payload["steps"], result["errors"])
        if make_default:
            self._processes.clear_defaults(company_id, hire_type=payload["hire_type"],
                                           department_id=payload["department_id"],
                                           keep_id=process_id)
        if process_id:
            row = self._processes.update_process(process_id, payload)
        else:
            payload["created_by"] = created_by
            row = self._processes.create_process(payload)
        if not row:
            return {"error": "could not save the hiring process"}
        return {"process": row, "reordered": result["reordered"], "errors": result["errors"]}

    def verify_owner_agents(self, company_id: str, steps: list, errors: list) -> None:
        """Drop any step owner naming an agent this workspace does not have.

        `normalize_steps` cannot do this - it has no company - and without it a step could
        be assigned to a name that never existed here, or to one that was removed months
        ago. Either way the step has an owner on paper and nobody at all in practice, which
        is the same failure as having no owner except that it looks answered.

        The step survives; only the false identity is removed, and the error says so. A
        process is not worth refusing over one stale assignment.
        """
        if not steps:
            return
        named = {(s.get("owner") or {}).get("agent_role") for s in steps}
        named = {r for r in named if r}
        if not named:
            return
        try:
            from app.repositories.agent_repository import AgentRepository

            live = {a.get("role") for a in
                    (AgentRepository().get_all_by_company(company_id) or []) if a.get("role")}
        except Exception as e:
            # A lookup that fails must not strip real assignments off a saved process.
            log.warning(f"owner agent check unavailable: {e}")
            return
        for step in steps:
            owner = step.get("owner") or {}
            role = owner.get("agent_role")
            if role and role not in live:
                errors.append(f"'{step.get('name')}' was assigned to '{role}', which is not "
                              f"an agent in this workspace - the assignment was cleared")
                step["owner"] = {"type": owner.get("type") or "human"}
                step["owner"].pop("agent_id", None)

    # ── The process one requisition is running ────────────────────────────────

    @staticmethod
    def process_for(req: dict | None) -> dict:
        """The snapshot attached to this requisition, or {} if none has been confirmed."""
        snap = ((req or {}).get("role_spec") or {}).get("hiring_process")
        return dict(snap) if isinstance(snap, dict) else {}

    @classmethod
    def steps_of(cls, req: dict | None) -> list:
        steps = cls.process_for(req).get("steps")
        return [s for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []

    @classmethod
    def requires_process(cls, req: dict | None) -> bool:
        """Does this hire need a process at all?

        A native agent does not. It is built to a spec, not selected from a field: there is
        nobody to screen, no round to schedule and no offer to negotiate, and asking the
        owner to design a five-step process for it would be ceremony around `deploy`. Human
        and paid-external hires both involve someone being assessed, and both need to say
        how.
        """
        return (req or {}).get("hire_type") in ("human", "paid_external_agent", "either")

    @classmethod
    def missing_process(cls, req: dict | None) -> bool:
        return bool(cls.requires_process(req)) and not cls.steps_of(req)

    @classmethod
    def stages_in_use(cls, req: dict | None) -> list[str] | None:
        """The stages this requisition's process visits - None when it has no process.

        None rather than the full spine on purpose: it lets the stage guard tell "no
        process configured, so apply the default ordering" apart from "a process that
        genuinely visits every stage", and only the first should ever be silent.
        """
        steps = cls.steps_of(req)
        return stages_in_use(steps) if steps else None

    def attach_to_requisition(self, req_id: str, *, steps: list, name: str = "",
                              process_id: str | None = None,
                              by: str | None = None) -> dict:
        """Freeze a process onto one requisition. This is the copy candidates run through."""
        req = self._reqs.get_by_id(req_id)
        if not req:
            return {"error": "requisition not found"}
        result = normalize_steps(steps)
        if not result["steps"]:
            return {"error": "a hiring process needs at least one step",
                    "errors": result["errors"]}
        self.verify_owner_agents(req.get("company_id"), result["steps"], result["errors"])
        spec = dict(req.get("role_spec") or {})
        spec["hiring_process"] = {
            "name": (name or "").strip()[:120] or "Hiring process",
            "steps": result["steps"],
            "process_id": process_id,
            "by": by,
            "at": now_iso(),
        }
        row = self._reqs.set_public(req_id, {"role_spec": spec})
        if not row:
            return {"error": "could not attach the hiring process"}
        return {"requisition": row, "process": spec["hiring_process"],
                "reordered": result["reordered"], "errors": result["errors"]}

    # ── Walking a candidate through it ───────────────────────────────────────

    @classmethod
    def step_at(cls, req: dict | None, index: int) -> dict | None:
        steps = cls.steps_of(req)
        return steps[index] if 0 <= index < len(steps) else None

    @classmethod
    def find_step(cls, req: dict | None, key: str) -> tuple[int, dict] | tuple[int, None]:
        for i, s in enumerate(cls.steps_of(req)):
            if s.get("key") == key:
                return i, s
        return -1, None

    @classmethod
    def current_step(cls, cand: dict | None, req: dict | None) -> dict | None:
        """Where this candidate is standing.

        A recorded step wins. When there is none - candidates that predate the process, or
        one added straight to a later stage - the step is DERIVED from the stage rather
        than left blank, because a board that shows half its candidates as "no step" is a
        board people stop reading.
        """
        steps = cls.steps_of(req)
        if not steps or not cand:
            return None
        stage = cand.get("stage") or "sourced"
        # Checked BEFORE the recorded step, not after: somebody who was rejected at the
        # panel keeps `process_step_key = panel` forever, and reading that as "standing at
        # the panel" makes them look live on the board and, worse, chaseable - the SLA
        # sweep would go on nagging about a candidate who left weeks ago.
        if stage in ("rejected", "withdrawn"):
            return None
        key = (cand.get("process_step_key") or "").strip()
        if key:
            _, step = cls.find_step(req, key)
            if step:
                return step
        at = spine_index(stage)
        for s in steps:
            if spine_index(s.get("stage")) >= at:
                return s
        return None

    @classmethod
    def next_step(cls, cand: dict | None, req: dict | None) -> dict | None:
        steps = cls.steps_of(req)
        current = cls.current_step(cand, req)
        if not steps:
            return None
        if not current:
            return steps[0]
        idx, _ = cls.find_step(req, current.get("key") or "")
        return steps[idx + 1] if 0 <= idx + 1 < len(steps) else None

    @classmethod
    def progress(cls, cand: dict | None, req: dict | None) -> dict:
        """One compact answer for the board and for an agent's tool result."""
        steps = cls.steps_of(req)
        if not steps:
            return {"configured": False}
        current = cls.current_step(cand, req)
        idx, _ = cls.find_step(req, (current or {}).get("key") or "")
        done = cls.completed_steps(cand)
        return {
            "configured": True,
            "process": cls.process_for(req).get("name"),
            "step": (current or {}).get("name"),
            "step_key": (current or {}).get("key"),
            "step_number": (idx + 1) if idx >= 0 else None,
            "total_steps": len(steps),
            "completed": [s.get("key") for s in steps if s.get("key") in done],
            "next": (cls.next_step(cand, req) or {}).get("name"),
            # A hold is invisible everywhere else - the stage does not change and the step
            # does not change - so a held candidate looks exactly like one nobody has got
            # round to. On the board they are the people who quietly never hear back.
            "on_hold": cls.is_held(cand),
        }

    @staticmethod
    def completed_steps(cand: dict | None) -> dict:
        record = ((cand or {}).get("scorecard") or {}).get("process_steps")
        return dict(record) if isinstance(record, dict) else {}

    def place_at_step(self, candidate_id: str, req: dict, step: dict | None,
                      *, by: str | None = None) -> dict | None:
        """Move a candidate onto a step, and onto the stage that step belongs to.

        The stage is written FROM the step rather than alongside it. Two fields that both
        claim to say where somebody is will disagree eventually, and when they do, every
        report reads one of them and every human reads the other.
        """
        if not step:
            return self._cands.get_by_id(candidate_id)
        idx, _ = self.find_step(req, step.get("key") or "")
        patch = {"process_step_key": step.get("key"),
                 "process_step_index": idx if idx >= 0 else None}
        cand = self._cands.get_by_id(candidate_id) or {}
        stage = step.get("stage")
        if stage and spine_index(stage) > spine_index(cand.get("stage") or "sourced"):
            patch["stage"] = stage
        # When they arrived. An SLA measured from `updated_at` measures the last time
        # anybody touched the row - a note, a résumé re-parse - which is exactly the number
        # that makes a stalled candidate look attended to.
        cand_scorecard = dict(cand.get("scorecard") or {})
        entered = dict(cand_scorecard.get("step_entered_at") or {})
        entered[step.get("key")] = now_iso()
        cand_scorecard["step_entered_at"] = entered
        patch["scorecard"] = cand_scorecard

        row = self._cands.patch(candidate_id, patch)
        # Arriving at a step is what triggers its on_enter work, and this is the one place
        # arrival happens - so a caller cannot move somebody and forget to run it.
        if row:
            HiringAutomation(cands=self._cands).fire(
                "on_enter", company_id=row.get("company_id") or cand.get("company_id"),
                candidate=row, requisition=req, step=step, by=by)
            row = self._cands.get_by_id(candidate_id) or row
        return row

    def record_step_result(self, candidate_id: str, step: dict, *, outcome: str = "passed",
                           notes: str = "", by: str | None = None,
                           evidence: dict | None = None) -> dict | None:
        """Write what happened at a step, and move nobody.

        Separate from `complete_step` because two callers need exactly this and nothing
        else: a round that ended in a rejection (the candidate has already been moved and
        already been told - doing it twice sends them a second rejection email), and any
        caller recording a step out of band.
        """
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        record = self.completed_steps(cand)
        record[step["key"]] = {"outcome": (outcome or "passed").strip()[:40],
                               "notes": (notes or "").strip()[:2000],
                               "evidence": evidence or {}, "by": by, "at": now_iso()}
        scorecard = dict(cand.get("scorecard") or {})
        scorecard["process_steps"] = record
        return self._cands.patch(candidate_id, {"scorecard": scorecard})

    def complete_step(self, candidate_id: str, *, step_key: str = "", outcome: str = "passed",
                      notes: str = "", by: str | None = None,
                      evidence: dict | None = None, force: bool = False) -> dict:
        """Record what happened at a step and move the candidate on - or not.

        `outcome` is the owner's word for it, and three of them mean something specific:

          **failed** stops the application (or goes wherever `on_fail` points).
          **hold**   records the round and moves NOBODY. A hold is a real decision - keep
                     them warm, wait for a stronger candidate, wait for a budget - and it
                     is the one every ATS gets wrong by quietly advancing or quietly
                     rejecting. Held people are the ones who get forgotten, so the state is
                     written where the board can show it rather than living in a note.
          anything else carries on. "strong yes", "proceed with reservations" and "passed"
                     all mean the same thing to a pipeline, and a service that tried to
                     rank them would be inventing a rubric the company never gave it.

        A round that owes independent write-ups is not finished until they exist: passing
        somebody on a panel of three when one person has written anything is a decision
        made by whoever moved the card. That is a refusal the caller can override with
        `force` - the company may genuinely decide to proceed - not a silent block.
        """
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return {"error": "candidate not found"}
        req = self._reqs.get_by_id(cand.get("requisition_id")) or {}
        steps = self.steps_of(req)
        if not steps:
            return {"error": "no hiring process is attached to this requisition",
                    "code": "PROCESS_REQUIRED"}

        step = None
        if step_key:
            _, step = self.find_step(req, step_key)
            if not step:
                return {"error": f"'{step_key}' is not a step in this process",
                        "steps": [s.get("key") for s in steps]}
        step = step or self.current_step(cand, req) or steps[0]

        verdict = (outcome or "passed").strip().lower()
        if verdict not in ("failed", "hold") and not force:
            missing = self.write_ups_outstanding(cand.get("company_id"), cand, step)
            if missing:
                need = (step.get("interview") or {}).get("required_reviewers")
                return {"error": f"'{step['name']}' asks for {need} independent write-ups "
                                 f"and {missing} {'is' if missing == 1 else 'are'} still "
                                 "missing",
                        "code": "WRITE_UPS_MISSING", "outstanding": missing,
                        "required": need, "step": step}

        row = self.record_step_result(candidate_id, step, outcome=outcome, notes=notes,
                                      by=by, evidence=evidence) or cand
        automation = HiringAutomation(cands=self._cands)
        automation.fire("on_exit", company_id=cand.get("company_id"), candidate=row,
                        requisition=req, step=step, by=by)

        if verdict == "hold":
            # Nothing moves. The record is the whole point: a hold that leaves no trace is
            # indistinguishable from a candidate nobody got round to.
            return {"candidate": row, "step": step, "held": True,
                    "note": "Kept at this step. Nothing advances until the hold is lifted."}

        failed = verdict == "failed"
        target = self.transition_target(step, failed=failed)
        if failed and target == "rejected":
            from app.services.hiring.candidates import CandidateService
            svc = CandidateService(**self._repos())
            row = self._cands.patch(candidate_id, {
                "stage": "rejected",
                "reject_reason": notes or f"did not pass {step['name']}"})
            svc._tell_candidate(row)
            return {"candidate": row, "step": step, "stopped": True}

        nxt = None
        if target:
            _, nxt = self.find_step(req, target)
        if not nxt and not target:
            idx, _ = self.find_step(req, step["key"])
            if 0 <= idx + 1 < len(steps):
                nxt = steps[idx + 1]
        row = self.place_at_step(candidate_id, req, nxt, by=by)
        return {"candidate": row, "step": step, "next": nxt,
                "process_complete": nxt is None}

    @staticmethod
    def transition_target(step: dict, *, failed: bool) -> str | None:
        """Where this outcome sends the candidate, or None for "the next step".

        The ordered list is the pass path, so a transition is only stored where the
        company wanted something other than it - a failure that parks somebody rather than
        ending it, a pass that skips a round. Reading it here rather than at each caller
        keeps "what happens next" a property of the process instead of of whoever moved
        them.
        """
        if failed:
            return step.get("on_fail") or "rejected"
        return step.get("on_pass")

    @staticmethod
    def write_ups_outstanding(company_id: str | None, cand: dict, step: dict) -> int:
        """How many independent assessments this round still owes.

        Zero for every step that never asked for any - the number is a rule the company
        wrote down, not a default. A panel of three whose notes are all written by one
        person is one opinion wearing three names, and this is the only thing that can
        tell the difference later.
        """
        need = int(((step or {}).get("interview") or {}).get("required_reviewers") or 0)
        if need <= 0 or not company_id or not cand.get("id"):
            return 0
        try:
            from app.services.hiring.interview_service import InterviewService

            filed = InterviewService().count_feedback(
                company_id, cand["id"], round_name=step.get("key") or step.get("name"))
        except Exception as e:
            # A lookup that fails must not hold a real candidate at a step forever.
            log.warning(f"write-up count failed for {cand.get('id')}: {e}")
            return 0
        return max(0, need - filed)

    def lift_hold(self, candidate_id: str, *, notes: str = "",
                  by: str | None = None) -> dict:
        """Take a candidate off hold and leave them exactly where they are.

        Deliberately not "advance them". A hold is lifted because the reason for it went
        away - the budget landed, the stronger candidate declined - and what happens next
        is still the round's decision, not a consequence of un-parking someone. Lifting and
        passing being one action is how a held candidate ends up in an offer nobody made.
        """
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return {"error": "candidate not found"}
        if not self.is_held(cand):
            return {"error": "this candidate is not on hold", "code": "NOT_HELD"}
        key = (cand.get("process_step_key") or "").strip()
        record = self.completed_steps(cand)
        held = dict(record.get(key) or {})
        record[key] = {**held, "outcome": "hold_lifted",
                       "held_notes": held.get("notes"),
                       "notes": (notes or "").strip()[:2000] or held.get("notes"),
                       "lifted_by": by, "lifted_at": now_iso()}
        scorecard = dict(cand.get("scorecard") or {})
        scorecard["process_steps"] = record
        row = self._cands.patch(candidate_id, {"scorecard": scorecard})
        return {"candidate": row, "step_key": key, "held": False,
                "note": "Back in the pipeline at the same step - the round still has to be "
                        "decided."}

    @classmethod
    def is_held(cls, cand: dict | None) -> bool:
        """Is this candidate parked at their current step?"""
        current = ((cand or {}).get("process_step_key") or "").strip()
        record = cls.completed_steps(cand)
        if current:
            return (record.get(current) or {}).get("outcome") == "hold"
        return any((r or {}).get("outcome") == "hold" for r in record.values())

    @classmethod
    def entered_step_at(cls, cand: dict | None, step_key: str) -> str | None:
        record = ((cand or {}).get("scorecard") or {}).get("step_entered_at")
        return (record or {}).get(step_key) if isinstance(record, dict) else None

    @classmethod
    def overdue_by(cls, cand: dict | None, req: dict | None) -> dict | None:
        """How long this candidate has been sitting past the step's own deadline.

        None when there is no deadline, no arrival time, or they are inside it. The company
        wrote `sla_days` down; until something reads it, it is a number in a form that
        nobody is held to - which is worse than not asking for it.
        """
        step = cls.current_step(cand, req)
        if not step or cls.is_held(cand):
            # A hold is a decision to wait. Chasing it would be nagging somebody about
            # something they chose on purpose.
            return None
        try:
            sla = int(step.get("sla_days") or 0)
        except (TypeError, ValueError):
            sla = 0
        if sla <= 0:
            return None
        entered = parse_dt(cls.entered_step_at(cand, step.get("key") or ""))
        if not entered:
            return None
        days = (datetime.now(timezone.utc) - entered).days
        if days < sla:
            return None
        return {"step": step, "days_at_step": days, "sla_days": sla,
                "overdue_by_days": days - sla, "since": entered.isoformat()}

    @classmethod
    def skipped_required_steps(cls, cand: dict | None, req: dict | None) -> list[str]:
        """Required steps that were never recorded for a candidate who has passed them.

        Not a refusal. A company that skips its own reference check for one candidate is
        making a decision, not committing an error, and blocking it would only teach people
        to stop recording steps. It rides along to the human approving the hire, where a
        skipped step is exactly the kind of thing a signature is for.
        """
        steps = cls.steps_of(req)
        if not steps or not cand:
            return []
        done = cls.completed_steps(cand)
        at = spine_index(cand.get("stage") or "sourced")
        return [s["name"] for s in steps
                if s.get("required", True)
                and s.get("key") not in done
                and spine_index(s.get("stage")) < at]
