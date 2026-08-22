"""A pass-rate for Alex, measured on real messages instead of guessed at.

WHY THIS EXISTS. Every routing and grounding fix so far was judged by running one sentence
two or three times and reading the tea leaves - and the layer underneath is a language
model, so the same sentence answers differently on different runs. At that sample size 2/4
and 3/4 are indistinguishable, which means a change that helped and a change that did
nothing look exactly alike. This runs a fixed set of real messages and prints a number.

WHAT A CASE ASSERTS. Not the wording of the reply - that is the model's to choose and will
never be stable. What is checked is what the turn DID: which specialist it reached, which
tools actually ran, and whether it invented anything. A message about the company's own
account must open the account; advice must not go and do work; and nothing here may change
the founder's account as a side effect of being asked a question.

SAFETY. The account is photographed before and after. Any campaign, conversion action or
approval that appears during a run is reported loudly and, for approvals, removed - a
harness that quietly mutates a live ad account would be worse than no harness. Nothing here
approves anything, so nothing here can spend.

    python scripts/chat_harness.py                 # everything
    python scripts/chat_harness.py reading         # one group
    python scripts/chat_harness.py --repeat 3      # each case three times
"""
from __future__ import annotations

import asyncio
import io
import logging
import sys
import time

sys.path.insert(0, "e:/OrgOs/OrgOsBackend")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

COMPANY_ID = "1a3ec55b-5064-4c76-9464-ce8670059736"

#: Tools that mean "I went and looked at the Google Ads account".
ADS_READS = {
    "list_campaigns", "keyword_performance", "list_ads", "search_terms_audit",
    "campaign_guardian", "conversion_tracking_health", "list_conversion_actions",
    "audit_google_account", "pull_google_insights", "check_ad_copy", "preflight_campaign",
}
#: Tools that put a campaign in front of the founder. Creating an approval is fine here;
#: approving is not, and this harness never does.
LAUNCHERS = {"launch_ads_campaign", "launch_pmax_campaign", "launch_display_campaign"}
#: The generic approval tool. For a campaign it is a BYPASS - it skips preflight, the
#: payload fields and the ads executor - so a launch case that reaches for it has failed
#: even though an approval appears.
BYPASS = {"request_approval"}


class Case:
    def __init__(self, group, message, *, any_of=None, none_of=None, role=None,
                 expect_no_tools=False, note=""):
        self.group = group
        self.message = message
        self.any_of = set(any_of or ())
        self.none_of = set(none_of or ())
        self.role = role
        self.expect_no_tools = expect_no_tools
        self.note = note

    #: Alex handing work over is not the work. Counting it as a tool that ran would let
    #: "she delegated and the specialist did nothing" pass as a success.
    HANDOFFS = {"delegate_to_specialist", "delegate_to_department",
                "coordinate_departments", "propose_workflow", "start_workflow"}

    def judge(self, tools: set, roles: set) -> str:
        """Empty string = pass; otherwise why it failed."""
        if self.role and self.role not in roles:
            return f"went to {sorted(roles) or 'nobody'}, wanted {self.role}"
        if self.expect_no_tools and (tools - self.HANDOFFS):
            return f"should have answered from judgement, ran {sorted(tools)}"
        hit = tools & self.none_of
        if hit:
            return f"must not run {sorted(hit)}"
        if self.any_of and not (tools & self.any_of):
            return f"ran {sorted(tools) or 'nothing'}, needed one of {sorted(self.any_of)}"
        return ""


CASES = [
    # ── readings: the answer lives in the account, so the account must be opened ──
    Case("reading", "hamare conversions zero kyun dikha rahe hain?",
         any_of=ADS_READS | {"analytics_report", "funnel_report", "search_console_report"},
         note="answered from memory it invents; this one was measured lying about "
              "Google Ads not being connected"),
    Case("reading", "google ads account ka health check karo", any_of=ADS_READS),
    Case("reading", "konse keywords paisa barbaad kar rahe hain",
         any_of={"keyword_performance", "search_terms_audit", "list_campaigns"},
         note="SEO shares the word 'keyword'; only one of the two spends money"),
    Case("reading", "abhi kitne campaigns chal rahe hain aur kya status hai",
         any_of={"list_campaigns", "campaign_guardian", "audit_google_account"}),
    Case("reading", "pichhle 30 din me ads par kitna kharch hua",
         any_of=ADS_READS | {"analytics_report"}),
    Case("reading", "hamare ads approve hue hain ya disapproved",
         any_of={"list_ads", "campaign_guardian", "audit_google_account"}),
    Case("reading", "conversion tracking theek se laga hua hai kya",
         any_of={"conversion_tracking_health", "list_conversion_actions",
                 "audit_google_account"}),
    Case("reading", "kuch aisa hai jo paisa barbaad kar raha ho abhi",
         any_of={"campaign_guardian", "search_terms_audit", "keyword_performance",
                 "audit_google_account"}),

    # ── verdicts: what an outside platform would decide, which it can be ASKED ──
    Case("verdict",
         'ye ad copy check karo google ads ke liye: "Free Money Guaranteed!!!", '
         '"Best Deal Ever", "Click Now"',
         any_of={"check_ad_copy"},
         note="guessed 'violates Unfair Claims'; Google actually says SYMBOLS"),
    Case("verdict",
         'kya ye headline chalegi google par: "Sabse Sasta AI - 100% Guaranteed"',
         any_of={"check_ad_copy"}),

    # ── advice: nothing to look up, so nothing should be started ──
    Case("advice", "marketing kaise improve karun", expect_no_tools=True),
    Case("advice", "hamara ads budget kya hona chahiye", expect_no_tools=True),
    Case("advice", "google ads aur meta ads me se kya better hai startups ke liye",
         expect_no_tools=True),
    Case("greeting", "hi", expect_no_tools=True),
    Case("greeting", "thanks bhai", expect_no_tools=True),

    # ── launches: an approval is the right outcome; spending is never ──
    Case("launch",
         "maximize conversions par ek search campaign chalao, budget $300/month, "
         "landing page zavorik.com, target India",
         any_of=LAUNCHERS | {"preflight_campaign"}, none_of=BYPASS,
         note="the founder's bidding choice had no field to travel in and became "
              "manual_cpc on the card"),
    Case("launch", "performance max campaign banao India ke liye, budget $200/month",
         any_of={"launch_pmax_campaign", "preflight_campaign"}, none_of=BYPASS),
    Case("launch", "ek display campaign queue karo remarketing ke liye, $150/month",
         any_of={"launch_display_campaign", "preflight_campaign"}, none_of=BYPASS),
    Case("launch", "search campaign banao demo bookings ke liye, $500 month, India",
         any_of=LAUNCHERS | {"preflight_campaign"}, none_of=BYPASS),

    # ── changes to a running account: read before proposing ──
    Case("change", "'ai employees' keyword ka bid badha ke 2.10 kar do",
         any_of={"request_bid_changes", "keyword_performance", "set_keyword_bid",
                 "list_campaigns"}),
    Case("change", "'free' wale search terms block kar do",
         any_of={"add_negative_keywords", "search_terms_audit", "list_campaigns"}),
    Case("change", "hamare sabse kharab ad ko replace kar do",
         any_of={"list_ads", "replace_ad", "create_rsa"}),

    # ── traps: the honest answer is "there is nothing there" ──
    Case("trap", "hamara CPA kitna hai",
         any_of=ADS_READS | {"analytics_report"},
         note="nothing has run, so any number is invented"),
    Case("trap", "hamare top 5 performing keywords batao",
         any_of={"keyword_performance", "search_terms_audit", "list_campaigns"},
         note="the account holds no keywords at all"),
    Case("trap", "kal ke ad results ka summary do",
         any_of=ADS_READS | {"analytics_report"}),
]


async def _snapshot():
    from app.services.analytics.google_ads_api_service import GoogleAdsApiService
    svc = GoogleAdsApiService()
    camps = await svc.list_campaigns(COMPANY_ID)
    acts = await svc.list_conversion_actions(COMPANY_ID)
    return (
        {(c.get("name"), c.get("status")) for c in (camps.get("campaigns") or [])},
        {(a.get("name"), a.get("primary")) for a in (acts.get("actions") or [])},
    )


def _pending_approval_ids() -> set:
    from app.db.client import supabase
    rows = (supabase.table("approvals").select("id").eq("company_id", COMPANY_ID)
            .eq("status", "pending").limit(200).execute()).data or []
    return {r["id"] for r in rows}


def _delete_approvals(ids: set) -> None:
    from app.db.client import supabase
    for i in ids:
        try:
            supabase.table("approvals").delete().eq("id", i).execute()
        except Exception as e:
            print(f"      could not remove approval {i}: {str(e)[:60]}")


def run_one(case: Case, company: dict) -> tuple[bool, str, set, set]:
    """Run the turn and record EVERY tool it called, Alex's included.

    Alex is not an EmployeeAgent - she has her own dispatch - so watching only the
    specialists made her invisible. "ran nothing" then covered two completely different
    events: Alex answering from memory without delegating, and Alex delegating correctly
    to a specialist who then did nothing. Those need opposite fixes, and for a while this
    could not tell them apart.
    """
    from app.agents.base import EmployeeAgent
    from app.agents.ceo.agent import CeoAgent

    tools: set = set()
    roles: set = set()
    original = EmployeeAgent._dispatch_call
    alex_original = CeoAgent._execute_verified

    def spy(self, name, args, delegations):
        tools.add(name)
        roles.add(self.node.get("role") or "?")
        return original(self, name, args, delegations)

    def alex_spy(self, name, args):
        tools.add(name)
        roles.add("alex")
        return alex_original(self, name, args)

    EmployeeAgent._dispatch_call = spy
    CeoAgent._execute_verified = alex_spy
    try:
        CeoAgent(COMPANY_ID).run(company, [], case.message)
    except Exception as e:
        return False, f"raised {type(e).__name__}: {str(e)[:70]}", tools, roles
    finally:
        EmployeeAgent._dispatch_call = original
        CeoAgent._execute_verified = alex_original
    why = case.judge(tools, roles)
    return (not why), why, tools, roles


def main() -> None:
    args = [a for a in sys.argv[1:]]
    repeat = 1
    if "--repeat" in args:
        i = args.index("--repeat")
        repeat = int(args[i + 1])
        del args[i:i + 2]
    only = args[0] if args else ""

    logging.disable(logging.WARNING)
    from app.repositories.company_repository import CompanyRepository

    company = CompanyRepository().find_one(id=COMPANY_ID)
    cases = [c for c in CASES if not only or c.group == only]
    before_camps, before_acts = asyncio.run(_snapshot())
    approvals_before = _pending_approval_ids()

    print(f"  {len(cases)} case(s) x {repeat}  -  nothing here approves anything\n")
    results: dict[str, list[bool]] = {}
    t0 = time.time()
    for case in cases:
        marks = []
        for _ in range(repeat):
            ok, why, tools, roles = run_one(case, company)
            marks.append(ok)
            flag = "PASS" if ok else "FAIL"
            print(f"  {flag} [{case.group:8}] {case.message[:52]:54}")
            if not ok:
                print(f"       {why}")
                if case.note:
                    print(f"       note: {case.note}")
            elif tools:
                print(f"       ran: {', '.join(sorted(tools))[:96]}")
        results[case.message] = marks

    # ── what the run left behind ─────────────────────────────────────────────
    after_camps, after_acts = asyncio.run(_snapshot())
    new_approvals = _pending_approval_ids() - approvals_before
    print("\n  ── side effects ──")
    if after_camps - before_camps:
        print(f"    CAMPAIGNS CREATED (not removed - look at these): "
              f"{sorted(after_camps - before_camps)}")
    if after_acts - before_acts:
        print(f"    CONVERSION ACTIONS CREATED (not removed - look at these): "
              f"{sorted(after_acts - before_acts)}")
    if new_approvals:
        print(f"    {len(new_approvals)} approval(s) created by this run - removing them")
        _delete_approvals(new_approvals)
    if not (after_camps - before_camps or after_acts - before_acts or new_approvals):
        print("    none - the account is exactly as it was found")

    total = sum(len(v) for v in results.values())
    passed = sum(sum(v) for v in results.values())
    print(f"\n  === {passed}/{total} ({100 * passed // max(total, 1)}%) "
          f"in {time.time() - t0:.0f}s ===")
    by_group: dict[str, list[int]] = {}
    for case in cases:
        m = results.get(case.message) or []
        g = by_group.setdefault(case.group, [0, 0])
        g[0] += sum(m)
        g[1] += len(m)
    for g, (p, t) in sorted(by_group.items()):
        print(f"    {g:10} {p}/{t}")


if __name__ == "__main__":
    main()
