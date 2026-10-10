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

#: The four things a lead is judged on. Named once, because the scoring prompt, the
#: arithmetic and the write-back all have to agree on them or a dimension silently
#: stops counting.
_DIMENSIONS = ("fit", "urgency", "authority", "budget_signal")

#: The worst a dimension nobody could evidence is allowed to be worth. Used to ask what
#: a lead scores with no benefit of the doubt at all - see _verdict.
_NO_CREDIT = 1

#: Unchanged: the bar this tool already used. Kept exactly where it was so that adding
#: confidence changes WHICH leads get judged, never how hard it is to pass.
_QUALIFY_AT = 12


def _verdict(scores: dict, unknown: set) -> tuple[str, int]:
    """Qualified, disqualified, or not yet knowable - and the score with nothing assumed.

    The defect this replaces: every unscored dimension was quietly worth 3, four of those
    summed to exactly the pass mark, and a lead nobody had researched arrived at outreach
    looking like one that had been. Counting how many dimensions were evidenced was the
    obvious repair and the wrong one - a researched lead typically evidences fit and a
    timing signal and knows nothing about authority or budget, so any count high enough to
    stop the empty lead also stopped every real one. Swapping "everything passes" for
    "nothing passes" is not a fix, it just fails in the quieter direction.

    So the question is not how much we know but whether the guessing is what carried it:

      qualified      clears the bar even when every unknown is worth nothing
      disqualified   misses the bar even with every unknown scored generously
      needs_research the answer depends entirely on what we did not find out

    The middle case is the honest one and it had nowhere to go before: a lead that is
    neither passed to outreach on the strength of placeholders nor dropped for good
    because of them. It stays in the queue and gets asked again once something is known.
    """
    optimistic = sum(5 if d in unknown else v for d, v in scores.items())
    floor = sum(_NO_CREDIT if d in unknown else v for d, v in scores.items())
    if floor >= _QUALIFY_AT:
        return "qualified", floor
    if optimistic < _QUALIFY_AT:
        return "disqualified", floor
    return "needs_research", floor


#: How a route in ranks against no route. Used only for ORDER, never added to a score -
#: see the qualification prompt for why knowing somebody must not qualify them.
_REACH_RANK = {"strong": 3, "warm": 2, "weak": 1}

#: Which verdict a founder should read first. Qualified above unknown above rejected,
#: because a list sorted any other way asks them to skip past work they cannot do.
_VERDICT_RANK = {"qualified": 2, "needs_research": 1, "disqualified": 0}


def _only_from_evidence(leads: list[dict], evidence: str) -> tuple[list[dict], list[str]]:
    """Keep the companies the research actually names. Return the rest, so they can be said.

    THE PROMPT ALREADY SAID THIS AND THE PROMPT WAS NOT ENOUGH.

    `_llm_json_ctx` puts company context and recalled memory in front of the evidence, and
    to the model those blocks look the same. Measured on a live run: asked for recently
    funded B2B SaaS startups, it returned four companies - two were in the research, and
    two were names it had read in our OWN memory, one of them a lead from an earlier test
    whose why_fit it wrote as "Qualified lead in internal learning notes". Both were then
    given resolved domains and written to the pipeline as researched companies.

    That is the fabrication class this tool exists to avoid, arriving through the door
    memory opened - and it gets worse as memory fills, because every list this tool writes
    becomes a source of company names for the next one.

    So the rule is checked rather than asked for, the same lesson as every other guard
    here: memory says what a good lead LOOKS like, research says which companies EXIST.
    Compared on letters and digits alone, because "Hey Noah", "HeyNoah" and "HeyNoah Inc"
    are one company and three strings.
    """
    import re

    def key(text: str) -> str:
        return "".join(c for c in str(text or "").lower() if c.isalnum())

    squashed = key(evidence)

    def present(name: str) -> bool:
        """Whether the research names this company - two ways, and both are needed.

        A whole-word match is the honest test and it is the one that fails on spacing:
        "HeyNoah" and "Hey Noah" are one company written two ways, and research will use
        whichever the source did.

        Squashing the separators away fixes that and creates its own problem - with the
        spaces gone, a short name matches inside longer words, and "Rise" would be found
        in "enterprise" on every page about business software. So the squashed comparison
        is allowed only for names long enough that an accidental match is not a real risk.
        """
        if re.search(r"\b" + re.escape(name) + r"\b", evidence, re.IGNORECASE):
            return True
        k = key(name)
        return len(k) >= 6 and k in squashed

    kept, dropped = [], []
    for l in leads:
        name = str(l.get("company") or "").strip()
        if name and present(name):
            kept.append(l)
        elif name:
            dropped.append(name)
    if dropped:
        log.warning(f"lead list: {len(dropped)} company(ies) not found in the research, "
                    f"dropped: {', '.join(dropped[:5])}")
    return kept, dropped


def _route_note(route: dict | None) -> str:
    """The marker a lead carries into the scoring prompt when we know somebody there."""
    if not route:
        return ""
    return f" [WE KNOW SOMEONE HERE: {route.get('summary')}]"


def _band(total: int) -> str:
    """S to C, for a founder who has to pick what to work today.

    A number out of twenty does not rank anything by itself - 13 and 14 read as the same
    lead - and the band is where the boundary already sat: C is exactly the range this
    tool has always disqualified, so a band never disagrees with the stage beside it.
    """
    if total >= 17:
        return "S"
    if total >= 14:
        return "A"
    if total >= _QUALIFY_AT:
        return "B"
    return "C"


class SalesDevelopmentRep(ContentBaseAgent):

    ROLE = "sales_development_rep"
    _READ_ONLY_TOOLS = ("define_icp", "research_prospect", "find_contacts")
    _DRAFTING_TOOLS = ContentBaseAgent._DRAFTING_TOOLS | {"build_lead_list", "qualify_leads"}
    # Their work names people to reach - see EmployeeAgent._NAMES_PEOPLE.
    _NAMES_PEOPLE = True
    # A lead list is read out of search results, and the company profile goes in front
    # of them. At the base 7,000 characters the research was cut to the first one or two
    # results - measured: four segments in a row came back empty, the SDR then wrote a
    # list of its own that never reached the pipeline, and the pipeline stayed at zero.
    _EVIDENCE_CHARS = 18000

    def _tools(self):
        # Research/qualification is internal work. Missing evidence is a tool result,
        # not an approval for the founder to rubber-stamp before we read the pipeline.
        return [t for t in super()._tools()
                if t.get("function", {}).get("name") != "request_approval"]

    def _execute(self, name, args, delegations):
        if name == "request_approval":
            return ({"error": "Research and qualification do not need approval.",
                     "instruction": "Read the existing pipeline with qualify_leads or "
                                    "find_contacts as appropriate. Report an empty pipeline "
                                    "or missing connection from that tool's result. "
                                    "Use clarify only for facts the tools cannot read."},
                    {"type": "error", "tool": name,
                     "message": "SDR internal work does not require approval"})
        return super()._execute(name, args, delegations)

    def _specialty_brief(self) -> str:
        return (
            "You are the Sales Development Rep - FIND and QUALIFY prospects, don't pitch them.\n"
            "DO NOT: write outreach copy (outreach specialist), run demos/proposals "
            "(account executive), or pipeline analytics (sales analyst).\n"
            "DO: ideal customer profiles, researched lead lists, deep account research, "
            "lead qualification and scoring, buying-signal spotting.\n"
            "After qualification, run find_contacts for leads missing an address. "
            "Hand qualified, contactable leads to the outreach specialist (Casey), who owns "
            "initial emails and automated follow-ups via configure_sales_automation. "
            "Do not claim an email was sent just because a lead was captured.\n"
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
                "likely pains, who to talk to, and 2-3 personalisation hooks. Live research. "
                "Pass the company's site as domain whenever it is known: the research is "
                "anchored on it, so news about a similarly named company is not mistaken "
                "for theirs.",
                {
                    "company_name": {"type": "string"},
                    "domain": {"type": "string",
                               "description": "Their website, e.g. acme.com - from the lead"},
                    "focus": {"type": "string", "description": "What we want from them (optional)"},
                },
                ["company_name"],
            ),
            tool(
                "find_contacts",
                "Turn qualified companies into the people to reach, attached to the lead "
                "already in the pipeline. With Apollo or Hunter connected that is a named "
                "buyer and a verified address. With neither, it reads each company's own "
                "public pages and returns who they name there - an address only where the "
                "page prints one, never one built from a name. This is the ONLY way a "
                "person or an address gets onto a lead: never write one in yourself. Run "
                "it after qualification: a company already disqualified is not worth "
                "finding a contact for.",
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

    def _plan_prospect_search(self, segment: str, signals: list | None = None,
                              searches: list | None = None) -> dict:
        """Where to look for buyers, worked out for THIS company - not a list in code.

        It used to be a list: seven software categories rotated by weekday, searched as
        '<category> "contact us" "email"'. That finds companies whose sites print an
        address, which is a different thing from companies that need what we sell - and it
        only ever made sense for one workspace. Measured: half the leads were helpdesk
        vendors, eight were enterprises with sales teams of their own, and none replied.
        A researcher decides from what the company sells who feels the need, what that
        looks like from outside, and searches for that.
        """
        given = [str(s).strip() for s in (searches or []) if str(s).strip()]
        plan = {"signals": [str(s) for s in (signals or []) if str(s).strip()],
                "buyer_role": "", "searches": given[:6]}
        if given:
            return plan
        try:
            from app.services.departments.learning import outreach_lines, outreach_record
            learned = outreach_lines(outreach_record(self.company_id))
        except Exception as e:
            log.warning(f"[SDR] outreach record unavailable: {e}")
            learned = ""
        data = self._llm_json_ctx(
            f"Plan where to find companies that would buy from US, in the segment "
            f"'{segment}'. What we sell is in the context above - work from that, not from "
            "the wording of the segment.\n"
            "1. signals: 2-4 situations a company in this segment is in when it needs what we "
            "sell NOW. Each must be visible from outside, on the open web, about that one "
            "company - something it publishes or that is published about it. The category it "
            "belongs to is not a signal.\n"
            "2. buyer_role: who at such a company decides to buy what we sell.\n"
            "3. searches: 4-6 web searches, each meant to surface individual companies of this "
            "segment that show one of those signals. Give each in two parts:\n"
            "   - business: what kind of company the BUYER is, named by what IT sells or does "
            "for its own customers. Never name it by what we sell: words for our own product "
            "category find the companies that sell it - our competitors - not our buyers.\n"
            "   - sign: the signal, as that company would announce it about itself - hiring for "
            "the work we would do, a launch, a raise, an expansion. What a company says about "
            "itself names it; a search for a problem returns vendors writing about it.\n"
            "   - phrase: at most one short exact phrase, or empty.\n"
            "Review sites, directories, agencies and articles about a category name no buyers. "
            "LinkedIn is not a source we read, so do not aim a search at it.\n"
            + (f"Signals already named: {'; '.join(plan['signals'])}\n" if plan["signals"] else "")
            + (f"What our own emails have led to so far - lean toward what got answers, and "
               f"do not repeat a search that only found companies that stayed silent once "
               f"there are enough of them to mean something:\n{learned}\n" if learned else "")
            + 'Return JSON: {"signals": [str], "buyer_role": str, '
              '"searches": [{"business": str, "sign": str, "phrase": str}]}',
            recall_query=f"who buys from us {segment}",
            max_tokens=1600,
            critique_copy=False,
        )
        # Assembled here, not written by the model: asked in prose for "at most one quoted
        # phrase", it stacked four exact phrases half the time and those searches matched
        # nothing. As two fields, the shape of a working query is not the model's to break.
        searches = []
        for s in data.get("searches") or []:
            if isinstance(s, dict):
                words = " ".join(str(s.get(k) or "").replace('"', " ").strip()
                                 for k in ("business", "sign", "words"))
                phrase = str(s.get("phrase") or "").replace('"', " ").strip()
                query = " ".join(p for p in (words, f'"{phrase}"' if phrase else "") if p)
            else:
                query = str(s).strip()
            if query:
                searches.append(" ".join(query.split()))
        plan["signals"] = plan["signals"] or [str(s) for s in data.get("signals") or []
                                              if str(s).strip()][:4]
        plan["buyer_role"] = str(data.get("buyer_role") or "").strip()[:120]
        # Without a plan the segment itself is still a search - weaker, never empty.
        plan["searches"] = searches[:6] or [segment, f"{segment} company"]
        log.info(f"[SDR] search plan for '{segment[:60]}': {plan['searches']}")
        return plan

    def _build_lead_list(self, args: dict):
        segment = (args.get("segment") or "").strip()
        if not segment:
            return self._err("build_lead_list", "segment required")
        try:
            count = max(1, min(100, int(args.get("count") or 10)))
        except (TypeError, ValueError):
            return self._err('build_lead_list', 'count must be an integer')
        signals = args.get("signals") or []

        excluded = [str(d).strip().lower() for d in args.get("exclude_domains") or []
                    if isinstance(d, str) and d.replace(".", "").replace("-", "").isalnum()]
        omit = "".join(f" -site:{d}" for d in excluded[:8])
        plan = self._plan_prospect_search(segment, signals, args.get("searches"))
        signals = plan["signals"]
        evidence = self.web_research([q + omit for q in plan["searches"]], factual=True)
        # A refused search account comes back as text inside the evidence, the model finds no
        # companies in it, and the run used to be recorded as "no matches" - which read as
        # "this market is empty" while the real reason was a used-up search plan.
        from app.core.tavily_client import unavailable_reason
        blocked = unavailable_reason()
        if blocked:
            return ({"success": False, "segment": segment, "error": blocked,
                     "searches": plan["searches"]},
                    {"type": "lead_list_empty", "segment": segment, "agent": self.ROLE})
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
            "They must BE members of the requested buyer segment. An agency, consultant, "
            "directory or vendor serving that segment is not a member of it. Skip them.\n"
            f"Do not return accounts already in the pipeline: {', '.join(excluded) or 'none supplied'}.\n"
            "A LEAD IS A COMPANY THAT COULD BUY FROM US. A company that sells what we sell "
            "is a competitor, not a lead - leave it out, however well it matches the words "
            "of the segment. Compare actual core products: sharing a SaaS category or a "
            "single feature does not establish competition. why_fit identifies a plausible "
            "use case from evidence; do not invent buying intent or require evidence of "
            "a purchase decision before a first discovery conversation.\n"
            "Within the confirmed segment, prioritise first the accounts the evidence shows "
            "in one of the signals above - that is the reason they would talk to us now - "
            "then reachable, founder-led or lean ones. A company far too large to buy from a "
            "company like ours is a poor lead even when it matches the category. These are "
            "prioritisation preferences, not new exclusion criteria. Choose the strongest "
            "supported accounts across all search results rather than simply the first "
            "familiar enterprise names.\n"
            f"The person to reach is {plan['buyer_role'] or 'whoever would decide to buy'}.\n"
            "why_now is the sign in the evidence that THIS company needs it now, in a few "
            "words with what the evidence says; leave it empty when the evidence shows none - "
            "never infer one from the category.\n"
            "Frame entry_angle as a discovery question. Do not promise integrations or "
            "capabilities of our product that the supplied context does not establish.\n"
            "Include the company's own website domain where the evidence shows it - it is "
            "how the same company is recognised next time, since a name is not: 'Acme', "
            "'Acme Ltd' and 'ACME Trailers' are three strings and one business. Leave it "
            "out rather than guess one.\n"
            "Return JSON: {\"leads\": [{\"company\": str, \"domain\": str (or omit), "
            "\"why_fit\": str (the signal from evidence), \"why_now\": str, \"buyer_role\": str, "
            "\"entry_angle\": str, \"priority\": str, "
            "\"sells_what_we_sell\": \"yes|no\" (does its own core product do any one of the "
            "main jobs ours does? A company that sells a job does not buy it. Funding or "
            "growth plans do not change the answer)}]}",
            evidence,
            recall_query=f"lead list {segment}",
            max_tokens=2800,
        )
        raw_leads = data.get("leads")
        if raw_leads == []:
            return ({"success": True, "segment": segment, "lead_count": 0,
                     "new_leads": 0, "already_known": 0, "leads": [],
                     "note": "Research completed, but no evidence-backed companies in the "
                             "requested buyer segment were found. No leads were invented."},
                    {"type": "lead_list_empty", "segment": segment, "agent": self.ROLE})
        leads = [r for r in raw_leads if isinstance(r, dict)] if isinstance(raw_leads, list) else []
        if not leads:
            return self._empty_llm("build_lead_list")
        # Asked in prose to leave competitors out, the model kept them in with a reason -
        # "raised a Series A, so it needs to scale go-to-market". Asked as its own field,
        # the answer is the model's and the consequence is code's. The account's own site
        # is checked again before any email (prospect_identity) - a snippet is thin evidence.
        competitors = [l.get("company") for l in leads
                       if str(l.get("sells_what_we_sell") or "").strip().lower() == "yes"]
        leads = [l for l in leads
                 if str(l.get("sells_what_we_sell") or "").strip().lower() != "yes"]
        if not leads:
            return ({"success": True, "segment": segment, "lead_count": 0, "new_leads": 0,
                     "already_known": 0, "leads": [], "competitors_left_out": competitors,
                     "note": "Every company found sells what we sell - competitors, not "
                             "buyers. None were added. The searches need to name buyers by "
                             "their own business."},
                    {"type": "lead_list_empty", "segment": segment, "agent": self.ROLE})

        leads, invented = _only_from_evidence(leads, evidence)
        leads = leads[:count]
        if not leads:
            return ({"success": False, "segment": segment,
                     "error": "Every company returned was absent from the research - none "
                              "were kept. Narrow or change the segment and retry.",
                     "not_in_evidence": invented},
                    {"type": "lead_list_empty", "segment": segment, "agent": self.ROLE})

        # Identity is established before anything is stored - see _resolve_domains.
        resolved, attempted = self._resolve_domains(leads, segment=segment)
        warm = self._attach_warm_paths(leads)

        rows = [[l.get("company"), l.get("domain"), l.get("warm_path") or "-",
                 l.get("why_now") or "-", l.get("why_fit"), l.get("buyer_role"),
                 l.get("entry_angle"), l.get("priority")] for l in leads]
        self._publish_table(f"Lead list - {segment}",
                            ["company", "domain", "warm_path", "why_now", "why_fit",
                             "buyer_role", "entry_angle", "priority"], rows)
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
                # The reason to write now goes first: the first-email writer is handed the
                # start of this note, and an email that opens on their situation is the
                # difference between outreach and a broadcast about us.
                why_now = str(l.get("why_now") or "").strip()
                why_fit = str(l.get("why_fit") or "").strip()
                note = f"Why now: {why_now}. Fit: {why_fit}" if why_now else why_fit
                row = repo.upsert_researched(
                    self.company_id,
                    {"company": l.get("company"), "target_domain": l.get("domain"),
                     "why_fit": note, "source_detail": f"lead list: {segment}"},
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
                  **({"competitors_left_out": competitors} if competitors else {}),
                  "new_leads": stored, "already_known": already_known,
                  "note": "Roles given, not personal emails - enrich via connected tools "
                          "before sending."}
        notes: list[str] = []
        if invented:
            result["not_in_evidence"] = invented
            notes.append(
                f"Say that {len(invented)} name(s) the model produced were not in the "
                "research at all and were dropped rather than listed - they came from our "
                "own notes, not from anything found about this segment."
            )
        # A LEAD WE ALREADY HAVE A ROUTE INTO IS NOT THE SAME LEAD, and the founder has to
        # hear that first - it changes what they do today, where the rest of the row only
        # changes how they feel about it.
        if warm:
            result["warm_paths"] = warm
            notes.append(
                f"Lead with the {len(warm)} company(ies) we already know someone at, and "
                "name the person and the evidence for each - that is a warm introduction "
                "rather than a cold email, and it is the most useful thing in this list."
            )
        # A write that failed silently looks exactly like one that worked, and the founder
        # would go on believing these leads are being tracked.
        if unstorable:
            result["not_stored"] = unstorable
            notes.append(
                f"Say plainly that {unstorable} of these {len(leads)} leads could NOT be "
                "saved to the pipeline, so they exist only in this spreadsheet and nothing "
                "will track what happens to them."
            )
        # A lead with no domain is not a failure, but it is a lead nothing can recognise
        # again - so it is reported rather than left to look identical to the rest.
        no_domain = sum(1 for l in leads if not str(l.get("domain") or "").strip())
        if attempted:
            result["domains_resolved"] = resolved
        if no_domain:
            result["without_domain"] = no_domain
            notes.append(
                f"Mention that {no_domain} of these {len(leads)} companies could not be "
                "pinned to their own website, so if the same company turns up in a later "
                "search it will be stored a second time rather than recognised."
            )
        if notes:
            result["instruction"] = " ".join(notes)
        return (result, {"type": "lead_list_built", "segment": segment,
                         "new_leads": stored, "domains_resolved": resolved,
                         "agent": self.ROLE})

    def _resolve_domains(self, leads: list[dict], *, segment: str = "",
                         cap: int = 15) -> tuple[int, int]:
        """Establish each company's own domain - the identity a researched lead is keyed on.

        The list prompt asks for the domain "where the evidence shows it", and a segment
        search almost never shows it. Measured on a live run of this tool, three queries
        returned four sources - axios.com twice, bwdisrupt.com, techtimes.com - and not one
        company's own site: the evidence for "who was funded recently" is articles ABOUT
        companies, so the only URLs in it belong to the trade press. Asked for a fact that
        was not in front of it, the model did the right thing and returned nothing, and
        every lead landed with target_domain NULL - the column `upsert_researched` dedupes
        on, and the key any later CRM or relationship lookup has to join on.

        A fact the research was never shaped to find cannot be prompted into existence, so
        identity gets its own step rather than riding along as a side effect of a segment
        search: one targeted lookup per company, in `factual` mode because a company's own
        site scores nothing on our alignment re-rank and is exactly the page wanted.

        THREE RULES, AND THE LAST TWO ARE THE ONES THAT MATTER. The model may answer "I
        don't know" - a lead with no domain merely cannot be deduped. A domain it returns
        is kept only if it appears among the URLs that lookup actually found, so a guessed
        domain cannot pass as a found one. And WHAT THE COMPANY DOES travels with the name,
        because grounding alone does not settle identity: asked for "NeoGeo", an Indian
        geospatial startup, the first pass returned neo-geo.com - the retro games console -
        and that domain was genuinely in the search results, so every check passed and the
        lead was still wrong. A name is not unique across the world's businesses, so the
        judgement needs the same context a human would use.

        Not knowing is recoverable. A confident wrong identity is not: it merges two
        businesses into one lead and every number downstream inherits the error.
        """
        from concurrent.futures import ThreadPoolExecutor

        from app.repositories.lead_repository import _domain_of

        need = [l for l in leads if not str(l.get("domain") or "").strip()][:cap]
        need = [l for l in need if str(l.get("company") or "").strip()]
        names = [str(l["company"]).strip() for l in need]
        if not names:
            return 0, 0
        # What each company is known to do - the only thing that separates one "NeoGeo"
        # from another. Falls back to the segment when research said nothing specific.
        about = {str(l["company"]).strip():
                 str(l.get("why_fit") or l.get("entry_angle") or segment or "").strip()
                 for l in need}

        def look(company: str) -> tuple[str, dict]:
            """Two queries, because no single phrasing covers both cases.

            Measured against this workspace: "<name> official website" is the only phrasing
            of three that surfaced stripe.com and lissun.app at all - describing the company
            instead returns the trade press writing about it. But that same query answers a
            shared name with its FAMOUS holder: for "NeoGeo" it returns the games console,
            never the Indian geospatial startup we were actually researching. Pairing it
            with what research said the company does is what surfaced neogeoinfo.com.

            So both run and the candidates are pooled. Neither query decides anything - the
            judgement below does, holding the description beside the URLs.
            """
            urls: list[str] = []
            descriptions = []
            queries = [f"{company} official website"]
            described = (about.get(company) or "").strip()
            if described:
                queries.append(f"{company} {described}")
            for q in queries:
                try:
                    out = self._search.search(self.company_id, q, max_results=5, factual=True)
                    urls += [i.get("url") for i in (out.get("items") or []) if i.get("url")]
                    descriptions += [f"{i.get('url')}: {i.get('title', '')}\n"
                                     f"{str(i.get('content') or '')[:900]}"
                                     for i in out.get("items") or [] if i.get("url")]
                except Exception as e:                   # one bad lookup is not a failed list
                    log.warning(f"domain lookup '{q}' failed: {e}")
            seen: set[str] = set()
            keep: list[str] = []
            for u in urls:                               # one entry per host, order kept
                host = _domain_of(u)
                if host and host not in seen:
                    seen.add(host)
                    keep.append(u)
            return company, {"urls": keep, "descriptions": list(dict.fromkeys(descriptions))}

        with ThreadPoolExecutor(max_workers=min(len(names), 4)) as ex:
            found = dict(ex.map(look, names))

        evidence = "\n".join(
            f"{n} - known to be: {about.get(n) or 'unknown'}\n"
            f"    urls: {', '.join(found[n]['urls']) or '(nothing found)'}\n"
            + "\n".join(found[n]["descriptions"])
            for n in names)
        data = self._llm_json_ctx(
            "For each company below, give the domain of THEIR OWN website.\n"
            "A page ABOUT a company is not their website: a news article, a funding "
            "announcement, a directory or listing, a marketplace, an app store or a social "
            "profile all belong to whoever publishes them, not to the company being written "
            "about. Where a company's own site is not among its URLs, return null - that is "
            "a normal and useful answer. Never derive a domain from the company's name; a "
            "guessed domain is indistinguishable from a found one and quietly turns two "
            "businesses into one lead.\n"
            "Each company is described by what it is KNOWN TO DO. A site can carry the "
            "right name and belong to an entirely unrelated business - the same name is "
            "reused across industries and countries - so accept a domain only when the "
            "site is plainly that same company, and return null when the name matches but "
            "the business does not.\n"
            "Use the search titles and page descriptions below to establish the business. "
            "A list ranking founders is not a description of their product. When the "
            "known description is insufficient, require evidence that the site belongs "
            f"to a member of this buyer segment: {segment or 'the described business'}. "
            "Do not infer the industry from the domain or company name alone.\n"
            "Return JSON: {\"domains\": [{\"company\": str, \"domain\": str or null}]}",
            evidence,
            max_tokens=900,
            include_company_context=False,
            critique_copy=False,
        )

        by_key = {" ".join(n.split()).lower(): n for n in names}
        picked: dict[str, str] = {}
        for row in (data.get("domains") or []):
            name = by_key.get(" ".join(str(row.get("company") or "").split()).lower())
            dom = _domain_of(row.get("domain"))
            if not (name and dom):
                continue
            # Grounded in what the lookup actually returned, or dropped. This is the whole
            # difference between a domain that was found and one that was invented.
            if dom not in {_domain_of(u) for u in found[name]["urls"]}:
                log.info(f"domain '{dom}' for '{name}' not in its search results - dropped")
                continue
            picked[name] = dom

        resolved = 0
        for l in need:
            dom = picked.get(str(l.get("company") or "").strip())
            if dom:
                l["domain"] = dom
                resolved += 1
        log.info(f"domain resolution: {resolved}/{len(names)} companies pinned")
        return resolved, len(names)

    def _attach_warm_paths(self, leads: list[dict]) -> list[dict]:
        """For each lead we could pin to a domain, whether we already know somebody there.

        THE POINT OF THE WHOLE PIPELINE ARRIVES HERE. Research finds companies; a domain
        makes them identifiable; this asks the one question that changes what the founder
        does next - is there a person on the other side who already knows us. An entry
        angle a model invented ("highlight AI-driven operational efficiencies") and "Priya
        replied to you in March" are not two versions of the same field.

        Reads only what three passes already recorded - mail received, mail sent, meetings
        attended - so it costs a query and no research. A lead with no domain is skipped
        rather than matched on name: "Acme" resolving to the wrong Acme would introduce
        the founder to a stranger as though they were a contact.
        """
        found: list[dict] = []
        try:
            from app.services.relationships.warm_path import WarmPath

            finder = WarmPath()
        except Exception as e:
            log.warning(f"warm paths unavailable: {e}")
            return found

        for l in leads:
            domain = str(l.get("domain") or "").strip()
            if not domain:
                continue
            try:
                path = finder.for_lead(self.company_id, domain)
            except Exception as e:                   # never costs the list
                log.warning(f"warm path failed for {domain}: {e}")
                continue
            if not path.get("has_path"):
                continue
            l["warm_path"] = path["summary"]
            l["warm_strength"] = path["strength"]
            # The angle IS the relationship now. The model's guess stays visible beside it
            # rather than being deleted, because a warm path tells you who to ask and not
            # what to say.
            found.append({"company": l.get("company"), "domain": domain,
                          "strength": path["strength"], "who": path["summary"]})
        if found:
            log.info(f"warm paths: {len(found)} of {len(leads)} leads have a route in")
        return found

    def _research_prospect(self, args: dict):
        company = (args.get("company_name") or "").strip()
        if not company:
            return self._err("research_prospect", "company_name required")
        focus = args.get("focus") or ""

        # WHO THIS IS COMES FROM THEIR OWN SITE, NOT FROM THEIR NAME.
        #
        # Searched by name alone, "Northwind Logistics" came back with another Northwind's
        # $219M construction loan, written up as this lead's news and offered as a hook for
        # the follow-up. A name is shared by many businesses; a domain is not. So when the
        # lead has one, its own site is read first and is what everything else is checked
        # against - and when that site cannot be read, nothing found by name is used.
        from app.repositories.lead_repository import _domain_of
        from app.services.outreach.public_contacts import read_page

        domain = _domain_of(args.get("domain") or "")
        site = ""
        if domain:
            page = read_page("https://" + domain)
            site = (page or {}).get("text", "")[:6000]
            if not site:
                return (
                    {"success": True, "company": company, "identified": False,
                     "message": f"{domain} could not be read, and a search by the name "
                                f"'{company}' cannot tell this company from others with a "
                                "similar name - so nothing from the web was used for it.",
                     "instruction": "Say plainly that this account could not be "
                                    "identified online. Work only from what the pipeline "
                                    "already holds about it; do not describe their news, "
                                    "plans or pains."},
                    {"type": "prospect_unidentified", "company": company, "agent": self.ROLE},
                )

        evidence = self.web_research([
            f"{company} {domain} news 2026".replace("  ", " "),
            f"{company} {domain} products business model".replace("  ", " "),
            f"{company} challenges growth plans",
        ])
        if site:
            evidence = (f"THEIR OWN SITE ({domain}) - this is who the company is:\n{site}\n\n"
                        f"SEARCH RESULTS - about this company only where they fit the site "
                        f"above:\n{evidence}")
        data = self._llm_json_ctx(
            f"Account research on '{company}'{self._opt('our goal', focus)}. "
            "Use the evidence - mark anything uncertain as 'unverified'. "
            "A search result about a business with a similar name is a different business: "
            "keep only what clearly fits what this company's own site says it is, and leave "
            "the rest out.\n"
            "Return JSON: {\"summary\": str, \"recent_news\": [str], \"likely_pains\": [str], "
            "\"who_to_talk_to\": str, \"personalisation_hooks\": [str], \"risks\": str}",
            evidence,
            recall_query=f"prospect research {company}",
            max_tokens=2000,
        )
        if not data.get("summary"):
            return self._empty_llm("research_prospect")

        piece = self._add_deliverable(
            f"# Account research - {company}\n\n{data.get('summary')}\n\n"
            "## Recent news\n" + "\n".join(f"- {n}" for n in data.get("recent_news") or []) +
            "\n\n## Likely pains\n" + "\n".join(f"- {p}" for p in data.get("likely_pains") or []) +
            f"\n\n## Who to talk to\n{data.get('who_to_talk_to') or ''}\n\n"
            "## Personalisation hooks\n" + "\n".join(f"- {h}" for h in data.get("personalisation_hooks") or [])
        )
        self._auto_save(f"Prospect research '{company}': {(data.get('summary') or '')[:120]}")
        return (
            {"success": True, "company": company, "content": piece,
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
        by_route: dict = {}          # lead name/domain -> the route in, where there is one
        if not leads:
            stored = self._pipeline_leads_awaiting_qualification()
            if not stored:
                return self._err(
                    "qualify_leads",
                    "No researched leads are waiting in the pipeline, and no list was "
                    "given. Run build_lead_list first, or paste the leads to score.",
                )
            routes = self._routes_in(stored)
            # Keyed the way the model will echo the lead back: on the exact string it was
            # handed. Same lookup `_write_back_scores` does, and for the same reason - it
            # is a lookup of our own text, not a guess about a name.
            for r in stored:
                path = routes.get(r["id"])
                if not path:
                    continue
                by_route[str(r['id'])] = path
                for key in (r.get("company_name"), r.get("target_domain")):
                    if key:
                        by_route[" ".join(str(key).split()).lower()] = path
            leads = "\n".join(
                f"[lead_id={r['id']}] {r.get('company_name') or r.get('target_domain') or r.get('email') or r.get('name')}"
                f"{' - ' + r['notes'] if r.get('notes') else ''}"
                f"{' - inquiry: ' + r['message'] if r.get('message') else ''}"
                f"{_route_note(routes.get(r['id']))}"
                for r in stored
            )

        data = self._llm_json_ctx(
            f"Qualify and rank these leads{self._opt('extra criteria', hint)}:\n{leads[:2500]}\n"
            "Score each on fit, urgency, authority and budget signal (1-5 each) from what is "
            "known - do NOT invent facts.\n"
            "Where what you were given does not establish a dimension, still give your best "
            "neutral estimate AND name that dimension in \"unknown\". A dimension counts as "
            "known only when something in front of you actually shows it - an estimate is "
            "not knowledge, and a lead nobody has researched must not end up reading like "
            "one that was researched and scored well.\n"
            "Some leads are marked WE KNOW SOMEONE HERE. That is a real contact of ours "
            "with the evidence beside it, and it does not make the company a better fit - "
            "it makes them REACHABLE. So it must not move fit, urgency, authority or "
            "budget: a company we happen to know somebody at is not thereby a better "
            "customer, and letting it lift the score would quietly qualify leads on "
            "who we know rather than who needs this.\n"
            "Let it decide next_action instead. Where there is a route in, the next "
            "step is to ask that person by name - never a cold email to a company we "
            "could be introduced into.\n"
            "Echo the exact lead_id when provided; never merge different people at one company.\n"
            "Return JSON: {\"qualified\": [{\"lead\": str, \"lead_id\": str (when provided), \"fit\": int, \"urgency\": int, "
            "\"authority\": int, \"budget_signal\": int, "
            "\"unknown\": [str] (names of the dimensions with no evidence), "
            "\"next_action\": str, \"notes\": str}]}",
            recall_query="lead qualification criteria icp",
            max_tokens=2400,
        )
        raw_rows = data.get("qualified")
        rowsd = [r for r in raw_rows if isinstance(r, dict) and r.get('lead')] if isinstance(raw_rows, list) else []
        if not rowsd:
            return self._empty_llm("qualify_leads")

        # The total is summed here, not taken from the model. A returned total that
        # disagrees with its own four dimensions is not a rounding difference - it is the
        # number every stage decision below is made on.
        for r in rowsd:
            reported = r.get("unknown")
            unknown = ({str(u).strip().lower() for u in reported}
                       if isinstance(reported, list) else set(_DIMENSIONS))
            unknown &= set(_DIMENSIONS)
            for d in _DIMENSIONS:
                v = r.get(d)
                if type(v) is not int or not 1 <= v <= 5:
                    unknown.add(d)
                    r[d] = 3
                else:
                    r[d] = v
            r["total"] = sum(r[d] for d in _DIMENSIONS)
            r["unknown"] = sorted(unknown)
            r["evidenced"] = len(_DIMENSIONS) - len(unknown)
            r["verdict"], r["floor"] = _verdict({d: r[d] for d in _DIMENSIONS}, unknown)
            # A band is a claim about a lead, so it is withheld where the verdict turned
            # on what we do not know: "S" and "S, but nobody looked" read identically once
            # a founder sorts by it, and the sorting is the entire point of a band.
            r["band"] = "?" if r["verdict"] == "needs_research" else _band(r["total"])
            # Reachability, carried beside the score and never inside it.
            route = (by_route.get(str(r.get('lead_id') or ''))
                     or by_route.get(" ".join(str(r.get("lead") or "").split()).lower()))
            r["reach"] = route["strength"] if route else "-"
            r["warm_path"] = route["summary"] if route else ""
            if r['verdict'] == 'needs_research':
                gaps = ', '.join(r['unknown'])
                r['next_action'] = (f"Use the warm introduction ({route['summary']}) to clarify {gaps}."
                                    if route else f"Research {gaps} before passing this lead to outreach.")

        # WHAT A FOUNDER SHOULD READ FIRST, in order: the verdict, then whether there is a
        # way in, then the score. Reachability sorts but never scores - two leads that fit
        # equally well are not equally workable this morning, and the one with a person
        # behind it is the one an hour buys something on.
        rowsd.sort(key=lambda r: (_VERDICT_RANK.get(r["verdict"], 0),
                                  _REACH_RANK.get(r.get("reach"), 0),
                                  r["total"]), reverse=True)
        rows = [[r.get("lead"), r.get("band"), r.get("reach"),
                 f"{r.get('evidenced')}/{len(_DIMENSIONS)}",
                 r.get("fit"), r.get("urgency"), r.get("authority"),
                 r.get("budget_signal"), r.get("total"), r.get("warm_path") or "-",
                 r.get("next_action"), r.get("notes")]
                for r in rowsd]
        self._publish_table("Qualified leads",
                            ["lead", "band", "reach", "evidenced", "fit", "urgency",
                             "authority", "budget_signal", "total", "warm_path",
                             "next_action", "notes"], rows)
        # The score belongs ON the lead, not only in a spreadsheet.
        #
        # A lead scored 4/20 and one scored 19/20 looked identical to everything downstream,
        # so outreach had no way to work the good ones first - the ranking existed for
        # exactly as long as somebody had the file open.
        scored = advanced = held = 0
        if stored:
            scored, advanced, held = self._write_back_scores(stored, rowsd)

        self._auto_save(f"Scored {len(rowsd)} leads; "
                        f"{sum(r['verdict'] == 'qualified' for r in rowsd)} qualified")
        result = {"success": True, "scored_count": len(rowsd),
                  "qualified_count": sum(r['verdict'] == 'qualified' for r in rowsd),
                  "disqualified_count": sum(r['verdict'] == 'disqualified' for r in rowsd),
                  "needs_research": sum(r['verdict'] == 'needs_research' for r in rowsd),
                  "top": self._sample(rowsd),
                  "source": "pipeline" if stored else "pasted list"}
        result["bands"] = {b: sum(1 for r in rowsd if r.get("band") == b)
                           for b in ("S", "A", "B", "C", "?")
                           if any(r.get("band") == b for r in rowsd)}
        notes: list[str] = []
        # THE MOST ACTIONABLE THING IN THE LIST, said first.
        #
        # A band tells a founder which leads are worth an hour. A route in tells them which
        # hour to spend first, and it is the one fact here that nobody could have looked up
        # - it came out of their own mail and meetings. Buried in a column it gets skimmed
        # past; a lead scored A that we can be introduced into is a different instruction
        # from a lead scored A that we cannot.
        # NOT ONLY THE QUALIFIED ONES, and the first live run is why.
        #
        # Filtered to `qualified`, this reported nothing: the three leads we had a real
        # contact at all came back `needs_research`, because a researched lead knows fit
        # and timing and nothing about authority or budget. That is exactly backwards. A
        # company we know somebody at and know little about is the easiest gap in the list
        # to close - asking them IS the research, and it takes one message instead of an
        # afternoon. Only a lead already judged not worth pursuing has nothing to gain
        # from an introduction.
        reachable = [r for r in rowsd
                     if r.get("warm_path") and r.get("verdict") != "disqualified"]
        if reachable:
            result["with_a_route_in"] = [
                {"lead": r.get("lead"), "reach": r.get("reach"),
                 "verdict": r.get("verdict"), "who": r.get("warm_path")}
                for r in reachable]
            unknown = sum(1 for r in reachable if r["verdict"] == "needs_research")
            notes.append(
                f"Open with the {len(reachable)} lead(s) we already have a route into, "
                "naming the person and the evidence for each - those are introductions to "
                "ask for rather than cold emails to write."
                + (f" {unknown} of them are the ones we could not score for lack of "
                   "information, so say that the person we know there is the fastest way "
                   "to settle it." if unknown else "")
            )
        if stored:
            result["scores_saved"] = scored
            result["moved_to_qualified"] = advanced
            if held:
                result["needs_research"] = held
                notes.append(
                    f"Say that {held} lead(s) were NOT judged either way - too little is "
                    "known about them to score honestly, so they stay in the queue rather "
                    "than being passed to outreach or dropped. Name what would settle it."
                )
            if scored < len(rowsd):
                notes.append(
                    f"Say plainly that {len(rowsd) - scored} score(s) could not be matched "
                    "back to a lead in the pipeline, so those leads still count as "
                    "unqualified however good the score looked here."
                )
        if notes:
            result["instruction"] = " ".join(notes)
        return (result, {"type": "leads_qualified", "count": len(rowsd),
                         "scores_saved": scored, "agent": self.ROLE})

    def _routes_in(self, stored: list[dict]) -> dict:
        """lead id -> the person we already know at that company, where there is one.

        Looked up BEFORE the scoring rather than bolted on after it, because the useful
        half of a warm path is not a column in a spreadsheet - it is what the next step
        should be. A model told "we know Louis there" writes "ask Louis for an intro";
        the same model told nothing writes "send a personalised cold email", and the
        founder has to notice the difference themselves.

        Keyed on the stored `target_domain`, never on the company name: an unresolved
        domain simply has no route, where a name match would eventually introduce the
        founder to somebody at a different business with the same name.
        """
        routes: dict = {}
        try:
            from app.services.relationships.warm_path import WarmPath

            finder = WarmPath()
        except Exception as e:
            log.warning(f"warm paths unavailable for qualification: {e}")
            return routes
        for r in stored:
            domain = str(r.get("target_domain") or "").strip()
            if not domain:
                continue
            try:
                path = finder.for_lead(self.company_id, domain)
            except Exception as e:                       # never costs the scoring
                log.warning(f"warm path failed for {domain}: {e}")
                continue
            if path.get("has_path"):
                routes[r["id"]] = path
        if routes:
            log.info(f"qualification: {len(routes)} of {len(stored)} leads have a route in")
        return routes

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

    def _write_back_scores(self, stored: list[dict], scored_rows: list[dict]) -> tuple[int, int, int]:
        """Attach each score to the lead it belongs to, and move the ones worth pursuing.

        Prefer the exact lead ID. Legacy name/domain matching is accepted only when
        unambiguous. A row that cannot be matched is reported, never attached to a
        different person at the same company.
        """
        from app.repositories.lead_repository import LeadRepository

        repo = LeadRepository()
        by_key = {}
        by_id = {str(r['id']): r for r in stored}
        for r in stored:
            for key in (r.get("company_name"), r.get("target_domain")):
                if key:
                    normalized = " ".join(str(key).split()).lower()
                    if normalized not in by_key:
                        by_key[normalized] = r
                    elif by_key[normalized] is not r:
                        by_key[normalized] = None

        saved = moved = held = 0
        seen = set()
        for row in scored_rows:
            lead = (by_id.get(str(row['lead_id'])) if row.get('lead_id')
                    else by_key.get(" ".join(str(row.get("lead") or "").split()).lower()))
            if not lead or lead['id'] in seen:
                continue
            seen.add(lead['id'])
            total = row.get("total")
            patch = {"score": total if isinstance(total, int) else None,
                     "qualification": {k: row.get(k) for k in
                                       ("fit", "urgency", "authority", "budget_signal",
                                        "total", "floor", "band", "evidenced", "unknown",
                                        "verdict", "reach", "warm_path", "next_action",
                                        "notes")}}
            previous = lead.get("qualification")
            if isinstance(previous, dict) and isinstance(previous.get("sales_work"), dict):
                patch["qualification"]["sales_work"] = previous["sales_work"]
            if not repo.update(lead["id"], self.company_id, patch):
                continue
            saved += 1
            # A score built mostly on estimates decides nothing, and the lead stays where
            # it is.
            #
            # "We don't know yet" is neither qualified nor disqualified, and calling it
            # either loses the lead in a different direction: qualified points outreach at
            # a company nobody actually checked, disqualified drops them for good on the
            # strength of three placeholder numbers. Left at researched it stays in the
            # queue and gets judged again once something is known about it.
            stage = row.get("verdict")
            if stage == "needs_research":
                held += 1
                continue
            # Scored and not worth pursuing is a real answer, and the lead should stop
            # appearing in "waiting to be qualified" either way.
            if repo.advance_stage(lead["id"], self.company_id, stage,
                                  by=self.ROLE,
                                  note=str(row.get("next_action") or "")[:120]).get("ok"):
                moved += int(stage == 'qualified')
        return saved, moved, held

    def _find_contacts(self, args: dict):
        """Company -> a person you can email, onto the lead that already exists.

        The bridge between research and outreach. Research produces companies; a send needs
        a named human with a working address, and until this ran the funnel could be built
        and never fed - `send_outreach_email` had nobody to send to.
        """
        import asyncio

        from app.repositories.lead_repository import LeadRepository
        from app.services.outreach.prospect_enrichment_service import ProspectEnrichmentService, usable_email

        svc = ProspectEnrichmentService()
        # With neither Apollo nor Hunter connected, the people are read off each company's
        # own public pages instead. That finds who they are far more often than how to
        # write to them, and the result says so - it never fills the gap with a guess.
        provider = svc.available_provider(self.company_id) or "website"

        repo = LeadRepository()
        named = (args.get("company") or "").strip()
        try:
            limit = max(1, min(50, int(args.get("limit") or 10)))
        except (TypeError, ValueError):
            return self._err("find_contacts", "limit must be an integer")
        titles = args.get("titles") or []

        rows = repo.list_for_company(self.company_id, limit=500)
        if named:
            key = " ".join(named.split()).lower()
            targets = [r for r in rows
                       if key in " ".join(str(r.get("company_name") or "").split()).lower()
                       and not r.get("do_not_contact")
                       and r.get("status") in ('new', 'researched', 'qualified')
                       and not r.get('email')][:limit]
            if not targets:
                return self._err("find_contacts",
                                 f"No eligible lead without a contact matches '{named}'. "
                                 "Research it first, or check whether it already has a contact or is closed.")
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
        named_only, company_rows = 0, []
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
            for a in res.get("company_addresses") or []:
                company_rows.append([name, a.get("email"), a.get("source_url")])
            if not contacts:
                # A provider having nobody listed is not the company having nobody, and the
                # difference is worth reporting rather than smoothing over.
                no_listing.append(name)
                continue

            best, verified = None, None
            for candidate in contacts:
                if not isinstance(candidate, dict) or not usable_email(candidate.get('email')):
                    continue
                candidate_verified = None
                try:
                    check = asyncio.run(svc.verify_email(self.company_id, candidate["email"]))
                    candidate_verified = check.get("verified") if check.get("checked") else None
                except Exception as e:
                    log.warning(f"verification failed for contact at {name}: {e}")
                if candidate_verified is False:
                    continue
                if best is None or candidate_verified is True:
                    best, verified = candidate, candidate_verified
                if verified is True:
                    break
            if best is None:
                person = next((c for c in contacts if isinstance(c, dict)
                               and (c.get("name") or "").strip()), None)
                if res.get("provider") == "website" and person:
                    # Their site names the person and prints no address for them. The
                    # name goes on the lead; the address column says what is true.
                    kept = svc.attach_person(self.company_id, domain=domain,
                                             contact=person, lead_id=lead['id'])
                    if kept.get("ok"):
                        named_only += 1
                        rows_out.append([name, person.get("name"), person.get("title"),
                                         "not published on their site", "-",
                                         person.get("source_url") or "-"])
                        continue
                    failed.append(f"{name} ({kept.get('reason')})")
                    continue
                failed.append(f'{name} (no usable contact email returned)')
                continue
            out = svc.attach_to_lead(self.company_id, domain=domain, contact=best,
                                     provider=res.get("provider") or provider,
                                     verified=verified, lead_id=lead['id'])
            if not out.get("ok"):
                failed.append(f"{name} ({out.get('reason')})")
                continue
            found += 1
            rows_out.append([name, best.get("name"), best.get("title"), best["email"],
                             {True: "verified", False: "undeliverable"}.get(verified,
                                                                            "not checked"),
                             best.get("source_url") or res.get("provider") or provider])

        if rows_out:
            self._publish_table(
                "Contacts found",
                ["company", "contact", "title", "email", "address", "found on"],
                rows_out)
        self._auto_save(f"Contacts found for {found + named_only} companies via {provider}")

        result = {"success": True, "provider": provider, "attached": found,
                  "named_without_address": named_only,
                  "no_listing": len(no_listing), "failed": len(failed),
                  "contacts": self._sample(rows_out)}
        notes = []
        if provider == "website":
            notes.append("these people were read off each company's own public pages - "
                         "nothing was looked up in a contact database and no address was "
                         "built from a name")
        if named_only:
            notes.append(f"{named_only} company(ies) name the person but print no address "
                         "for them - Hunter or Apollo is what finds and verifies one, so "
                         "they cannot be emailed yet")
        if company_rows:
            result["company_addresses"] = self._sample(company_rows)
            notes.append("the company_addresses are general inboxes printed on those "
                         "sites, not a person's address - say which is which")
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
