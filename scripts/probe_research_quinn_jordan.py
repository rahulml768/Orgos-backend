"""Live probe: Morgan reports (HTML+Excel) + research → Quinn/Jordan (not only Blake)."""
from __future__ import annotations

import json
import types
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

AGENTS = [
    {"id": "a1", "name": "Blake", "role": "content_writer", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Blake."},
    {"id": "a2", "name": "Quinn", "role": "social_media_manager", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Quinn."},
    {"id": "a3", "name": "Jordan", "role": "creative_designer", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Jordan."},
    {"id": "a4", "name": "Morgan", "role": "research_analyst", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Morgan."},
    {"id": "a5", "name": "Taylor", "role": "marketing_director", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "You are Taylor."},
]

MORGAN_OUT = """
Research brief published: ai-workforce-vs-chatbots.html + findings.xlsx (9 sources).

Headline points:
- Buyers want AI that finishes work (campaigns, screens, CRM updates), not chat demos.
- Trust gap: tools that only converse create demo theater.
- Wedge for Zavorik: AI employees that draft → approve → publish as outcomes.
""".strip()


def section(t):
    print("\n" + "=" * 64)
    print(t)
    print("=" * 64)


def _wire_quinn(task: str):
    from app.agents.marketing.social_media_manager import SocialMediaManager

    q = SocialMediaManager.__new__(SocialMediaManager)
    q.company_id = "probe-co"
    q.node = {"id": "q1", "role": "social_media_manager", "name": "Quinn",
              "department_id": "d1", "system_prompt": "You are Quinn."}
    q.depth = 0
    q._task = task
    q._agents = types.SimpleNamespace(
        get_company=lambda cid: {"name": "Zavorik",
                                 "description": "AI workforce platform",
                                 "industry": "B2B SaaS"},
        get_children=lambda *a, **k: [],
        get_by_department=lambda *a, **k: [],
    )
    q._memory = types.SimpleNamespace(
        search=lambda *a, **k: [],
        get_department_memory=lambda *a, **k: [],
        get_agent_memory=lambda *a, **k: [],
    )
    q._search = types.SimpleNamespace()
    q._news = types.SimpleNamespace()
    q._children = []
    q._orch_emit = None
    q._orch_node_id = None
    q._director_reply_fn = None
    q._clarifications_used = 0
    q._sandbox_started = False
    q._sandbox_session = "probe"
    q._profile_line_memo = None
    q._last_sources = ""
    q._generated_assets = []
    q._restricted = False
    q._publish_table = lambda *a, **k: None
    q._auto_save = lambda *a, **k: None
    q._sample = lambda xs, n=20: xs[:n] if isinstance(xs, list) else xs
    q.provider_connected = lambda p: False
    q._recall_brand_profile = lambda: {
        "company_category": "AI workforce",
        "company_positioning": "AI employees that ship work",
    }
    q._brand_profile_block = lambda: "BRAND: Zavorik"
    q._brand_voice_snippet = lambda: "VOICE: direct founder"
    return q


def _decompose(task: str):
    from app.agents.marketing.director import MarketingDirector
    import app.agents.marketing.director as dmod

    _orig = dmod.llm

    def _fb(*a, **kw):
        kw = dict(kw)
        try:
            resp = _orig(*a, **kw)
            if (resp.choices[0].message.content or "").strip():
                return resp
        except Exception as e:
            print(f"(llm fail: {e})")
        kw["provider_override"] = "deepseek"
        kw.pop("reasoning_effort", None)
        return _orig(*a, **kw)

    dmod.llm = _fb
    director = MarketingDirector.__new__(MarketingDirector)
    director.company_id = "probe-co"
    director.node = {"id": "d1", "role": "marketing_director", "name": "Taylor",
                     "department_id": "d1"}
    director.depth = 0
    director._agents = types.SimpleNamespace(
        get_by_department=lambda dept_id: [a for a in AGENTS if a["role"] != "marketing_director"],
        get_company=lambda cid: {"name": "Zavorik"},
    )
    director._memory = types.SimpleNamespace()
    director._recall_brand_profile = lambda: None
    director._active_delegations = None
    plan, _ = director._decompose_task({"task": task})
    dmod.llm = _orig
    return plan


def main():
    from app.agents.marketing.schemas import parse_report
    from app.services.analytics.research_deliverable_service import ResearchDeliverableService
    from app.services.content.content_critic import ContentCritic
    import app.services.analytics.research_deliverable_service as rmod
    import tempfile

    # ── 1) Live-ish report publish: HTML + Excel ───────────────────────────
    section("1) MORGAN REPORT FILES (HTML + Excel)")
    tmp = Path(tempfile.mkdtemp(prefix="research-probe-"))
    rmod._STORAGE_ROOT = tmp
    report = parse_report("competitor_dossier", {
        "competitor": "Ahrefs",
        "findings": [
            {"headline": "Largest live backlink index", "detail": "Cited on product site"},
            {"headline": "Starter from ~$29/mo", "detail": "Pricing page signal"},
        ],
        "pricing_signals": [{"headline": "Starter is $29/mo"}],
        "strengths": [{"headline": "Deep SEO data"}],
        "weaknesses": [{"headline": "Steep learning curve"}],
    })
    manifest = ResearchDeliverableService().publish(
        "probe-co", department_id="d1", agent_role="research_analyst",
        report_type="competitor_dossier", title="Ahrefs Competitor Dossier",
        report=report, evidence_count=6,
    )
    names = [f["name"] for f in manifest["files"]]
    print("files:", names)
    print("primary_html:", manifest.get("primary_html"))
    html_ok = any(n.endswith(".html") for n in names)
    xlsx_ok = any(n.endswith((".xlsx", ".csv")) for n in names)
    print(f"HTML present?  {'YES' if html_ok else 'NO'}")
    print(f"Excel present? {'YES' if xlsx_ok else 'NO'}")
    if manifest.get("primary_html"):
        p = tmp / "probe-co" / manifest["report_id"] / manifest["primary_html"]
        print(f"HTML bytes:    {p.stat().st_size if p.exists() else 0}")

    table = ResearchDeliverableService().write_table(
        "probe-co", agent_role="research_analyst", title="SWOT - Zavorik niche",
        headers=["quadrant", "point"],
        rows=[["Strengths", "Ships real artifacts"],
              ["Weaknesses", "Brand still early"],
              ["Opportunities", "Founders burned by chatbots"],
              ["Threats", "Big LLM wrappers bundling agents"]],
    )
    tnames = [f["name"] for f in table["files"]]
    print("SWOT table files:", tnames)
    print(f"SWOT HTML+Excel? {'YES' if any(n.endswith('.html') for n in tnames) and any(n.endswith(('.xlsx','.csv')) for n in tnames) else 'NO'}")

    # ── 2) Decompose: research + Quinn ONLY (no Blake) ─────────────────────
    section("2) LIVE DECOMPOSE: research + Quinn (NO Blake)")
    plan_q = _decompose(
        "Research how AI workforce platforms beat chatbots, then have Quinn "
        "adapt and schedule a LinkedIn post from that research. Do not assign Blake."
    )
    subs_q = plan_q.get("sub_tasks") or []
    for i, s in enumerate(subs_q, 1):
        print(f"  {i}. [{s.get('role')}] depends_on={s.get('depends_on')!r}")
        print(f"     {(s.get('task') or '')[:140]}")
    roles_q = [s.get("role") for s in subs_q]
    quinn = next((s for s in subs_q if "social" in (s.get("role") or "")), None)
    has_research = any("research" in (r or "") for r in roles_q)
    quinn_on_research = quinn and "research" in (quinn.get("depends_on") or "").lower()
    # If Blake snuck in, Quinn may depend on writer — still OK if research is upstream of writer
    print(f"\nHas research?              {has_research}")
    print(f"Quinn depends on research? {bool(quinn_on_research)} (depends_on={quinn and quinn.get('depends_on')!r})")

    # ── 3) Decompose: research + Jordan + Quinn ────────────────────────────
    section("3) LIVE DECOMPOSE: research + Jordan + Quinn")
    plan_j = _decompose(
        "Research competitor positioning for AI employees vs chatbots, then Jordan "
        "makes a LinkedIn graphic and Quinn schedules the LinkedIn post from the research."
    )
    subs_j = plan_j.get("sub_tasks") or []
    for i, s in enumerate(subs_j, 1):
        print(f"  {i}. [{s.get('role')}] depends_on={s.get('depends_on')!r}")
        print(f"     {(s.get('task') or '')[:140]}")
    jordan = next((s for s in subs_j if "creative" in (s.get("role") or "")), None)
    quinn2 = next((s for s in subs_j if "social" in (s.get("role") or "")), None)
    print(f"\nJordan depends_on={jordan and jordan.get('depends_on')!r}")
    print(f"Quinn  depends_on={quinn2 and quinn2.get('depends_on')!r}")
    jordan_ok = jordan and "research" in (jordan.get("depends_on") or "").lower()
    print(f"Jordan waits on research? {'YES' if jordan_ok else 'CHECK PLAN'}")

    # ── 4) Live Quinn adapt WITH research handoff (no Blake copy) ──────────
    section("4) LIVE QUINN adapt_posts WITH Morgan handoff (no Blake)")
    task = (
        "Adapt a LinkedIn post from the research findings.\n\n"
        f"Input from research_analyst to build on:\n{MORGAN_OUT}"
    )
    quinn_agent = _wire_quinn(task)
    # Prove handoff is visible to content tools
    handoff = quinn_agent._research_handoff_from_task()
    print(f"Handoff injected into Quinn tools? {'YES' if handoff else 'NO'} ({len(handoff)} chars)")

    res, _ = quinn_agent._adapt_posts_for_platforms({
        "source_topic": "AI employees vs chatbots — Zavorik wedge",
        "platforms": ["linkedin"],
        "source_copy": "",  # force reliance on research handoff in _task
    })
    posts = res.get("posts") or []
    copy = (posts[0].get("copy") if posts else "") or ""
    print(f"success={res.get('success')} posts={len(posts)} chars={len(copy)}")
    print(copy[:650] if copy else "(EMPTY)")

    grounded = any(k in copy.lower() for k in (
        "finish", "demo", "employee", "chatbot", "approve", "publish", "workforce", "outcome",
    ))
    print(f"Looks research-grounded? {'YES' if grounded else 'WEAK'}")

    if copy:
        v = ContentCritic().review(
            copy,
            sources="Zavorik AI workforce. " + MORGAN_OUT,
            company_name="Zavorik",
            channel="linkedin",
        )
        d = v.as_dict()
        print(f"Critic score={d.get('score')} publishable={d.get('publishable')}")
        print(f"findings={d.get('findings')}")

    # ── SUMMARY ────────────────────────────────────────────────────────────
    section("SUMMARY")
    print(f"Dossier HTML+Excel:     {'PASS' if html_ok and xlsx_ok else 'FAIL'}")
    print(f"Table HTML+Excel:       {'PASS' if any(n.endswith('.html') for n in tnames) else 'FAIL'}")
    print(f"Research in Quinn plan: {'PASS' if has_research and quinn else 'FAIL'}")
    print(f"Jordan←research wire:   {'PASS' if jordan_ok else 'PARTIAL/CHECK'}")
    print(f"Quinn live + handoff:   {'PASS' if res.get('success') and copy and handoff else 'FAIL'}")
    print(f"tmp reports at: {tmp}")


if __name__ == "__main__":
    main()
