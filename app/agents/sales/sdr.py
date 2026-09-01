"""Jordan - Sales Development Rep.

Finds and qualifies the right prospects: ideal customer profiles, researched
lead lists, account research, and qualification scoring. Jordan does NOT write
outreach copy (Casey) or run deals (Morgan) - Jordan opens the doors.

Built on ContentBaseAgent - the shared executor base (memory-aware LLM calls,
auto-saved learnings, CSV/xlsx exports); it is not marketing-specific.
"""

from __future__ import annotations

from app.agents.base import tool
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)


class SalesDevelopmentRep(ContentBaseAgent):

    ROLE = "sales_development_rep"

    def _specialty_brief(self) -> str:
        return (
            "You are the Sales Development Rep - FIND and QUALIFY prospects, don't pitch them.\n"
            "DO NOT: write outreach copy (outreach specialist), run demos/proposals "
            "(account executive), or pipeline analytics (sales analyst).\n"
            "DO: ideal customer profiles, researched lead lists, deep account research, "
            "lead qualification and scoring, buying-signal spotting.\n"
            "EVIDENCE RULES (non-negotiable):\n"
            "- Every company/contact you list must come from live research or provided data - "
            "NEVER invent names, emails or numbers.\n"
            "- If research finds nothing for a segment, say so and suggest the nearest segment "
            "that has real results.\n"
            "- Always state WHY each prospect fits (the signal), not just who they are."
        )

    def _role_status_extra(self) -> str:
        parts: list[str] = []
        for p in ("apollo", "hubspot", "salesforce", "linkedin"):
            if self.provider_connected(p):
                parts.append(f"{p} connected")
        return ", ".join(parts)

    def _extra_tools(self) -> list:
        return [
            tool(
                "build_icp",
                "Define the Ideal Customer Profile from company memory + live research: "
                "firmographics, roles, pains, buying triggers, disqualifiers. Exports CSV/xlsx.",
                {
                    "product": {"type": "string", "description": "What we sell"},
                    "market_hint": {"type": "string", "description": "Any known segment/geography focus"},
                },
                ["product"],
            ),
            tool(
                "build_lead_list",
                "Research and build a lead list for a segment: company, why-fit signal, "
                "likely buyer role, suggested entry angle. Uses LIVE web research - "
                "never invented names. Exports CSV/xlsx.",
                {
                    "segment": {"type": "string", "description": "Target segment, e.g. 'D2C skincare brands in India'"},
                    "count": {"type": "string", "description": "How many leads to aim for (e.g. 10, 25)"},
                    "signals": {"type": "array", "items": {"type": "string"},
                                "description": "Buying signals to prioritise, e.g. hiring, funding, tech change"},
                },
                ["segment"],
            ),
            tool(
                "research_prospect",
                "Deep-dive ONE account before outreach or a call: recent news, what they sell, "
                "likely pains, who to talk to, and 2-3 personalisation hooks. Live research.",
                {
                    "company_name": {"type": "string"},
                    "focus": {"type": "string", "description": "What we want from them (optional)"},
                },
                ["company_name"],
            ),
            tool(
                "find_contacts",
                "Turn qualified companies into people you can actually email - a named "
                "buyer and a verified address, attached to the lead already in the "
                "pipeline. Needs Apollo or Hunter connected. Run it after qualification: "
                "every lookup costs, and a company already disqualified is not worth "
                "buying a contact for.",
                {
                    "company": {"type": "string", "description":
                                "One company by name. OMIT to work the qualified leads "
                                "waiting in the pipeline."},
                    "titles": {"type": "array", "items": {"type": "string"},
                               "description": "Buyer roles to look for, e.g. Head of Ops"},
                    "limit": {"type": "integer", "description": "How many companies to enrich (default 10)"},
                },
                [],
            ),
            tool(
                "qualify_leads",
                "Score leads against the ICP (fit, urgency, authority, budget signal) and "
                "rank them with a clear next action each. OMIT `leads` to qualify the ones "
                "already researched and waiting in the pipeline - only paste a list when it "
                "came from somewhere else. Exports CSV/xlsx.",
                {
                    "leads": {"type": "string", "description":
                              "Only if the leads come from outside the pipeline - paste the "
                              "list. Omit to score the researched leads already stored."},
                    "criteria_hint": {"type": "string", "description": "Extra qualification criteria (optional)"},
                },
                [],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "build_icp":
            return self._build_icp(args)
        if name == "build_lead_list":
            return self._build_lead_list(args)
        if name == "research_prospect":
            return self._research_prospect(args)
        if name == "find_contacts":
            return self._find_contacts(args)
        if name == "qualify_leads":
            return self._qualify_leads(args)
        return None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _build_icp(self, args: dict):
        product = (args.get("product") or "").strip()
        if not product:
            return self._err("build_icp", "product required")
        hint = args.get("market_hint") or ""

        evidence = self.web_research([
            f"who buys {product} customer segments",
            f"{product} target market {hint}".strip(),
        ])
        data = self._llm_json_ctx(
            f"Define the Ideal Customer Profile for '{product}'"
            f"{self._opt('market focus', hint)}.\n"
            "Ground every attribute in the evidence + company memory - no invented statistics.\n"
            "Return JSON: {\"profiles\": [{\"segment\": str, \"firmographics\": str, "
            "\"buyer_roles\": str, \"pains\": str, \"buying_triggers\": str, "
            "\"disqualifiers\": str, \"priority\": str (high/medium/low)}]}",
            evidence,
            recall_query=f"ideal customer profile {product}",
            max_tokens=2400,
        )
        profiles = data.get("profiles") or []
        if not profiles:
            return self._empty_llm("build_icp")

        rows = [[p.get("segment"), p.get("firmographics"), p.get("buyer_roles"),
                 p.get("pains"), p.get("buying_triggers"), p.get("disqualifiers"),
                 p.get("priority")] for p in profiles]
        self._publish_table(f"ICP - {product}",
                            ["segment", "firmographics", "buyer_roles", "pains",
                             "buying_triggers", "disqualifiers", "priority"], rows)
        self._auto_save(f"ICP for '{product}': {len(profiles)} segments, "
                        f"top={profiles[0].get('segment')}")
        return (
            {"success": True, "product": product, "segments": len(profiles),
             "profiles": self._sample(profiles)},
            {"type": "icp_built", "product": product, "agent": self.ROLE},
        )

    def _build_lead_list(self, args: dict):
        segment = (args.get("segment") or "").strip()
        if not segment:
            return self._err("build_lead_list", "segment required")
        count = args.get("count") or "10"
        signals = args.get("signals") or []

        evidence = self.web_research([
            f"{segment} companies list",
            f"{segment} recently funded OR hiring OR expanding",
            f"fast growing {segment} 2026",
        ])
        if not evidence.strip():
            return ({"success": False, "segment": segment,
                     "error": "Live research returned nothing for this segment - no leads "
                              "invented. Narrow or change the segment and retry."},
                    {"type": "lead_list_empty", "segment": segment, "agent": self.ROLE})

        data = self._llm_json_ctx(
            f"From the EVIDENCE ONLY, build a lead list for segment '{segment}' "
            f"(target ~{count} leads){self._opt_list('prioritise signals', signals)}.\n"
            "STRICT: only companies actually present in the evidence. Skip any you can't "
            "ground. Do NOT fabricate contact names or emails - give the likely buyer ROLE.\n"
            "Include the company's own website domain where the evidence shows it - it is "
            "how the same company is recognised next time, since a name is not: 'Acme', "
            "'Acme Ltd' and 'ACME Trailers' are three strings and one business. Leave it "
            "out rather than guess one.\n"
            "Return JSON: {\"leads\": [{\"company\": str, \"domain\": str (or omit), "
            "\"why_fit\": str (the signal from evidence), \"buyer_role\": str, "
            "\"entry_angle\": str, \"priority\": str}]}",
            evidence,
            recall_query=f"lead list {segment}",
            max_tokens=2800,
        )
        leads = data.get("leads") or []
        if not leads:
            return self._empty_llm("build_lead_list")

        rows = [[l.get("company"), l.get("why_fit"), l.get("buyer_role"),
                 l.get("entry_angle"), l.get("priority")] for l in leads]
        self._publish_table(f"Lead list - {segment}",
                            ["company", "why_fit", "buyer_role", "entry_angle", "priority"], rows)
        # The list becomes leads, not just a spreadsheet.
        #
        # Fifty companies were researched, published as a table and forgotten - so nothing
        # could answer "of the leads we found last week, how many were emailed, how many
        # replied". Each one is now a row carrying its own stage from here to won, and a
        # company found twice is recognised rather than duplicated.
        stored = already_known = unstorable = 0
        try:
            from app.repositories.lead_repository import LeadRepository

            repo = LeadRepository()
            for l in leads:
                row = repo.upsert_researched(
                    self.company_id,
                    {"company": l.get("company"), "target_domain": l.get("domain"),
                     "why_fit": l.get("why_fit"), "source_detail": f"lead list: {segment}"},
                    by=self.ROLE,
                )
                if row is None:
                    unstorable += 1
                elif row.get("_already_known"):
                    already_known += 1
                else:
                    stored += 1
        except Exception as e:                     # the research is worth keeping either way
            log.warning(f"lead list not stored: {e}")
            unstorable = len(leads)

        self._auto_save(f"Lead list '{segment}': {len(leads)} researched leads")
        result = {"success": True, "segment": segment, "lead_count": len(leads),
                  "leads": self._sample(leads),
                  "new_leads": stored, "already_known": already_known,
                  "note": "Roles given, not personal emails - enrich via connected tools "
                          "before sending."}
        # A write that failed silently looks exactly like one that worked, and the founder
        # would go on believing these leads are being tracked.
        if unstorable:
            result["not_stored"] = unstorable
            result["instruction"] = (
                f"Say plainly that {unstorable} of these {len(leads)} leads could NOT be "
                "saved to the pipeline, so they exist only in this spreadsheet and nothing "
                "will track what happens to them."
            )
        return (result, {"type": "lead_list_built", "segment": segment,
                         "new_leads": stored, "agent": self.ROLE})

    def _research_prospect(self, args: dict):
        company = (args.get("company_name") or "").strip()
        if not company:
            return self._err("research_prospect", "company_name required")
        focus = args.get("focus") or ""

        evidence = self.web_research([
            f"{company} news 2026",
            f"{company} products business model",
            f"{company} challenges growth plans",
        ])
        data = self._llm_json_ctx(
            f"Account research on '{company}'{self._opt('our goal', focus)}. "
            "Use the evidence - mark anything uncertain as 'unverified'.\n"
            "Return JSON: {\"summary\": str, \"recent_news\": [str], \"likely_pains\": [str], "
            "\"who_to_talk_to\": str, \"personalisation_hooks\": [str], \"risks\": str}",
            evidence,
            recall_query=f"prospect research {company}",
            max_tokens=2000,
        )
        if not data.get("summary"):
            return self._empty_llm("research_prospect")

        self._primary_deliverable = (
            f"# Account research - {company}\n\n{data.get('summary')}\n\n"
            "## Recent news\n" + "\n".join(f"- {n}" for n in data.get("recent_news") or []) +
            "\n\n## Likely pains\n" + "\n".join(f"- {p}" for p in data.get("likely_pains") or []) +
            f"\n\n## Who to talk to\n{data.get('who_to_talk_to') or ''}\n\n"
            "## Personalisation hooks\n" + "\n".join(f"- {h}" for h in data.get("personalisation_hooks") or [])
        )
        self._auto_save(f"Prospect research '{company}': {(data.get('summary') or '')[:120]}")
        return (
            {"success": True, "company": company, "content": self._primary_deliverable,
             "instruction": "Show this full account research to the user."},
            {"type": "prospect_researched", "company": company, "agent": self.ROLE},
        )

    def _qualify_leads(self, args: dict):
        """Score leads - the ones in the pipeline, unless someone pasted a list.

        Qualification used to demand a pasted list, so the leads the SDR had researched
        minutes earlier had to be copied back in by hand to be scored, and the score then
        landed in a spreadsheet rather than on the lead. Two halves of one job, joined by
        the founder's clipboard.
        """
        leads = (args.get("leads") or "").strip()
        hint = args.get("criteria_hint") or ""
        stored: list[dict] = []
        if not leads:
            stored = self._pipeline_leads_awaiting_qualification()
            if not stored:
                return self._err(
                    "qualify_leads",
                    "No researched leads are waiting in the pipeline, and no list was "
                    "given. Run build_lead_list first, or paste the leads to score.",
                )
            leads = "\n".join(
                f"{r.get('company_name') or r.get('target_domain')}"
                f"{' - ' + r['notes'] if r.get('notes') else ''}" for r in stored
            )

        data = self._llm_json_ctx(
            f"Qualify and rank these leads{self._opt('extra criteria', hint)}:\n{leads[:2500]}\n"
            "Score each on fit, urgency, authority and budget signal (1-5 each) from what is "
            "known - do NOT invent facts; unknown scores get 3 with a note.\n"
            "Return JSON: {\"qualified\": [{\"lead\": str, \"fit\": int, \"urgency\": int, "
            "\"authority\": int, \"budget_signal\": int, \"total\": int, "
            "\"next_action\": str, \"notes\": str}]}",
            recall_query="lead qualification criteria icp",
            max_tokens=2400,
        )
        rowsd = data.get("qualified") or []
        if not rowsd:
            return self._empty_llm("qualify_leads")

        rowsd.sort(key=lambda r: -(r.get("total") or 0))
        rows = [[r.get("lead"), r.get("fit"), r.get("urgency"), r.get("authority"),
                 r.get("budget_signal"), r.get("total"), r.get("next_action"), r.get("notes")]
                for r in rowsd]
        self._publish_table("Qualified leads",
                            ["lead", "fit", "urgency", "authority", "budget_signal",
                             "total", "next_action", "notes"], rows)
        # The score belongs ON the lead, not only in a spreadsheet.
        #
        # A lead scored 4/20 and one scored 19/20 looked identical to everything downstream,
        # so outreach had no way to work the good ones first - the ranking existed for
        # exactly as long as somebody had the file open.
        scored = advanced = 0
        if stored:
            scored, advanced = self._write_back_scores(stored, rowsd)

        self._auto_save(f"Qualified {len(rowsd)} leads; top: {rowsd[0].get('lead')}")
        result = {"success": True, "qualified_count": len(rowsd), "top": self._sample(rowsd),
                  "source": "pipeline" if stored else "pasted list"}
        if stored:
            result["scores_saved"] = scored
            result["moved_to_qualified"] = advanced
            if scored < len(rowsd):
                result["instruction"] = (
                    f"Say plainly that {len(rowsd) - scored} score(s) could not be matched "
                    "back to a lead in the pipeline, so those leads still count as "
                    "unqualified however good the score looked here."
                )
        return (result, {"type": "leads_qualified", "count": len(rowsd),
                         "scores_saved": scored, "agent": self.ROLE})

    def _pipeline_leads_awaiting_qualification(self, limit: int = 60) -> list[dict]:
        """Researched leads nobody has judged yet."""
        try:
            from app.repositories.lead_repository import LeadRepository

            rows = LeadRepository().list_for_company(self.company_id, limit=400)
        except Exception as e:
            log.warning(f"pipeline leads unreadable: {e}")
            return []
        return [r for r in rows
                if (r.get("status") in ("researched", "new")) and not r.get("do_not_contact")
                ][:limit]

    def _write_back_scores(self, stored: list[dict], scored_rows: list[dict]) -> tuple[int, int]:
        """Attach each score to the lead it belongs to, and move the ones worth pursuing.

        Matched on the name the model was given, normalised - it is echoing back a string we
        handed it, so this is a lookup rather than a guess. A row that cannot be matched is
        counted and reported, never attached to whichever lead happens to be nearest.
        """
        from app.repositories.lead_repository import LeadRepository

        repo = LeadRepository()
        by_key = {}
        for r in stored:
            for key in (r.get("company_name"), r.get("target_domain")):
                if key:
                    by_key[" ".join(str(key).split()).lower()] = r

        saved = moved = 0
        for row in scored_rows:
            lead = by_key.get(" ".join(str(row.get("lead") or "").split()).lower())
            if not lead:
                continue
            total = row.get("total")
            patch = {"score": total if isinstance(total, int) else None,
                     "qualification": {k: row.get(k) for k in
                                       ("fit", "urgency", "authority", "budget_signal",
                                        "total", "next_action", "notes")}}
            if repo.update(lead["id"], self.company_id, patch):
                saved += 1
            # Scored and not worth pursuing is a real answer, and the lead should stop
            # appearing in "waiting to be qualified" either way.
            stage = "qualified" if (total or 0) >= 12 else "disqualified"
            if repo.advance_stage(lead["id"], self.company_id, stage,
                                  by=self.ROLE,
                                  note=str(row.get("next_action") or "")[:120]).get("ok"):
                moved += 1
        return saved, moved

    def _find_contacts(self, args: dict):
        """Company -> a person you can email, onto the lead that already exists.

        The bridge between research and outreach. Research produces companies; a send needs
        a named human with a working address, and until this ran the funnel could be built
        and never fed - `send_outreach_email` had nobody to send to.
        """
        import asyncio

        from app.repositories.lead_repository import LeadRepository
        from app.services.outreach.prospect_enrichment_service import ProspectEnrichmentService

        svc = ProspectEnrichmentService()
        provider = svc.available_provider(self.company_id)
        if not provider:
            return self._err(
                "find_contacts",
                "Neither Apollo nor Hunter is connected, so there is no way to turn a "
                "company into a contactable person. Nothing was invented - connect one in "
                "Integrations and run this again.",
            )

        repo = LeadRepository()
        named = (args.get("company") or "").strip()
        limit = int(args.get("limit") or 10)
        titles = args.get("titles") or []

        rows = repo.list_for_company(self.company_id, limit=500)
        if named:
            key = " ".join(named.split()).lower()
            targets = [r for r in rows
                       if key in " ".join(str(r.get("company_name") or "").split()).lower()]
            if not targets:
                return self._err("find_contacts",
                                 f"'{named}' is not in the pipeline. Research it first so "
                                 "the contact has a lead to attach to.")
        else:
            # Qualified only, and only where nobody has been found yet. Enriching a company
            # already disqualified is money spent on a lead nobody will work.
            targets = [r for r in rows
                       if r.get("status") == "qualified" and not r.get("email")
                       and not r.get("do_not_contact")][:limit]
            if not targets:
                return self._err(
                    "find_contacts",
                    "No qualified leads are waiting for a contact. Run qualify_leads first, "
                    "or name a company directly.",
                )

        found, no_listing, failed, rows_out = 0, [], [], []
        for lead in targets:
            domain = lead.get("target_domain") or ""
            name = lead.get("company_name") or domain
            try:
                res = asyncio.run(svc.find_contacts(
                    self.company_id, company_name=name, domain=domain,
                    titles=titles, limit=3))
            except Exception as e:
                log.warning(f"contact lookup failed for {name}: {e}")
                failed.append(name)
                continue
            if not res.get("success"):
                failed.append(f"{name} ({res.get('reason')})")
                continue
            contacts = res.get("contacts") or []
            if not contacts:
                # A provider having nobody listed is not the company having nobody, and the
                # difference is worth reporting rather than smoothing over.
                no_listing.append(name)
                continue

            best = contacts[0]
            verified = None
            if best.get("email"):
                try:
                    check = asyncio.run(svc.verify_email(self.company_id, best["email"]))
                    verified = check.get("verified") if check.get("checked") else None
                except Exception as e:
                    log.warning(f"verification failed for {best.get('email')}: {e}")
            out = svc.attach_to_lead(self.company_id, domain=domain, contact=best,
                                     provider=res.get("provider") or provider,
                                     verified=verified)
            if not out.get("ok"):
                failed.append(f"{name} ({out.get('reason')})")
                continue
            found += 1
            rows_out.append([name, best.get("name"), best.get("title"), best["email"],
                             {True: "verified", False: "undeliverable"}.get(verified,
                                                                            "not checked"),
                             len(contacts) - 1])

        if rows_out:
            self._publish_table(
                "Contacts found",
                ["company", "contact", "title", "email", "address", "others at this company"],
                rows_out)
        self._auto_save(f"Contacts found for {found} companies via {provider}")

        result = {"success": True, "provider": provider, "attached": found,
                  "no_listing": len(no_listing), "failed": len(failed),
                  "contacts": self._sample(rows_out)}
        notes = []
        if no_listing:
            notes.append(f"{len(no_listing)} company(ies) had nobody listed with this "
                         f"provider - that is not the same as having nobody: "
                         f"{', '.join(no_listing[:4])}")
        if failed:
            notes.append(f"{len(failed)} lookup(s) failed outright: {', '.join(failed[:4])}")
        unverified = [r for r in rows_out if r[4] != "verified"]
        if unverified:
            notes.append(f"{len(unverified)} address(es) are NOT verified - sending to dead "
                         "addresses is what gets a sending domain blacklisted, so say so "
                         "before anyone emails them")
        if notes:
            result["instruction"] = "Report these plainly: " + "; ".join(notes) + "."
        return (result, {"type": "contacts_found", "attached": found, "agent": self.ROLE})
