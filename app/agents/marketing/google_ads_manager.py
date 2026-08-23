"""Google Ads Manager (Logan) - Search, Display & PMax execution specialist."""

from __future__ import annotations

from app.agents.base import tool
from app.agents.marketing.ads_channel_base import AdsChannelAgent
from app.core.logger import get_logger
# Shared with the platform service - these tools are sync, the API client is async,
# and the agent loop may or may not already be inside a loop when it calls them.
from app.services.analytics.ads_platform_service import _run_async

log = get_logger(__name__)


class GoogleAdsManager(AdsChannelAgent):
    ROLE = "google_ads_manager"
    PLATFORM = "google_ads"
    PLATFORM_LABEL = "Google Ads"

    def _capability_families(self) -> dict:
        """Group the Google Ads tools by the QUESTION being asked, and open only that group.

        Splitting them by job rather than by resource is deliberate. "Everything to do with
        keywords" would put the report that finds a wasteful keyword in a different family
        from the tool that fixes it, so the agent would have to reach for open_toolkit in
        the middle of the one obvious next step. Grouped this way, a family is a whole piece
        of work: diagnose, or change spend, or change the ad, or run a test.

        The sizes matter as much as the grouping. This started as two families and one of
        them grew to twenty-four tools as capabilities were added, which put roughly
        thirty-five tool descriptions in front of the model at once - three times what any
        other agent here shows, and the point at which choosing well stops being likely.
        Everything still reachable in one open_toolkit call; the shape just stopped hiding
        the right tool among two dozen near-neighbours.
        """
        return {
            "BUILD": (
                "creating something new before any spend - campaign structure, the keyword "
                "plan, the ads, launching a Search, Performance Max or Display campaign for "
                "approval, and setting up what the account counts as a conversion",
                # launch_ads_campaign closes this family. A capability the scoper never
                # opens is a capability the agent does not have: it comes from the base,
                # belongs to no family, and was therefore filtered out of every turn -
                # so the plan came back as documents and the campaign was never queued.
                ("build_google_campaign_structure", "keyword_plan", "draft_rsa_ads",
                 "launch_ads_campaign", "launch_pmax_campaign",
                 "launch_display_campaign", "enable_campaign", "preflight_campaign",
                 "list_conversion_actions", "create_conversion_action"),
            ),
            "MEASURE": (
                "finding out what is actually happening - live metrics, which keywords and "
                "ads earned what, what people really searched, account health, whether "
                "conversions are being recorded at all, and what is quietly wasting money",
                ("pull_google_insights", "list_campaigns", "keyword_performance",
                 "search_terms_audit", "audit_google_account", "landing_page_fit",
                 "campaign_guardian", "conversion_tracking_health", "list_ads",
                 "google_ads_report"),
            ),
            "REPORT": (
                "publishing a styled Google Ads report the founder can open - performance, "
                "campaigns, keywords, search terms, ads, budget, conversions, or account "
                "health - as HTML (with PDF download) plus Excel for Sheets",
                ("google_ads_report",),
            ),
            "TUNE": (
                "changing what a running campaign spends and what it matches - budgets, "
                "bids, adding keywords, blocking search terms, pausing keywords - and "
                "running the protective PPC automation pass (Tier-1 auto / Tier-2 approvals)",
                ("set_campaign_budget", "add_keywords", "add_negative_keywords",
                 "set_keyword_bid", "pause_keywords", "propose_google_bid_adjust",
                 "request_bid_changes", "run_ppc_automation"),
            ),
            "ADS": (
                "the ads themselves - list them with what they earned, check copy against "
                "Google's policy before creating it, write a new responsive search ad, "
                "swap a weak one for a replacement, pause or re-enable an individual ad",
                ("list_ads", "check_ad_copy", "create_rsa", "replace_ad", "pause_ad",
                 "enable_ad"),
            ),
            "EXPERIMENT": (
                "proving whether a change actually helped - set up an A/B test that splits "
                "the same traffic over the same days, start it, and read both arms",
                ("create_campaign_experiment", "schedule_experiment", "experiment_results"),
            ),
        }

    #: Naming the campaign is REQUIRED only where getting it wrong starts spending.
    #: Enabling a campaign is that case; nothing else here is.
    _CAMPAIGN_STAYS_REQUIRED = {"enable_campaign"}

    def _extra_tools(self) -> list:
        # super() carries launch_ads_campaign - see AdsChannelAgent for why the
        # specialist, not only the director, has to be able to finish the job.
        tools = super()._extra_tools() + [
            tool(
                "create_conversion_action",
                "Create something for this account to COUNT - a lead form, a signup, a "
                "purchase - and get back the Google tag that does the counting. Ask which "
                "category it is rather than choosing the closest-sounding one, and ask what "
                "one is worth only if the founder can say; without a value it counts events "
                "honestly instead of inventing a figure that would flow into ROAS. The "
                "action counts NOTHING until the tag is on the site, so always say that and "
                "offer the snippets.",
                {"name": {"type": "string"},
                 "category": {"type": "string",
                              "description": "purchase, submit_lead_form, signup, "
                                             "book_appointment, request_quote, contact, "
                                             "download, add_to_cart, subscribe_paid..."},
                 "value": {"type": "string",
                           "description": "Only if the founder states what one is worth"},

                 "counting": {"type": "string",
                              "enum": ["ONE_PER_CLICK", "MANY_PER_CLICK"]}},
                ["name", "category"],
            ),
            tool(
                "conversion_tracking_health",
                "Is anything actually being COUNTED, or does it only look that way? Checks "
                "whether each enabled conversion action has recorded anything recently. An "
                "untagged action keeps its ENABLED status forever and simply reports zero, "
                "which is indistinguishable from ads that are not converting - so run this "
                "BEFORE concluding that a campaign is failing, and before recommending any "
                "pause based on zero conversions.",
                {"days": {"type": "integer", "description": "Default 30"}},
                [],
            ),
            tool(
                "launch_display_campaign",
                "Queue a DISPLAY campaign for the founder's approval. Display shows picture "
                "ads beside content across Google's network - nobody searched for anything, "
                "so it earns its place on reach and remarketing, and its CPA will read worse "
                "than a Search campaign's without that being a fault. Needs the same "
                "pictures PMax does (landscape, square, logo, already in the Google Ads "
                "asset library) plus a long headline and the business name. Nothing is "
                "generated: if the images or the copy are missing it says so. Like every "
                "launch this creates an approval, never a live campaign.",
                {"objective": {"type": "string"}, "budget": {"type": "string"},
                 "campaign_name": {"type": "string"},
                 "landing_url": {"type": "string"},
                 "headlines": {"type": "array", "items": {"type": "string"},
                               "description": "Up to 5, 30 characters each"},
                 "long_headline": {"type": "string", "description": "Up to 90 characters"},
                 "descriptions": {"type": "array", "items": {"type": "string"},
                                  "description": "Up to 5, 90 characters each"},
                 "business_name": {"type": "string"},
                 "locations": {"type": "array", "items": {"type": "string"}},
                 "bidding_strategy": {"type": "string",
                                      "enum": ["maximize_clicks", "manual_cpc",
                                               "maximize_conversions", "target_cpa"]},
                 "target_cpa": {"type": "string"}},
                ["objective", "budget"],
            ),
            tool(
                "create_campaign_experiment",
                "Set up an A/B test on a live SEARCH campaign: Google splits the same "
                "traffic over the same days between the current campaign and a copy, so the "
                "two differ only by what is being tested. This is the honest version of "
                "'did that change help' - comparing the weeks before and after a change "
                "credits it with whatever else moved that week. Created in SETUP: it spends "
                "nothing and shows nothing until it is scheduled. The reply hands back a "
                "TREATMENT campaign id - change that copy, bid or landing page into the "
                "thing being tested, or the experiment runs for a month and proves nothing.",
                {"campaign_name": {"type": "string"},
                 "name": {"type": "string", "description": "What is being tested"},
                 "days": {"type": "integer", "description": "7-90, default 30"},
                 "traffic_split": {"type": "integer",
                                   "description": "Percent to the treatment, default 50"}},
                ["campaign_name"],
            ),
            tool(
                "schedule_experiment",
                "START a set-up experiment. THIS SPLITS REAL TRAFFIC from the start date - "
                "a share of a live campaign's visitors begin seeing the variant. Ask the "
                "founder before calling it, and only once the treatment campaign has "
                "actually been changed into what is being tested.",
                {"experiment_name": {"type": "string"}},
                ["experiment_name"],
            ),
            tool(
                "experiment_results",
                "Both arms of an experiment side by side - impressions, clicks, cost, "
                "conversions, CTR and CPA, over the experiment's own dates. Read the volume "
                "before the difference: a few dozen clicks can show a large gap that is pure "
                "noise, and the reply says so when the data is thin. Do not announce a "
                "winner as settled; name the difference, say what it rests on, and leave "
                "the decision with the founder.",
                {"experiment_name": {"type": "string"}},
                ["experiment_name"],
            ),
            tool(
                "campaign_guardian",
                "Check running campaigns for the things that quietly waste money: spending "
                "above budget, CPA far past target, spend with no conversions, disapproved "
                "ads, a campaign capped by its budget, and a landing page that is down. "
                "Reports findings ONLY - it changes nothing, and anything marked "
                "recommend_pause still needs the founder to agree. Pass target_cpa only if "
                "the founder has actually stated one; without it that check is skipped on "
                "purpose rather than measured against a guess. Read each finding's "
                "recommend text before advising: several of them have a likelier innocent "
                "explanation than the obvious one.",
                {"campaign_name": {"type": "string", "description": "Omit for all"},
                 "days": {"type": "integer", "description": "Default 7"},
                 "target_cpa": {"type": "string"},
                 "alert_after_spend": {"type": "string",
                                       "description": "Spend with no conversions that "
                                                      "counts as a problem"}},
                [],
            ),
            tool(
                "request_bid_changes",
                "Queue keyword bid changes for the founder to approve. Every keyword is "
                "checked against the account first: the CURRENT bid, cost, conversions and "
                "CPA on the card come from Google, not from you, and any keyword that is "
                "not really in the campaign is dropped and named. Use this instead of "
                "set_keyword_bid whenever the founder has not already agreed to the "
                "specific numbers - raising a bid raises real spend immediately, and "
                "nothing about the account announces that it happened. Pull "
                "keyword_performance first so the reasons you give are the real figures.",
                {"campaign_name": {"type": "string"},
                 "changes": {"type": "array", "items": {"type": "object", "properties": {
                     "keyword": {"type": "string"},
                     "new_bid": {"type": "string", "description": "e.g. 2.10"},
                     "reason": {"type": "string",
                                "description": "the metric that justifies it"}}}}},
                ["campaign_name", "changes"],
            ),
            tool(
                "run_ppc_automation",
                "Run the protective Google Ads automation pass now: search-term negatives "
                "and obvious keyword pauses (Tier 1, auto when safe), campaign pause / "
                "budget / bid-up proposals (Tier 2, founder approval), and alerts for "
                "tracking silence, spend/CPA spikes, and stopped-serving campaigns. Never "
                "enables or launches campaigns, never does major budget increases. "
                "dry_run=true reports what would happen without mutating. Use when the "
                "founder asks to optimize, clean waste, or run the daily PPC guardian.\n"
                "NOT WHEN THEY NAMED THE THING. This is a sweep of the whole account; asked "
                "to block one search term, pause one keyword or fix one campaign, use the "
                "tool for exactly that. A sweep may or may not touch the one item they "
                "asked about, and reporting a general pass as though it did what they said "
                "is worse than doing nothing - they will believe it is handled.",
                {"dry_run": {"type": "boolean",
                             "description": "If true, detect and propose only - no mutates"}},
                [],
            ),
            tool(
                "list_ads",
                "Every ad in the account or one campaign, with the actual headlines and "
                "descriptions alongside impressions, clicks, CTR, cost, conversions and "
                "CPA - plus whether Google has approved it. Compare ads only within the "
                "same ad group; across campaigns they are competing for different things. "
                "An ad with few impressions has not had a fair test yet however bad it "
                "looks, and an ad that is not APPROVED has a policy problem rather than a "
                "performance one.",
                {"campaign_name": {"type": "string", "description": "Omit for all campaigns"},
                 "days": {"type": "integer", "description": "Default 30"}},
                [],
            ),
            tool(
                "pause_ad",
                "Stop ONE ad running, by the ad_id from list_ads. Ads have no names and two "
                "can differ by a single headline, so the id is the only safe handle. If it "
                "is the last enabled ad in its ad group the reply says so - the ad group "
                "then serves nothing even though the campaign is still on, so a replacement "
                "should go live first.",
                {"ad_id": {"type": "string"}, "campaign_name": {"type": "string"}},
                ["ad_id"],
            ),
            tool(
                "enable_ad",
                "Turn a paused ad back on, by the ad_id from list_ads.",
                {"ad_id": {"type": "string"}, "campaign_name": {"type": "string"}},
                ["ad_id"],
            ),
            tool(
                "check_ad_copy",
                "Ask GOOGLE whether this ad copy is allowed, before creating anything. Sends "
                "the real ad to Google with validate-only set, so the answer comes from the "
                "same policy engine that would judge it later - not from an opinion about "
                "what might be risky. Refusals name the headline or description at fault "
                "where Google identifies it. A clean result means nothing was raised NOW; "
                "it is not an approval, since ads are reviewed again after they go live.",
                {"campaign_name": {"type": "string"},
                 "headlines": {"type": "array", "items": {"type": "string"}},
                 "descriptions": {"type": "array", "items": {"type": "string"}},
                 "final_url": {"type": "string"}},
                ["headlines", "descriptions"],
            ),
            tool(
                "create_rsa",
                "Add a new responsive search ad to a campaign. Needs 3+ headlines (30 chars "
                "each) and 2+ descriptions (90 chars each), written for THIS business - "
                "nothing is generated from a template. The copy is checked with Google "
                "first, so a policy problem is reported instead of created.",
                {"campaign_name": {"type": "string"},
                 "headlines": {"type": "array", "items": {"type": "string"}},
                 "descriptions": {"type": "array", "items": {"type": "string"}},
                 "final_url": {"type": "string"},
                 "status": {"type": "string", "enum": ["ENABLED", "PAUSED"]}},
                ["campaign_name", "headlines", "descriptions"],
            ),
            tool(
                "replace_ad",
                "Swap a weak ad for new copy: the replacement goes live FIRST and the old ad "
                "is paused only once the new one is confirmed. Use this rather than pausing "
                "and then creating - the other order can leave the ad group serving nothing "
                "if the new copy is refused. Report the new headlines to the founder; their "
                "ad is what changed.",
                {"campaign_name": {"type": "string"},
                 "ad_id": {"type": "string", "description": "The ad being replaced"},
                 "headlines": {"type": "array", "items": {"type": "string"}},
                 "descriptions": {"type": "array", "items": {"type": "string"}},
                 "final_url": {"type": "string"}},
                ["campaign_name", "ad_id", "headlines", "descriptions"],
            ),
            tool(
                "keyword_performance",
                "What each KEYWORD actually did - impressions, clicks, CTR, cost, "
                "conversions, CPA and conversion rate - together with its Quality Score and "
                "the three things that make it up: expected CTR, ad relevance and "
                "landing-page experience. Different question from search_terms_audit, which "
                "shows what people TYPED: this shows what the account is BUYING, and it is "
                "the level a bid change actually applies to. Every number comes from "
                "Google. Read the Quality Score components before advising: low ad "
                "relevance is a copy problem, low landing-page experience is a website "
                "problem, and raising a bid fixes neither.",
                {"campaign_name": {"type": "string",
                                   "description": "Omit for the whole account"},
                 "days": {"type": "integer", "description": "Default 30"},
                 "limit": {"type": "integer"}},
                [],
            ),
            tool(
                "preflight_campaign",
                "Check a campaign BEFORE queueing it for approval: the account, what counts "
                "as a conversion, the budget, the ad copy, the locations, and whether the "
                "landing page actually works. Returns errors (would block creation - fix "
                "first) separately from warnings (would let it run, but change what it is "
                "worth). Call this before launch_ads_campaign - an approval card for a "
                "campaign that cannot be created wastes the founder's decision.",
                {"name": {"type": "string"}, "daily_budget": {"type": "string"},
                 "final_url": {"type": "string"},
                 "locations": {"type": "array", "items": {"type": "string"}},
                 "headlines": {"type": "array", "items": {"type": "string"}},
                 "descriptions": {"type": "array", "items": {"type": "string"}},
                 "keywords": {"type": "array", "items": {"type": "string"}},
                 "bidding_strategy": {"type": "string",
                                      "enum": ["manual_cpc", "maximize_clicks",
                                               "maximize_conversions", "target_cpa",
                                               "maximize_conversion_value"]},
                 "campaign_type": {"type": "string",
                                   "enum": ["search", "performance_max", "display"],
                                   "description": "Performance Max is checked against "
                                                  "different requirements - pictures and a "
                                                  "long headline instead of keywords"},
                 "long_headline": {"type": "string"},
                 "business_name": {"type": "string"}},
                [],
            ),
            tool(
                "list_conversion_actions",
                "What this account counts as a conversion, and which ones bidding optimises "
                "toward. Read this before advising on CPA or ROAS - a conversion figure is "
                "meaningless until you know whether it counted purchases or newsletter "
                "signups. An account with none enabled reports zero forever, whatever the "
                "ads achieve.",
                {}, [],
            ),
            tool(
                "list_campaigns",
                "What is ACTUALLY in the Google Ads account right now: every campaign with "
                "its status, type and daily budget. Read-only. Use whenever the founder asks "
                "what they have running, or before advising on an account you have not "
                "looked at - a paused campaign with a budget is invisible in spend figures "
                "and is usually the thing worth telling them about.",
                {}, [],
            ),
            tool(
                "enable_campaign",
                "Turn a PAUSED campaign on. THIS STARTS SPENDING REAL MONEY at its daily "
                "budget, so only call it when the founder has asked for that campaign by "
                "name - never to 'finish setting things up', and never on your own "
                "initiative. Campaigns are created paused deliberately; this is the step "
                "that makes one live. If more than one paused campaign matches the name it "
                "refuses and asks which, rather than guessing with their money.",
                {"campaign": {"type": "string",
                              "description": "The campaign name, as the founder said it"}},
                ["campaign"],
            ),
            tool(
                "set_campaign_budget",
                "Change what a campaign spends per day. CHANGES REAL SPEND - only when the "
                "founder named the campaign and the number. Reports the old figure beside "
                "the new one, because the size of the change is the point.",
                {"campaign": {"type": "string"}, "daily_budget": {"type": "string"}},
                ["campaign", "daily_budget"],
            ),
            tool(
                "add_negative_keywords",
                "Stop a campaign matching queries it should not. The one post-launch change "
                "that only REDUCES spend, so it is the first thing to reach for after a "
                "search-terms audit finds money going somewhere useless. Added at campaign "
                "level as PHRASE negatives, so they also block queries containing them.",
                {"campaign": {"type": "string"},
                 "terms": {"type": "array", "items": {"type": "string"},
                           "description": "The queries to block - real ones, from the audit"}},
                ["campaign", "terms"],
            ),
            tool(
                "add_keywords",
                "Add keywords to a live campaign's ad group. This WIDENS what it matches, "
                "so it can only increase spend - name them explicitly, never a guess at "
                "what might work. Refuses if the campaign has more than one ad group rather "
                "than picking, since keywords in the wrong group compete with the wrong ads.",
                {"campaign": {"type": "string"},
                 "keywords": {"type": "array", "items": {"type": "string"}},
                 "match_type": {"type": "string", "enum": ["EXACT", "PHRASE", "BROAD"]}},
                ["campaign", "keywords"],
            ),
            tool(
                "launch_pmax_campaign",
                "Queue a PERFORMANCE MAX campaign for the founder's approval. Different "
                "from Search in ways that matter: it runs on smart bidding only (so the "
                "account must count conversions), and it needs PICTURES - a landscape "
                "image, a square image and a logo already in the Google Ads asset library. "
                "It also needs a long headline and the business name, which Search does "
                "not. Nothing is generated: if the images or the copy are missing it says "
                "so rather than inventing a company's look. Like every launch this creates "
                "an approval, never a live campaign.",
                {"objective": {"type": "string"}, "budget": {"type": "string"},
                 "campaign_name": {"type": "string"},
                 "landing_url": {"type": "string"},
                 "headlines": {"type": "array", "items": {"type": "string"},
                               "description": "3+ distinct, 30 characters each"},
                 "long_headline": {"type": "string", "description": "Up to 90 characters"},
                 "descriptions": {"type": "array", "items": {"type": "string"},
                                  "description": "2+, 90 characters each"},
                 "business_name": {"type": "string"},
                 "locations": {"type": "array", "items": {"type": "string"}},
                 "bidding_strategy": {"type": "string",
                                      "enum": ["maximize_conversions", "target_cpa",
                                               "maximize_conversion_value"]},
                 "target_cpa": {"type": "string"}},
                ["objective", "budget"],
            ),
            tool(
                "set_keyword_bid",
                "Set what ONE keyword pays per click - the apply half of "
                "propose_google_bid_adjust. CHANGES REAL SPEND. Name the keyword and the "
                "bid exactly; reports the old figure beside the new one.",
                {"campaign": {"type": "string"}, "keyword": {"type": "string"},
                 "bid": {"type": "string", "description": "Max CPC, e.g. 1.50"}},
                ["campaign", "keyword", "bid"],
            ),
            tool(
                "pause_keywords",
                "Stop bidding on keywords that are losing money, WITHOUT deleting them - "
                "their history survives and they can be turned back on. Use after a "
                "search-terms audit or a bid review names the ones not paying for "
                "themselves. Reports any that were already off rather than staying silent.",
                {"campaign": {"type": "string"},
                 "keywords": {"type": "array", "items": {"type": "string"}}},
                ["campaign", "keywords"],
            ),
            tool(
                "pull_google_insights",
                "Pull LIVE Google Ads metrics: spend, conversions, CPA, ROAS, CTR, clicks, "
                "impressions. Exports performance CSV/xlsx. Optional campaign name filter.",
                {"campaign": {"type": "string"}},
                [],
            ),
            tool(
                "google_ads_report",
                "Publish a styled Google Ads REPORT (HTML + Excel). Each report_type has a "
                "different structure — not one table renamed. Types: performance (7d KPIs, "
                "top/worst, waste, actions), campaigns (roster + health 🟢🟡🔴 + IS), "
                "keywords (PPC winners/losers + QS), search_terms (waste → negatives), "
                "ads (best/worst creatives), budget (utilization), conversions (tracking "
                "health), account_health (weekly PPC audit). PDF via Download PDF on the "
                "HTML; Excel opens in Google Sheets. Prefer this over dumping raw metrics "
                "when the founder asks for a report.",
                {
                    "report_type": {
                        "type": "string",
                        "enum": [
                            "performance", "campaigns", "keywords", "search_terms",
                            "ads", "budget", "conversions", "account_health",
                        ],
                    },
                    "days": {"type": "integer",
                             "description": "Window; defaults differ by report type"},
                    "campaign": {"type": "string",
                                 "description": "Optional campaign name filter"},
                },
                ["report_type"],
            ),
            tool(
                "build_google_campaign_structure",
                "Blueprint Google Ads: Search/PMax/Display - campaigns, ad groups, match types. "
                "No spend. Exports structure table.",
                {
                    "objective": {"type": "string"},
                    "campaign_type": {
                        "type": "string",
                        "enum": ["search", "performance_max", "display"],
                    },
                    "budget": {"type": "string", "description": "Budget amount as text"},
                    "geo": {"type": "string"},
                },
                ["objective"],
            ),
            tool(
                "keyword_plan",
                "Paid search keyword plan: clusters, match types, negatives starter list. "
                "Exports keywords.csv/xlsx.",
                {
                    "product_or_offer": {"type": "string"},
                    "geo": {"type": "string"},
                    "intent": {"type": "string", "description": "e.g. high-intent demo bookings"},
                },
                ["product_or_offer"],
            ),
            tool(
                "draft_rsa_ads",
                "Draft Responsive Search Ads: up to 15 headlines, 4 descriptions, path fields. "
                "Exports rsa.csv/xlsx.",
                {
                    "campaign": {"type": "string"},
                    "landing_angle": {"type": "string"},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                },
                ["campaign", "landing_angle"],
            ),
            tool(
                "search_terms_audit",
                "Audit search terms for wasted spend: irrelevant queries, low-intent terms, "
                "negative keyword candidates. Exports terms + negatives CSV.",
                {
                    "campaign": {"type": "string"},
                    "search_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Paste terms from Google Ads report if available",
                    },
                    "product": {"type": "string"},
                },
                ["campaign"],
            ),
            tool(
                "audit_google_account",
                "Google Ads health audit: conversion tracking, quality score signals, bidding "
                "strategy fit, impression share gaps. Exports audit CSV. No spend changes.",
                {
                    "account_context": {"type": "string"},
                    "campaign": {"type": "string"},
                },
                [],
            ),
            tool(
                "propose_google_bid_adjust",
                "Recommend keyword/ad-group bid or budget adjustments on Google. "
                "Recommendation only - Parker approves live spend changes.",
                {
                    "campaign": {"type": "string"},
                    "performance": {"type": "string"},
                    "goal": {"type": "string"},
                },
                ["campaign"],
            ),
            tool(
                "landing_page_fit",
                "Score landing page fit vs keyword intent: message match, CTA, trust, speed hints. "
                "Uses web fetch on URL. Exports fit matrix CSV.",
                {
                    "landing_url": {"type": "string"},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "offer": {"type": "string"},
                },
                ["landing_url", "keywords"],
            ),
        ]
        # THE CAMPAIGN NAME IS DEMOTED HERE, in one place, rather than in thirteen schemas.
        #
        # A required argument the model cannot fill is a tool the model cannot call. Given
        # "block the search term 'free'", the specialist planned add_negative_keywords,
        # called nothing, and asked which campaign - on an account holding exactly one.
        # Three change requests in a row died the same way, each costing a round-trip to
        # read back a fact the account already states.
        #
        # Safe because the service resolves it: with one campaign there is nothing to
        # guess, and with several `_one_campaign` refuses AND NAMES THEM, which is a
        # sharper question than the model's blind one. Enabling keeps its requirement -
        # picking the wrong campaign there starts real spend.
        for t in tools:
            fn = t.get("function") or {}
            if fn.get("name") in self._CAMPAIGN_STAYS_REQUIRED:
                continue
            params = fn.get("parameters") or {}
            before = list(params.get("required") or [])
            params["required"] = [r for r in before
                                  if r not in ("campaign", "campaign_name")]
            # AND SAY SO, because dropping it from `required` was not enough on its own.
            # The schema stopped demanding a campaign and the model kept asking for one
            # anyway - it reads the description, and the description said nothing about
            # leaving it out. Added here rather than to a dozen separate strings, so a
            # tool added tomorrow inherits it.
            if len(before) != len(params["required"]):
                fn["description"] = (fn.get("description") or "").rstrip() + (
                    " You may LEAVE THE CAMPAIGN OUT: with one campaign in the account "
                    "there is nothing to choose, and with several this returns their names "
                    "so you can ask a question worth asking. Do not ask the founder which "
                    "campaign before calling it - the account already knows.")
        return tools

    # ── the account as it actually is ─────────────────────────────────────────
    #
    # Both of these go straight to the Google Ads API rather than to a model. That is the
    # whole point: what campaigns exist and whether one is running are FACTS about the
    # founder's account, and a plausible answer to either is worse than no answer.

    def _account_read(self, name: str, args: dict) -> tuple[dict, dict]:
        """Read-only checks against the real account - preflight and conversion setup."""
        blocked = self._require_connected()
        if blocked:
            return blocked
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        svc = GoogleAdsApiService()
        if name == "list_conversion_actions":
            out = _run_async(svc.list_conversion_actions(self.company_id))
            if not out.get("success"):
                return ({"error": out.get("error")},
                        {"type": "error", "tool": name, "message": str(out.get("error"))[:200]})
            return (out, {"type": "conversion_actions_listed",
                          "enabled": out.get("enabled"), "total": out.get("total")})

        fields = ("name", "daily_budget", "final_url", "locations",
                  "headlines", "descriptions", "keywords", "bidding_strategy",
                  "campaign_type", "long_headline", "business_name")
        out = _run_async(svc.preflight(
            self.company_id, **{k: args.get(k) for k in fields if args.get(k) is not None}))
        return (out, {"type": "campaign_preflight", "ready": bool(out.get("ready")),
                      "errors": len(out.get("errors") or []),
                      "warnings": len(out.get("warnings") or [])})

    def _list_campaigns(self) -> tuple[dict, dict]:
        blocked = self._require_connected()
        if blocked:
            return blocked
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService
        out = _run_async(GoogleAdsApiService().list_campaigns(self.company_id))
        if not out.get("success"):
            return ({"error": out.get("error")},
                    {"type": "error", "tool": "list_campaigns",
                     "message": str(out.get("error"))[:200]})
        return (out, {"type": "campaigns_listed", "platform": self.PLATFORM,
                      "total": out.get("total"), "enabled": out.get("enabled")})

    #: The three post-launch changes, and what each one does to spend. Held together
    #: because they share one shape - name the campaign, refuse ambiguity, report what
    #: actually changed - and differ only in direction.
    _CHANGES = {
        "set_campaign_budget":   ("budget_changed",   ("campaign", "daily_budget")),
        "add_negative_keywords": ("negatives_added",  ("campaign", "terms")),
        "add_keywords":          ("keywords_added",   ("campaign", "keywords", "match_type")),
        "set_keyword_bid":       ("bid_changed",      ("campaign", "keyword", "bid")),
        "pause_keywords":        ("keywords_paused",  ("campaign", "keywords")),
    }

    def _account_change(self, name: str, args: dict) -> tuple[dict, dict]:
        """Apply a change to a campaign that already exists.

        These were the gap that made the whole channel read-only after launch: the account
        could be built and measured, and then not touched. A recommendation the founder has
        to go and apply by hand is half a job - and the half that is missing is the one
        that costs them money while they get to it.
        """
        blocked = self._require_connected()
        if blocked:
            return blocked
        action, fields = self._CHANGES[name]
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService

        svc = GoogleAdsApiService()
        kwargs = {k: args.get(k) for k in fields if args.get(k) is not None}
        if not kwargs.get("campaign"):
            return ({"error": "name the campaign - I will not change one by guessing"},
                    {"type": "error", "tool": name, "message": "no campaign named"})
        call = {"set_campaign_budget": svc.set_campaign_budget,
                "add_negative_keywords": svc.add_negative_keywords,
                "add_keywords": svc.add_keywords,
                "set_keyword_bid": svc.set_keyword_bid,
                "pause_keywords": svc.pause_keywords}[name]
        out = _run_async(call(self.company_id, **kwargs))

        if not out.get("success"):
            if out.get("ambiguous"):
                return ({**out, "instruction": "Change NOTHING. List what matched and ask "
                                               "which they meant."},
                        {"type": "needs_clarification",
                         "question": out.get("error")})
            return ({"error": out.get("error")},
                    {"type": "error", "tool": name, "message": str(out.get("error"))[:200]})
        return (out, {"type": action, "platform": self.PLATFORM,
                      "campaign": out.get("campaign")})

    def _enable_campaign(self, args: dict) -> tuple[dict, dict]:
        blocked = self._require_connected()
        if blocked:
            return blocked
        name = (args.get("campaign") or "").strip()
        if not name:
            return ({"error": "name the campaign - I will not enable one by guessing"},
                    {"type": "error", "tool": "enable_campaign", "message": "no campaign named"})
        from app.services.analytics.google_ads_api_service import GoogleAdsApiService
        out = _run_async(GoogleAdsApiService().enable_campaign(self.company_id, name))
        if not out.get("success"):
            # Ambiguity comes back as a question to put to the founder, not an error to
            # apologise for - two campaigns matching one name is something only they can
            # settle, and settling it wrongly spends their money on the wrong thing.
            if out.get("ambiguous"):
                return ({**out, "instruction":
                         "Do NOT enable anything. List the matches with their daily budgets "
                         "and ask which one they meant."},
                        {"type": "needs_clarification",
                         "question": f"Which campaign did you mean? {len(out.get('matches') or [])} "
                                     f"paused ones match '{name}'."})
            return ({"error": out.get("error")},
                    {"type": "error", "tool": "enable_campaign",
                     "message": str(out.get("error"))[:200]})
        return (out, {"type": "campaign_enabled", "platform": self.PLATFORM,
                      "campaign": out.get("campaign"),
                      "daily_budget": out.get("daily_budget")})

    #: What this agent has instead of a generic approval, and what each one is for.
    _OWN_APPROVAL_PATHS = (
        "launch_ads_campaign (Search), launch_pmax_campaign (Performance Max), "
        "launch_display_campaign (Display), request_bid_changes (bids)"
    )

    def _execute_extra(self, name: str, args: dict):
        # A GENERIC APPROVAL IS A BYPASS HERE, and it looks like success from outside.
        #
        # `request_approval` comes from the shared core, so it sits in this agent's hands
        # next to three purpose-built launchers. Reaching for it produces an approval card
        # the founder can press - and skips ALL of it: no preflight, so a campaign that
        # cannot be created is queued anyway; no typed payload, so budget, locations,
        # bidding and copy never travel; and an `agent_review` row, which the ads executor
        # does not handle, so approving it builds nothing. Measured: asked for a Performance
        # Max campaign, the agent did exactly this.
        #
        # Refused ONCE, naming the real paths, and allowed on a second attempt - the same
        # shape as the clarify guard. Some approval genuinely outside these tools must
        # still be reachable; being wrong about that must cost a turn, not the capability.
        # ANOTHER SILENT CONVERSION ACTION FIXES NOTHING, and it is being created to get
        # past a guard rather than because anybody asked for it.
        #
        # The chain, measured four times: the founder asks for a Performance Max or a
        # maximize-conversions campaign; preflight refuses because the account has recorded
        # no conversions in thirty days; the agent creates a new conversion action to
        # satisfy it and tries again. But a brand-new action records nothing either - the
        # verdict is unchanged, the campaign is still refused, and the founder is left with
        # an extra row in their account they never asked for. "Demo Sign-Up", "Zavorik Demo
        # Lead", "Demo Request", "Zavorik Demo Form Submit" all appeared this way.
        #
        # Refused once, with the actual problem named. A second attempt goes through, in
        # case they genuinely want another action while the tag is being fixed.
        if (name == "create_conversion_action"
                and not getattr(self, "_silent_action_warned", False)):
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService

            health = _run_async(
                GoogleAdsApiService().conversion_tracking_health(self.company_id, days=30)
            ) or {}
            if health.get("verdict") == "configured_but_silent":
                self._silent_action_warned = True
                log.info("[google_ads] refused a new conversion action - "
                         f"{health.get('silent')} existing one(s) already record nothing")
                return ({"not_yet": True, "verdict": health.get("verdict"),
                         "silent_actions": health.get("silent"),
                         "instruction": (
                             f"This account already has {health.get('silent')} conversion "
                             "action(s) switched on that have recorded NOTHING in 30 days. "
                             "Another one will record nothing too - the problem is the tag "
                             "on the site, not a missing action, and creating one only "
                             "hides that. If you were about to create this so a smart "
                             "bidding campaign would pass its checks, it will not: the "
                             "check reads what is actually being counted. Tell the founder "
                             "the tag needs fixing, or launch on maximize_clicks or "
                             "manual_cpc meanwhile.")},
                        {"type": "note", "tool": name, "deferred": True})

        if name == "request_approval" and not getattr(self, "_approval_bypass_warned", False):
            self._approval_bypass_warned = True
            log.info("[google_ads] request_approval used where a launcher exists - "
                     "sending it back once")
            return ({"not_yet": True, "use_instead": self._OWN_APPROVAL_PATHS,
                     "instruction": (
                         "Do not queue this with the generic approval tool - it skips the "
                         "pre-launch checks and produces a card that cannot actually build "
                         "the campaign when approved. Use the one for this job: "
                         + self._OWN_APPROVAL_PATHS + ". If what you are approving is "
                         "genuinely none of those, call request_approval again and say in "
                         "the summary why none of them fit.")},
                    {"type": "note", "tool": "request_approval", "deferred": True})

        return self._execute_extra_inner(name, args)

    def _execute_extra_inner(self, name: str, args: dict):
        shared = super()._execute_extra(name, args)
        if shared is not None:
            return shared
        if name == "list_campaigns":
            return self._list_campaigns()
        if name == "launch_display_campaign":
            from app.services.ads_launch import launch_ads_campaign
            return launch_ads_campaign(
                company_id=self.company_id,
                args={**args, "platform": "google_ads", "campaign_type": "display"},
                department_id=self.node.get("department_id"),
                created_by=self.node.get("name"), role=self.ROLE)
        if name == "launch_pmax_campaign":
            from app.services.ads_launch import launch_ads_campaign
            return launch_ads_campaign(
                company_id=self.company_id,
                args={**args, "platform": "google_ads", "campaign_type": "performance_max"},
                department_id=self.node.get("department_id"),
                created_by=self.node.get("name"), role=self.ROLE)
        if name in ("create_conversion_action", "conversion_tracking_health"):
            blocked = self._require_connected()
            if blocked:
                return blocked
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService
            svc = GoogleAdsApiService()
            if name == "conversion_tracking_health":
                out = _run_async(svc.conversion_tracking_health(
                    self.company_id, days=int(args.get("days") or 30)))
                return (out, {"type": "conversion_health", "verdict": out.get("verdict"),
                              "recording": out.get("recording"),
                              "silent": out.get("silent")})
            out = _run_async(svc.create_conversion_action(
                self.company_id, args.get("name") or "",
                category=args.get("category") or "", value=args.get("value"),
                counting=args.get("counting") or "ONE_PER_CLICK",
                # PRIMARY IS NOT THIS TOOL'S TO GIVE, so it is not offered at all.
                #
                # A primary action is what every smart-bidding campaign in the account
                # steers by. Defaulting it to true meant an action created in passing -
                # during a campaign launch, say - silently re-aimed the whole account;
                # measured twice, "Demo Signup" and "Free Demo Signup", both ENABLED and
                # PRIMARY, neither requested and neither counting anything until tagged.
                #
                # Making the default false was not enough: the description asked the model
                # not to set it and the model set it anyway. Creating something to count is
                # safe and reversible; deciding what the account OPTIMISES TOWARD is a
                # different act, and it belongs to the founder. Removing the parameter is a
                # boundary rather than a request, which is the only version that has held.
                primary=False))
            return (out, {"type": "conversion_action_created",
                          "action_id": out.get("action_id"), "name": out.get("name")})
        if name in ("create_campaign_experiment", "schedule_experiment",
                    "experiment_results"):
            blocked = self._require_connected()
            if blocked:
                return blocked
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService
            svc = GoogleAdsApiService()
            if name == "create_campaign_experiment":
                out = _run_async(svc.create_campaign_experiment(
                    self.company_id, args.get("campaign_name") or "",
                    name=args.get("name") or "",
                    days=int(args.get("days") or 30),
                    traffic_split=int(args.get("traffic_split") or 50)))
                return (out, {"type": "experiment_created",
                              "experiment": out.get("experiment"),
                              "treatment_campaign_id": out.get("treatment_campaign_id")})
            if name == "schedule_experiment":
                out = _run_async(svc.schedule_experiment(
                    self.company_id, args.get("experiment_name") or ""))
                return (out, {"type": "experiment_scheduled",
                              "experiment": out.get("experiment"),
                              "status": out.get("status")})
            out = _run_async(svc.experiment_results(
                self.company_id, args.get("experiment_name") or ""))
            return (out, {"type": "experiment_results",
                          "experiment": out.get("experiment"),
                          "arms": len(out.get("arms") or []),
                          "too_early": bool(out.get("too_early"))})
        if name == "campaign_guardian":
            blocked = self._require_connected()
            if blocked:
                return blocked
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService
            out = _run_async(GoogleAdsApiService().campaign_guardian(
                self.company_id, campaign_name=args.get("campaign_name") or "",
                days=int(args.get("days") or 7),
                target_cpa=args.get("target_cpa"),
                alert_after_spend=args.get("alert_after_spend")))
            worst = [f for f in (out.get("findings") or [])
                     if f.get("severity") in ("alert", "recommend_pause")]
            return (out, {"type": "campaign_guardian",
                          "findings": len(out.get("findings") or []),
                          "needs_attention": len(worst)})
        if name == "request_bid_changes":
            blocked = self._require_connected()
            if blocked:
                return blocked
            from app.services.ads_bid_change import request_bid_changes
            return request_bid_changes(
                company_id=self.company_id, args=args,
                department_id=self.node.get("department_id"),
                created_by=self.node.get("name"), role=self.ROLE)
        if name == "run_ppc_automation":
            from app.services.analytics.google_ads_automation import run_ppc_automation_tool
            return run_ppc_automation_tool(
                self, dry_run=bool(args.get("dry_run")), force=True)
        if name in ("list_ads", "pause_ad", "enable_ad", "check_ad_copy",
                    "create_rsa", "replace_ad"):
            blocked = self._require_connected()
            if blocked:
                return blocked
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService
            svc = GoogleAdsApiService()
            camp = args.get("campaign_name") or ""
            if name == "list_ads":
                out = _run_async(svc.list_ads(self.company_id, campaign_name=camp,
                                              days=int(args.get("days") or 30)))
                return (out, {"type": "ad_list", "ads": len(out.get("ads") or [])})
            if name in ("pause_ad", "enable_ad"):
                want = "PAUSED" if name == "pause_ad" else "ENABLED"
                out = _run_async(svc.set_ad_status(self.company_id, args.get("ad_id"),
                                                   want, campaign_name=camp))
                return (out, {"type": "ad_status", "ad_id": out.get("ad_id"),
                              "status": out.get("status")})
            heads = args.get("headlines") if isinstance(args.get("headlines"), list) else []
            descs = args.get("descriptions") if isinstance(args.get("descriptions"), list) else []
            if name == "check_ad_copy":
                out = _run_async(svc.check_ad_copy(self.company_id, camp, heads, descs,
                                                   args.get("final_url") or ""))
                return (out, {"type": "ad_copy_check", "allowed": out.get("allowed"),
                              "issues": len(out.get("issues") or [])})
            if name == "create_rsa":
                out = _run_async(svc.create_rsa(
                    self.company_id, camp, heads, descs, args.get("final_url") or "",
                    status=args.get("status") or "ENABLED"))
                return (out, {"type": "ad_created", "ad_id": out.get("ad_id")})
            out = _run_async(svc.replace_ad(self.company_id, camp, args.get("ad_id"),
                                            heads, descs, args.get("final_url") or ""))
            return (out, {"type": "ad_replaced", "new_ad_id": out.get("new_ad_id"),
                          "old_ad_paused": out.get("old_ad_paused")})
        if name == "keyword_performance":
            blocked = self._require_connected()
            if blocked:
                return blocked
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService
            out = _run_async(GoogleAdsApiService().keyword_performance(
                self.company_id, campaign_name=args.get("campaign_name") or "",
                days=int(args.get("days") or 30), limit=int(args.get("limit") or 50)))
            return (out, {"type": "keyword_performance",
                          "keywords": len(out.get("keywords") or []),
                          "spend": out.get("total_spend")})
        if name in ("preflight_campaign", "list_conversion_actions"):
            return self._account_read(name, args)
        if name in ("set_campaign_budget", "add_negative_keywords", "add_keywords",
                    "set_keyword_bid", "pause_keywords"):
            return self._account_change(name, args)
        if name == "enable_campaign":
            return self._enable_campaign(args)
        if name == "pull_google_insights":
            return self._pull_platform_insights(args, tool_name="google_insights_pulled")
        if name == "google_ads_report":
            from app.services.analytics.google_ads_report_builder import build_google_ads_report
            return build_google_ads_report(
                self,
                report_type=args.get("report_type") or "",
                days=args.get("days"),
                campaign=args.get("campaign") or "",
            )
        if name == "build_google_campaign_structure":
            return self._build_structure(args)
        if name == "keyword_plan":
            return self._keyword_plan(args)
        if name == "draft_rsa_ads":
            return self._draft_rsa(args)
        if name == "search_terms_audit":
            return self._search_terms_audit(args)
        if name == "audit_google_account":
            return self._audit_account(args)
        if name == "propose_google_bid_adjust":
            return self._propose_bid_adjust(args)
        if name == "landing_page_fit":
            return self._landing_page_fit(args)
        return None

    # ── Tool handlers ─────────────────────────────────────────────────────────

    def _build_structure(self, args: dict):
        objective = (args.get("objective") or "").strip()
        if not objective:
            return self._err("build_google_campaign_structure", "objective required")
        ctype = args.get("campaign_type") or "search"
        spec = self._llm_json_ctx(
            "Design Google Ads structure. Return JSON: "
            '{"campaigns":[{"name":"","type":"","budget":"","bidding":"","geo":""}],'
            '"ad_groups":[{"campaign":"","name":"","theme":"","match_types":[]}],"notes":[""]}',
            f"Objective: {objective}\nType: {ctype}\nBudget: {args.get('budget','')}\n"
            f"Geo: {args.get('geo','')}",
            recall_query=f"Google Ads structure {ctype} {objective}",
        )
        if not spec.get("ad_groups"):
            return self._empty_llm("build_google_campaign_structure")
        rows = []
        for ag in spec.get("ad_groups") or []:
            if not isinstance(ag, dict):
                continue
            rows.append([
                ag.get("campaign", ""),
                ag.get("name", ""),
                ag.get("theme", ""),
                ", ".join(ag.get("match_types") or []),
            ])
        self._publish_table(
            f"Google structure - {objective[:50]}",
            ["campaign", "ad_group", "theme", "match_types"],
            rows,
        )
        self._auto_save(f"Google {ctype} structure for '{objective[:50]}': "
                        f"{len(rows)} ad groups")
        return (
            {"success": True, "structure": spec,
             "instruction": "Hand to Parker for launch approval - do not claim live."},
            {"type": "google_structure_built", "agent": self.ROLE},
        )

    def _keyword_plan(self, args: dict):
        offer = (args.get("product_or_offer") or "").strip()
        if not offer:
            return self._err("keyword_plan", "product_or_offer required")
        spec = self._llm_json_ctx(
            'Return JSON {"keywords":[{"keyword":"","match_type":"exact|phrase|broad",'
            '"tier":"high|medium|low","notes":""}],"negatives":[""]}',
            f"Offer: {offer}\nGeo: {args.get('geo','')}\nIntent: {args.get('intent','')}",
            recall_query=f"keyword plan {offer} search intent negatives",
        )
        if not spec.get("keywords"):
            return self._empty_llm("keyword_plan")
        rows = []
        for kw in spec.get("keywords") or []:
            if not isinstance(kw, dict):
                continue
            rows.append([
                kw.get("keyword", ""),
                kw.get("match_type", ""),
                kw.get("tier", ""),
                kw.get("notes", ""),
            ])
        self._publish_table(
            f"Keyword plan - {offer[:40]}",
            ["keyword", "match_type", "tier", "notes"],
            rows,
        )
        negatives = spec.get("negatives") or []
        if negatives:
            self._publish_table(
                "Negative keywords starter",
                ["negative"],
                [[n] for n in negatives if n],
            )
        self._auto_save(f"Keyword plan for '{offer[:40]}': {len(rows)} keywords, "
                        f"{len(negatives)} negatives")
        return (
            {"success": True, "plan": spec},
            {"type": "keyword_plan_built", "agent": self.ROLE},
        )

    def _draft_rsa(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        angle = (args.get("landing_angle") or "").strip()
        if not campaign or not angle:
            return self._err("draft_rsa_ads", "campaign and landing_angle required")
        kws = ", ".join(args.get("keywords") or [])
        spec = self._llm_json_ctx(
            'Return JSON {"headlines":[""],"descriptions":[""],"path1":"","path2":"",'
            '"pinning_notes":""} - up to 15 headlines, 4 descriptions.',
            f"Campaign: {campaign}\nAngle: {angle}\nKeywords: {kws}",
            max_tokens=2200,
            recall_query=f"RSA ads {campaign} headlines brand voice",
        )
        if not spec.get("headlines"):
            return self._empty_llm("draft_rsa_ads")
        h_rows = [[i + 1, h] for i, h in enumerate(spec.get("headlines") or []) if h]
        d_rows = [[i + 1, d] for i, d in enumerate(spec.get("descriptions") or []) if d]
        self._publish_table(f"RSA headlines - {campaign[:30]}", ["#", "headline"], h_rows)
        self._publish_table(f"RSA descriptions - {campaign[:30]}", ["#", "description"], d_rows)
        self._auto_save(f"RSA for '{campaign[:30]}': {len(h_rows)} headlines, "
                        f"{len(d_rows)} descriptions, angle='{angle[:40]}'")
        return (
            {"success": True, "rsa": spec,
             "instruction": "Present headlines/descriptions; files exported for upload review."},
            {"type": "rsa_drafted", "campaign": campaign, "agent": self.ROLE},
        )

    def _search_terms_audit(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("search_terms_audit", "campaign required")
        terms = args.get("search_terms") or []
        # ASK THE ACCOUNT BEFORE ASKING THE FOUNDER. The refusal below - no terms, so no
        # numbers - was the right answer to having no data, and it quietly became the
        # normal outcome: the data was in the account the whole time and nothing fetched
        # it, so a founder with API access was pasting search terms out of the Google Ads
        # UI to get an audit of an account we can read directly.
        if not terms:
            try:
                from app.services.analytics.google_ads_api_service import GoogleAdsApiService
                pulled = _run_async(GoogleAdsApiService().search_terms(
                    self.company_id, campaign_name=campaign))
                if pulled.get("success") and pulled.get("terms"):
                    # Real figures travel WITH each term, so the audit reasons over cost
                    # instead of guessing which query was expensive.
                    terms = [f"{t['term']} — {t['clicks']} clicks, ${t['cost']}, "
                             f"{t['conversions']} conv" for t in pulled["terms"]]
                    log.info(f"search_terms_audit: pulled {len(terms)} real terms for '{campaign}'")
            except Exception as e:
                log.warning(f"search-term pull failed, auditing without figures: {e}")
        # Auditing terms nobody has seen means inventing both the queries AND their
        # clicks and cost - a fabricated spend report. With no real terms, this becomes
        # an honest pre-launch negatives plan instead, with no numeric columns at all.
        if terms:
            spec = self._llm_json_ctx(
                'Return JSON {"terms":[{"term":"","clicks":"","cost":"","intent":"high|medium|low|waste",'
                '"verdict":"keep|watch|negative","reason":""}],"negatives":[""],"summary":""} - audit '
                'ONLY the terms given. Leave clicks and cost empty unless those figures appear in the '
                'pasted data; never estimate them.',
                f"Campaign: {campaign}\nProduct: {args.get('product','')}\n"
                f"Search terms:\n" + "\n".join(f"- {t}" for t in terms[:200]),
                max_tokens=2200,
                recall_query=f"search terms {campaign} negative keywords wasted spend",
            )
        else:
            spec = self._llm_json_ctx(
                'Return JSON {"terms":[{"term":"","intent":"high|medium|low|waste",'
                '"verdict":"keep|watch|negative","reason":""}],"negatives":[""],"summary":""}. '
                'No search-term report was provided, so these are ANTICIPATED query patterns for '
                'this product, not observed ones - say so in the summary and give no click, cost '
                'or spend figures.',
                f"Campaign: {campaign}\nProduct: {args.get('product','')}\n"
                f"No search-term report available - plan negatives ahead of spend.",
                max_tokens=2200,
                recall_query=f"search terms {campaign} negative keywords wasted spend",
            )
        if not spec.get("terms") and not spec.get("negatives"):
            return self._empty_llm("search_terms_audit")

        observed = bool(terms)
        headers = (["term", "clicks", "cost", "intent", "verdict", "reason"] if observed
                   else ["anticipated_term", "intent", "verdict", "reason"])
        rows = []
        for t in spec.get("terms") or []:
            if not isinstance(t, dict):
                continue
            rows.append(
                [t.get("term", ""), t.get("clicks", ""), t.get("cost", ""),
                 t.get("intent", ""), t.get("verdict", ""), t.get("reason", "")]
                if observed else
                [t.get("term", ""), t.get("intent", ""), t.get("verdict", ""), t.get("reason", "")]
            )
        self._publish_table(
            f"Search terms {'audit' if observed else 'plan (pre-launch)'} - {campaign[:40]}",
            headers,
            rows,
        )
        negatives = spec.get("negatives") or []
        if negatives:
            self._publish_table(
                "Suggested negatives",
                ["negative"],
                [[n] for n in negatives if n],
            )
        waste = sum(1 for t in spec.get("terms",[]) if isinstance(t,dict) and t.get("verdict") == "negative")
        self._auto_save(f"Search terms audit '{campaign[:30]}': {len(rows)} terms, "
                        f"{waste} waste/negative, {len(negatives)} negatives suggested")
        return (
            {"success": True, "audit": spec, "observed_data": observed,
             "instruction": ("Export negatives for upload." if observed else
                             "These are ANTICIPATED query patterns, not a real search-terms report - "
                             "say that explicitly, and ask for the Google Ads search-terms export (or "
                             "connect Google Ads) to audit actual wasted spend.")},
            {"type": "search_terms_audited", "campaign": campaign, "agent": self.ROLE},
        )

    def _audit_account(self, args: dict):
        """Audit the account against what the account actually says.

        This used to be handed campaign metrics and a web search, and then asked to grade
        `tracking`, `structure` and `pmax` - none of which it had been given a single fact
        about. It duly graded them. Caught live: it reported "critical issue in conversion
        tracking" on an account whose conversion data it had never read. It was right, and
        that is the dangerous part - a guess that happens to land looks exactly like a
        measurement, and the next one will not land.

        So the real state goes in: what campaigns exist, and whether anything is being
        counted. What is still not covered by data is graded `unknown`, which is a true
        answer, rather than a confident one that isn't.
        """
        ctx = (args.get("account_context") or "").strip()
        campaign = (args.get("campaign") or "").strip()
        live_parts: list[str] = []
        if self.provider_connected(self.PLATFORM):
            for camp in self._campaign_targets(campaign)[:3]:
                live_parts.append(f"{camp.get('name')}: {self._fetch_compact_metrics(camp)}")
        live = "\n".join(live_parts)

        # THE FACTS THE AUDIT IS ABOUT, read from Google rather than inferred.
        facts: list[str] = []
        try:
            from app.services.analytics.ads_platform_service import _run_async
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService

            svc = GoogleAdsApiService()
            camps = _run_async(svc.list_campaigns(self.company_id)) or {}
            if camps.get("success"):
                rows = camps.get("campaigns") or []
                facts.append("CAMPAIGNS (from Google): " + (
                    "; ".join(f"{c.get('name')} [{c.get('status')}, {c.get('type')}, "
                              f"budget {c.get('daily_budget')}/day]" for c in rows[:10])
                    or "none in this account"))
            health = _run_async(svc.conversion_tracking_health(self.company_id, days=30)) or {}
            if health.get("success"):
                acts = health.get("actions") or []
                facts.append(
                    f"CONVERSION TRACKING (from Google, last 30 days): "
                    f"verdict={health.get('verdict')}, "
                    f"{health.get('recording')} action(s) recording, "
                    f"{health.get('silent')} enabled but silent"
                    + (" - " + "; ".join(
                        f"{a.get('name')}: {a.get('conversions')} conversions, "
                        f"{a.get('status')}" for a in acts[:6]) if acts else ""))
        except Exception as e:
            log.warning(f"[google_ads] audit could not read live account state: {e}")
            facts.append("ACCOUNT STATE: could not be read - grade anything that depends "
                         "on it as unknown")

        web = self._search_context(
            "Google Ads conversion tracking quality score bidding best practices 2026")
        spec = self._llm_json_ctx(
            'Return JSON {"checks":[{"area":"tracking|bidding|quality|structure|negatives|pmax",'
            '"item":"","status":"ok|warning|critical|unknown","severity":"low|medium|high",'
            '"fix":""}],"summary":"","priority_fixes":[""]} - grade ONLY from the account '
            'facts given below. Every check must be traceable to one of them: if the data '
            'does not cover an area, its status is "unknown" and the fix is how to find '
            'out, never a guess dressed as a finding. An account with nothing running has '
            'nothing to grade on performance, and saying so is the correct audit.',
            f"Context: {ctx or '(not provided)'}\nCampaign: {campaign or '(account-wide)'}\n"
            + ("\n".join(facts) + "\n" if facts else "")
            + f"Live metrics: {live or '(not connected or no data)'}\nReference:\n{web}",
            max_tokens=2200,
            recall_query="Google Ads account audit tracking quality issues",
        )
        if not spec.get("checks"):
            return self._empty_llm("audit_google_account")
        rows = []
        for c in spec.get("checks") or []:
            if not isinstance(c, dict):
                continue
            rows.append([
                c.get("area", ""),
                c.get("item", ""),
                c.get("status", ""),
                c.get("severity", ""),
                c.get("fix", ""),
            ])
        self._publish_table("Google Ads account audit",
                            ["area", "item", "status", "severity", "fix"], rows)
        critical = sum(1 for c in spec.get("checks",[])
                       if isinstance(c,dict) and c.get("status") == "critical")
        self._auto_save(f"Google audit: {len(rows)} checks, {critical} critical. "
                        f"Summary: {(spec.get('summary') or '')[:120]}")
        return (
            {"success": True, "audit": spec,
             "instruction": "Account health checklist - recommendations only, no live bid changes."},
            {"type": "google_account_audited", "agent": self.ROLE},
        )

    def _propose_bid_adjust(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("propose_google_bid_adjust", "campaign required")
        # A bid proposal is nothing but numbers - current bid, proposed bid, change %.
        # Without real account data every one of them would be fiction.
        perf, measured = self._performance_evidence(campaign, args.get("performance") or "")
        if not measured:
            return self._needs_platform_data("propose_google_bid_adjust", "propose bid changes")
        spec = self._llm_json_ctx(
            'Return JSON {"adjustments":[{"level":"campaign|ad_group|keyword","name":"",'
            '"current_bid":"","proposed_bid":"","change_pct":0,"rationale":"","risk":""}],'
            '"summary":""} - every adjustment must cite the metric that justifies it, and only at '
            'the level the data covers: if you were given campaign totals, do not quote ad-group or '
            'keyword figures you were not given. Label any industry benchmark you use as a general '
            'benchmark, never as this account\'s data.',
            f"Campaign: {campaign}\nPerformance (actual): {perf}\n"
            f"Goal: {args.get('goal','')}",
            recall_query=f"Google bid adjust {campaign} CPA ROAS",
        )
        if not spec.get("adjustments"):
            return self._empty_llm("propose_google_bid_adjust")
        rows = []
        for a in spec.get("adjustments") or []:
            if not isinstance(a, dict):
                continue
            rows.append([
                a.get("level", ""),
                a.get("name", ""),
                a.get("current_bid", ""),
                a.get("proposed_bid", ""),
                a.get("change_pct", ""),
                a.get("rationale", ""),
                a.get("risk", ""),
            ])
        self._publish_table(
            f"Google bid proposal - {campaign[:40]}",
            ["level", "name", "current", "proposed", "change_pct", "rationale", "risk"],
            rows,
        )
        self._auto_save(f"Google bid proposal '{campaign[:30]}': "
                        f"{len(rows)} adjustments proposed")
        return (
            {"success": True, "proposal": spec,
             "instruction": "Bid recommendations only - Parker must approve live spend/bid changes."},
            {"type": "google_bid_proposed", "campaign": campaign, "agent": self.ROLE},
        )

    def _landing_page_fit(self, args: dict):
        url = (args.get("landing_url") or "").strip()
        keywords = args.get("keywords") or []
        if not url or not keywords:
            return self._err("landing_page_fit", "landing_url and keywords required")
        web = self._search_context(f"site:{url} {args.get('offer','')}")
        if not web:
            web = self._search_context(url)
        spec = self._llm_json_ctx(
            'Return JSON {"scores":[{"keyword":"","message_match":0,"cta_match":0,"trust":0,'
            '"overall":0,"gaps":[""],"fixes":[""]}],"page_summary":"","top_issues":[""]} '
            "Scores 0-10.",
            f"URL: {url}\nOffer: {args.get('offer','')}\nKeywords: {', '.join(keywords)}\n"
            f"Web context:\n{web or '(limited - score from URL + keywords only)'}",
            max_tokens=2200,
            recall_query=f"landing page {url} keyword intent match",
        )
        if not spec.get("scores"):
            return self._empty_llm("landing_page_fit")
        rows = []
        for s in spec.get("scores") or []:
            if not isinstance(s, dict):
                continue
            rows.append([
                s.get("keyword", ""),
                s.get("message_match", ""),
                s.get("cta_match", ""),
                s.get("trust", ""),
                s.get("overall", ""),
                "; ".join(s.get("gaps") or []),
                "; ".join(s.get("fixes") or []),
            ])
        self._publish_table(
            f"LP fit - {url[:50]}",
            ["keyword", "message", "cta", "trust", "overall", "gaps", "fixes"],
            rows,
        )
        avg = sum(s.get("overall",0) for s in spec.get("scores",[]) if isinstance(s,dict)) / max(len(spec.get("scores",[])),1)
        self._auto_save(f"LP fit score for {url[:40]}: avg={avg:.1f}/10, "
                        f"issues={', '.join(spec.get('top_issues',[])[:3])}")
        return (
            {"success": True, "fit": spec,
             "instruction": "Intent vs landing page alignment - hand LP fixes to content/Blake if needed."},
            {"type": "landing_page_fit_scored", "url": url, "agent": self.ROLE},
        )
