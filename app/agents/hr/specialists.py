"""
HR specialist agents — each owns one stage of the hiring pipeline and drives it
through HiringService. They are thin: the judgement lives in the LLM + persona,
the state transitions live in the service.

  TalentSourcer        (talent_acquisition_specialist) — post, capture, add candidates
  ScreeningSpecialist  (screening_specialist)          — score & advance/reject
  InterviewSpecialist  (interview_specialist)          — interview / agent test-eval
  PeopleOpsSpecialist  (people_ops_specialist)         — offer (gate) + deploy
  OnboardingSpecialist (onboarding_specialist)         — ramp plan + first task

All also inherit the base tools every agent has (memory/recall, web_search,
request_approval) and — because hr_graph grants the 'integrations' capability —
use_external_tool for the company's connected apps (LinkedIn, Gmail, Calendar…).
"""

from app.agents.base import EmployeeAgent, tool, llm, GROQ_TEMPERATURE_CHAT
from app.services.hiring_service import HiringService
from app.core.logger import get_logger

log = get_logger(__name__)


class HRSpecialist(EmployeeAgent):
    """Shared read tools + service handle for every HR pipeline specialist."""

    @property
    def _hiring(self) -> HiringService:
        return HiringService()

    def _hr_dept_id(self) -> str | None:
        return self.node.get("department_id")

    def _synth(self, instruction: str, system: str = "You are a sharp HR professional. Be concise and concrete.") -> str:
        try:
            resp = llm([{"role": "system", "content": system},
                        {"role": "user", "content": instruction}], None, GROQ_TEMPERATURE_CHAT)
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"HR synth failed: {e}")
            return ""

    def _extra_tools(self) -> list:
        return [
            tool("list_requisitions",
                 "List open requisitions (jobs) for this company so you can pick which one to work on.",
                 {"status": {"type": "string", "description": "optional filter, e.g. 'open','screening','offer'"}},
                 []),
            tool("view_pipeline",
                 "See a requisition's candidates grouped by stage — who is sourced/screened/interviewed/offer/hired.",
                 {"requisition_id": {"type": "string"}}, ["requisition_id"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "list_requisitions":
            rows = self._hiring.list_requisitions(self.company_id, args.get("status") or None)
            slim = [{"id": r["id"], "title": r.get("title"), "status": r.get("status"),
                     "hire_type": r.get("hire_type"), "headcount": r.get("headcount")} for r in rows]
            return ({"requisitions": slim, "count": len(slim)},
                    {"type": "requisitions_listed", "count": len(slim), "agent": getattr(self, "ROLE", "hr")})
        if name == "view_pipeline":
            rid = (args.get("requisition_id") or "").strip()
            if not rid:
                return ({"error": "requisition_id required"}, {"type": "error", "tool": "view_pipeline"})
            return (self._hiring.pipeline(rid),
                    {"type": "pipeline_viewed", "requisition": rid, "agent": getattr(self, "ROLE", "hr")})
        return None


class TalentSourcer(HRSpecialist):
    ROLE = "talent_acquisition_specialist"

    def _extra_tools(self) -> list:
        return super()._extra_tools() + [
            tool("draft_job_post",
                 "Write a job/role post to publish (LinkedIn, boards). Returns the post text — you "
                 "then publish it with use_external_tool if LinkedIn is connected. Grounded in the "
                 "requisition's role spec; do NOT invent salary numbers.",
                 {"requisition_id": {"type": "string"},
                  "channel": {"type": "string", "description": "e.g. linkedin, board, referral"}},
                 ["requisition_id"]),
            tool("capture_listing",
                 "Record an inbound reply / found profile as a marketplace listing (the candidate pool). "
                 "For a paid external agent, include vendor + price EXACTLY as stated — never guess a price.",
                 {"title": {"type": "string"},
                  "kind": {"type": "string", "description": "human | native_agent | external_agent"},
                  "source": {"type": "string"},
                  "profile": {"type": "object", "description": "skills, links, resume text, capabilities"},
                  "vendor": {"type": "string"},
                  "price_amount": {"type": "number"},
                  "price_currency": {"type": "string"},
                  "price_period": {"type": "string", "description": "month | year | usage | once"}},
                 ["title", "kind"]),
            tool("add_candidate",
                 "Add a candidate into a requisition's pipeline (stage: sourced). Pass listing_id if it "
                 "came from the pool, otherwise give name/kind/profile directly.",
                 {"requisition_id": {"type": "string"},
                  "listing_id": {"type": "string"},
                  "name": {"type": "string"},
                  "kind": {"type": "string", "description": "human | native_agent | external_agent"},
                  "source": {"type": "string"},
                  "profile": {"type": "object"}},
                 ["requisition_id"]),
            tool("import_candidates",
                 "You own the ATS. Bulk-import candidates into a requisition — e.g. an export you pulled "
                 "from an external ATS (Greenhouse/Lever/Workable) via use_external_tool. Give a list of "
                 "{name, kind, source, profile}.",
                 {"requisition_id": {"type": "string"},
                  "candidates": {"type": "array", "items": {"type": "object"},
                                 "description": "each: {name, kind, source?, profile?}"}},
                 ["requisition_id", "candidates"]),
            tool("pipeline_report",
                 "You own ATS reporting/hygiene. Get every open requisition with candidate counts by "
                 "stage across the whole company — to spot stalls, thin pipelines and reqs that need a push.",
                 {}, []),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "draft_job_post":
            rid = (args.get("requisition_id") or "").strip()
            req = self._hiring.get_requisition(rid) if rid else None
            if not req:
                return ({"error": "requisition not found"}, {"type": "error", "tool": "draft_job_post"})
            spec = req.get("role_spec") or {}
            post = self._synth(
                f"Write a {args.get('channel') or 'LinkedIn'} post to attract candidates for this role.\n"
                f"Title: {req.get('title')}\nHire type: {req.get('hire_type')}\n"
                f"Role spec: {spec}\n"
                "Short, specific, human. State what they'll own and what makes a great fit. "
                "Do NOT invent salary/comp — omit it or say 'competitive, DOE'.")
            return ({"requisition_id": rid, "post": post,
                     "instruction": "Publish with use_external_tool (channel connected?) or hand to the human."},
                    {"type": "job_post_drafted", "requisition": rid, "agent": self.ROLE})
        if name == "capture_listing":
            row = self._hiring.post_listing(
                self.company_id, args.get("title") or "Candidate", args.get("kind") or "human",
                source=args.get("source") or "inbound", profile=args.get("profile") or {},
                vendor=args.get("vendor"), price_amount=args.get("price_amount"),
                price_currency=args.get("price_currency") or "USD",
                price_period=args.get("price_period") or "month")
            return ({"listing": row}, {"type": "listing_captured",
                                       "kind": args.get("kind"), "agent": self.ROLE})
        if name == "add_candidate":
            rid = (args.get("requisition_id") or "").strip()
            if not rid:
                return ({"error": "requisition_id required"}, {"type": "error", "tool": "add_candidate"})
            if args.get("listing_id"):
                cand = self._hiring.add_candidate_from_listing(rid, args["listing_id"])
            else:
                cand = self._hiring.add_candidate(
                    self.company_id, rid, name=args.get("name") or "Candidate",
                    kind=args.get("kind") or "human", source=args.get("source") or "manual",
                    profile=args.get("profile") or {})
            return ({"candidate": cand}, {"type": "candidate_added", "agent": self.ROLE})
        if name == "import_candidates":
            rid = (args.get("requisition_id") or "").strip()
            rows = args.get("candidates") or []
            if not rid:
                return ({"error": "requisition_id required"}, {"type": "error", "tool": "import_candidates"})
            result = self._hiring.import_candidates(self.company_id, rid, rows)
            return (result, {"type": "candidates_imported", "count": result.get("imported"), "agent": self.ROLE})
        if name == "pipeline_report":
            return (self._hiring.company_report(self.company_id),
                    {"type": "pipeline_reported", "agent": self.ROLE})
        return super()._execute_extra(name, args)


class ScreeningSpecialist(HRSpecialist):
    ROLE = "screening_specialist"

    def _extra_tools(self) -> list:
        return super()._extra_tools() + [
            tool("screen_candidate",
                 "Score a candidate against the role spec and advance (passed) or reject. Score 0-10. "
                 "Judge substance, not keywords; for an agent candidate, judge real capability match.",
                 {"candidate_id": {"type": "string"},
                  "score": {"type": "number", "description": "0-10"},
                  "passed": {"type": "boolean"},
                  "notes": {"type": "string", "description": "why — the reason they're in or out"}},
                 ["candidate_id", "score", "passed"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "screen_candidate":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"}, {"type": "error", "tool": "screen_candidate"})
            row = self._hiring.screen_candidate(
                cid, score=float(args.get("score") or 0), passed=bool(args.get("passed")),
                notes=args.get("notes") or "")
            return ({"candidate": row}, {"type": "candidate_screened",
                                         "passed": bool(args.get("passed")), "agent": self.ROLE})
        return super()._execute_extra(name, args)


class InterviewSpecialist(HRSpecialist):
    ROLE = "interview_specialist"

    def _extra_tools(self) -> list:
        return super()._extra_tools() + [
            tool("evaluate_agent_candidate",
                 "Evaluate an AI candidate on a concrete test task instead of taking its claims on "
                 "faith. Give the task; returns a structured evaluation you use to score. (You have "
                 "the sandbox capability for running real tests.)",
                 {"candidate_id": {"type": "string"},
                  "test_task": {"type": "string", "description": "a realistic task the role would face"}},
                 ["candidate_id", "test_task"]),
            tool("interview_candidate",
                 "Record the interview outcome and advance (passed) or reject. Score 0-10. Base it on "
                 "evidence — for an agent, on the test-task output, not the pitch.",
                 {"candidate_id": {"type": "string"},
                  "score": {"type": "number", "description": "0-10"},
                  "passed": {"type": "boolean"},
                  "notes": {"type": "string"}},
                 ["candidate_id", "score", "passed"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "evaluate_agent_candidate":
            cid = (args.get("candidate_id") or "").strip()
            task = (args.get("test_task") or "").strip()
            if not cid or not task:
                return ({"error": "candidate_id and test_task required"},
                        {"type": "error", "tool": "evaluate_agent_candidate"})
            cand = self._hiring._cands.get_by_id(cid) or {}
            evaluation = self._synth(
                f"You are evaluating an AI candidate for a role by its work, not its claims.\n"
                f"Candidate profile: {cand.get('profile')}\n"
                f"Test task: {task}\n"
                "Assess: would this candidate's stated capabilities actually produce a strong result on "
                "this task? Give concrete strengths, concrete risks, and a recommended 0-10 score with "
                "one line of reasoning. Be skeptical of vague capability claims.",
                system="You are a rigorous technical interviewer who trusts evidence over pitches.")
            return ({"candidate_id": cid, "evaluation": evaluation,
                     "instruction": "Use this to set the score via interview_candidate."},
                    {"type": "agent_candidate_evaluated", "candidate": cid, "agent": self.ROLE})
        if name == "interview_candidate":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"}, {"type": "error", "tool": "interview_candidate"})
            row = self._hiring.interview_candidate(
                cid, score=float(args.get("score") or 0), passed=bool(args.get("passed")),
                notes=args.get("notes") or "")
            return ({"candidate": row}, {"type": "candidate_interviewed",
                                         "passed": bool(args.get("passed")), "agent": self.ROLE})
        return super()._execute_extra(name, args)


class PeopleOpsSpecialist(HRSpecialist):
    ROLE = "people_ops_specialist"

    def _extra_tools(self) -> list:
        return super()._extra_tools() + [
            tool("make_offer",
                 "Extend an offer and raise the human hire-approval gate (the owner signs off before "
                 "anyone is actually hired). Put ONLY real, provided terms in 'terms' — never invent "
                 "comp/price; leave blank if unknown and it will be flagged for the human.",
                 {"candidate_id": {"type": "string"},
                  "terms": {"type": "object", "description": "e.g. {comp, start_date, notes} — provided values only"}},
                 ["candidate_id"]),
            tool("deploy_hire",
                 "Deploy an approved hire. native_agent → the agent goes live in its target team with "
                 "base tools; human → prepared for a Team-page invite (email is an owner action); "
                 "paid external agent → flagged for the adapter + entitlement (Phase 3).",
                 {"candidate_id": {"type": "string"}}, ["candidate_id"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "make_offer":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"}, {"type": "error", "tool": "make_offer"})
            row = self._hiring.make_offer(cid, terms=args.get("terms") or {}, created_by=self.node.get("name"))
            return ({"candidate": row, "note": "Hire-approval gate raised for the owner."},
                    {"type": "offer_made", "candidate": cid, "agent": self.ROLE})
        if name == "deploy_hire":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"}, {"type": "error", "tool": "deploy_hire"})
            self._hiring.mark_hired(cid)
            result = self._hiring.deploy_hire(cid)
            return (result, {"type": "hire_deployed", "candidate": cid, "agent": self.ROLE})
        return super()._execute_extra(name, args)


class OnboardingSpecialist(HRSpecialist):
    ROLE = "onboarding_specialist"

    def _extra_tools(self) -> list:
        return super()._extra_tools() + [
            tool("onboard_hire",
                 "Onboard a deployed hire: write a first-week ramp plan and a concrete first task. For "
                 "an agent this seeds its scoped (department-only) memory so it's useful immediately.",
                 {"candidate_id": {"type": "string"},
                  "ramp_plan": {"type": "string"},
                  "first_task": {"type": "string"}},
                 ["candidate_id"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "onboard_hire":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"}, {"type": "error", "tool": "onboard_hire"})
            ramp = args.get("ramp_plan") or ""
            if not ramp:
                cand = self._hiring._cands.get_by_id(cid) or {}
                ramp = self._synth(
                    f"Write a crisp first-week ramp plan for a new hire named {cand.get('name')} "
                    f"({cand.get('kind')}). Day-by-day, concrete, outcomes not fluff.")
            result = self._hiring.onboard_hire(cid, ramp_plan=ramp, first_task=args.get("first_task") or "")
            return (result, {"type": "hire_onboarded", "candidate": cid, "agent": self.ROLE})
        return super()._execute_extra(name, args)
