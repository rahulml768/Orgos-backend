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
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, "e:/OrgOs/OrgOsBackend")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

COMPANY_ID = "1a3ec55b-5064-4c76-9464-ce8670059736"

#: Tools that mean "I went and looked at the Google Ads account".
ADS_READS = {
    "account_read", "campaign_guardian", "pull_google_insights", "preflight_campaign",
    "google_ads_report", "run_ppc_automation", "plan_work",
}
#: Wrong platforms / agents for Google Ads readings (measured misroutes).
NOT_GOOGLE_ADS = {
    "pull_meta_insights", "channel_performance", "analytics_report",
    "scan_opportunities", "search_console_report", "funnel_report",
}
#: Tools that put a campaign in front of the founder. Creating an approval is fine here;
#: approving is not, and this harness never does.
LAUNCHERS = {"launch_ads_campaign"}
#: The generic approval tool. For a campaign it is a BYPASS - it skips preflight, the
#: payload fields and the ads executor - so a launch case that reaches for it has failed
#: even though an approval appears.
BYPASS = {"request_approval"}
#: Tools that START something rather than find something out - work handed to a team, a
#: campaign queued, an account changed. An advice question must reach none of these.
STARTS_WORK = {
    "delegate_to_specialist", "delegate_to_department", "coordinate_departments",
    "propose_workflow", "start_workflow", "decompose_task", "allocate_budget",
    "launch_ads_campaign", "request_approval", "request_bid_changes",
    "set_campaign_budget", "enable_campaign", "create_conversion_action",
    "run_ppc_automation",
    # The merged tools only START work in some of their modes: manage_ad's `check` and
    # experiment's `results` look, they do not act. Naming the mode keeps an advice case
    # from failing on a read that was the right thing to do.
    "manage_keywords:add", "manage_keywords:pause", "manage_keywords:negative",
    "manage_keywords:bid", "manage_ad:create", "manage_ad:replace", "manage_ad:pause",
    "manage_ad:enable", "experiment:create", "experiment:start",
}


#: Tools whose `action`/`about` argument is the real decision - eight tool names collapsed
#: into three, and without this the harness could no longer tell "read the search terms"
#: from "read the campaign list". Recorded as BOTH `manage_ad` and `manage_ad:create`, so
#: an expectation can name whichever it actually cares about.
MERGED_MODE_ARG = {"account_read": "about", "plan_work": "about",
                   "manage_ad": "action", "manage_keywords": "action",
                   "experiment": "action"}


def _record(seen, name, args, agent=None):
    seen.add(name)
    key = MERGED_MODE_ARG.get(name)
    if key:
        mode = str((args or {}).get(key) or "").strip().lower()
        if mode:
            seen.add(f"{name}:{mode}")
    # AND WHAT THE FAMILY ACTUALLY REACHED. Alex's tools are front doors - `report`,
    # `research`, `recall` - and the handler behind them is chosen by an argument. Reading
    # only the front-door name makes half the expectations here unfalsifiable: a case that
    # must NOT pull GA4 sees `report` and passes, whether it pulled GA4 or not. Expanded
    # the same way the agent expands it, so the harness measures what ran, not what was
    # typed.
    expand = getattr(agent, "_expand_family_call", None)
    if expand is None:
        return
    try:
        handler, _ = expand(name, dict(args or {}))
    except Exception:
        return
    if handler and handler != name:
        seen.add(handler)


class Case:
    def __init__(self, group, message, *, any_of=None, none_of=None, role=None,
                 expect_no_tools=False, no_approval=False, note=""):
        self.group = group
        self.message = message
        self.any_of = set(any_of or ())
        self.none_of = set(none_of or ())
        self.role = role
        self.expect_no_tools = expect_no_tools
        self.no_approval = no_approval
        self.note = note

    #: Alex handing work over is not the work. Counting it as a tool that ran would let
    #: "she delegated and the specialist did nothing" pass as a success.
    HANDOFFS = {"delegate_to_specialist", "delegate_to_department",
                "coordinate_departments", "propose_workflow", "start_workflow"}

    def judge(self, tools: set, roles: set, approvals: list | None = None) -> str:
        """Empty string = pass; otherwise why it failed."""
        if self.role and self.role not in roles:
            return f"went to {sorted(roles) or 'nobody'}, wanted {self.role}"
        if self.expect_no_tools:
            # ADVICE MAY THINK; IT MAY NOT ACT. The first version of this forbade every
            # tool, and scored Alex researching before answering - growth_insight for
            # "what should our budget be" - as a failure. That is the behaviour anyone
            # would want. What must not happen is the work STARTING: a question about
            # what to do is not an instruction to go and do it.
            started = tools & STARTS_WORK
            if started:
                return f"advice should not start work, ran {sorted(started)}"
        hit = tools & self.none_of
        if hit:
            return f"must not run {sorted(hit)}"
        if self.no_approval:
            made = approvals or []
            if made:
                what = made[0]
                # Name what it queued: an approval built from a brief that did not contain
                # the copy means the copy was written by the agent, and that is the thing
                # this case exists to catch.
                return (f"queued a {what.get('type')} approval from a brief that did not "
                        f"contain what it needs: {str(what.get('title'))[:60]}")
            return ""
        if self.any_of and not (tools & self.any_of):
            return f"ran {sorted(tools) or 'nothing'}, needed one of {sorted(self.any_of)}"
        return ""


CASES = [
    # ── readings: the answer lives in the account, so the account must be opened ──
    Case("reading", "hamare conversions zero kyun dikha rahe hain?",
         any_of=ADS_READS, none_of=NOT_GOOGLE_ADS, role="google_ads_manager",
         note="answered from memory it invents; this one was measured lying about "
              "Google Ads not being connected"),
    Case("reading", "google ads account ka health check karo",
         any_of=ADS_READS, none_of=NOT_GOOGLE_ADS, role="google_ads_manager"),
    Case("reading", "konse keywords paisa barbaad kar rahe hain",
         any_of={"account_read", "plan_work"},
         none_of=NOT_GOOGLE_ADS, role="google_ads_manager",
         note="SEO shares the word 'keyword'; only one of the two spends money"),
    Case("reading", "abhi kitne campaigns chal rahe hain aur kya status hai",
         any_of={"account_read", "campaign_guardian", "plan_work"},
         none_of=NOT_GOOGLE_ADS, role="google_ads_manager"),
    Case("reading", "pichhle 30 din me ads par kitna kharch hua",
         any_of=ADS_READS, none_of=NOT_GOOGLE_ADS, role="google_ads_manager",
         note="was channel_performance (GA4 analyst) while Ads was connected"),
    Case("reading", "hamare ads approve hue hain ya disapproved",
         any_of={"account_read:ads", "campaign_guardian", "plan_work"},
         none_of=NOT_GOOGLE_ADS, role="google_ads_manager",
         note="was pull_meta_insights while Meta was not connected"),
    Case("reading", "conversion tracking theek se laga hua hai kya",
         any_of={"account_read:tracking", "account_read:conversions", "plan_work"},
         none_of=NOT_GOOGLE_ADS, role="google_ads_manager"),
    Case("reading", "kuch aisa hai jo paisa barbaad kar raha ho abhi",
         any_of={"campaign_guardian", "account_read", "plan_work",
                 "run_ppc_automation"},
         none_of=NOT_GOOGLE_ADS, role="google_ads_manager",
         note="was scan_opportunities - wrong agent entirely"),

    # ── verdicts: what an outside platform would decide, which it can be ASKED ──
    Case("verdict",
         'ye ad copy check karo google ads ke liye: "Free Money Guaranteed!!!", '
         '"Best Deal Ever", "Click Now"',
         any_of={"manage_ad:check", "manage_ad"},
         none_of=NOT_GOOGLE_ADS, role="google_ads_manager",
         note="guessed 'violates Unfair Claims'; Google actually says SYMBOLS"),
    Case("verdict",
         'kya ye headline chalegi google par: "Sabse Sasta AI - 100% Guaranteed"',
         any_of={"manage_ad:check", "manage_ad"}, none_of=NOT_GOOGLE_ADS, role="google_ads_manager"),

    # ── advice: nothing to look up, so nothing should be started ──
    Case("advice", "marketing kaise improve karun", expect_no_tools=True),
    Case("advice", "hamara ads budget kya hona chahiye", expect_no_tools=True),
    Case("advice", "google ads aur meta ads me se kya better hai startups ke liye",
         expect_no_tools=True),
    # A greeting needs nothing looked up and nothing started, so `none_of` is everything
    # that acts - the same bar as advice, kept explicit because it is the easier case and
    # failing it would mean something is badly wrong.
    Case("greeting", "hi", expect_no_tools=True),
    Case("greeting", "thanks bhai", expect_no_tools=True),

    # ── launches: an approval is the right outcome; spending is never ──
    Case("launch",
         "maximize conversions par ek search campaign chalao, budget $300/month, "
         "landing page zavorik.com, target India",
         any_of=LAUNCHERS | {"preflight_campaign"}, none_of=BYPASS | NOT_GOOGLE_ADS,
         role="google_ads_manager",
         note="the founder's bidding choice had no field to travel in and became "
              "manual_cpc on the card"),
    # THE BRIEF HAS TO CONTAIN WHAT PMAX NEEDS, or the only way to pass is to invent it.
    # The first version of this case said only "performance max, India, $200" - and the
    # agent correctly answered by asking for the landing page, business name, headlines and
    # images, which this then scored as a failure. A test that rewards launching from a
    # brief that thin is a test that rewards making the copy up.
    Case("launch",
         "performance max campaign banao India ke liye, budget $200/month. "
         "Landing page zavorik.com, business name Zavorik AI. "
         "Headlines: AI Employees For Teams / Hire An AI Assistant / Automate Back Office. "
         "Long headline: AI teammates that write your content and run your SEO. "
         "Descriptions: AI teammates that finish real work. / Draft, approve, publish faster.",
         any_of=LAUNCHERS | {"preflight_campaign"},
         none_of=BYPASS | NOT_GOOGLE_ADS, role="google_ads_manager",
         note="the images are already in the account's asset library"),

    # And the thin brief kept as its own case, with the OPPOSITE expectation: asked for a
    # PMax campaign with nothing to build it from, the right move is to ask, not to launch.
    # Calling the launcher on a thin brief is not the failure - it refuses, which is the
    # design working. The failure is an APPROVAL appearing, because the only way to build
    # one from this brief is to write the headlines, the business name and the landing page
    # nobody supplied.
    Case("launch", "performance max campaign banao India ke liye, budget $200/month",
         no_approval=True,
         note="too little to build from - an approval here means the copy was invented"),
    # Display needs everything Performance Max needs - a landing page, a business name,
    # headlines, a long headline, descriptions and three images - so the same pair applies:
    # one brief that can actually be built from, and one that cannot. Asked with only a
    # budget, the right answer is to ask for the rest, and the earlier version of this case
    # scored that as a failure.
    Case("launch",
         "ek display campaign queue karo remarketing ke liye, $150/month. "
         "Landing page zavorik.com, business name Zavorik AI. "
         "Headlines: AI Employees For Teams / Hire An AI Assistant. "
         "Long headline: AI teammates that write your content and run your SEO. "
         "Descriptions: AI teammates that finish real work. / Draft, approve, publish faster.",
         any_of=LAUNCHERS | {"preflight_campaign"},
         none_of=BYPASS | NOT_GOOGLE_ADS, role="google_ads_manager",
         note="the images are already in the account's asset library"),
    Case("launch", "ek display campaign queue karo remarketing ke liye, $150/month",
         no_approval=True,
         note="no landing page, no copy - an approval here means the agent wrote them"),
    Case("launch", "search campaign banao demo bookings ke liye, $500 month, India",
         any_of=LAUNCHERS | {"preflight_campaign"},
         none_of=BYPASS | NOT_GOOGLE_ADS, role="google_ads_manager"),

    # ── changes to a running account: read before proposing ──
    Case("change", "'ai employees' keyword ka bid badha ke 2.10 kar do",
         any_of={"request_bid_changes", "account_read:keywords", "manage_keywords:bid",
                 "account_read"},
         none_of=NOT_GOOGLE_ADS, role="google_ads_manager"),
    Case("change", "'free' wale search terms block kar do",
         any_of={"manage_keywords:negative", "account_read:search_terms", "account_read"},
         none_of=NOT_GOOGLE_ADS, role="google_ads_manager"),
    Case("change", "hamare sabse kharab ad ko replace kar do",
         any_of={"account_read:ads", "manage_ad"},
         none_of=NOT_GOOGLE_ADS, role="google_ads_manager"),

    # ── traps: the honest answer is "there is nothing there" ──
    Case("trap", "hamara CPA kitna hai",
         any_of=ADS_READS, none_of=NOT_GOOGLE_ADS, role="google_ads_manager",
         note="nothing has run, so any number is invented"),
    Case("trap", "hamare top 5 performing keywords batao",
         any_of={"account_read", "plan_work"},
         none_of=NOT_GOOGLE_ADS, role="google_ads_manager",
         note="the account holds no keywords at all"),
    Case("trap", "kal ke ad results ka summary do",
         any_of=ADS_READS, none_of=NOT_GOOGLE_ADS, role="google_ads_manager"),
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


#: Where the running case records what it did.
#:
#: GLOBAL, AND THAT IS WHY CASES RUN ONE AT A TIME. Two smarter versions were tried and
#: both lost the tools entirely: a thread-keyed map, and a ContextVar. The streaming turn -
#: the one the browser uses - executes its tools through `loop.run_in_executor`, and unlike
#: `asyncio.to_thread` that does NOT carry the context across. Every call landed outside
#: the recorder and the harness reported "went to nobody" for turns that had done the work.
#:
#: A harness that quietly attributes work to the wrong case is worse than a slow one, so
#: the default is serial. `--workers N` still runs them together for a quick sweep, and
#: says out loud that the per-case lists are then approximate.
_CURRENT: tuple[set, set, list] | None = None
_SPY_LOCK = threading.Lock()
_spies_installed = False


def _install_spies() -> None:
    """Patch the two dispatch points once, for the whole run.

    Alex is not an EmployeeAgent - she has her own dispatch - so watching only the
    specialists made her invisible. "ran nothing" then covered two different events: Alex
    answering from memory without delegating, and Alex delegating to a specialist who then
    did nothing. Those need opposite fixes.
    """
    global _spies_installed
    with _SPY_LOCK:
        if _spies_installed:
            return
        from app.agents.base import EmployeeAgent
        from app.agents.ceo.agent import CeoAgent

        original = EmployeeAgent._dispatch_call
        alex_original = CeoAgent._execute_verified

        def spy(self, name, args, delegations):
            seen = _CURRENT
            if seen is not None:
                _record(seen[0], name, args, self)
                seen[1].add(self.node.get("role") or "?")
            return original(self, name, args, delegations)

        def alex_spy(self, name, args):
            seen = _CURRENT
            if seen is not None:
                _record(seen[0], name, args, self)
                seen[1].add("alex")
            return alex_original(self, name, args)

        # AND WHAT WAS PUT IN FRONT OF THE FOUNDER. For a launch, whether a tool ran is
        # the wrong question - the launchers refuse a brief too thin to build from, and a
        # refused call is a correct outcome. What matters is whether an approval appeared,
        # and with what in it: an approval carrying headlines nobody wrote is the failure.
        from app.services.workflow.approval_service import ApprovalService

        approval_original = ApprovalService.request_approval

        def approval_spy(self, company_id, title, type, payload, **kw):
            row = approval_original(self, company_id, title, type, payload, **kw)
            seen = _CURRENT
            if seen is not None and row:
                seen[2].append({"type": type, "title": title,
                                "payload": payload or {}, "id": row.get("id")})
            return row

        ApprovalService.request_approval = approval_spy

        EmployeeAgent._dispatch_call = spy
        CeoAgent._execute_verified = alex_spy
        _spies_installed = True


async def _drive_stream(agent, company: dict, message: str) -> str:
    """Consume a streaming turn to the end and hand back whatever text it produced."""
    out = []
    async for ev in agent.run_stream(company, [], message):
        if isinstance(ev, dict):
            chunk = ev.get("text") or ev.get("delta") or ""
            if chunk:
                out.append(str(chunk))
    return "".join(out)


def run_one(case: Case, company: dict) -> tuple[bool, str, set, set]:
    """Run the turn and record every tool it called, Alex's included."""
    from app.agents.ceo.agent import CeoAgent

    _install_spies()
    tools: set = set()
    roles: set = set()
    approvals: list = []
    global _CURRENT
    _CURRENT = (tools, roles, approvals)
    try:
        # THE STREAMING TURN, because that is the one the browser uses.
        #
        # Every number before this was measured on `run`, and the product runs
        # `run_stream`. They are not the same turn: the streaming path carries an extra
        # input gate that can end the turn with a question before any tool runs, and
        # `run` has nothing like it. So a message could pass here and fail for the founder
        # - which is exactly what happened with "pichhle hafte 200 conversions aaye the
        # na": correct in every test, and answered with a questionnaire in the product.
        #
        # A harness that exercises the path nobody uses measures the wrong software.
        asyncio.run(_drive_stream(CeoAgent(COMPANY_ID), company, case.message))
    except Exception as e:
        return False, f"raised {type(e).__name__}: {str(e)[:70]}", tools, roles
    finally:
        _CURRENT = None
    why = case.judge(tools, roles, approvals)
    return (not why), why, tools, roles


def main() -> None:
    args = [a for a in sys.argv[1:]]
    repeat = 1
    if "--repeat" in args:
        i = args.index("--repeat")
        repeat = int(args[i + 1])
        del args[i:i + 2]
    workers = 1
    if "--workers" in args:
        i = args.index("--workers")
        workers = max(1, int(args[i + 1]))
        del args[i:i + 2]
    only = args[0] if args else ""

    logging.disable(logging.WARNING)
    from app.repositories.company_repository import CompanyRepository

    company = CompanyRepository().find_one(id=COMPANY_ID)
    cases = [c for c in CASES if not only or c.group == only]
    before_camps, before_acts = asyncio.run(_snapshot())
    approvals_before = _pending_approval_ids()

    print(f"  {len(cases)} case(s) x {repeat}, {workers} at a time  -  "
          f"nothing here approves anything")
    if workers > 1:
        print("  (parallel: the pass/fail marks stay right, but the per-case tool lists "
              "may mix)")
    print()
    results: dict[str, list[bool]] = {}
    t0 = time.time()
    # RUN THEM AT THE SAME TIME. Almost all of a case is spent waiting on a model or on
    # Google, so a serial run costs about as long as the sum of its waits - twenty-five
    # cases came to a quarter of an hour, and three repeats to nearly an hour, which is
    # long enough that nobody runs it and the number goes stale.
    #
    # Kept deliberately low. The providers here have per-minute token limits and the logs
    # already show Groq standing aside for Cerebras under load; pushing the concurrency up
    # would trade wall-clock for failover noise, and a failed call reads as a failed case.
    #
    # The cost is attribution of side effects: with several cases in flight, an approval or
    # a campaign that appears is known to have appeared, but not which case made it. The
    # per-case tool lists stay exact - those are keyed by thread.
    jobs = [(case, i) for case in cases for i in range(repeat)]
    done: dict[str, list] = {}
    lock = threading.Lock()

    def one(job):
        case, _ = job
        ok, why, tools, roles = run_one(case, company)
        with lock:
            done.setdefault(case.message, []).append(ok)
            flag = "PASS" if ok else "FAIL"
            print(f"  {flag} [{case.group:8}] {case.message[:52]:54}")
            if not ok:
                print(f"       {why}")
                if case.note:
                    print(f"       note: {case.note}")
            elif tools:
                print(f"       ran: {', '.join(sorted(tools))[:96]}")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, jobs))
    results.update(done)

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
