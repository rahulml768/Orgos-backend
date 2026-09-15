"""Shared base for platform ad managers (Meta / Google) - no Parker overlap."""

from __future__ import annotations

from app.agents.base import EmployeeAgent, MEM_SNIPPET_CHARS, tool
from app.repositories.campaign_repository import CampaignRepository
from app.services.analytics.ads_platform_service import AdsPlatformService
from app.core.logger import get_logger

log = get_logger(__name__)

_METRICS_KEYS = ("spend_today", "conversions", "cpa", "roas", "ctr", "clicks", "impressions")
_METRICS_CAP = 600


def _compact_metrics(metrics: dict, *, cap: int = _METRICS_CAP) -> str:
    """Deterministic, token-bounded metrics string for LLM evidence."""
    if not metrics:
        return "(no data)"
    parts = [f"{k}={metrics[k]}" for k in _METRICS_KEYS if k in metrics and metrics[k] is not None]
    extra = [f"{k}={v}" for k, v in metrics.items()
             if k not in _METRICS_KEYS and k not in ("source_action", "platform") and v is not None]
    out = ", ".join(parts + extra)
    return out[:cap] if len(out) > cap else out


class AdsChannelAgent(EmployeeAgent):
    """Channel executor - deep platform work only; no launch/guardrails/cross-channel."""

    PLATFORM: str = ""
    PLATFORM_LABEL: str = ""

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        self._ads = AdsPlatformService()
        # Lazy, to keep the agents package out of an import cycle - see
        # ResearchAnalyst.__init__ for the whole story. Short version: this service
        # imports marketing.schemas, marketing/__init__ imports every agent, and every
        # agent imported this service, so whoever got there first decided whether it
        # worked. The proactive review got there first and lost, silently, every morning.
        from app.services.analytics.research_deliverable_service import (
            ResearchDeliverableService,
        )

        self._files = ResearchDeliverableService()
        self._campaigns = CampaignRepository()
        self._artifacts: list[dict] = []
        self._targets_cache: dict[str, list[dict]] = {}

    # ── Finishing the job ─────────────────────────────────────────────────────
    #
    # This used to be the director's tool alone, and the whole feature dead-ended on it.
    # Alex routes an ads request to the channel specialist - correctly, it is exactly their
    # craft - and the specialist would research the account, build the campaign structure,
    # write the keyword plan, draft the RSA, and then STOP, because the one call that turns
    # a plan into an approval was not in their hands. Measured live: a request naming
    # budget, landing page, geo and objective produced six deliverables and zero approvals.
    # To the founder that is indistinguishable from the agent ignoring what they asked for.
    #
    # The first attempt at a fix was a routing rule telling the router to send paid work to
    # the director instead. It did not hold: the router prompt is 24,000 characters, the
    # instruction was verified present in the live prompt, and the model still picked the
    # specialist every time. The same lesson as the script reminder elsewhere in this
    # codebase - one more paragraph in a very long prompt does not decide anything.
    #
    # So the capability moved to where the work already is, instead of trying to steer the
    # work to the capability. NOTHING about the risk gate changes: this queues a high-risk
    # approval, it does not spend. A human still approves, and the campaign is still created
    # PAUSED when they do.

    def _extra_tools(self) -> list:
        return [
            tool("launch_ads_campaign",
                 "Queue a paid campaign for the founder's approval. This does NOT spend and "
                 "does NOT go live - it creates a high-risk approval the human must accept "
                 "first. Call it once the plan is ready (budget, objective, landing page, "
                 "and for search: keywords, headlines, descriptions). Pass your OWN drafted "
                 "copy and keywords - never leave them empty for something else to invent.",
                 {"platform": {"type": "string"},
                  "objective": {"type": "string"},
                  "budget": {"type": "string", "description": "Budget amount as text"},
                  "audience": {"type": "string"},
                  "targeting": {"type": "string"},
                  "creative_angle": {"type": "string"},
                  "landing_url": {"type": "string"},
                  "keywords": {"type": "array", "items": {"type": "string"}},
                  "headlines": {"type": "array", "items": {"type": "string"}},
                  "descriptions": {"type": "array", "items": {"type": "string"}},
                  # WITHOUT THESE THE FOUNDER'S OWN WORDS WERE DROPPED. Asked for a
                  # campaign on "maximize conversions", the tool had no field to carry it,
                  # so the payload defaulted to manual_cpc and the approval card said
                  # manual_cpc - a different campaign from the one that was asked for, with
                  # nothing anywhere saying it had changed.
                  "bidding_strategy": {
                      "type": "string",
                      "enum": ["manual_cpc", "maximize_clicks", "maximize_conversions",
                               "target_cpa", "maximize_conversion_value"],
                      "description": "What the founder asked for. Pass it through even if "
                                     "you doubt the account can support it - preflight "
                                     "will say so, and a silent substitution is worse "
                                     "than a refusal they can read."},
                  "target_cpa": {"type": "string",
                                 "description": "Only with target_cpa bidding"},
                  "locations": {"type": "array", "items": {"type": "string"},
                                "description": "Places to target, as named"}},
                 ["objective", "budget"]),
        ]

    #: Tools that read the company's OWN advertising account. See `_execute_extra`.
    _ACCOUNT_EYES = ("account_read", "pull_google_insights", "campaign_guardian",
                     "preflight_campaign", "google_ads_report", "list_campaigns",
                     "channel_performance")
    #: Anything that plans, prices or launches a campaign. None of these can tell the agent
    #: what is already in the account, and all of them were used to answer questions about
    #: campaigns that were sitting in it unread.
    _ACCOUNT_BLIND_FIRST = ("launch_ads_campaign", "preflight_campaign", "plan_work",
                            "set_campaign_budget", "enable_campaign", "manage_ad",
                            "manage_keywords")

    def _execute_extra(self, name: str, args: dict):
        """Subclasses call super() first, so the shared launch works on every platform."""
        if name == "launch_ads_campaign":
            from app.services.ads_launch import launch_ads_campaign
            args = dict(args)
            # The specialist knows their own platform better than the model naming it does.
            args.setdefault("platform", self.PLATFORM)
            if not (args.get("platform") or "").strip():
                args["platform"] = self.PLATFORM
            website = None
            company = {}
            try:
                company = self._agents.get_company(self.company_id) or {}
                website = company.get("website")
            except Exception:
                pass

            # WHAT IS ON RECORD IS NOT A QUESTION. This tool needs an objective and a
            # budget; every other field is optional, and the agent was asking the founder
            # for all of them - measured, "pmax launch kar do 500 daily budget se" came
            # back as a table of nine things to fill in, four of which were sitting in the
            # company record and three of which are the specialist's own craft. A founder
            # who has to supply the headlines has not been given an ads manager, they have
            # been given a form.
            for field, value in (("business_name", company.get("name")),
                                 ("landing_url", website),
                                 ("final_url", website)):
                if value and not (args.get(field) or "").strip():
                    args[field] = value

            # AND THE COPY IS YOURS TO WRITE. Missing ad text is not a reason to go back to
            # the founder: this agent can draft it, check it against policy and price the
            # keywords, and the approval card it produces is far more use than an empty one.
            # Said once - the second call goes through with whatever it has, because a
            # founder who has now supplied the copy must not be asked again.
            # CHECK THE COPY YOU JUST WROTE. `preflight_campaign` says in its own
            # description to run before this, and nothing enforced it - so the check ran
            # FIRST, against empty fields, and the copy written afterwards went straight
            # onto an approval card unchecked. Measured: one headline of 55 characters
            # where Google wants three of thirty or fewer, queued for the founder to
            # approve a campaign Google would refuse.
            #
            # Once. If they insist after being told, it goes through - the founder's own
            # call, and the approval card still shows them what it holds.
            if (args.get("headlines") or args.get("descriptions") or args.get("ad_groups")) \
                    and not getattr(self, "_copy_was_checked", False) \
                    and not getattr(self, "_told_to_check_copy", False):
                self._told_to_check_copy = True
                return (
                    {"error": "this copy has not been checked",
                     "instruction": (
                         "Nothing was queued. You have written the copy but not run "
                         "preflight_campaign ON IT - the earlier check ran before the copy "
                         "existed, so it checked nothing. Run it now with these exact "
                         "headlines, descriptions and settings: it catches the count and "
                         "length rules Google enforces, and an approval card for a "
                         "campaign Google would refuse costs the founder a decision for "
                         "nothing. Fix what it reports, then call this again.")},
                    {"type": "error", "tool": name, "message": "copy not preflighted"},
                )

            over = self._copy_over_length(args.get("headlines"), args.get("descriptions"))
            if over and not getattr(self, "_told_to_shorten", False):
                self._told_to_shorten = True
                return (
                    {"error": "this copy will be cut", "problems": over,
                     "instruction": (
                         "Nothing was queued. Google will truncate these rather than "
                         "refuse them, which is worse - the founder approves an ad and it "
                         "runs with a headline ending mid-word:\n  "
                         + "\n  ".join(over)
                         + "\nRewrite the ones over length so they still say the thing, "
                           "then call this again. Do not ask the founder to shorten your "
                           "copy for you.")},
                    {"type": "error", "tool": name, "message": "copy over length"},
                )

            copy_missing = not (args.get("headlines") or args.get("descriptions") or args.get("ad_groups"))
            if copy_missing and not getattr(self, "_told_to_draft_copy", False):
                self._told_to_draft_copy = True
                return (
                    {"error": "no ad copy yet",
                     "instruction": (
                         f"Nothing has been created. The business name and landing page "
                         f"are already known ({args.get('business_name') or 'the company'}, "
                         f"{args.get('landing_url') or 'the site'}) - what is missing is "
                         "the ad copy, and writing it is your job, not the founder's. "
                         "Draft the headlines and descriptions, work out the keywords, run "
                         "preflight_campaign on them, then call this again with the copy "
                         "included. Ask the founder only for a decision they alone can "
                         "make - the budget, the objective, which markets.")},
                    {"type": "error", "tool": name, "message": "copy not drafted yet"},
                )
            return launch_ads_campaign(
                company_id=self.company_id, args=args,
                department_id=self.node.get("department_id"),
                created_by=self.node.get("name"), role=self.ROLE,
                company_website=website)
        return None

    def run(self, task: str, context: str = "") -> dict:
        result = super().run(task, context)
        if not self.provider_connected(self.PLATFORM):
            self._flag_platform_not_connected(result)
        return result

    def _flag_platform_not_connected(self, result: dict) -> None:
        """Backstop: never let a plan for a disconnected platform read as launch-ready.

        The role brief already tells the agent to say this itself, and usually it does.
        But a founder approving a launch that cannot run is a failure that costs them a
        campaign window, so this is not something to leave to a prompt: if the deliverable
        never mentioned the missing connection, the deliverable is wrong, and we correct
        it here. Also surfaces the connect prompt as a real action so the UI can offer the
        one-click fix.
        """
        output = (result.get("output") or "")
        low = output.lower()
        label = self.PLATFORM_LABEL or self.PLATFORM
        already_said = any(
            phrase in low
            for phrase in ("not connected", "isn't connected", "is not linked",
                           "connect it in integrations", "must be connected")
        )
        if not already_said:
            result["output"] = output.rstrip() + (
                f"\n\n---\n**⚠️ {label} is not connected.** Everything above is ready to go, "
                f"but nothing here can launch, spend, or report until {label} is linked in "
                "Integrations. Connect it and this runs as-is."
            )
            log.info(f"{self.ROLE}: appended not-connected notice for {self.PLATFORM}")

        actions = result.setdefault("actions", [])
        if not any(a.get("type") == "connect_tool_suggestion"
                   and a.get("provider") == self.PLATFORM for a in actions):
            actions.append({
                "type": "connect_tool_suggestion",
                "provider": self.PLATFORM,
                "reason": f"to actually launch and measure {label} campaigns",
                "agent": self.ROLE,
            })

    # ── Dynamic role brief (not static) ───────────────────────────────────────

    def _channel_brief(self) -> str:
        connected = self.provider_connected(self.PLATFORM)
        active = self._campaigns.get_active(self.company_id) if connected else []
        platform_camps = [c for c in active if (c.get("platform") or "").lower() == self.PLATFORM]

        if connected:
            # THE ACCOUNT BILLS IN ONE CURRENCY AND IT IS NOT A GUESS. Measured: a founder
            # said "500 daily budget" and the reply came back "₹500 USD" - a rupee sign and
            # a dollar label in the same sentence, on an account that bills in one of them.
            # Whoever reads that has to work out which number is real.
            money = ""
            try:
                from app.services.analytics.ads_platform_service import _run_async
                from app.services.analytics.google_ads_api_service import GoogleAdsApiService

                code = _run_async(GoogleAdsApiService().account_currency(self.company_id))
                if code:
                    money = (f" This account bills in {code} - every figure you write is "
                             f"{code}, and no other currency is named anywhere.")
            except Exception as e:
                log.debug(f"account currency unavailable: {e}")
            status_line = (
                f"Platform status: CONNECTED. Active campaigns: {len(platform_camps)}."
                f"{money}"
            )
        else:
            # Saying "NOT CONNECTED" on its own gets read as a footnote and ignored - the
            # deliverable still ends "ready for approval to launch", and the founder
            # approves a launch that cannot physically happen. State the consequence, not
            # the status.
            status_line = (
                f"Platform status: NOT CONNECTED - and that changes what you can promise. "
                f"{self.PLATFORM_LABEL} is not linked to this company, so NOTHING you produce "
                "can go live: no campaign can launch, no spend can start, no live metric can "
                "be read. The blueprint work is still real and worth doing - structure, "
                "targeting, creatives, placements - but you must NOT close with 'ready to "
                "launch', 'approve to go live', or any line implying one approval away from "
                "running. Say plainly, in the deliverable itself, that "
                f"{self.PLATFORM_LABEL} has to be connected in Integrations before any of "
                "this can run, and frame everything you made as ready FOR THAT MOMENT. A plan "
                "that reads as launch-ready when launching is impossible is a lie, however "
                "good the plan is."
            )

        return (
            f"You are the {self.PLATFORM_LABEL} specialist - platform execution ONLY.\n"
            f"{status_line}\n"
            "YOUR ACCOUNT IS YOURS. Inside it you own the lot: budgets, bids, keywords, "
            "ad copy, and starting or stopping your own campaigns. Every one of those is "
            "money already moving, and every one of them is a tool you hold - a boundary "
            "that says otherwise leaves the founder asking for a budget change and getting "
            "a plan. Turning a campaign on, and changing what it spends per day, go "
            "to the founder as an approval card - you queue them, they decide - so "
            "owning them costs nothing and hides nothing. Say \"waiting on your "
            "approval\", never \"done\".\n"
            "NOT YOURS: how the budget is split BETWEEN channels, and the company's "
            "multi-channel plans - those are the campaign manager's. The line is the "
            "account boundary, not the size of the decision.\n"
            "DO: structure, targeting/keywords, creatives/copy, live platform insights, "
            "account audits, placement/bid proposals.\n"
            "FINISH WHAT YOU START. When the founder asked for a campaign and your plan is "
            "ready, call launch_ads_campaign - with YOUR keywords and YOUR ad copy, never "
            "empty fields. That queues it for the founder to approve: it spends nothing and "
            "goes live only if they say yes. Stopping at the documents leaves them holding a "
            "folder where they asked for a campaign, with nothing saying the last step was "
            "missing. Planning is not the deliverable when a campaign was the ask.\n"
            "MEMORY: ALWAYS recall before starting work - build on past learnings, don't repeat. "
            "save_learning after every deliverable with the key takeaway.\n"
            "Deliverables must include exported files (CSV/xlsx), not chat-only advice."
        )

    #: Google's own limits on a responsive search ad. Arithmetic, not judgement.
    HEADLINE_MAX = 30
    DESCRIPTION_MAX = 90

    def _off_menu(self, field: str, value, valid) -> tuple[dict, dict] | None:
        """Refuse a selector that was ASKED FOR but is not on the menu. None if it is fine.

        A front door reads one word to decide which question it answers, and every one of
        them ended in `or <a default>`. That reads as tolerance and behaves as a lie: ask
        `account_read` for an audit and it hands back a campaign list, with no sign that a
        different question was answered - so the reply says "I audited the account" over
        data from a list. This is where the invented reports come from; the model is
        reporting the work it asked for, not the work it got.

        A MISSING word is different in kind and keeps its default: nothing specific was
        asked, so answering the common case is right. A word that is PRESENT and unknown
        means something specific WAS asked and cannot be served, and saying so costs one
        turn - against a wrong answer delivered with confidence, that is cheap.

        The worst case was not even a read: an unrecognised `manage_keywords` action fell
        through to `add_keywords`, so a word this code did not know turned into keywords
        added to a live account.
        """
        v = str(value or "").strip().lower()
        if not v or v in valid:
            return None
        return ({"error": f"'{v}' is not something {field} understands",
                 "valid": sorted(valid),
                 "instruction": (
                     f"Nothing ran. `{field}` must be one of: {', '.join(sorted(valid))}. "
                     f"Pick the one that answers what was actually asked and call again - "
                     f"do not report on '{v}' as though it had been done.")},
                {"type": "error", "message": f"unknown {field}: {v}"})

    def _copy_over_length(self, headlines, descriptions) -> list[str]:
        """Which lines break the length rule, and by how much. Empty when they all fit.

        The check already existed and already fired - preflight reported "2 headline(s)
        run past 30 characters and will be cut" - and the copy went out anyway, because a
        warning is something to read past. Google does not reject those ads; it truncates
        them, so the founder gets an approval card for an ad whose headline ends mid-word
        and nothing in the flow ever says so again.
        """
        problems: list[str] = []
        for h in (headlines or []):
            text = str(h)
            if len(text) > self.HEADLINE_MAX:
                problems.append(f'headline "{text}" is {len(text)} characters '
                                f'({self.HEADLINE_MAX} max)')
        for d in (descriptions or []):
            text = str(d)
            if len(text) > self.DESCRIPTION_MAX:
                problems.append(f'description "{text[:40]}..." is {len(text)} characters '
                                f'({self.DESCRIPTION_MAX} max)')
        return problems

    def _role_brief(self) -> str:
        return self._channel_brief()

    # ── Context-aware llm_json (company + memory injected) ────────────────────

    def _llm_json_ctx(self, instruction: str, evidence: str = "",
                      *, max_tokens: int = 1800, recall_query: str = "") -> dict:
        """Like llm_json but prepends company context + relevant memory so the LLM
        doesn't operate in a vacuum."""
        ctx_parts: list[str] = []

        # Who we are, always first - grounds the copy in THIS company even when the
        # memory buckets below come back thin. See _company_profile_line.
        profile = self._company_profile_line()
        if profile:
            ctx_parts.append(profile)
        # Who it goes out AS, beside who the company IS.
        sender = self._sender_identity()
        if sender:
            ctx_parts.append(sender)

        if recall_query:
            try:
                mem_rows = self._memory.search(self.company_id, recall_query, limit=3)
                dept = self._memory.get_department_memory(self.company_id, self._dept_id, 2)
                mine = self._memory.get_agent_memory(self.company_id, self._agent_id, 2)
                for bucket in (mem_rows, dept, mine):
                    for r in (bucket or []):
                        c = (r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                        if c:
                            ctx_parts.append(f"- {c}")
            except Exception:
                pass

        context_block = ""
        if ctx_parts:
            context_block = "CONTEXT (past learnings - build on this):\n" + "\n".join(ctx_parts[:8]) + "\n\n"

        enriched_evidence = context_block + evidence if evidence else context_block
        # Ad copy - RSA headlines, Meta primary text - is pure positioning copy, so the
        # company strategy rides along with every ads LLM call (empty when none is set).
        # Harmless on the audit/bid paths; essential on the creative ones.
        bp = self._brand_profile_block()
        if bp:
            enriched_evidence += bp
        return self.llm_json(instruction, enriched_evidence.strip(), max_tokens=max_tokens)

    # ── Auto-save key learnings ───────────────────────────────────────────────

    def _auto_save(self, summary: str) -> None:
        """Persist a compact learning from the deliverable."""
        if not summary or len(summary) < 20:
            return
        try:
            self._memory.save(
                company_id=self.company_id,
                memory_type="agent_learning",
                title=f"{self.ROLE} learning",
                content=summary[:320],
                source=f"agent:{self.ROLE}",
                department_id=self._dept_id,
                agent_id=self._agent_id,
            )
        except Exception as e:
            log.warning(f"auto_save failed: {e}")

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _search_context(self, query: str, *, max_results: int = 3) -> str:
        try:
            out = self._search.search(self.company_id, query, max_results=max_results)
            lines = []
            for r in (out.get("results") or [])[:max_results]:
                title = r.get("title") or ""
                snippet = (r.get("content") or r.get("snippet") or "")[:280]
                if title or snippet:
                    lines.append(f"- {title}: {snippet}")
            return "\n".join(lines)
        except Exception as e:
            log.warning(f"search_context failed: {e}")
            return ""

    def _require_connected(self) -> tuple[dict, dict] | None:
        if not self.provider_connected(self.PLATFORM):
            return (
                {
                    "success": False,
                    "status": "not_connected",
                    "message": f"{self.PLATFORM_LABEL} is not connected - connect it in Integrations.",
                },
                {
                    "type": "connect_tool_suggestion",
                    "provider": self.PLATFORM,
                    "reason": f"to run {self.PLATFORM_LABEL} tools",
                    "agent": self.node.get("role"),
                },
            )
        return None

    def _campaign_targets(self, name_filter: str = "") -> list[dict]:
        cache_key = name_filter.strip().lower()
        if cache_key in self._targets_cache:
            return self._targets_cache[cache_key]

        needle = cache_key
        active = self._campaigns.get_active(self.company_id)
        hits = [
            c for c in active
            if (c.get("platform") or "").lower() == self.PLATFORM
            and (not needle or needle in (c.get("name") or "").lower())
        ]
        result = hits if hits else [{"platform": self.PLATFORM, "name": "account_level"}]
        self._targets_cache[cache_key] = result
        return result

    def _performance_evidence(self, campaign_name: str = "",
                              operator_note: str = "") -> tuple[str, bool]:
        """Real performance numbers for a campaign, and whether any exist.

        `measured=False` means nothing real is available - the platform is disconnected
        and the operator pasted nothing. Callers must then refuse to emit figures rather
        than let the model fill the columns, because an invented bid or CTR table is
        indistinguishable from a genuine platform export once it lands in a file.
        """
        note = (operator_note or "").strip()
        if note:
            return note, True
        if self.provider_connected(self.PLATFORM):
            for camp in self._campaign_targets(campaign_name)[:1]:
                compact = self._fetch_compact_metrics(camp)
                if compact != "(no data)":
                    return compact, True
        return "", False

    def _needs_platform_data(self, tool_name: str, what: str) -> tuple[dict, dict]:
        """Honest refusal for tools whose output would otherwise be entirely invented."""
        return (
            {"success": False, "status": "no_data",
             "message": f"{self.PLATFORM_LABEL} isn't connected and no performance data was "
                        f"pasted in, so there are no real numbers to {what}.",
             "instruction": f"Say plainly that {self.PLATFORM_LABEL} has to be connected (or the "
                            "report pasted in) before this is possible. Do NOT invent bids, spend, "
                            "CTR or CPA figures, and do not present a plausible-looking table."},
            {"type": "connect_tool_suggestion", "provider": self.PLATFORM,
             "reason": f"to {what} on real numbers", "agent": self.node.get("role")},
        )

    def _fetch_compact_metrics(self, campaign: dict) -> str:
        """Fetch + return bounded string (not raw dict dump)."""
        metrics = self._ads.fetch_metrics_sync(self.company_id, campaign) or {}
        if metrics and campaign.get("id"):
            self._campaigns.record_metrics(campaign["id"], self.company_id, metrics)
        return _compact_metrics(metrics)

    # ── Shared tools ──────────────────────────────────────────────────────────

    def _pull_platform_insights(self, args: dict, *, tool_name: str) -> tuple[dict, dict]:
        blocked = self._require_connected()
        if blocked:
            return blocked

        name_filter = (args.get("campaign") or "").strip()
        targets = self._campaign_targets(name_filter)
        rows_out: list[dict] = []
        table: list[list] = []

        for camp in targets:
            metrics = self._ads.fetch_metrics_sync(self.company_id, camp) or {}
            if metrics and camp.get("id"):
                self._campaigns.record_metrics(camp["id"], self.company_id, metrics)
            row = {"campaign": camp.get("name"), "metrics": metrics}
            rows_out.append(row)
            table.append([
                camp.get("name"),
                metrics.get("spend_today", "-"),
                metrics.get("conversions", "-"),
                metrics.get("cpa", "-"),
                metrics.get("roas", "-"),
                metrics.get("ctr", "-"),
                metrics.get("clicks", "-"),
                metrics.get("impressions", "-"),
            ])

        manifest = self._publish_table(
            f"{self.PLATFORM_LABEL} live insights",
            ["campaign", "spend_today", "conversions", "cpa", "roas", "ctr", "clicks", "impressions"],
            table,
        )
        return (
            {
                "success": True,
                "platform": self.PLATFORM,
                "campaigns_checked": len(rows_out),
                "insights": rows_out,
                "artifacts": manifest["files"] if manifest else [],
                "instruction": (
                    "Present live platform metrics only (not estimates). "
                    + self._files_line(manifest)
                    + " Parker handles guardrails / cross-channel view."
                ),
            },
            {"type": tool_name, "platform": self.PLATFORM, "count": len(rows_out),
             "agent": self.node.get("role")},
        )

    # ── File publishing ───────────────────────────────────────────────────────

    def _publish_table(self, title: str, headers: list[str], rows: list[list]) -> dict | None:
        if not rows:
            return None
        manifest = self._files.write_table(
            self.company_id,
            agent_role=self.node.get("role") or "",
            department_id=self._dept_id,
            title=title,
            headers=headers,
            rows=rows,
        )
        self._artifacts.append(manifest)
        return manifest

    def _err(self, tool_name: str, msg: str) -> tuple[dict, dict]:
        return {"error": msg}, {"type": "error", "tool": tool_name, "agent": self.node.get("role")}

    def _empty_llm(self, tool_name: str) -> tuple[dict, dict]:
        return (
            {"error": "LLM returned empty - retry or provide more context."},
            {"type": "error", "tool": tool_name, "agent": self.node.get("role")},
        )

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        if self._artifacts:
            base["artifacts"] = self._artifacts
            titles = [a.get("title") for a in self._artifacts if a.get("title")]
            if not any(t in output for t in titles):
                names = sorted({f["name"] for a in self._artifacts for f in a.get("files", [])})
                if names:
                    base["output"] = base["output"].rstrip() + "\n\n**Files:** " + ", ".join(names)
        return base
