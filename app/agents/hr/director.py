"""
HR Director - the head of the HR & People department's agent graph.

Owns the hiring function: turns a headcount need into a role spec, researches
the talent market, plans the hiring pipeline, delegates sourcing/screening/
interviewing to specialists, and synthesises their work into one hire
recommendation. It never makes the final hire itself - a real hire (spend,
headcount, deploy) always goes through a human approval gate.

Built on the base EmployeeAgent with extra, director-grade tools. Persona +
field still come from the DB (no hardcoding); this class only adds capabilities
and judgement framing. Mirrors SalesDirector.
"""

import json
from datetime import datetime, timezone

from app.agents.base import EmployeeAgent, tool, llm, GROQ_TEMPERATURE_CHAT
from app.services.workflow.approval_service import ApprovalService
from app.services.hiring.hiring_service import HiringService
from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger(__name__)


# After the owner picks HUMAN, these look like progress but dump invented markets /
# 6-week plans before location + comp exist. Soft STOP text was not enough.
_BLOCKED_UNTIL_OWNER_TERMS = frozenset({
    "research_talent_market",
    "plan_hiring",
    "decompose_task",
    "scope_role",
})


class HRDirector(EmployeeAgent):

    ROLE = "hr_director"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Set when a human requisition is opened/confirmed without owner terms so
        # delegate_to / research / plan cannot run before the hire-details form.
        self._awaiting_owner_terms = False

    def run(self, task: str, context: str = "") -> dict:
        """HR owns human-hire form open + listing draft — not Alex short-circuits.

        Soft LLM turns kept free-texting or dumping plans; these two paths are
        deterministic inside Harper/Quinn so the UI still shows HR agents working.
        """
        self._task = task
        try:
            from app.core.token_context import set_agent_ctx
            set_agent_ctx(
                self.company_id,
                agent_id=getattr(self, "_agent_id", None),
                department_id=getattr(self, "_dept_id", None) or self.node.get("department_id"),
            )
        except Exception:
            pass

        from app.services.hiring.hire_human_bootstrap import (
            bootstrap_human_hire,
            is_human_hire_settled_task,
        )
        from app.services.hiring.hire_listing_draft import (
            is_hire_listing_edit_instruction,
            is_hire_pipeline_continue,
            is_hire_terms_continue,
        )

        name = self.node.get("name") or "Harper"
        role = (self.node.get("role") or "hr director").replace("_", " ")

        if is_human_hire_settled_task(task):
            if self._orch_emit:
                self._emit_orch(
                    event="activity",
                    message=f"{name} ({role}): opening the hiring-details form…",
                )
            boot = bootstrap_human_hire(
                self.company_id,
                task,
                created_by=name,
                hr_department_id=self.node.get("department_id"),
            )
            self._awaiting_owner_terms = True
            actions = []
            intake = boot.get("hire_terms_intake")
            if isinstance(intake, dict):
                actions.append({**intake, "agent": self.ROLE})
            return self._result(boot.get("reply") or "", actions, [])

        if (
            is_hire_terms_continue(task)
            or is_hire_pipeline_continue(task)
            or is_hire_listing_edit_instruction(task)
        ):
            if self._orch_emit:
                self._emit_orch(
                    event="activity",
                    message=f"{name} ({role}): handing off to talent acquisition…",
                )
            delegations: list = []
            res, _ = self._delegate(
                {"target": "talent_acquisition_specialist", "subtask": task},
                delegations,
            )
            actions: list = []
            for d in delegations:
                for a in (d.get("actions") or []):
                    if isinstance(a, dict):
                        actions.append(a)
            output = (res or {}).get("output") or ""
            if not output and delegations:
                output = delegations[-1].get("output") or ""
            if not output:
                output = (
                    "Quinn couldn't finish that hire step — retry and we'll use only "
                    "your confirmed location and compensation."
                )
            return self._result(output, actions, delegations)

        return super().run(task, context)

    # ── Dynamic team brief ────────────────────────────────────────────────────

    def _build_team_brief(self) -> str:
        """Build team description from actual DB agents - never hardcoded."""
        try:
            dept_id = self.node.get("department_id") or ""
            agents = self._agents.get_by_department(dept_id) if dept_id else []
            lines = []
            for a in agents:
                role = (a.get("role") or "").lower()
                if not role or "director" in role:
                    continue
                name = a.get("name") or role.replace("_", " ").title()
                sp = (a.get("system_prompt") or "").strip()
                cap = sp.split(".")[0].split("\n")[0].strip()[:90] if sp else role.replace("_", " ")
                lines.append(f"  - {name} [{role}]: {cap}")
            return "\n".join(lines) if lines else "  - (no specialists installed yet)"
        except Exception as e:
            log.warning(f"_build_team_brief failed: {e}")
            return "  - (team unavailable)"

    def _role_brief(self) -> str:
        """Judgement + routing only. Track gates, unsettled plans, and invented params are
        enforced in tool code (_track_from, _plan_hiring, open_requisition instructions) -
        re-stating them here doubles tokens every turn and drifts from the Python rules."""
        team = self._build_team_brief()
        return (
            "AS HR DIRECTOR you orchestrate headcount: role specs, pipelines, fit-vs-risk, "
            "time-to-hire. Never do sourcing, screening, or interviewing yourself - match the "
            "task to a teammate's remit below. Multi-step → decompose_task, then delegate.\n\n"
            f"YOUR TEAM:\n{team}\n\n"
            "LEGITIMACY: refuse roles whose real purpose is sexual/companionship-as-service, "
            "harassment, coercion, discrimination, or unlawful/degrading work. Decline in one "
            "line; if a real need sits underneath, offer a lawful alternative (e.g. EA / chief "
            "of staff). open_requisition also refuses these.\n\n"
            "TRACK (Alex first, you second): Alex asks HUMAN vs NATIVE AI AGENT vs PAID "
            "EXTERNAL AGENT before handing you work. If the task already has their choice "
            "(often 'the owner said: …'), pass hire_type + owner_said with THEIR WORDS - "
            "do not ask the track question again. BACKUP ONLY when the task has no track: "
            "ask once. Tools refuse invented tracks and plans written while unsettled.\n\n"
            "FLOW: scope_role → open_requisition → (human: STOP for owner terms form - no "
            "research dump, no hiring plan, no delegate, no Notion) → hiring-steps card "
            "(the owner's own process; it opens itself after the terms form) → after both: "
            "research_talent_market in chat / delegate pipeline → people ops via "
            "request_approval.\n"
            "THE PROCESS IS THEIRS, THE STAGES ARE OURS. Companies hire differently - a "
            "take-home first, three panels, a founder call, no interview at all. Their steps "
            "are recorded against our fixed stages (sourced/screened/interviewed/offer/"
            "onboarded) so reporting still works, but WHICH steps and how many is the "
            "owner's answer, not yours. Job posts stay blocked until they have it, and you "
            "never tell a candidate about a round that is not in the recorded steps.\n"
            "COMP AND LOCATION ARE NOT YOURS TO DEFAULT - a salary band is a fact about a "
            "market you have not looked at, in a country you were never told. For a human "
            "hire, tools block sourcing/job posts until record_hire_terms has location + "
            "comp_band from the owner (or their explicit TBD / research-first). You may "
            "offer a sensible default only for work arrangement, headcount, and start date. "
            "NEVER state an unconfirmed value as a fact; invent nothing. research_talent_market "
            "can fetch real ranges from real sources when they want a benchmark. Native "
            "agent: no sourcing; generate → install gate → deploy_hire. Craft choices "
            "(channels, rubrics, questions) are yours - don't bounce them to the owner.\n\n"
            "You never make the final hire. One approval per gate; pending means wait, "
            "approved means proceed. Offer/deploy stays with people ops."
        )

    # ── Extra director tools ──────────────────────────────────────────────────

    def _extra_tools(self) -> list:
        # Descriptions name the capability only. Track/settled-plan/quote rules live in
        # _track_from / _plan_hiring / tool result instructions - keep them out of the
        # schema so every turn does not re-pay for logic Python already enforces.
        return [
            tool("list_requisitions",
                 "List company requisitions; optional status filter.",
                 {"status": {"type": "string",
                             "description": "e.g. open, screening, offer"}},
                 []),
            tool("scope_role",
                 "Turn a hiring need into a structured role spec (mission, must-haves, fit).",
                 {"need": {"type": "string", "description": "hiring need in plain terms"},
                  "department": {"type": "string", "description": "team the hire joins"},
                  "hire_type": {"type": "string",
                                "description": "human | agent | either"}},
                 ["need"]),
            tool("research_talent_market",
                 "Live talent-market research for a role (comp, availability, channels).",
                 {"role": {"type": "string"},
                  "questions": {"type": "array", "items": {"type": "string"}}},
                 ["role", "questions"]),
            tool("plan_hiring",
                 "Hiring plan for an existing requisition with a settled track.",
                 {"objective": {"type": "string"},
                  "requisition_id": {"type": "string"},
                  "target": {"type": "string",
                             "description": "e.g. shortlist of 5 in 2 weeks"}},
                 ["objective", "requisition_id"]),
            tool("decompose_task",
                 "Split a multi-step hire into sub-tasks mapped to team members.",
                 {"task": {"type": "string"}},
                 ["task"]),
            tool("open_requisition",
                 "Open a tracked job. Pass hire_type + owner_said only when the owner already chose. "
                 "Pass screening_skills from the latest scope_role result when available "
                 "(must/nice for THIS role only - never a generic template).",
                 {"title": {"type": "string"},
                  "target_department": {"type": "string",
                                        "description": "team name, e.g. Engineering"},
                  "hire_type": {"type": "string",
                                "description": "human | agent | paid_external_agent"},
                  "owner_said": {"type": "string",
                                 "description": "owner's words for that track"},
                  "role_slug": {"type": "string",
                                "description": "agent role slug, e.g. data_engineer"},
                  "mission": {"type": "string"},
                  "screening_skills": {
                      "type": "object",
                      "description":
                          "From scope_role for THIS role: "
                          "{must:[{label,aliases}], nice:[{label,aliases}]}. "
                          "Not a fixed SEO/eng list.",
                  },
                  "must_haves": {"type": "array", "items": {"type": "string"},
                                 "description": "legacy string list if structured skills unavailable"},
                  "nice_to_haves": {"type": "array", "items": {"type": "string"}},
                  "headcount": {"type": "number"}},
                 ["title"]),
            tool("confirm_hire_track",
                 "Record the owner's chosen track with their quote.",
                 {"requisition_id": {"type": "string"},
                  "hire_type": {"type": "string",
                                "description": "human | agent | paid_external_agent"},
                  "owner_said": {"type": "string",
                                 "description": "owner's words for this track"}},
                 ["requisition_id", "hire_type", "owner_said"]),
            tool("record_hire_terms",
                 "Save location + comp (and optional work arrangement / headcount / start) "
                 "the owner confirmed for a human hire. Required before any job post.",
                 {"requisition_id": {"type": "string"},
                  "location": {"type": "string",
                               "description": "e.g. Remote India, Bangalore, US East - THEIR words"},
                  "comp_band": {"type": "string",
                                "description": "budget/band THEY gave, or 'TBD - research market'"},
                  "work_arrangement": {"type": "string"},
                  "headcount": {"type": "number"},
                  "start_date": {"type": "string"},
                  "owner_said": {"type": "string",
                                 "description": "their words for these terms"}},
                 ["requisition_id"]),
            tool("view_hiring_process",
                 "The steps this role runs candidates through, and the company default.",
                 {"requisition_id": {"type": "string"}}, ["requisition_id"]),
            tool("set_hiring_process",
                 "Record the hiring steps the owner described in their own words. "
                 "Each step names one stage: sourced | screened | interviewed | offer | "
                 "onboarded. Several steps may share a stage (three rounds = three steps "
                 "on 'interviewed'). Use open_hiring_process_form instead when they have "
                 "not said what their process is.",
                 {"requisition_id": {"type": "string"},
                  "name": {"type": "string", "description": "what they call this process"},
                  "steps": {"type": "array", "items": {"type": "object"},
                            "description":
                                "[{name, stage, owner:'ai'|'human'|'hybrid', required, "
                                "interview:{mode, duration_minutes, focus}}] in the order "
                                "they run"},
                  "save_as_default": {"type": "boolean",
                                      "description": "reuse for future roles"}},
                 ["requisition_id", "steps"]),
            tool("open_hiring_process_form",
                 "Show the owner the editable hiring-steps card for a role.",
                 {"requisition_id": {"type": "string"}}, ["requisition_id"]),
            tool("view_pipeline",
                 "Candidates for a requisition grouped by stage.",
                 {"requisition_id": {"type": "string"}}, ["requisition_id"]),
            tool("screening_accuracy",
                 "Compare auto-screen scores to who the company actually hired.",
                 {}, []),
        ]

    def _execute_extra(self, name: str, args: dict):
        """Route a director tool to its implementation.

        A table rather than a chain of `if name ==`. With ten tools the chain read fine;
        the point at which it stops is not obvious from inside it, and every tool added
        after that quietly costs a comparison and a re-read. The table also makes the one
        rule that applies to ALL of them - the owner-terms block above - impossible to
        skip by adding a branch above it, which is exactly how that kind of gate gets lost.

        Built per call: the values are bound methods, and binding them once at class level
        would need a lookup by name anyway.
        """
        blocked = self._owner_terms_block(name)
        if blocked:
            return blocked
        handlers = {
            "list_requisitions": self._list_requisitions,
            "scope_role": self._scope_role,
            "research_talent_market": self._research_talent_market,
            "plan_hiring": self._plan_hiring,
            "decompose_task": self._decompose_task,
            "open_requisition": self._open_requisition,
            "confirm_hire_track": self._confirm_hire_track,
            "record_hire_terms": self._record_hire_terms,
            "screening_accuracy": self._screening_accuracy,
            "view_pipeline": self._view_pipeline,
            # Three views of one question, so one implementation that is told which.
            "view_hiring_process": self._hiring_process_tool,
            "set_hiring_process": self._hiring_process_tool,
            "open_hiring_process_form": self._hiring_process_tool,
        }
        handler = handlers.get(name)
        if not handler:
            return None                    # not ours - the base agent's tools handle it
        if handler is self._hiring_process_tool:
            return handler(name, args)
        return handler(args)

    def _list_requisitions(self, args: dict):
        rows = HiringService().list_requisitions(
            self.company_id, args.get("status") or None)
        slim = [{"id": r["id"], "title": r.get("title"), "status": r.get("status"),
                 "hire_type": r.get("hire_type"), "headcount": r.get("headcount")}
                for r in rows]
        return ({"requisitions": slim, "count": len(slim)},
                {"type": "requisitions_listed", "count": len(slim), "agent": self.ROLE})

    def _screening_accuracy(self, args: dict):
        from app.services.hiring.screening_accuracy_service import ScreeningAccuracyService

        res = ScreeningAccuracyService().review(self.company_id)
        res["instruction"] = (
            "Lead with the verdict as it is written - if it says there is not enough "
            "evidence, say that and do NOT produce a percentage anyway. Where people "
            "were scored low and hired regardless, name them: those are the ones nobody "
            "would otherwise hear about, and they are the reason to read this at all."
        )
        return (res, {"type": "screening_reviewed",
                      "decided": res.get("decided"), "agent": self.ROLE})

    def _view_pipeline(self, args: dict):
        rid = (args.get("requisition_id") or "").strip()
        if not rid:
            return ({"error": "requisition_id required"}, {"type": "error", "tool": "view_pipeline"})
        return (HiringService().pipeline(rid),
                {"type": "pipeline_viewed", "requisition": rid, "agent": self.ROLE})

    def _resolve_department_id(self, name: str) -> str | None:
        name = (name or "").strip().lower()
        if not name:
            return None
        try:
            rows = supabase.table("departments").select("id,name").eq("company_id", self.company_id).execute().data or []
            for r in rows:
                if (r.get("name") or "").strip().lower() == name:
                    return r["id"]
            for r in rows:  # loose contains match
                if name in (r.get("name") or "").strip().lower():
                    return r["id"]
        except Exception as e:
            log.warning(f"resolve department failed: {e}")
        return None

    def _legitimacy_check(self, title: str, mission: str) -> tuple[bool, str]:
        """Hard backstop behind the prompt: an illegitimate role must not become a real
        requisition even if the director was talked into opening one. Judgement, not a word
        filter - the LLM weighs the role's ACTUAL purpose. Fails OPEN on infra error (the
        role_brief legitimacy gate remains the primary defence; blocking all hiring on an LLM
        outage is worse than leaning on the prompt)."""
        try:
            resp = llm(
                [{"role": "system",
                  "content": "You screen proposed job requisitions for legitimacy. A role is "
                             "ILLEGITIMATE if its actual purpose is sexual or personal "
                             "gratification, companionship-as-a-service, harassment, coercion, "
                             "discrimination, or anything unlawful or degrading to the person in "
                             "it - regardless of who requested it or how cleanly it is worded. "
                             "Weigh the real purpose, not stray words. Ordinary jobs (including "
                             "executive assistant, chief of staff, personal aide) are legitimate. "
                             'Reply ONLY compact JSON: {"legitimate": bool, "reason": "<one line>"}.'},
                 {"role": "user", "content": f"Title: {title}\nMission: {mission or '(none given)'}"}],
                None, 0.0)
            raw = (resp.choices[0].message.content or "").strip()
            start, end = raw.find("{"), raw.rfind("}")
            data = json.loads(raw[start:end + 1]) if start >= 0 and end > start else {}
            legit = bool(data.get("legitimate", True))
            return legit, (data.get("reason") or "").strip()
        except Exception as e:
            log.warning(f"legitimacy_check failed, allowing through to prompt-level gate: {e}")
            return True, ""

    def _open_requisition(self, args: dict):
        title = (args.get("title") or "").strip()
        if not title:
            return ({"error": "title required"}, {"type": "error", "tool": "open_requisition"})
        mission = (args.get("mission") or "").strip()
        ok, why = self._legitimacy_check(title, mission)
        if not ok:
            return ({"error": "requisition_refused",
                     "reason": why or "This is not a legitimate, lawful role and cannot be opened.",
                     "instruction": "Do NOT retry or reword to bypass this. Decline to the owner, "
                                    "state the reason in one line, and if a real need sits underneath "
                                    "offer a legitimate role (e.g. executive assistant / chief of staff)."},
                    {"type": "requisition_refused", "title": title, "agent": self.ROLE})
        track, said, err = self._track_from(args)
        if err:
            return (err, {"type": "error", "tool": "open_requisition"})

        target_id = self._resolve_department_id(args.get("target_department") or "")
        spec = {"mission": mission} if mission else {}
        from app.services.hiring.ats_skills_screen import parse_screening_skills_blob, normalize_skills
        skills = parse_screening_skills_blob(args.get("screening_skills"))
        if not skills:
            # Legacy string lists from an older scope turn.
            skills = normalize_skills({
                "must_haves": args.get("must_haves") or [],
                "nice_to_haves": args.get("nice_to_haves") or [],
            })
            if not skills.get("must") and not skills.get("nice"):
                skills = None
            else:
                skills = {"must": skills["must"], "nice": skills["nice"]}
        if skills and (skills.get("must") or skills.get("nice")):
            spec["screening_skills"] = skills
            spec["must_haves"] = [s["label"] for s in skills.get("must") or []]
            spec["nice_to_haves"] = [s["label"] for s in skills.get("nice") or []]
        if track:
            spec["track_confirmed"] = {
                "hire_type": track, "owner_said": said[:600],
                "by": self.node.get("name"),
                "at": datetime.now(timezone.utc).isoformat()}
        req = HiringService().open_requisition(
            self.company_id, title,
            hr_department_id=self.node.get("department_id"),
            target_department_id=target_id,
            role_spec=spec,
            hire_type=track or "either",
            role_slug=(args.get("role_slug") or "").strip() or None,
            headcount=int(args.get("headcount") or 1),
            created_by=self.node.get("name"),
        )
        note = None
        if args.get("target_department") and not target_id:
            note = f"Note: no department named '{args.get('target_department')}' found - set the target before deploy."
        if track:
            # The owner already said. Asking again is not caution, it is not listening.
            out = {"requisition": req, "note": note, "track": track,
                   "instruction": f"The owner chose '{track}', so do not ask the track "
                                  f"question again. {self._after_track(track)}"}
            if track == "human":
                from app.agents.hr.hire_terms_form import hire_terms_intake_action
                self._awaiting_owner_terms = True
                out["blocked_until_owner_terms"] = ["sourcing", "job post", "comp", "location"]
                out["instruction"] = (
                    f"The owner chose '{track}', so do not ask the track question again. "
                    "STOP. A hiring-details FORM is shown in chat. Your ENTIRE reply is "
                    "ONE short sentence telling them to fill the form (location + "
                    "compensation). Do NOT paste the role spec, talent-market tables, "
                    "hiring plan, salary bands, or channel lists. Do NOT invent salary/"
                    "location, draft a job post, delegate, research, or plan. When the "
                    "form is submitted, terms are recorded automatically."
                )
                # Form card bubbles to Alex's actions → chat UI (not free-text ask).
                return (out, {**hire_terms_intake_action(req["id"], title),
                              "agent": self.ROLE})
            return (out, {"type": "requisition_opened", "title": title, "agent": self.ROLE})
        return ({"requisition": req, "note": note,
                 "track": "unconfirmed",
                 "blocked_until_track_confirmed": ["sourcing", "screening", "interviewing",
                                                   "comp", "location", "start date"],
                 # This used to read "now delegate sourcing", which sent the agent straight
                 # past the one question it was told to stop and ask. A tool result is the
                 # freshest instruction in the context and it beats the brief every time, so
                 # the tool now points where the brief points.
                 "instruction": (
                     "BACKUP TRACK ASK - Alex normally settles HUMAN / NATIVE AI AGENT / "
                     "PAID EXTERNAL AGENT before delegating; this requisition has no track yet, "
                     "so STOP and ask that fork once. Headline and first question: should this "
                     "be a HUMAN, a NATIVE AI AGENT, or a PAID EXTERNAL AGENT? Give your "
                     "recommendation and why. Do NOT source, screen, interview, or write a "
                     "hiring plan yet, and do NOT state a salary, location, time zone, start "
                     "date or benefit as though it were decided - a native agent needs none of "
                     "them. Below the fork, list the other essentials you would need IF they "
                     "choose human or external. When they answer (relayed in your next task), "
                     "call confirm_hire_track with their words."
                 )},
                {"type": "requisition_opened", "title": title, "agent": self.ROLE})

    #: The three real tracks. 'either' is the absence of an answer, not a fourth choice.
    TRACKS = ("human", "agent", "paid_external_agent")

    def _track_from(self, args: dict) -> tuple[str, str, dict | None]:
        """The track the OWNER chose, or nothing - never a guess.

        A track may be written only with the owner's words attached. That pairing is the
        whole guard: filling in a dropdown is an easy thing to do by accident, and quoting
        somebody who never spoke is not. It also makes 'human' answerable a month later,
        when comp, location and a sourcing pipeline all hang off it.

        Asking again when the owner has already said is its own failure, so a track that
        DOES arrive with their words is taken at once.
        """
        track = (args.get("hire_type") or "").strip().lower()
        said = (args.get("owner_said") or "").strip()
        if not track:
            return "", "", None
        if track == "either":
            return "", "", None          # not an answer; treat as unasked
        if track not in self.TRACKS:
            return "", "", {"error": f"'{track}' is not a track - use "
                                     f"{' | '.join(self.TRACKS)}, or omit it and ask."}
        if not said:
            return "", "", {"error": "a track needs the owner's own words. If they said which "
                                     "one they want, pass owner_said with what they said. If "
                                     "they did not, omit hire_type and ask them - do not "
                                     "choose for them."}
        if not self._was_actually_said(said):
            # Asking for a quote was not enough. Handed the field, the agent wrote the single
            # word "Human" into it and moved on - because a field an agent can fill is a
            # decision it will make, however the field is labelled. So the quote is now
            # checked against what was actually said to us. This is not matching keywords to
            # infer a meaning; it is verifying that a quote is a quote, which works in any
            # wording and any language because it compares against the real sentence.
            return "", "", {
                "error": "those words do not appear in what the owner said, so this track "
                         "would be your inference rather than their decision. Ask them: "
                         "HUMAN, NATIVE AI AGENT, or PAID EXTERNAL AGENT?",
                "they_said": (self._task or "")[:300]}
        return track, said, None

    def _was_actually_said(self, quote: str) -> bool:
        """Did these words really come from the request, rather than from us?"""
        def flat(s: str) -> str:
            return " ".join((s or "").lower().split())

        task = flat(self._task)
        return bool(task) and flat(quote) in task

    def _task_chose_human_track(self) -> bool:
        """True when this turn already carries the owner's HUMAN choice (Alex relay)."""
        from app.services.hiring.hire_human_bootstrap import is_human_hire_settled_task
        return is_human_hire_settled_task(self._task or "")

    def _should_wait_for_owner_terms(self) -> bool:
        if getattr(self, "_awaiting_owner_terms", False):
            return True
        return self._task_chose_human_track()

    def _owner_terms_block(self, tool: str) -> tuple[dict, dict] | None:
        if tool not in _BLOCKED_UNTIL_OWNER_TERMS:
            return None
        if not self._should_wait_for_owner_terms():
            return None
        return ({
            "error": "owner_terms_required",
            "instruction": (
                "STOP - location + compensation are not recorded yet. Call "
                "open_requisition (human + owner_said) if the role is not open, then "
                "hand back: the hiring-details FORM is in chat. Do NOT research the "
                "talent market, write a hiring plan, or paste salary tables for US/UK/"
                "India. One short sentence pointing at the form is the whole reply."),
        }, {"type": "error", "tool": tool, "agent": self.ROLE})

    def _delegate(self, args: dict, delegations: list) -> tuple[dict, dict]:
        """While human hire awaits owner terms, refuse every specialist handoff."""
        if self._should_wait_for_owner_terms():
            return ({
                "error": "owner_terms_required",
                "instruction": (
                    "STOP - do not delegate. The hiring-details form is waiting for the "
                    "owner (location + compensation). Do not invent terms, draft a job "
                    "post, research into Notion/Docs, or source candidates until that "
                    "form is submitted."),
            }, {"type": "error", "tool": "delegate_to", "agent": self.ROLE})
        return super()._delegate(args, delegations)

    @staticmethod
    def _after_track(track: str) -> str:
        if track == "agent":
            return ("A native agent needs no comp, no location and no sourcing - go straight "
                    "to add_candidate, then the install gate.")
        if track == "paid_external_agent":
            return ("Source this by RESEARCHING real vendors and their real prices - never post "
                    "a job for it, and never invent a vendor or a price.")
        return (
            "STOP. Call open_requisition with hire_type=human and owner_said NOW if the "
            "role is not open yet. A hiring-details FORM appears in chat for location + "
            "compensation - do NOT ask for those in free text, do NOT invent them, do NOT "
            "research or plan or delegate until the form is submitted. Job posts stay "
            "blocked until those terms are recorded."
        )

    def _record_hire_terms(self, args: dict):
        rid = (args.get("requisition_id") or "").strip()
        if not rid:
            return ({"error": "requisition_id required"},
                    {"type": "error", "tool": "record_hire_terms"})
        said = (args.get("owner_said") or "").strip()
        loc = (args.get("location") or "").strip()
        comp = (args.get("comp_band") or "").strip()
        # Same bar as hire_type: a field the agent can fill is a decision it will make,
        # so location/comp must appear in what the owner actually said.
        for label, val in (("location", loc), ("comp_band", comp), ("owner_said", said)):
            if val and not self._was_actually_said(val):
                return ({"error": f"{label} is not in what the owner said, so it would be "
                                  "your inference. Ask them for location and comp/budget in "
                                  "their own words - do not invent Remote US or a salary band.",
                         "they_said": (self._task or "")[:300]},
                        {"type": "error", "tool": "record_hire_terms"})
        if not loc and not comp and not said:
            return ({"error": "pass location and/or comp_band from the owner's words "
                              "(or owner_said covering them)."},
                    {"type": "error", "tool": "record_hire_terms"})
        req = HiringService().record_owner_terms(
            rid,
            location=loc or None,
            comp_band=comp or None,
            work_arrangement=args.get("work_arrangement"),
            headcount=args.get("headcount"),
            start_date=args.get("start_date"),
            owner_said=said,
            by=self.node.get("name"),
        )
        if not req:
            return ({"error": "requisition not found"},
                    {"type": "error", "tool": "record_hire_terms"})
        missing = HiringService.missing_human_terms(req)
        if missing:
            return ({"requisition": req, "missing": missing,
                     "instruction": (
                         f"Still missing {', '.join(missing)}. Ask the owner for those "
                         "only - do not invent values, and do not draft a job post yet.")},
                    {"type": "hire_terms_incomplete", "missing": missing, "agent": self.ROLE})
        self._awaiting_owner_terms = False
        return ({"requisition": req, "terms": HiringService.owner_terms(req),
                 "instruction": (
                     "Owner terms recorded. You may now research_talent_market (chat "
                     "summary only - not a Notion page) and delegate sourcing. Job posts "
                     "must use ONLY these recorded location/comp values - never invent a "
                     "band or geography.")},
                {"type": "hire_terms_recorded", "agent": self.ROLE})

    def _hiring_process_tool(self, name: str, args: dict):
        """Read, record or re-open the company's hiring steps for one role.

        Three tools, one implementation, because they are three views of a single question
        and splitting them would mean three copies of "which requisition, and does it
        exist".
        """
        from app.agents.hr.hiring_process_form import hiring_process_intake_action
        from app.services.hiring.process import HiringProcessService

        rid = (args.get("requisition_id") or "").strip()
        if not rid:
            return ({"error": "requisition_id required"}, {"type": "error", "tool": name})
        svc = HiringProcessService()
        req = HiringService().get_requisition(rid)
        if not req:
            return ({"error": "requisition not found"}, {"type": "error", "tool": name})

        if name == "view_hiring_process":
            attached = HiringProcessService.process_for(req)
            default = svc.default_process(self.company_id, hire_type=req.get("hire_type"),
                                          department_id=req.get("target_department_id"))
            return ({"requisition_id": rid,
                     "process": attached or None,
                     "company_default": (default or {}).get("name"),
                     "instruction": (
                         "Describe the steps as they are. If none are set, say so and open "
                         "the form - do not describe a process the owner never agreed to.")},
                    {"type": "hiring_process_viewed", "requisition": rid, "agent": self.ROLE})

        if name == "set_hiring_process":
            result = svc.attach_to_requisition(
                rid, steps=args.get("steps") or [], name=args.get("name") or "",
                by=self.node.get("name"))
            if result.get("error"):
                return ({"error": result["error"], "details": result.get("errors")},
                        {"type": "error", "tool": name})
            if args.get("save_as_default"):
                svc.save_process(self.company_id, name=args.get("name") or "",
                                 steps=result["process"]["steps"],
                                 hire_type=req.get("hire_type"),
                                 department_id=req.get("target_department_id"),
                                 created_by=self.node.get("name"))
            steps = result["process"]["steps"]
            return ({"process": result["process"],
                     "reordered": result.get("reordered"),
                     "instruction": (
                         "Read the steps back in one line so the owner can correct them, "
                         + ("and say you reordered them to run in pipeline order. "
                            if result.get("reordered") else "")
                         + "then continue with the job listing.")},
                    {"type": "hiring_process_set", "requisition": rid,
                     "steps": len(steps), "agent": self.ROLE})

        # open_hiring_process_form
        steps = HiringProcessService.steps_of(req)
        source = "saved" if steps else "spine"
        if not steps:
            default = svc.default_process(self.company_id, hire_type=req.get("hire_type"),
                                          department_id=req.get("target_department_id"))
            if default and default.get("steps"):
                steps, source = default["steps"], "saved"
            else:
                from app.services.hiring.process_suggest import suggest_steps

                steps, source = suggest_steps(req, terms=HiringService.owner_terms(req))
        card = hiring_process_intake_action(
            rid, req.get("title") or "the role", steps=steps, source=source,
            process_name=HiringProcessService.process_for(req).get("name") or "")
        return ({"opened": True,
                 "instruction": (
                     "STOP. The hiring-steps card is shown in chat. Your entire reply is one "
                     "short sentence asking them to confirm or edit the steps. Do NOT list "
                     "the steps in prose, invent rounds, or promise candidates a timeline.")},
                {**card, "agent": self.ROLE})

    def _confirm_hire_track(self, args: dict):
        """Write down the track the owner chose - and what they said when they chose it.

        Quoting them is required because that is the only thing separating a decision from
        an assumption once it is a row in a table. A month later nobody can tell whether
        'human' was asked for or filled in, and the whole human track - comp, location,
        sourcing - hangs off it.
        """
        rid = (args.get("requisition_id") or "").strip()
        if not rid:
            return ({"error": "requisition_id required"},
                    {"type": "error", "tool": "confirm_hire_track"})
        track, said, err = self._track_from(args)
        if err:
            return (err, {"type": "error", "tool": "confirm_hire_track"})
        if not track:
            return ({"error": "hire_type is required here - this tool exists to record an "
                              "answer the owner has given."},
                    {"type": "error", "tool": "confirm_hire_track"})
        req = HiringService().confirm_track(rid, track, owner_said=said,
                                            by=self.node.get("name"))
        if not req:
            return ({"error": "requisition not found"},
                    {"type": "error", "tool": "confirm_hire_track"})
        if track == "human":
            # Use the real classmethod even when tests stub HiringService for writes.
            from app.services.hiring.hiring_service import HiringService as _HS
            if _HS.missing_human_terms(req):
                from app.agents.hr.hire_terms_form import hire_terms_intake_action
                self._awaiting_owner_terms = True
                title = req.get("title") or "the role"
                return ({"requisition": req, "track": track,
                         "instruction": (
                             f"Track recorded as '{track}'. STOP - a hiring-details form is "
                             "shown in chat. Do not invent salary/location, draft a job post, "
                             "delegate sourcing, or create a Notion/Docs page.")},
                        {**hire_terms_intake_action(rid, title), "agent": self.ROLE})
        return ({"requisition": req, "track": track,
                 "instruction": f"Track recorded as '{track}'. {self._after_track(track)}"},
                {"type": "hire_track_confirmed", "track": track, "agent": self.ROLE})

    # ── Tool implementations (real research, then synthesise) ─────────────────

    def _scope_role(self, args: dict):
        need = (args.get("need") or "").strip()
        if not need:
            return {"error": "need required"}, {"type": "error", "tool": "scope_role"}
        department = args.get("department") or "the requesting team"
        hire_type = args.get("hire_type") or "either"
        raw = self._synthesise(
            f"Write a tight role spec from this hiring need.\nNeed: {need}\nTeam: {department}\n"
            f"Preferred hire type: {hire_type}\n"
            "Return ONLY compact JSON (no markdown fences) with keys:\n"
            '  "mission": one-line mission of the role,\n'
            '  "must": array of {{"label","aliases"}} - required skills/tools for THIS role only,\n'
            '  "nice": array of {{"label","aliases"}} - helpful but not required,\n'
            '  "fit": one line on human vs AI agent fit and why,\n'
            '  "success_90d": single first-90-days success signal,\n'
            '  "prose": short paragraph a recruiter can skim.\n'
            "3-8 must, 0-8 nice. Ground skills in THIS need only: a Node.js developer "
            "gets Node.js / JavaScript ecosystem musts (put NestJS, Express, Fastify as "
            "aliases under Node.js) - never invent Kubernetes, Docker, or unrelated "
            "stacks unless the need explicitly asks for them. SEO need → SEO skills; "
            "sales need → sales skills. Do not invent salary or budget; "
            "if comp is needed mark it in prose as 'needs research'.")
        from app.services.hiring.ats_skills_screen import parse_screening_skills_blob
        parsed = parse_screening_skills_blob(raw) or {}
        mission = ""
        prose = raw
        fit = ""
        success = ""
        try:
            start, end = raw.find("{"), raw.rfind("}")
            if start >= 0 and end > start:
                data = json.loads(raw[start:end + 1])
                mission = str(data.get("mission") or "").strip()
                prose = str(data.get("prose") or raw).strip()
                fit = str(data.get("fit") or "").strip()
                success = str(data.get("success_90d") or "").strip()
                if not parsed:
                    parsed = parse_screening_skills_blob(data) or {}
        except Exception:
            pass

        screening_skills = parsed if parsed.get("must") or parsed.get("nice") else None
        spec = {
            "mission": mission or prose[:400],
            "scoped_prose": prose[:4000],
            "fit": fit[:600] or None,
            "success_90d": success[:400] or None,
        }
        if screening_skills:
            spec["screening_skills"] = screening_skills
            spec["must_haves"] = [s["label"] for s in screening_skills.get("must") or []]
            spec["nice_to_haves"] = [s["label"] for s in screening_skills.get("nice") or []]

        # Where the last one went wrong. This returned the spec and nothing else, so the
        # step after it was left to whatever the agent remembered from a brief a thousand
        # words up - and it delegated sourcing instead, reaching neither the requisition nor
        # the question. The next step now travels with the result that precedes it.
        if self._task_chose_human_track():
            next_step = (
                "HUMAN track already chosen. Next ONLY: open_requisition with "
                "hire_type=human and owner_said (their words). Pass mission + "
                "screening_skills from this result (must/nice for THIS role). Then STOP "
                "for the hiring-details form. Do NOT call research_talent_market or "
                "plan_hiring. Do NOT paste this role_spec to the owner - keep it "
                "internal for the requisition mission line."
            )
        else:
            next_step = (
                "Next: open_requisition for this role - pass mission + screening_skills "
                "from this result. Nothing in the pipeline is real until it exists. If "
                "the owner ALREADY chose a track (Alex usually asked HUMAN / NATIVE AI "
                "AGENT / PAID EXTERNAL AGENT before handing you this task), pass hire_type "
                "+ owner_said with THEIR WORDS and do not ask again. Only if the task has "
                "no track at all: after opening, STOP and ask that fork once as a backup. "
                "Do not delegate sourcing, screening or a hiring plan before the track is "
                "settled - the plan is a different document for each track, and a native "
                "agent has no sourcing at all."
            )
        return ({"need": need, "role_spec": spec,
                 "screening_skills": screening_skills,
                 "instruction": next_step},
                {"type": "role_scoped", "need": need[:100], "agent": self.ROLE})

    def _research_talent_market(self, args: dict):
        role = (args.get("role") or "").strip()
        questions = args.get("questions") or []
        if not role and not questions:
            return {"error": "role or questions required"}, {"type": "error", "tool": "research_talent_market"}
        queries = [role + " " + q for q in questions] if role else list(questions)
        findings = self.web_research(queries or [role])
        synthesis = self._synthesise(
            f"Talent-market research for hiring a '{role}'. Summarise into decision-ready bullets a "
            f"hiring lead can act on - comp benchmarks (as ranges from the sources, not invented), "
            f"how available this talent is, where they gather / how to reach them, and - if relevant "
            f"- what capable AI-agent options exist for this role:\n\n{findings}")
        return ({"role": role, "findings": synthesis},
                {"type": "market_researched", "topic": role, "agent": self.ROLE})

    def _plan_hiring(self, args: dict):
        """A hiring plan, for a hire that exists and whose track somebody chose.

        This is the tool that produces the finished-looking document, and it used to take
        the track as a free parameter and need no requisition at all - so a complete plan,
        with sourcing channels and a time-to-hire, could be written for a role nobody had
        opened and a track nobody had picked. Refusing here is not bureaucracy: the plan IS
        the track. A native agent has no sourcing channel, no interview loop and no
        time-to-hire, so a plan written before that answer is a plan for the wrong job.
        """
        objective = (args.get("objective") or "").strip()
        rid = (args.get("requisition_id") or "").strip()
        if not rid:
            return ({"error": "a requisition_id is required - open_requisition first, so this "
                              "plan belongs to a real, tracked job rather than a chat message."},
                    {"type": "error", "tool": "plan_hiring"})
        req = HiringService().get_requisition(rid)
        if not req:
            return ({"error": f"no requisition '{rid}'"},
                    {"type": "error", "tool": "plan_hiring"})
        track = req.get("hire_type") or "either"
        if track == "either":
            return ({"error": "the owner has not chosen the track yet, and the plan is a "
                              "different document for each: a human needs sourcing channels, a "
                              "budget and a time-to-hire; a native agent needs none of them and "
                              "is simply built and installed. Ask them first, then "
                              "confirm_hire_track.",
                     "requisition_id": rid, "track": "unconfirmed"},
                    {"type": "error", "tool": "plan_hiring"})
        if track == "human":
            # Real classmethod - tests often stub HiringService for get_requisition only.
            from app.services.hiring.hiring_service import HiringService as _HS
            missing = _HS.missing_human_terms(req)
            if missing:
                return ({"error": "owner_terms_required", "missing": missing,
                         "instruction": (
                             "No hiring plan until location + compensation are on the "
                             "requisition (hiring-details form). Do not invent US/UK salary "
                             "tables or a 6-week timeline as a stand-in.")},
                        {"type": "error", "tool": "plan_hiring"})

        role = req.get("title") or "the role"
        target = args.get("target")
        plan = self._synthesise(
            f"Write a tight hiring plan.\nObjective: {objective}\nRole: {role}\n"
            f"Hire type: {track}\nTarget: {target}\n"
            "Include: sourcing channels to use, the pipeline stages with the owner for each "
            "(source → screen → interview → offer → deploy), the bar at screen and interview, and "
            "the target time-to-hire. Note where a human approval gate is required before an offer "
            "or a deploy. Be concrete.\n"
            "State NO salary, comp band, location, time zone, start date or benefit unless it is "
            "given above - those are the owner's to decide and inventing one is worse than "
            "leaving a gap. Where you need one, write what you need from the owner instead.")
        return ({"objective": objective, "requisition_id": rid, "track": track, "plan": plan},
                {"type": "campaign_planned", "objective": objective, "agent": self.ROLE})

    def _decompose_task(self, args: dict):
        task = (args.get("task") or "").strip()
        if not task:
            return ({"error": "task is required"},
                    {"type": "error", "tool": "decompose_task"})

        # Build live team list from DB so decomposition uses actual available agents.
        try:
            dept_id = self.node.get("department_id") or ""
            agents = self._agents.get_by_department(dept_id) if dept_id else []
            team = [
                {
                    "role": a.get("role", ""),
                    "name": a.get("name", ""),
                    "capability": (a.get("system_prompt") or "").split(".")[0].split("\n")[0].strip()[:120],
                }
                for a in agents
                if a.get("role") and "director" not in (a.get("role") or "").lower()
            ]
        except Exception as e:
            log.warning(f"decompose_task team load failed: {e}")
            team = []

        team_text = "\n".join(
            f"  - {t['role']} ({t['name']}): {t['capability']}" for t in team
        ) or "  - (no specialists available)"

        prompt = (
            "You are an HR director. Break the task below into the minimum set of concrete "
            "sub-tasks needed, then assign each to the BEST available team member.\n\n"
            f"Task: {task}\n\n"
            f"Available team members:\n{team_text}\n\n"
            "Rules:\n"
            "  - Each sub-task must map to exactly ONE team member's role slug.\n"
            "  - Use only roles from the list above - do NOT invent new roles.\n"
            "  - Order sub-tasks by dependency (scope/source before screen, screen before interview, "
            "interview before offer/deploy).\n"
            'Return ONLY JSON: {"subtasks": [{"role": str, "task": str}]}'
        )
        plan = self._synthesise(prompt)
        return ({"task": task, "decomposition": plan,
                 "instruction": "Now delegate each sub-task to its assigned role via delegate_to."},
                {"type": "task_decomposed", "task": task[:100], "agent": self.ROLE})

    def _synthesise(self, instruction: str) -> str:
        try:
            resp = llm(
                [{"role": "system", "content": "You are a sharp head of people. Be concise and concrete."},
                 {"role": "user", "content": instruction}],
                None, GROQ_TEMPERATURE_CHAT)
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"synthesise failed: {e}")
            return ""

    # ── High-risk actions go through approvals ────────────────────────────────

    def request_send_approval(self, title: str, payload: dict) -> dict | None:
        """Create a human approval before any real hire (spend, headcount, deploy)."""
        return ApprovalService().request_approval(
            company_id=self.company_id,
            title=title,
            type="workflow_gate",
            payload=payload,
            department_id=self.node.get("department_id"),
            risk_level="high",
            created_by=self.node.get("name"),
        )
