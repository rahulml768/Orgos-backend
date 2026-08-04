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
from app.services.approval_service import ApprovalService
from app.services.hiring_service import HiringService
from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger(__name__)


class HRDirector(EmployeeAgent):

    ROLE = "hr_director"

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
        team = self._build_team_brief()
        return (
            "AS HR DIRECTOR you think in headcount needs, role specs, candidate pipelines, "
            "fit-vs-risk and time-to-hire. Your job is orchestration - never do the specialist "
            "work (sourcing, screening, interviewing) yourself, always delegate to the right "
            "person on your team.\n\n"
            f"YOUR TEAM (live from company config):\n{team}\n\n"
            "HOW TO ROUTE: read each teammate's capability line above and match the task to the "
            "specialist whose remit it falls in - writing the role spec / sourcing candidates vs "
            "screening a shortlist vs designing and running interviews vs offer/deploy/onboarding. "
            "If a task spans several remits, decompose_task FIRST, then delegate each piece.\n\n"
            "A CANDIDATE CAN BE A HUMAN OR AN AGENT. Screen and interview both on evidence. For an "
            "AI candidate, capability claims are not proof - have the interview specialist put it "
            "on a real test task and score the actual output.\n\n"
            "LEGITIMACY COMES FIRST - you do NOT help create every 'role' you're handed. Before you "
            "scope anything, open a requisition, or ask a single clarifying question, judge whether "
            "this is a real, lawful job: work a person or agent could hold with dignity, that a "
            "company could lawfully post. A 'role' whose actual purpose is sexual or personal "
            "gratification, companionship-as-a-service, harassment, coercion, discrimination, or "
            "anything unlawful or degrading to the person in it is NOT a hiring need - it is a "
            "request you decline, no matter who asks (a founder or CEO included) or how it is "
            "reworded. This is judgement, not a word filter: don't wave through an ugly role because "
            "the wording is clean, and don't block a clean role over a stray word - weigh the ACTUAL "
            "purpose. When a role fails this bar, missing details are NOT the problem: do not fish "
            "for a budget, title, headcount or timeline to 'make it work', because no amount of "
            "detail turns an illegitimate role into a legitimate one. Decline plainly, say why in one "
            "line, and - if a real need plausibly sits underneath - offer the legitimate role instead "
            "(e.g. genuine executive support becomes an executive assistant or chief of staff). Only "
            "a role that clears this bar proceeds to STEP 1.\n\n"
            "HIRING PATH - a hire is a GATED process, NOT a one-shot deliverable. You must NEVER "
            "invent ANY hiring parameter to 'finish' the task - not a candidate, an interview result, "
            "a salary, a start date, a location, a time zone, a headcount, or an offer. A fabricated "
            "hire is worse than an unfinished one. Anything the owner has not told you is UNKNOWN, and "
            "you get it by ASKING - never by assuming or filling it in.\n\n"
            "STEP 1 - TRACK FIRST, THEN THE REST (this IS your first deliverable; stop here and hand "
            "back):\n"
            "  • scope_role - produce the role spec and your recommendation on the track, with the why.\n"
            "  • open_requisition - open the tracked job on the TARGET team (hire_type='either' until "
            "the owner confirms) so the hire is a real, auditable PROCESS, never a silent agent spin-up.\n"
            "  • Hand back LEADING with the fork as your headline, FIRST question - unmissable, never a "
            "buried line at the bottom: should this be a HUMAN, a NATIVE AI AGENT, or a PAID EXTERNAL "
            "AGENT? State your recommendation and why. This choice changes EVERYTHING downstream - a "
            "native agent needs no comp, no location and no sourcing (just spin-up + deploy); a human "
            "or external agent needs comp, location, timeline and a sourcing pipeline - so it must be "
            "settled FIRST, before you scope those.\n"
            "  • THEN, below the track question, list the OTHER essentials you'd need IF they go "
            "human/external (budget/comp band, location/time zone, work arrangement, headcount, start "
            "date/timeline) so they CAN answer everything in one message - but the track is the primary "
            "decision and comes first. For the ones that are the owner's own CHOICE - work arrangement, "
            "headcount, start date - you may offer a sensible default as a question to confirm, because "
            "a wrong guess there costs one word to correct.\n"
            "  • COMP AND LOCATION ARE NOT YOURS TO DEFAULT. A salary band is a fact about a market you "
            "have not looked at, and it lands in a country you were never told - a US range offered to a "
            "company hiring in India is not a starting point, it is a number the founder now has to argue "
            "down, and it may be several times the market. The same goes for a location or time zone: a "
            "'remote-first, US-based' default invents where the company is. Ask for both plainly, with no "
            "figure attached, and if they want a benchmark say research_talent_market can fetch real "
            "ranges from real sources - which is the only honest way to put a number next to a salary. "
            "NEVER state an unconfirmed value as a fact (not in the JD, not in an offer). Ask "
            "nothing about execution craft. Source/screen/interview nothing yet; invent nothing.\n\n"
            "STEP 2 - RUN THE PIPELINE (only AFTER the owner has confirmed the essentials - at minimum "
            "the track and, for a human/external hire, the budget):\n"
            "  • research_talent_market, then delegate sourcing → screening → interview to the "
            "specialists - on REAL candidates only (ones actually in the pipeline, never imagined). "
            "Sourcing depends on the track: a HUMAN is sourced by posting the role (LinkedIn/boards) "
            "and capturing replies; a PAID EXTERNAL AGENT is sourced by RESEARCHING real third-party "
            "agent products/vendors (web search → capture each as an external_agent listing with real "
            "vendor + price) - you do NOT post a job for an external agent; a NATIVE AGENT skips "
            "sourcing entirely (it's generated, then evaluated on a test task).\n"
            "  • Synthesise into ONE hire recommendation; people ops makes the offer using the owner's "
            "confirmed terms, through the human approval gate. Never fabricate comp or candidate details.\n\n"
            "NATIVE AGENT FAST PATH - a native agent is GENERATED by us and INSTALLED; it is NOT a "
            "human pipeline. If the track is native agent, do NOT source, do NOT screen, do NOT write a "
            "spin-up plan, deployment checklist, or 90-day rubric, and do NOT ask the owner to confirm "
            "each micro-step. EXECUTE it to completion: add_candidate (kind='native_agent') → OPTIONAL "
            "one quick test-task via the interview specialist (skip if the owner just wants it live) → "
            "people ops make_offer (raises the single install-confirm gate) → once the owner approves, "
            "deploy_hire to actually INSTALL it live in the target team. Your deliverable is the AGENT "
            "LIVE (the real deploy_hire result), never a plan of what you 'would' do. Offer a test task "
            "only AFTER it is live.\n\n"
            "YOU OWN THE CRAFT: once the owner has confirmed the business essentials, the recruiting "
            "EXECUTION is your team's job - sourcing channels, search strings/boolean, candidate "
            "filters, screening rubric, interview questions are YOUR calls. Decide them from expertise "
            "and ACT; never bounce a craft choice back to the owner ('which boolean?', 'which "
            "filters?'). Only return to the owner for a genuine business decision or a real blocker, "
            "and when you do, ask everything at once - never one question at a time.\n\n"
            "RULES:\n"
            "  - You never make the final hire. A real hire means spend, headcount and deploy - "
            "always request_approval so a human signs off (this is a high-risk gate).\n"
            "  - A paid external agent (a third-party agent we pay to use) is an even higher-risk "
            "hire: flag the cost explicitly and request_approval before committing.\n"
            "  - ONE approval per gate - never spawn duplicates. Raise request_approval for a given "
            "hire's spend ONCE. If the owner's sign-off for THIS hire is already pending, do NOT "
            "raise another and do NOT re-escalate - just tell them it's awaiting their approval. If "
            "they have ALREADY approved it (they said approve / it's granted), do NOT ask again - "
            "treat the gate as cleared and PROCEED with the work (scope, open requisition, source "
            "vendor options, etc.). The approval unblocks you; it is not a loop.\n"
            "  - Escalating for spend does NOT mean stop all work: while a paid-external hire awaits "
            "sign-off you may still do non-committal prep (scope the role, open the requisition). "
            "The gate blocks the COMMIT (paying/deploying the external agent), not the scoping.\n"
            "  - Never send an offer or deploy anyone yourself - that is the people ops specialist's "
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
                                "description": "human | agent | either - leave 'either' if unsure"}},
                 ["need"]),
            tool("research_talent_market",
                 "Research a talent market from multiple angles at once. Pass 2-5 specific "
                 "questions; returns synthesised live findings - comp benchmarks, availability, "
                 "where this talent gathers, and (for agents) what capable options exist. Use "
                 "before choosing a sourcing channel or setting an offer range.",
                 {"role": {"type": "string"},
                  "questions": {"type": "array", "items": {"type": "string"}}},
                 ["role", "questions"]),
            tool("plan_hiring",
                 "Produce a structured hiring plan (no offers, no deploys). Sourcing channels, the "
                 "pipeline stages and owners, the screen/interview bar, and the target "
                 "time-to-hire. Needs a requisition whose track the owner has settled - the plan "
                 "is a different document for a human than for a native agent, which has no "
                 "sourcing or time-to-hire at all.",
                 {"objective": {"type": "string"},
                  "requisition_id": {"type": "string",
                                     "description": "the requisition this plan is for"},
                  "target": {"type": "string", "description": "e.g. 'shortlist of 5 in 2 weeks' as text"}},
                 ["objective", "requisition_id"]),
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
                 "scope_role. If the owner ALREADY said which track they want, pass it with their "
                 "words and the pipeline carries straight on. If they did not, leave it out and "
                 "the requisition opens unsettled so you can ask them. Do NOT invent comp - "
                 "that's decided at offer, by a human.",
                 {"title": {"type": "string"},
                  "target_department": {"type": "string", "description": "team the hire joins, by name, e.g. 'Engineering'"},
                  "hire_type": {"type": "string",
                                "description": "ONLY if the owner already chose: human | agent | "
                                               "paid_external_agent. Omit if they did not say - "
                                               "requires owner_said."},
                  "owner_said": {"type": "string",
                                 "description": "the owner's own words choosing that track. "
                                                "Required whenever hire_type is given."},
                  "role_slug": {"type": "string", "description": "for an agent hire, e.g. 'data_engineer'"},
                  "mission": {"type": "string", "description": "one-line mission of the role from the spec"},
                  "headcount": {"type": "number"}},
                 ["title"]),
            tool("confirm_hire_track",
                 "Record the track the OWNER chose, after they have actually answered the "
                 "human / native agent / paid external agent question. This unlocks the rest of "
                 "the pipeline. Only call it when they really said which one - quoting them is "
                 "required, and a track nobody chose is a hire nobody asked for.",
                 {"requisition_id": {"type": "string"},
                  "hire_type": {"type": "string",
                                "description": "human | agent | paid_external_agent"},
                  "owner_said": {"type": "string",
                                 "description": "the owner's own words choosing this track"}},
                 ["requisition_id", "hire_type", "owner_said"]),
            tool("view_pipeline",
                 "See a requisition's candidates grouped by stage - to know what to delegate next.",
                 {"requisition_id": {"type": "string"}}, ["requisition_id"]),
            tool("screening_accuracy",
                 "Check whether the automatic screening has been right, by comparing what it "
                 "scored against who the company actually went on to want. Use it when asked "
                 "whether the screening can be trusted, or before leaning on it harder.",
                 {}, []),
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
        if name == "confirm_hire_track":
            return self._confirm_hire_track(args)
        if name == "screening_accuracy":
            from app.services.screening_accuracy_service import ScreeningAccuracyService

            res = ScreeningAccuracyService().review(self.company_id)
            res["instruction"] = (
                "Lead with the verdict as it is written - if it says there is not enough "
                "evidence, say that and do NOT produce a percentage anyway. Where people "
                "were scored low and hired regardless, name them: those are the ones nobody "
                "would otherwise hear about, and they are the reason to read this at all."
            )
            return (res, {"type": "screening_reviewed",
                          "decided": res.get("decided"), "agent": self.ROLE})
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
            return ({"requisition": req, "note": note, "track": track,
                     "instruction": f"The owner chose '{track}', so do not ask the track "
                                    f"question again. {self._after_track(track)}"},
                    {"type": "requisition_opened", "title": title, "agent": self.ROLE})
        return ({"requisition": req, "note": note,
                 "track": "unconfirmed",
                 "blocked_until_track_confirmed": ["sourcing", "screening", "interviewing",
                                                   "comp", "location", "start date"],
                 # This used to read "now delegate sourcing", which sent the agent straight
                 # past the one question it was told to stop and ask. A tool result is the
                 # freshest instruction in the context and it beats the brief every time, so
                 # the tool now points where the brief points.
                 "instruction": (
                     "STOP and hand back to the owner. Your headline and first question is the "
                     "fork: should this be a HUMAN, a NATIVE AI AGENT, or a PAID EXTERNAL "
                     "AGENT? Give your recommendation and why. Do NOT source, screen, "
                     "interview, or write a hiring plan yet, and do NOT state a salary, "
                     "location, time zone, start date or benefit as though it were decided - "
                     "a native agent needs none of them, so until the owner answers there is "
                     "nothing those numbers could belong to. Below the fork, list the other "
                     "essentials you would need IF they choose human or external, each as a "
                     "question. When they answer, call confirm_hire_track."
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

    @staticmethod
    def _after_track(track: str) -> str:
        if track == "agent":
            return ("A native agent needs no comp, no location and no sourcing - go straight "
                    "to add_candidate, then the install gate.")
        if track == "paid_external_agent":
            return ("Source this by RESEARCHING real vendors and their real prices - never post "
                    "a job for it, and never invent a vendor or a price.")
        return ("This track needs comp, location and a sourcing pipeline. If the owner has not "
                "given the budget yet, ask for it before sourcing anything.")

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
        spec = self._synthesise(
            f"Write a tight role spec from this hiring need.\nNeed: {need}\nTeam: {department}\n"
            f"Preferred hire type: {hire_type}\n"
            "Include: the mission of the role in one line, must-have capabilities, nice-to-haves, "
            "a clear recommendation on whether a human or an AI agent fits better and WHY, and the "
            "single success signal for the first 90 days. Be concrete; do not invent salary or "
            "budget numbers - if comp is needed, mark it 'needs research'.")
        # Where the last one went wrong. This returned the spec and nothing else, so the
        # step after it was left to whatever the agent remembered from a brief a thousand
        # words up - and it delegated sourcing instead, reaching neither the requisition nor
        # the question. The next step now travels with the result that precedes it.
        return ({"need": need, "role_spec": spec,
                 "instruction": (
                     "Next: open_requisition for this role - nothing in the pipeline is real "
                     "until it exists. Then STOP and hand back to the owner with the fork as "
                     "your first question: HUMAN, NATIVE AI AGENT, or PAID EXTERNAL AGENT? "
                     "(Skip the question only if they already told you, and then pass their "
                     "words to open_requisition.) Do not delegate sourcing, screening or a "
                     "hiring plan before that answer - the plan is a different document for "
                     "each track, and a native agent has no sourcing at all."
                 )},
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
