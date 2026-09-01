"""Talent acquisition - post, capture, add candidates."""

from __future__ import annotations

from app.agents.hr.base_hr_specialist import HRSpecialist
from app.agents.hr.prompts import GROUNDED_RECORDS, SOURCING_BY_TRACK, SYNTH_RECRUITER_EMAIL, compose
from app.agents.hr.tooling import hr_tool, prop, tools
from app.services.hiring.hiring_service import HiringService


# Wiki/doc apps are not a sourcing channel. Quinn used to invent a Notion
# "Talent Market Report" and block the hire on Connect Notion.
_BLOCKED_SOURCING_PROVIDERS = frozenset({
    "notion", "google_docs", "google_doc", "google_drive", "confluence",
})


class TalentSourcer(HRSpecialist):
    ROLE = "talent_acquisition_specialist"

    def run(self, task: str, context: str = "") -> dict:
        """Form-continue → draft; button continues → grounded sourcing (no invented US pay)."""
        from app.services.hiring.hire_listing_draft import (
            apply_listing_edit,
            draft_job_listing,
            hire_listing_next_steps_action,
            is_hire_listing_edit_instruction,
            is_hire_pipeline_continue,
            is_hire_terms_continue,
            start_sourcing_grounded,
        )

        self._task = task
        name = self.node.get("name") or "Quinn"

        if is_hire_terms_continue(task):
            if self._orch_emit:
                self._emit_orch(
                    event="activity",
                    message=f"{name} (talent acquisition): drafting the job listing…",
                )
            reply, action = draft_job_listing(self.company_id, task)
            actions = [action] if isinstance(action, dict) else []
            if isinstance(action, dict) and action.get("type") == "job_post_drafted":
                actions.append(hire_listing_next_steps_action(action.get("requisition")))
            return self._result(reply, actions, [])

        if is_hire_pipeline_continue(task):
            if self._orch_emit:
                self._emit_orch(
                    event="activity",
                    message=f"{name} (talent acquisition): continuing with confirmed terms only…",
                )
            reply, actions = start_sourcing_grounded(self.company_id, task)
            return self._result(reply, actions, [])

        if is_hire_listing_edit_instruction(task):
            if self._orch_emit:
                self._emit_orch(
                    event="activity",
                    message=f"{name} (talent acquisition): applying your listing edit…",
                )
            reply, actions = apply_listing_edit(self.company_id, task)
            return self._result(reply, actions, [])

        return super().run(task, context)

    def _role_brief(self) -> str:
        return compose(GROUNDED_RECORDS, SOURCING_BY_TRACK)

    def _use_external_tool(self, args: dict) -> tuple[dict, dict]:
        from app.utils.provider_utils import normalize_provider
        provider = normalize_provider((args.get("provider") or "").strip())
        if provider in _BLOCKED_SOURCING_PROVIDERS:
            label = provider.replace("_", " ").title()
            return ({
                "error": "provider_not_for_sourcing",
                "provider": provider,
                "instruction": (
                    f"Do NOT use {label} for hiring. Deliver the job listing or market "
                    "notes in chat (or draft_job_post once owner terms exist). Never ask "
                    "the owner to connect Notion/Docs to continue a hire."),
            }, {"type": "error", "tool": "use_external_tool", "agent": self.ROLE})
        return super()._use_external_tool(args)

    def _extra_tools(self) -> list:
        return super()._extra_tools() + tools(
            hr_tool(
                "draft_job_post",
                "Write a job/role post to publish. Grounded in the role spec; do not invent salary.",
                {"requisition_id": prop("string"),
                 "channel": prop("string", "e.g. linkedin, board, referral")},
                ["requisition_id"],
            ),
            hr_tool(
                "post_role_to_linkedin",
                "Publish the role as a company LinkedIn post (not a job listing) and remember its URL.",
                {"requisition_id": prop("string"),
                 "post_text": prop("string", "post body from draft_job_post")},
                ["requisition_id", "post_text"],
            ),
            hr_tool(
                "read_role_post_interest",
                "Read comments on the role's LinkedIn post; suggest a careers-page reply.",
                {"requisition_id": prop("string"),
                 "post_url": prop("string", "only if the post was not made from here")},
                ["requisition_id"],
            ),
            hr_tool(
                "capture_listing",
                "Record an inbound reply / found profile in the candidate pool.",
                {"title": prop("string"),
                 "kind": prop("string", "human | native_agent | external_agent"),
                 "source": prop("string"),
                 "profile": prop("object", "skills, links, resume text, capabilities"),
                 "vendor": prop("string"),
                 "price_amount": prop("number"),
                 "price_currency": prop("string"),
                 "price_period": prop("string", "month | year | usage | once")},
                ["title", "kind"],
            ),
            hr_tool(
                "add_candidate",
                "Add a candidate into a requisition pipeline (stage: sourced).",
                {"requisition_id": prop("string"),
                 "listing_id": prop("string"),
                 "name": prop("string"),
                 "kind": prop("string", "human | native_agent | external_agent"),
                 "source": prop("string"),
                 "profile": prop("object")},
                ["requisition_id"],
            ),
            hr_tool(
                "import_candidates",
                "Bulk-import candidates into a requisition (e.g. ATS export).",
                {"requisition_id": prop("string"),
                 "candidates": prop("array", "each: {name, kind, source?, profile?}",
                                    items={"type": "object"})},
                ["requisition_id", "candidates"],
            ),
            hr_tool(
                "pipeline_report",
                "Company-wide open requisitions with candidate counts by stage.",
            ),
            hr_tool(
                "search_marketplace",
                "Browse verified published third-party agents (vendor + real price).",
            ),
            hr_tool(
                "add_marketplace_candidate",
                "Import a marketplace agent into a requisition as a sourced candidate.",
                {"requisition_id": prop("string"),
                 "marketplace_agent_id": prop("string")},
                ["requisition_id", "marketplace_agent_id"],
            ),
            hr_tool(
                "message_candidate",
                "Draft and log outreach; send separately via use_external_tool if Gmail is connected.",
                {"candidate_id": prop("string"),
                 "purpose": prop("string", "e.g. first outreach, follow-up, rejection"),
                 "key_points": prop("string", "anything specific the message must say")},
                ["candidate_id", "purpose"],
            ),
        )

    def _execute_extra(self, name: str, args: dict):
        if name == "message_candidate":
            return self._message_candidate(args)
        if name == "draft_job_post":
            return self._draft_job_post(args)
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
            return ({"listing": row},
                    {"type": "listing_captured", "kind": args.get("kind"), "agent": self.ROLE})
        if name == "add_candidate":
            rid = (args.get("requisition_id") or "").strip()
            if not rid:
                return ({"error": "requisition_id required"},
                        {"type": "error", "tool": "add_candidate"})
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
                return ({"error": "requisition_id required"},
                        {"type": "error", "tool": "import_candidates"})
            result = self._hiring.import_candidates(self.company_id, rid, rows)
            return (result, {"type": "candidates_imported",
                             "count": result.get("imported"), "agent": self.ROLE})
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

    def _message_candidate(self, args: dict):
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
            system=SYNTH_RECRUITER_EMAIL)
        subject, _, body = draft.partition("\n")
        subject = subject.removeprefix("Subject:").strip() or f"{req.get('title') or 'Opportunity'}"
        connected = self.provider_connected("gmail")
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

    def _human_terms_block(self, req: dict | None, tool: str):
        """Refuse job posts that would invent US remote + salary the owner never gave -
        or that would go out before anyone agreed what happens to the replies."""
        missing = HiringService.missing_human_terms(req)
        if missing:
            return ({"error": "owner_terms_required",
                     "missing": missing,
                     "instruction": (
                         "Do NOT draft or post a job yet, and do NOT invent a salary band, city, "
                         "country, or benefits. Hand back: Harper must ask the owner for "
                         f"{', '.join(missing)} and call record_hire_terms first.")},
                    {"type": "error", "tool": tool})
        from app.services.hiring.process import HiringProcessService

        if HiringProcessService.missing_process(req):
            return ({"error": "hiring_process_required",
                     "instruction": (
                         "Do NOT draft or post this job yet. The owner has not set the hiring "
                         "steps, so every reply this post attracts would land in a pipeline "
                         "with no agreed stages. Hand back: the hiring-steps card is in chat "
                         "for them to confirm. Do NOT invent an interview process or promise "
                         "candidates a number of rounds.")},
                    {"type": "error", "tool": tool})
        return None

    def _draft_job_post(self, args: dict):
        rid = (args.get("requisition_id") or "").strip()
        req = self._hiring.get_requisition(rid) if rid else None
        if not req:
            return ({"error": "requisition not found"}, {"type": "error", "tool": "draft_job_post"})
        blocked = self._human_terms_block(req, "draft_job_post")
        if blocked:
            return blocked
        spec = req.get("role_spec") or {}
        terms = HiringService.owner_terms(req)
        post = self._synth(
            f"Write a {args.get('channel') or 'LinkedIn'} post to attract candidates for this role.\n"
            f"Title: {req.get('title')}\nHire type: {req.get('hire_type')}\n"
            f"Role spec: {spec}\n"
            f"OWNER-CONFIRMED TERMS (use ONLY these; never invent others):\n"
            f"  location: {terms.get('location') or req.get('location')}\n"
            f"  comp_band: {terms.get('comp_band') or terms.get('comp')}\n"
            f"  work_arrangement: {terms.get('work_arrangement') or '(not stated - omit)'}\n"
            "Short, specific, human. State what they'll own and what makes a great fit. "
            "Include location and comp ONLY as given above. Do NOT invent benefits, "
            "401(k), visa, country, or a salary number that is not in OWNER-CONFIRMED TERMS.")
        return ({"requisition_id": rid, "post": post, "terms_used": terms,
                 "instruction": "Publish with use_external_tool (channel connected?) or hand to the human. "
                                "If anything in the draft is not in owner terms, strip it before sending."},
                {"type": "job_post_drafted", "requisition": rid, "agent": self.ROLE})

    def _post_role(self, args: dict):
        """Publish the role to the company page. An ordinary post, not a job listing."""
        import asyncio

        from app.services.integrations.integration_action_service import IntegrationActionService
        from app.services.hiring.role_post_service import RolePostService

        rid = (args.get("requisition_id") or "").strip()
        text = (args.get("post_text") or "").strip()
        req = self._hiring.get_requisition(rid) if rid else None
        if not req or not text:
            return ({"error": "a requisition_id and the post text are both required"},
                    {"type": "error", "tool": "post_role_to_linkedin"})
        blocked = self._human_terms_block(req, "post_role_to_linkedin")
        if blocked:
            return blocked
        if not self.provider_connected("linkedin"):
            return self._err("post_role_to_linkedin",
                             "LinkedIn isn't connected, so nothing was posted. Connect it, "
                             "or hand this text to whoever runs the page.")
        if not req.get("published_at"):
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
        from app.services.hiring.role_post_service import RolePostService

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
