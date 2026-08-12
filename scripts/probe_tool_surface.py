"""LIVE: call every tool Alex is offered, through the real dispatch, and report what happens.

Not a unit test - this goes through _dispatch_tool exactly as a model call would, hits the
real DB and the real internet, and says for each tool: did it run, did it come back with
something usable, or did it fail.

  PYTHONPATH=. python scripts/probe_tool_surface.py <company_id> [--writes]

Without --writes only read-only tools run; --writes adds the ones that create rows.
Tools that reach OUTSIDE the company (sending, publishing, delegating real work) are never
run here - they are listed as skipped with the reason.
"""
import sys, time, logging, json
logging.basicConfig(level=logging.ERROR)

from app.agents.ceo_agent import CeoAgent, TOOLS

CID = sys.argv[1]
WRITES = "--writes" in sys.argv

# Tools whose whole point is to reach outside or start real work. Never fired by a probe.
OUTWARD = {
    "prepare_tool_action": "drafts a real email/message for a human to confirm",
    "delegate_to_specialist": "starts real work, costs a full agent run",
    "delegate_to_department": "starts real work, costs a full agent run",
    "coordinate_departments": "starts real work across teams",
    "social_replies": "sends/dismisses real public replies",
    "dynamic_team": "needs a live ephemeral session id",
    "playbook": "use=sends via an integration, save=needs founder intent",
    "workflow": "propose/start kicks off a real pipeline",
    "review_approval": "approves real pending work",
    "suggest_connect_tool": "puts a Connect card in front of the founder",
    "schedule_event": "writes to their real calendar",
    "calendar_connection": "OAuth flow",
    "team_standup": "runs every specialist agent - minutes and real cost",
    "show_org_chart": "safe but needs a live UI to render",
}

# (args, writes?) per tool. Reads first; writes only with --writes.
CASES: dict[str, tuple[dict, bool]] = {
    # ── reads / lookups ──
    "pending": ({"scope": "overview"}, False),
    "recall": ({"kind": "memory", "query": "revenue"}, False),
    "check_integration": ({"provider": "gmail"}, False),
    "find_deliverable": ({"query": "memo"}, False),
    "get_brand_strategy": ({}, False),
    "graph_lookup": ({"entity": "Riyash"}, False),
    "task_overview": ({}, False),
    # ── research / external reads ──
    "web_search": ({"query": "SEO agency pricing India 2026", "max_results": 3}, False),
    "deep_research": ({"topic": "AI marketing agencies 2026", "save_to_memory": False}, False),
    "verify": ({"type": "web_claim", "claim": "Google launched AI Overviews"}, False),
    "analyze": ({"kind": "competitor", "name": "WebFX"}, False),
    "scan_opportunities": ({}, False),
    "measure_goal": ({"metric": "organic traffic", "goal": "grow organic traffic"}, False),
    "report": ({"source": "analytics", "days": 7}, False),
    "forecast": ({"metric": "revenue", "horizon": "next quarter"}, False),
    "growth_insight": ({"focus_area": "revenue"}, False),
    # ── produce ──
    "present_visually": ({"viz_type": "bar", "title": "Probe",
                          "data": [{"label": "A", "value": 1}]}, False),
    "create_plan": ({"goal": "probe plan", "steps": ["one", "two"]}, False),
    # ── writes ──
    "remember": ({"kind": "observation", "subject": "probe check",
                  "content": "tool probe ran"}, True),
    "log_metric": ({"metric_name": "probe_metric", "value": "1"}, True),
    "task": ({"action": "create", "title": "Probe task (safe to delete)"}, True),
    "okr": ({"action": "create", "title": "Probe objective (safe to delete)"}, True),
    "initiative": ({"action": "update"}, True),
    "write_deliverable": ({"title": "Probe doc (safe to delete)",
                           "markdown": "# probe\nthis is a tool probe."}, True),
    "set_search_profile": ({"must_include_topics": ["seo"]}, True),
    "resolve": ({"kind": "commitment", "id": "00000000-0000-0000-0000-000000000000"}, True),
}

agent = CeoAgent(CID)
offered = sorted(t["function"]["name"] for t in TOOLS)
print(f"tools offered to the model: {len(offered)}\n")

ok = fail = skipped = untested = 0
for name in offered:
    if name in OUTWARD:
        print(f"  SKIP  {name:<22} {OUTWARD[name]}")
        skipped += 1
        continue
    if name not in CASES:
        print(f"  ----  {name:<22} no probe case written")
        untested += 1
        continue
    args, is_write = CASES[name]
    if is_write and not WRITES:
        print(f"  SKIP  {name:<22} write - pass --writes to run")
        skipped += 1
        continue
    t0 = time.time()
    try:
        result, action = agent._dispatch_tool(name, dict(args))
    except Exception as e:
        print(f"  FAIL  {name:<22} raised {type(e).__name__}: {str(e)[:90]}")
        fail += 1
        continue
    took = time.time() - t0
    err = (result or {}).get("error") if isinstance(result, dict) else None
    atype = (action or {}).get("type")
    if err or atype == "error":
        print(f"  FAIL  {name:<22} [{took:4.1f}s] {str(err)[:95]}")
        fail += 1
    else:
        blob = json.dumps(result, default=str)
        print(f"  OK    {name:<22} [{took:4.1f}s] type={atype} {len(blob)}B "
              f"{blob[:70].replace(chr(10), ' ')}")
        ok += 1

print(f"\nok={ok} fail={fail} skipped={skipped} no-case={untested}")
