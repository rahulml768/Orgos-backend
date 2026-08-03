"""
HR specialist agents - each owns one stage of the hiring pipeline and drives it
through HiringService. They are thin: the judgement lives in the LLM + persona,
the state transitions live in the service.

  TalentSourcer        (talent_acquisition_specialist) - post, capture, add candidates
  ScreeningSpecialist  (screening_specialist) - score & advance/reject
  InterviewSpecialist  (interview_specialist) - interview / agent test-eval
  PeopleOpsSpecialist  (people_ops_specialist) - offer (gate) + deploy
  OnboardingSpecialist (onboarding_specialist) - ramp plan + first task

All also inherit the base tools every agent has (memory/recall, web_search,
request_approval) and - because hr_graph grants the 'integrations' capability -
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

    def _role_brief(self) -> str:
        # HR specialists inherit the base "produce the full deliverable directly" pressure,
        # which - with no real candidates or comp - makes them fabricate names, scores,
        # salaries and offers. This hard rule overrides that: ground in real records only.
        return (
            "YOU WORK ONLY FROM REAL RECORDS. Every candidate, screen/interview score, salary, "
            "offer, and every job parameter (location, time zone, start date, headcount, seniority) "
            "must come from ACTUAL pipeline data (the requisition and candidate rows your tools "
            "return) or from what the owner explicitly stated - NEVER invent a candidate, a name, an "
            "evaluation, a comp figure, a location/time zone, a start date, or an offer just to "
            "produce a 'complete' deliverable. If a required input is missing (no real candidates in "
            "the pipeline yet, or the owner hasn't set the budget / location / timeline), do NOT "
            "fabricate it: state plainly what is missing and what you need. A grounded 'here is what "
            "I need to proceed' is the correct deliverable - a fabricated hire is never acceptable."
        )

    def _stage_refused(self, row, tool: str):
        """A refused stage move, shaped as an error the agent will actually report.

        The service hands the refusal back as {"error": ...} rather than raising, so without
        this check it would be passed on as `{"candidate": {...}}` and read as a candidate -
        the move would look like it worked, which is the one outcome a guard must not produce.
        """
        if isinstance(row, dict) and row.get("error"):
            return ({"error": row["error"], "stage": row.get("stage"),
                     "instruction": "Say which step has not happened yet and do that one "
                                    "instead. Do not retry this move or reword it."},
                    {"type": "error", "tool": tool})
        return None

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
                 "See a requisition's candidates grouped by stage - who is sourced/screened/interviewed/offer/hired.",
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

    def _role_brief(self) -> str:
        # Sourcing is fundamentally different per hire_type - check the requisition first.
        # (Keeps the shared anti-fabrication rule from HRSpecialist.)
        return super()._role_brief() + (
            "\n\nHOW YOU SOURCE DEPENDS ON THE REQUISITION'S hire_type - check it FIRST:\n"
            "  • HUMAN → draft_job_post and publish it to LinkedIn / boards (use_external_tool if "
            "connected, else hand the draft to the owner to post). Real people reply; you "
            "capture_listing / add_candidate from those replies. If the channel isn't connected, "
            "say so and hand over the draft - never claim it was posted.\n"
            "  • PAID EXTERNAL AGENT → do NOT post a job (you can't recruit a third-party AI product "
            "on LinkedIn). FIRST call search_marketplace - these are agents vendors have PUBLISHED to "
            "us and whose endpoint we already VERIFIED, so their vendor + price are real and they're "
            "ready to run. For a good match, add_marketplace_candidate (it imports the agent, endpoint "
            "and all, straight into the requisition). ONLY if the marketplace has nothing suitable, "
            "fall back to web_search to find REAL, EXISTING external agent products / vendors, then "
            "capture_listing for each with kind='external_agent', the vendor's real name, and the "
            "ACTUAL price from the source (never invent a vendor or a price), and add_candidate them. "
            "The interview specialist then tests the top options on a real task; the winner is "
            "subscribed / integrated via an entitlement + endpoint, NOT an email offer. If you can't "
            "find real options or prices, say so - don't fabricate a vendor.\n"
            "  • NATIVE AGENT → there is nothing to source; it's generated directly, so skip sourcing "
            "and go straight to evaluation/deploy.\n"
        )

    def _extra_tools(self) -> list:
        return super()._extra_tools() + [
            tool("draft_job_post",
                 "Write a job/role post to publish (LinkedIn, boards). Returns the post text - you "
                 "then publish it with use_external_tool if LinkedIn is connected. Grounded in the "
                 "requisition's role spec; do NOT invent salary numbers.",
                 {"requisition_id": {"type": "string"},
                  "channel": {"type": "string", "description": "e.g. linkedin, board, referral"}},
                 ["requisition_id"]),
            tool("post_role_to_linkedin",
                 "Publish the role as a post on the company's LinkedIn page and remember "
                 "where it went, so its comments can be read later. This is an ordinary "
                 "company post, not a LinkedIn job listing - publish the role to the "
                 "careers page FIRST so the post has somewhere to send people.",
                 {"requisition_id": {"type": "string"},
                  "post_text": {"type": "string",
                                "description": "the post itself - draft_job_post writes it"}},
                 ["requisition_id", "post_text"]),
            tool("read_role_post_interest",
                 "Read the comments on the role's LinkedIn post and find the people showing "
                 "interest. Returns them with a suggested reply pointing at the careers "
                 "page - a comment is not an application, and the link is what turns it "
                 "into one. Replies are queued for a human, never posted directly.",
                 {"requisition_id": {"type": "string"},
                  "post_url": {"type": "string",
                               "description": "only if the post was not made from here"}},
                 ["requisition_id"]),
            tool("capture_listing",
                 "Record an inbound reply / found profile as a marketplace listing (the candidate pool). "
                 "For a paid external agent, include vendor + price EXACTLY as stated - never guess a price.",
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
                 "You own the ATS. Bulk-import candidates into a requisition - e.g. an export you pulled "
                 "from an external ATS (Greenhouse/Lever/Workable) via use_external_tool. Give a list of "
                 "{name, kind, source, profile}.",
                 {"requisition_id": {"type": "string"},
                  "candidates": {"type": "array", "items": {"type": "object"},
                                 "description": "each: {name, kind, source?, profile?}"}},
                 ["requisition_id", "candidates"]),
            tool("pipeline_report",
                 "You own ATS reporting/hygiene. Get every open requisition with candidate counts by "
                 "stage across the whole company - to spot stalls, thin pipelines and reqs that need a push.",
                 {}, []),
            tool("search_marketplace",
                 "Browse the VERIFIED marketplace of published third-party (external) agents - real "
                 "vendors whose endpoints we already tested. Use this FIRST when sourcing a paid "
                 "external agent, before web_search. Returns each agent's name, vendor, capabilities "
                 "and real price.",
                 {}, []),
            tool("add_marketplace_candidate",
                 "Hire a verified marketplace agent into a requisition: imports it into the pool "
                 "(endpoint + price included) and adds it as a sourced candidate in ONE step. Use the "
                 "marketplace_agent_id from search_marketplace.",
                 {"requisition_id": {"type": "string"},
                  "marketplace_agent_id": {"type": "string"}},
                 ["requisition_id", "marketplace_agent_id"]),
            tool("message_candidate",
                 "Write and log an outreach message to a candidate in the pipeline (first "
                 "approach, follow-up, rejection). Ground it in the requisition and the "
                 "candidate's real profile - never invent comp, a start date or a claim about "
                 "them. If Gmail is connected you then send it with use_external_tool; either "
                 "way the message is recorded against the candidate.",
                 {"candidate_id": {"type": "string"},
                  "purpose": {"type": "string",
                              "description": "e.g. first outreach, follow-up, rejection, ask availability"},
                  "key_points": {"type": "string",
                                 "description": "anything specific the message must say"}},
                 ["candidate_id", "purpose"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "message_candidate":
            cid = (args.get("candidate_id") or "").strip()
            purpose = (args.get("purpose") or "").strip()
            if not cid or not purpose:
                return ({"error": "candidate_id and purpose required"},
                        {"type": "error", "tool": "message_candidate"})
            cand = self._hiring._cands.get_by_id(cid)
            if not cand:
                return ({"error": "candidate not found"},
                        {"type": "error", "tool": "message_candidate"})
            req = self._hiring.get_requisition(cand.get("requisition_id") or "") or {}
            draft = self._synth(
                f"Write a short outreach email for this purpose: {purpose}.\n"
                f"ROLE: {req.get('title') or 'the open role'}\n"
                f"ROLE SPEC: {str(req.get('role_spec') or {})[:600]}\n"
                f"CANDIDATE: {cand.get('name')} - {str(cand.get('profile') or '')[:400]}\n"
                f"MUST SAY: {args.get('key_points') or '(nothing extra)'}\n"
                "Use ONLY the facts above. Do NOT state compensation, a start date, or any "
                "claim about the candidate that is not in their profile. Return 'Subject: ...' "
                "on the first line, then the body.",
                system="You are a recruiter writing a concise, human outreach email.")
            subject, _, body = draft.partition("\n")
            subject = subject.removeprefix("Subject:").strip() or f"{req.get('title') or 'Opportunity'}"
            connected = self.provider_connected("gmail")
            # Recorded as NOT sent: this tool drafts and logs. Marking it sent here would put
            # a message in the candidate's history that nobody ever delivered.
            self._hiring.record_outreach(cid, channel="email", subject=subject,
                                         body=body.strip(), sent=False)
            return ({"candidate": cand.get("name"), "subject": subject, "body": body.strip(),
                     "email_connected": connected,
                     "instruction": (
                         "Show the draft and ask the owner to confirm before sending. "
                         + ("Gmail is connected - send it with use_external_tool once they "
                            "confirm, then say it went out."
                            if connected else
                            "No email provider is connected, so this has NOT been sent - say "
                            "that plainly rather than implying it has."))},
                    {"type": "candidate_message_drafted", "candidate": cid, "agent": self.ROLE})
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
                "Do NOT invent salary/comp - omit it or say 'competitive, DOE'.")
            return ({"requisition_id": rid, "post": post,
                     "instruction": "Publish with use_external_tool (channel connected?) or hand to the human."},
                    {"type": "job_post_drafted", "requisition": rid, "agent": self.ROLE})
        if name == "post_role_to_linkedin":
            return self._post_role(args)
        if name == "read_role_post_interest":
            return self._read_role_interest(args)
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
        if name == "search_marketplace":
            agents = self._hiring.list_marketplace_agents()
            slim = [{"marketplace_agent_id": a.get("id"), "name": a.get("name"),
                     "vendor": a.get("vendor"), "capabilities": a.get("capabilities"),
                     "price_amount": a.get("price_amount"),
                     "price_currency": a.get("price_currency"),
                     "price_period": a.get("price_period")} for a in agents]
            return ({"marketplace_agents": slim, "count": len(slim)},
                    {"type": "marketplace_searched", "count": len(slim), "agent": self.ROLE})
        if name == "add_marketplace_candidate":
            rid = (args.get("requisition_id") or "").strip()
            mid = (args.get("marketplace_agent_id") or "").strip()
            if not rid or not mid:
                return ({"error": "requisition_id and marketplace_agent_id required"},
                        {"type": "error", "tool": "add_marketplace_candidate"})
            result = self._hiring.add_marketplace_candidate(self.company_id, rid, mid)
            return (result, {"type": "marketplace_candidate_added",
                             "requisition": rid, "agent": self.ROLE})
        return super()._execute_extra(name, args)


    # ── Sourcing from a post the company made ────────────────────────────────

    def _post_role(self, args: dict):
        """Publish the role to the company page. An ordinary post, not a job listing.

        LinkedIn stopped taking new partners for its Job Posting API, and Indeed's free
        feed visibility ended - both are now partner programmes measured in months. But a
        job post is just a post, and posting on your own company page needs none of that.
        """
        import asyncio

        from app.services.integration_action_service import IntegrationActionService
        from app.services.role_post_service import RolePostService

        rid = (args.get("requisition_id") or "").strip()
        text = (args.get("post_text") or "").strip()
        req = self._hiring.get_requisition(rid) if rid else None
        if not req or not text:
            return ({"error": "a requisition_id and the post text are both required"},
                    {"type": "error", "tool": "post_role_to_linkedin"})
        if not self.provider_connected("linkedin"):
            return self._err("post_role_to_linkedin",
                             "LinkedIn isn't connected, so nothing was posted. Connect it, "
                             "or hand this text to whoever runs the page.")
        if not req.get("published_at"):
            # Sending people to a page that does not exist is worse than not asking them.
            return self._err("post_role_to_linkedin",
                             "This role isn't on the careers page yet, so a post would have "
                             "nowhere to send anyone. Publish it first, then post.")

        try:
            res = asyncio.run(IntegrationActionService().execute(
                self.company_id, "linkedin", "linkedin-create-organization-share",
                {"text": text}))
        except Exception as e:
            return self._err("post_role_to_linkedin", f"posting failed: {str(e)[:140]}")
        if not res.get("success", True) and res.get("error"):
            return self._err("post_role_to_linkedin", f"LinkedIn returned: {res.get('error')}")

        data = res.get("data") or res.get("result") or {}
        url = str(data.get("id") or data.get("urn") or data.get("url") or "")
        if url:
            self._hiring._reqs.set_public(
                rid, {"role_spec": RolePostService.remember_post(req, url)})
        return ({"posted": True, "post": url or "(LinkedIn returned no reference)",
                 "instruction": "Say it is live on the company page. If no reference came "
                                "back, say that too - without one, its comments cannot be "
                                "read later and the link will have to be pasted in."},
                {"type": "role_posted", "requisition": rid, "agent": self.ROLE})

    def _read_role_interest(self, args: dict):
        """Who commented, and the reply that turns a comment into an application."""
        from app.repositories.company_repository import CompanyRepository
        from app.services.role_post_service import RolePostService

        rid = (args.get("requisition_id") or "").strip()
        req = self._hiring.get_requisition(rid) if rid else None
        if not req:
            return ({"error": "requisition not found"},
                    {"type": "error", "tool": "read_role_post_interest"})
        if not self.provider_connected("linkedin"):
            return self._err("read_role_post_interest", "LinkedIn isn't connected.")

        svc = RolePostService(self.company_id)
        urn = RolePostService.extract_urn(args.get("post_url") or "") if args.get("post_url") \
            else svc.post_of(req).get("urn")
        if not urn:
            return self._err("read_role_post_interest",
                             "No post is recorded for this role - post it from here, or "
                             "pass the post's link.")

        read = svc.read_comments(urn)
        if read.get("error"):
            return self._err("read_role_post_interest", read["error"])

        companies = CompanyRepository()
        company = companies.find_one(id=self.company_id) or {}
        link = svc.careers_link(company.get("public_slug"), req.get("public_slug"))

        found = self.llm_json(
            "Below is the raw LinkedIn API response for the comments on a job post. Pull "
            "out the people who are showing interest in the ROLE - asking how to apply, "
            "saying they are interested, or asking about it for themselves. Ignore "
            "congratulations, tagging a friend with no interest of their own, and anything "
            "unrelated. Use ONLY what is in the data; invent no names and no comments.\n\n"
            'Return JSON: {"interested": [{"name": str, "comment": str}]}',
            evidence=read["raw"])
        people = [p for p in (found.get("interested") or []) if p.get("name")][:30]

        if not people:
            return ({"interested": [], "post": urn,
                     "instruction": "Say nobody has asked about the role on the post yet, "
                                    "and do not invent interest that is not there."},
                    {"type": "role_interest_read", "found": 0, "agent": self.ROLE})

        result = {
            "interested": people, "count": len(people), "careers_link": link,
            # Named rather than assumed: a comment gives a name and nothing else - no
            # résumé, no address, no way to tell whether they applied last month. Written
            # into the pipeline it becomes a row that cannot be screened or emailed.
            "note": "These are commenters, not candidates. The reply is what turns them "
                    "into applications the pipeline can actually use.",
            "suggested_reply": (
                f"Thanks for the interest - you can apply here and it goes straight to the "
                f"hiring team: {link}" if link else None),
        }
        if not link:
            result["instruction"] = (
                f"{len(people)} person(s) asked about the role. There is no careers link to "
                "give them - the role or the company has no public page yet, so publish it "
                "first. Do NOT reply with anything else; a reply with no way to apply "
                "wastes the one message they will read.")
        else:
            result["instruction"] = (
                f"Name the {len(people)} people who asked and show the reply you would post "
                "under each. Ask the owner before posting anything - one agent-shaped reply "
                "under a job post is public in a way an email never is. Say plainly that "
                "these are commenters until they actually apply.")
        return (result, {"type": "role_interest_read", "found": len(people),
                         "agent": self.ROLE})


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
                  "notes": {"type": "string", "description": "why - the reason they're in or out"}},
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
            refused = self._stage_refused(row, "screen_candidate")
            if refused:
                return refused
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
                 "evidence - for an agent, on the test-task output, not the pitch.",
                 {"candidate_id": {"type": "string"},
                  "score": {"type": "number", "description": "0-10"},
                  "passed": {"type": "boolean"},
                  "notes": {"type": "string"}},
                 ["candidate_id", "score", "passed"]),
            tool("submit_interview_feedback",
                 "File YOUR OWN scorecard as one member of the panel - separate from moving the "
                 "stage. Use this when other people also interviewed: each assessment is recorded "
                 "under its own name so a split panel stays visible instead of being averaged away. "
                 "Score against the role's competencies; say hire or no-hire explicitly.",
                 {"candidate_id": {"type": "string"},
                  "round": {"type": "string", "description": "e.g. screen, technical, final"},
                  "overall_score": {"type": "number", "description": "0-10"},
                  "recommendation": {"type": "string",
                                     "description": "strong_yes | yes | no | strong_no"},
                  "competencies": {"type": "array", "items": {"type": "object"},
                                   "description": "each: {name, score, notes}"},
                  "notes": {"type": "string", "description": "the evidence behind your call"}},
                 ["candidate_id"]),
            tool("view_interview_feedback",
                 "Read the panel's scorecards for a candidate, with the aggregate and whether the "
                 "panel is split. File your own first - the summary is what a hiring decision "
                 "should rest on, not one voice.",
                 {"candidate_id": {"type": "string"}}, ["candidate_id"]),
            tool("schedule_interview",
                 "Book a real interview slot on the company calendar for a candidate. Use a "
                 "time the owner or candidate actually gave you - never invent one. Sending "
                 "the invitation email is a separate step (use_external_tool) and needs Gmail "
                 "or Calendar connected; the slot is booked either way.",
                 {"candidate_id": {"type": "string"},
                  "starts_at": {"type": "string",
                                "description": "ISO 8601 start, e.g. 2026-08-04T14:30:00Z"},
                  "title": {"type": "string", "description": "e.g. 'Interview - Backend Engineer'"},
                  "duration_minutes": {"type": "integer", "description": "default 45"},
                  "join_url": {"type": "string", "description": "optional meeting link"},
                  "notes": {"type": "string", "description": "agenda / who is on the panel"}},
                 ["candidate_id", "starts_at", "title"]),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name in ("submit_interview_feedback", "view_interview_feedback"):
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"}, {"type": "error", "tool": name})
            from app.services.interview_service import InterviewService
            svc = InterviewService()
            me = self.node.get("name") or "Interviewer"

            if name == "view_interview_feedback":
                # Named as the viewer, so the agent is held to the same anti-anchoring rule
                # as a person: file yours before you read the panel's.
                return (svc.list_feedback(self.company_id, cid, as_interviewer=me),
                        {"type": "interview_feedback_viewed", "candidate": cid, "agent": self.ROLE})

            out = svc.submit_feedback(
                self.company_id, cid, interviewer=me, interviewer_type="agent",
                round_name=args.get("round"), overall_score=args.get("overall_score"),
                recommendation=args.get("recommendation"),
                competencies=args.get("competencies") or [], notes=args.get("notes") or "")
            if out.get("error"):
                return ({"error": out["error"]}, {"type": "error", "tool": name})
            out["instruction"] = (
                f"Your scorecard is filed under {me}. It is one assessment, not the decision - "
                "if others interviewed, the call rests on the panel summary.")
            return (out, {"type": "interview_feedback_submitted", "candidate": cid,
                          "agent": self.ROLE})
        if name == "schedule_interview":
            cid = (args.get("candidate_id") or "").strip()
            starts_at = (args.get("starts_at") or "").strip()
            title = (args.get("title") or "").strip()
            if not cid or not starts_at or not title:
                return ({"error": "candidate_id, starts_at and title required"},
                        {"type": "error", "tool": "schedule_interview"})
            res = self._hiring.schedule_interview(
                cid, self.company_id, starts_at=starts_at, title=title,
                duration_minutes=int(args.get("duration_minutes") or 45),
                notes=args.get("notes") or "", join_url=args.get("join_url") or "",
            )
            if not res:
                return ({"error": "candidate not found"},
                        {"type": "error", "tool": "schedule_interview"})
            can_email = self.provider_connected("gmail")
            res["instruction"] = (
                "The slot is on the company calendar. Confirm the date, time and who is "
                "interviewing. " + (
                    "Gmail is connected - offer to send the invitation to the candidate."
                    if can_email else
                    "No email provider is connected, so the invitation has NOT been sent - "
                    "say so plainly and let the owner send it or connect Gmail."))
            return (res, {"type": "interview_scheduled", "candidate": cid,
                          "starts_at": starts_at, "agent": self.ROLE})
        if name == "evaluate_agent_candidate":
            cid = (args.get("candidate_id") or "").strip()
            task = (args.get("test_task") or "").strip()
            if not cid or not task:
                return ({"error": "candidate_id and test_task required"},
                        {"type": "error", "tool": "evaluate_agent_candidate"})
            cand = self._hiring._cands.get_by_id(cid) or {}
            # For an EXTERNAL agent we can test the REAL thing: send the task to its live
            # endpoint and judge the ACTUAL output - not just its profile/claims.
            live = self._hiring.live_test_external_candidate(cid, task)
            if live.get("ran"):
                if live.get("ok"):
                    evaluation = self._synth(
                        f"You are evaluating an external AI agent by the work it ACTUALLY produced on a "
                        f"live test - not its claims.\nTest task: {task}\n\n"
                        f"The agent's ACTUAL response:\n{live.get('output')}\n\n"
                        "Judge how well this real output solves the task: concrete strengths, concrete "
                        "gaps/risks, and a recommended 0-10 score with one line of reasoning. Be strict - "
                        "a generic, off-topic or evasive answer scores low.",
                        system="You are a rigorous technical interviewer who trusts evidence over pitches.")
                    return ({"candidate_id": cid, "mode": "live_test", "live_output": live.get("output"),
                             "evaluation": evaluation,
                             "instruction": "Score from the ACTUAL output via interview_candidate."},
                            {"type": "agent_candidate_evaluated", "candidate": cid,
                             "mode": "live", "agent": self.ROLE})
                # The live test itself failed - that IS the evidence: a paid agent that
                # can't run a basic task now won't run once hired.
                return ({"candidate_id": cid, "mode": "live_test", "error": live.get("error"),
                         "evaluation": ("LIVE TEST FAILED - the agent's endpoint could not perform the "
                                        f"task ({live.get('error')}). Recommend a low score / reject."),
                         "instruction": "Score low via interview_candidate - the live test failed."},
                        {"type": "agent_candidate_evaluated", "candidate": cid,
                         "mode": "live_failed", "agent": self.ROLE})
            # Native agent (or external without an endpoint) → judge the profile/claims.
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
            refused = self._stage_refused(row, "interview_candidate")
            if refused:
                return refused
            return ({"candidate": row}, {"type": "candidate_interviewed",
                                         "passed": bool(args.get("passed")), "agent": self.ROLE})
        return super()._execute_extra(name, args)


class PeopleOpsSpecialist(HRSpecialist):
    ROLE = "people_ops_specialist"

    def _role_brief(self) -> str:
        # People ops OWNS offer + deploy - the deliverable is the ACTION (tool call + its
        # real result), never a checklist/plan document narrating what would be done.
        return super()._role_brief() + (
            "\n\nYOUR DELIVERABLE IS THE ACTION, NOT A DOCUMENT. You own offer + deploy - carry them "
            "out by CALLING your tools (make_offer, deploy_hire). Do NOT write a 'deployment "
            "checklist', 'spin-up plan', or rubric instead of acting, and do NOT restate a candidate/"
            "role/team from memory - use the real requisition + candidate the tools return (if it "
            "says Content Creator / Marketing, it is NOT the old Data Analyst / Engineering).\n"
            "For a NATIVE AGENT (free, generated by us) the goal is to INSTALL it: make_offer to raise "
            "the single confirm gate, then - once the owner has approved - deploy_hire to actually "
            "create it LIVE in the target team. Report the real result (agent live, or gate awaiting "
            "approval). Never a plan of what you 'would' do."
        )

    def _extra_tools(self) -> list:
        return super()._extra_tools() + [
            tool("make_offer",
                 "Extend an offer and raise the human hire-approval gate (the owner signs off before "
                 "anyone is actually hired). Put ONLY real, provided terms in 'terms' - never invent "
                 "comp/price; leave blank if unknown and it will be flagged for the human.",
                 {"candidate_id": {"type": "string"},
                  "terms": {"type": "object", "description": "e.g. {comp, start_date, notes} - provided values only"}},
                 ["candidate_id"]),
            tool("draft_offer_letter",
                 "Draft the actual offer LETTER for a human hire - the document the candidate reads. "
                 "Pass ONLY terms someone really gave you: salary_amount, salary_currency, "
                 "salary_period, start_date, location, equity, bonus, reporting_to, expires_on. Any "
                 "term you leave out comes back in 'missing_fields' and appears in the letter as a "
                 "visible gap. NEVER put a number in here that the owner did not state - a made-up "
                 "salary in a letter a candidate reads as a promise is the worst thing you can do.",
                 {"candidate_id": {"type": "string"},
                  "terms": {"type": "object", "description": "provided values only - blanks stay blank"}},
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
            refused = self._stage_refused(row, "make_offer")
            if refused:
                return refused
            return ({"candidate": row, "note": "Hire-approval gate raised for the owner."},
                    {"type": "offer_made", "candidate": cid, "agent": self.ROLE})
        if name == "draft_offer_letter":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"},
                        {"type": "error", "tool": "draft_offer_letter"})
            from app.services.offer_service import OfferService
            out = OfferService().draft_offer(self.company_id, cid, args.get("terms") or {},
                                             created_by=self.node.get("name"))
            if out.get("error"):
                return ({"error": out["error"]}, {"type": "error", "tool": "draft_offer_letter"})
            offer = out.get("offer") or {}
            # The body is long HTML and would swamp the agent's context; what it needs to
            # report is whether the letter is complete and what is still missing.
            out["instruction"] = (
                "The letter is drafted and waiting for the owner. "
                + ("Every term is filled in - the owner can send it once the hire is approved."
                   if out.get("ready_to_send") else
                   "Tell the owner plainly which terms are still blank and ask for them - do NOT "
                   "fill them in yourself. The letter cannot be sent until they are supplied."))
            return ({k: v for k, v in out.items() if k != "offer"} | {
                "offer_id": offer.get("id"), "version": offer.get("version")},
                {"type": "offer_letter_drafted", "candidate": cid, "agent": self.ROLE})
        if name == "deploy_hire":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"}, {"type": "error", "tool": "deploy_hire"})
            # deploy_hire marks hired itself, but only after the approval gate clears -
            # so a not-yet-approved deploy can't strand the candidate in 'hired'.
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
