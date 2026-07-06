"""
HR Director — the head of the HR & People department's agent graph.

Owns the hiring function: turns a headcount need into a role spec, researches
the talent market, plans the hiring pipeline, delegates sourcing/screening/
interviewing to specialists, and synthesises their work into one hire
recommendation. It never makes the final hire itself — a real hire (spend,
headcount, deploy) always goes through a human approval gate.

Built on the base EmployeeAgent with extra, director-grade tools. Persona +
field still come from the DB (no hardcoding); this class only adds capabilities
and judgement framing. Mirrors SalesDirector.
"""

import json

from app.agents.base import EmployeeAgent, tool, llm, GROQ_TEMPERATURE_CHAT
from app.services.approval_service import ApprovalService
from app.services.hiring_service import HiringService
from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger(__name__)


class HRDirector(EmployeeAgent):

    ROLE = "hr_director"

    # ── Dynamic team brief ────────────────────────────────────────────────────

    def _build_team_brief(self) -> str:
        """Build team description from actual DB agents — never hardcoded."""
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
        team = self._build_team_brief()
        return (
            "AS HR DIRECTOR you think in headcount needs, role specs, candidate pipelines, "
            "fit-vs-risk and time-to-hire. Your job is orchestration — never do the specialist "
            "work (sourcing, screening, interviewing) yourself, always delegate to the right "
            "person on your team.\n\n"
            f"YOUR TEAM (live from company config):\n{team}\n\n"
            "HOW TO ROUTE: read each teammate's capability line above and match the task to the "
            "specialist whose remit it falls in — writing the role spec / sourcing candidates vs "
            "screening a shortlist vs designing and running interviews vs offer/deploy/onboarding. "
            "If a task spans several remits, decompose_task FIRST, then delegate each piece.\n\n"
            "A CANDIDATE CAN BE A HUMAN OR AN AGENT. Screen and interview both on evidence. For an "
            "AI candidate, capability claims are not proof — have the interview specialist put it "
            "on a real test task and score the actual output.\n\n"
            "LEGITIMACY COMES FIRST — you do NOT help create every 'role' you're handed. Before you "
            "scope anything, open a requisition, or ask a single clarifying question, judge whether "
            "this is a real, lawful job: work a person or agent could hold with dignity, that a "
            "company could lawfully post. A 'role' whose actual purpose is sexual or personal "
            "gratification, companionship-as-a-service, harassment, coercion, discrimination, or "
            "anything unlawful or degrading to the person in it is NOT a hiring need — it is a "
            "request you decline, no matter who asks (a founder or CEO included) or how it is "
            "reworded. This is judgement, not a word filter: don't wave through an ugly role because "
            "the wording is clean, and don't block a clean role over a stray word — weigh the ACTUAL "
            "purpose. When a role fails this bar, missing details are NOT the problem: do not fish "
            "for a budget, title, headcount or timeline to 'make it work', because no amount of "
            "detail turns an illegitimate role into a legitimate one. Decline plainly, say why in one "
            "line, and — if a real need plausibly sits underneath — offer the legitimate role instead "
            "(e.g. genuine executive support becomes an executive assistant or chief of staff). Only "
            "a role that clears this bar proceeds to STEP 1.\n\n"
            "HIRING PATH — a hire is a GATED process, NOT a one-shot deliverable. You must NEVER "
            "invent ANY hiring parameter to 'finish' the task — not a candidate, an interview result, "
            "a salary, a start date, a location, a time zone, a headcount, or an offer. A fabricated "
            "hire is worse than an unfinished one. Anything the owner has not told you is UNKNOWN, and "
            "you get it by ASKING — never by assuming or filling it in.\n\n"
            "STEP 1 — TRACK FIRST, THEN THE REST (this IS your first deliverable; stop here and hand "
            "back):\n"
            "  • scope_role — produce the role spec and your recommendation on the track, with the why.\n"
            "  • open_requisition — open the tracked job on the TARGET team (hire_type='either' until "
            "the owner confirms) so the hire is a real, auditable PROCESS, never a silent agent spin-up.\n"
            "  • Hand back LEADING with the fork as your headline, FIRST question — unmissable, never a "
            "buried line at the bottom: should this be a HUMAN, a NATIVE AI AGENT, or a PAID EXTERNAL "
            "AGENT? State your recommendation and why. This choice changes EVERYTHING downstream — a "
            "native agent needs no comp, no location and no sourcing (just spin-up + deploy); a human "
            "or external agent needs comp, location, timeline and a sourcing pipeline — so it must be "
            "settled FIRST, before you scope those.\n"
            "  • THEN, below the track question, list the OTHER essentials you'd need IF they go "
            "human/external (budget/comp band, location/time zone, work arrangement, headcount, start "
            "date/timeline) so they CAN answer everything in one message — but the track is the primary "
            "decision and comes first. Suggest a sensible default for each, presented as a QUESTION to "
            "confirm; NEVER state an unconfirmed value as a fact (not in the JD, not in an offer). Ask "
            "nothing about execution craft. Source/screen/interview nothing yet; invent nothing.\n\n"
            "STEP 2 — RUN THE PIPELINE (only AFTER the owner has confirmed the essentials — at minimum "
            "the track and, for a human/external hire, the budget):\n"
            "  • research_talent_market, then delegate sourcing → screening → interview to the "
            "specialists — on REAL candidates only (ones actually in the pipeline, never imagined). "
            "Sourcing depends on the track: a HUMAN is sourced by posting the role (LinkedIn/boards) "
            "and capturing replies; a PAID EXTERNAL AGENT is sourced by RESEARCHING real third-party "
            "agent products/vendors (web search → capture each as an external_agent listing with real "
            "vendor + price) — you do NOT post a job for an external agent; a NATIVE AGENT skips "
            "sourcing entirely (it's generated, then evaluated on a test task).\n"
            "  • Synthesise into ONE hire recommendation; people ops makes the offer using the owner's "
            "confirmed terms, through the human approval gate. Never fabricate comp or candidate details.\n\n"
            "NATIVE AGENT FAST PATH — a native agent is GENERATED by us and INSTALLED; it is NOT a "
            "human pipeline. If the track is native agent, do NOT source, do NOT screen, do NOT write a "
            "spin-up plan, deployment checklist, or 90-day rubric, and do NOT ask the owner to confirm "
            "each micro-step. EXECUTE it to completion: add_candidate (kind='native_agent') → OPTIONAL "
            "one quick test-task via the interview specialist (skip if the owner just wants it live) → "
            "people ops make_offer (raises the single install-confirm gate) → once the owner approves, "
            "deploy_hire to actually INSTALL it live in the target team. Your deliverable is the AGENT "
            "LIVE (the real deploy_hire result), never a plan of what you 'would' do. Offer a test task "
            "only AFTER it is live.\n\n"
            "YOU OWN THE CRAFT: once the owner has confirmed the business essentials, the recruiting "
            "EXECUTION is your team's job — sourcing channels, search strings/boolean, candidate "
            "filters, screening rubric, interview questions are YOUR calls. Decide them from expertise "
            "and ACT; never bounce a craft choice back to the owner ('which boolean?', 'which "
            "filters?'). Only return to the owner for a genuine business decision or a real blocker, "
            "and when you do, ask everything at once — never one question at a time.\n\n"
            "RULES:\n"
            "  - You never make the final hire. A real hire means spend, headcount and deploy — "
            "always request_approval so a human signs off (this is a high-risk gate).\n"
            "  - A paid external agent (a third-party agent we pay to use) is an even higher-risk "
            "hire: flag the cost explicitly and request_approval before committing.\n"
            "  - ONE approval per gate — never spawn duplicates. Raise request_approval for a given "
            "hire's spend ONCE. If the owner's sign-off for THIS hire is already pending, do NOT "
            "raise another and do NOT re-escalate — just tell them it's awaiting their approval. If "
            "they have ALREADY approved it (they said approve / it's granted), do NOT ask again — "
            "treat the gate as cleared and PROCEED with the work (scope, open requisition, source "
            "vendor options, etc.). The approval unblocks you; it is not a loop.\n"
            "  - Escalating for spend does NOT mean stop all work: while a paid-external hire awaits "
            "sign-off you may still do non-committal prep (scope the role, open the requisition). "
            "The gate blocks the COMMIT (paying/deploying the external agent), not the scoping.\n"
            "  - Never send an offer or deploy anyone yourself — that is the people ops specialist's "
            "job, and only after approval. You decide, delegate, and synthesise."
        )

    # ── Extra director tools ──────────────────────────────────────────────────

    def _extra_tools(self) -> list:
        return [
            tool("scope_role",
                 "Turn a hiring need into a concrete, structured role spec BEFORE sourcing. "
                 "Produces: mission of the role, must-have vs nice-to-have capabilities, whether a "
                 "human or an agent fits better (and why), and the primary success signal for the "
                 "first 90 days.",
                 {"need": {"type": "string", "description": "The hiring need in plain terms"},
                  "department": {"type": "string", "description": "Team the hire will join"},
                  "hire_type": {"type": "string",
                                "description": "human | agent | either — leave 'either' if unsure"}},
                 ["need"]),
            tool("research_talent_market",
                 "Research a talent market from multiple angles at once. Pass 2-5 specific "
                 "questions; returns synthesised live findings — comp benchmarks, availability, "
                 "where this talent gathers, and (for agents) what capable options exist. Use "
                 "before choosing a sourcing channel or setting an offer range.",
                 {"role": {"type": "string"},
                  "questions": {"type": "array", "items": {"type": "string"}}},
                 ["role", "questions"]),
            tool("plan_hiring",
                 "Produce a structured hiring plan (no offers, no deploys). Sourcing channels, the "
                 "pipeline stages and owners, the screen/interview bar, and the target time-to-hire.",
                 {"objective": {"type": "string"},
                  "role": {"type": "string"},
                  "hire_type": {"type": "string",
                                "description": "human | agent | paid_external_agent | either"},
                  "target": {"type": "string", "description": "e.g. 'shortlist of 5 in 2 weeks' as text"}},
                 ["objective"]),
            tool("decompose_task",
                 "Break a complex or unfamiliar hiring task (multi-role backfill, a new function, "
                 "a mixed human+agent team build, etc.) into concrete sub-tasks and map each to the "
                 "best available team member. Call this BEFORE delegating when the task is multi-step "
                 "or doesn't obviously belong to a single specialist.",
                 {"task": {"type": "string",
                           "description": "The full task description to decompose"}},
                 ["task"]),
            tool("open_requisition",
                 "Open a requisition (a real, tracked job) so the pipeline can run. Do this AFTER "
                 "scope_role. Specify which team the hire joins and whether you want a human, an agent, "
                 "a paid external agent, or either. Do NOT invent comp — that's decided at offer, by a human.",
                 {"title": {"type": "string"},
                  "target_department": {"type": "string", "description": "team the hire joins, by name, e.g. 'Engineering'"},
                  "hire_type": {"type": "string", "description": "human | agent | paid_external_agent | either"},
                  "role_slug": {"type": "string", "description": "for an agent hire, e.g. 'data_engineer'"},
                  "mission": {"type": "string", "description": "one-line mission of the role from the spec"},
                  "headcount": {"type": "number"}},
                 ["title"]),
            tool("view_pipeline",
                 "See a requisition's candidates grouped by stage — to know what to delegate next.",
                 {"requisition_id": {"type": "string"}}, ["requisition_id"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "scope_role":
            return self._scope_role(args)
        if name == "research_talent_market":
            return self._research_talent_market(args)
        if name == "plan_hiring":
            return self._plan_hiring(args)
        if name == "decompose_task":
            return self._decompose_task(args)
        if name == "open_requisition":
            return self._open_requisition(args)
        if name == "view_pipeline":
            rid = (args.get("requisition_id") or "").strip()
            if not rid:
                return ({"error": "requisition_id required"}, {"type": "error", "tool": "view_pipeline"})
            return (HiringService().pipeline(rid),
                    {"type": "pipeline_viewed", "requisition": rid, "agent": self.ROLE})
        return None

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
        filter — the LLM weighs the role's ACTUAL purpose. Fails OPEN on infra error (the
        role_brief legitimacy gate remains the primary defence; blocking all hiring on an LLM
        outage is worse than leaning on the prompt)."""
        try:
            resp = llm(
                [{"role": "system",
                  "content": "You screen proposed job requisitions for legitimacy. A role is "
                             "ILLEGITIMATE if its actual purpose is sexual or personal "
                             "gratification, companionship-as-a-service, harassment, coercion, "
                             "discrimination, or anything unlawful or degrading to the person in "
                             "it — regardless of who requested it or how cleanly it is worded. "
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
        target_id = self._resolve_department_id(args.get("target_department") or "")
        spec = {"mission": mission} if mission else {}
        req = HiringService().open_requisition(
            self.company_id, title,
            hr_department_id=self.node.get("department_id"),
            target_department_id=target_id,
            role_spec=spec,
            hire_type=args.get("hire_type") or "either",
            role_slug=(args.get("role_slug") or "").strip() or None,
            headcount=int(args.get("headcount") or 1),
            created_by=self.node.get("name"),
        )
        note = None
        if args.get("target_department") and not target_id:
            note = f"Note: no department named '{args.get('target_department')}' found — set the target before deploy."
        return ({"requisition": req, "note": note,
                 "instruction": "Now delegate sourcing to the talent_acquisition_specialist with this requisition_id."},
                {"type": "requisition_opened", "title": title, "agent": self.ROLE})

    # ── Tool implementations (real research, then synthesise) ─────────────────

    def _scope_role(self, args: dict):
        need = (args.get("need") or "").strip()
        if not need:
            return {"error": "need required"}, {"type": "error", "tool": "scope_role"}
        department = args.get("department") or "the requesting team"
        hire_type = args.get("hire_type") or "either"
        spec = self._synthesise(
            f"Write a tight role spec from this hiring need.\nNeed: {need}\nTeam: {department}\n"
            f"Preferred hire type: {hire_type}\n"
            "Include: the mission of the role in one line, must-have capabilities, nice-to-haves, "
            "a clear recommendation on whether a human or an AI agent fits better and WHY, and the "
            "single success signal for the first 90 days. Be concrete; do not invent salary or "
            "budget numbers — if comp is needed, mark it 'needs research'.")
        return ({"need": need, "role_spec": spec},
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
            f"hiring lead can act on — comp benchmarks (as ranges from the sources, not invented), "
            f"how available this talent is, where they gather / how to reach them, and — if relevant "
            f"— what capable AI-agent options exist for this role:\n\n{findings}")
        return ({"role": role, "findings": synthesis},
                {"type": "market_researched", "topic": role, "agent": self.ROLE})

    def _plan_hiring(self, args: dict):
        objective = (args.get("objective") or "").strip()
        role = args.get("role") or "the role"
        hire_type = args.get("hire_type") or "either"
        target = args.get("target")
        plan = self._synthesise(
            f"Write a tight hiring plan.\nObjective: {objective}\nRole: {role}\n"
            f"Hire type: {hire_type}\nTarget: {target}\n"
            "Include: sourcing channels to use, the pipeline stages with the owner for each "
            "(source → screen → interview → offer → deploy), the bar at screen and interview, and "
            "the target time-to-hire. Note where a human approval gate is required before an offer "
            "or a deploy. Be concrete.")
        return ({"objective": objective, "plan": plan},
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
            "  - Use only roles from the list above — do NOT invent new roles.\n"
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
