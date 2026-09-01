"""Live probe: Research Analyst (Morgan) — critique? handoff to Blake?

Answers:
1) Does Morgan go through ContentCritic / improve_before_showing? (code + runtime)
2) Can Taylor chain research → Blake via depends_on? (live decompose)
3) Does Blake write better when Morgan's findings are handed over? (live write + critic)
"""
from __future__ import annotations

import inspect
import json
import types

from dotenv import load_dotenv

load_dotenv()

AGENTS = [
    {"id": "a1", "name": "Blake", "role": "content_writer", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Blake, the Content Writer."},
    {"id": "a2", "name": "Quinn", "role": "social_media_manager", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Quinn, the Social Media Manager."},
    {"id": "a3", "name": "Morgan", "role": "research_analyst", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Morgan, the Research Analyst."},
    {"id": "a4", "name": "Sterling", "role": "brand_strategist", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Sterling, the Brand Strategist."},
    {"id": "a5", "name": "Taylor", "role": "marketing_director", "department_id": "d1",
     "departments": {"name": "Marketing"},
     "system_prompt": "You are Taylor, the Marketing Director."},
]

TASK = (
    "Research how AI employee / AI workforce platforms are positioned vs chatbots, "
    "then write a strong LinkedIn post for Zavorik grounded in that research."
)

# What Morgan would typically hand back (short hand-back + headline points).
# Format matches director._dispatch_subtasks: "Input from research_analyst to build on:"
MORGAN_HANDOFF = """
Research brief published: ai-workforce-vs-chatbots-report.md (12 sources).

Headline points (verbatim from report):
- Founders complain chatbots answer questions but don't finish work (support tickets, campaigns, hiring screens).
- Competitors (Motion, Adept-style demos, generic GPT wrappers) sell "AI assistant"; buyers still hire humans for execution.
- Trust gap: tools that only chat create demo theater; tools that ship artifacts (docs, posts, CRM updates) rebuild credibility.
- Positioning wedge for Zavorik: AI employees that own outcomes (draft → approve → publish), not another chat box.
- Cite cautiously: no invented market-share % — use qualitative buyer pain from reviews and G2 themes.
""".strip()


def _wire_blake(task: str):
    from app.agents.marketing.content_writer import ContentWriter

    agent = ContentWriter.__new__(ContentWriter)
    agent.company_id = "probe-co"
    agent.node = {
        "id": "id-blake", "role": "content_writer", "name": "Blake",
        "department_id": "d1", "system_prompt": "You are Blake.",
    }
    agent.depth = 0
    agent._task = task
    agent._agents = types.SimpleNamespace(
        get_company=lambda cid: {
            "name": "Zavorik",
            "description": "AI workforce platform — hire AI employees that run marketing, sales, ops.",
            "website": "https://zavorik.com",
            "industry": "B2B SaaS",
        },
        get_children=lambda *a, **k: [],
        get_by_department=lambda *a, **k: [],
    )
    agent._memory = types.SimpleNamespace(
        search=lambda *a, **k: [],
        get_department_memory=lambda *a, **k: [],
        get_agent_memory=lambda *a, **k: [],
    )
    agent._search = types.SimpleNamespace()
    agent._news = types.SimpleNamespace()
    agent._children = []
    agent._orch_emit = None
    agent._orch_node_id = None
    agent._director_reply_fn = None
    agent._clarifications_used = 0
    agent._sandbox_started = False
    agent._sandbox_session = "probe"
    agent._profile_line_memo = None
    agent._last_sources = ""
    agent._generated_assets = []
    agent._restricted = False
    agent._publish_table = lambda *a, **k: None
    agent._auto_save = lambda *a, **k: None
    agent._sample = lambda xs, n=20: xs[:n] if isinstance(xs, list) else xs
    agent.provider_connected = lambda p: False
    agent._recall_brand_profile = lambda: {
        "company_category": "AI workforce / AI employees platform",
        "company_positioning": "Hire AI teammates that actually ship work, not chatbots.",
    }
    agent._brand_profile_block = lambda: (
        "BRAND: Zavorik — AI workforce. AI employees that ship real work."
    )
    agent._brand_voice_snippet = lambda: "VOICE: direct, founder-to-founder."
    return agent


def section(title: str):
    print("\n" + "=" * 64)
    print(title)
    print("=" * 64)


def main():
    from app.agents.base import EmployeeAgent
    from app.agents.marketing.content_base import ContentBaseAgent
    from app.agents.marketing.content_writer import ContentWriter
    from app.agents.marketing.research_analyst import ResearchAnalyst
    from app.agents.marketing.director import MarketingDirector
    from app.services.content.content_critic import ContentCritic

    # ── 1) Architecture ────────────────────────────────────────────────────
    section("1) DOES MORGAN GO THROUGH CONTENT CRITIQUE?")
    print(f"ResearchAnalyst bases : {ResearchAnalyst.__mro__[:4]}")
    print(f"is ContentBaseAgent?  : {issubclass(ResearchAnalyst, ContentBaseAgent)}")
    print(f"is EmployeeAgent?     : {issubclass(ResearchAnalyst, EmployeeAgent)}")
    print(f"has improve_before_showing? : {hasattr(ResearchAnalyst, 'improve_before_showing')}")
    print(f"Blake is ContentBase? : {issubclass(ContentWriter, ContentBaseAgent)}")
    print(f"Blake has improve_before_showing? : {hasattr(ContentWriter, 'improve_before_showing')}")
    src = inspect.getsource(ResearchAnalyst._role_brief)
    print("Morgan role gate:",
          "evidence / no invent" if "Never invent" in src or "evidence" in src.lower() else "?")
    print("\nVERDICT: Morgan is evidence/research path — NOT ContentCritic polish.")
    print("         Blake/Quinn ARE ContentCritic (improve_before_showing via _llm_json_ctx).")

    # ── 2) Live decompose: research → writer ───────────────────────────────
    section("2) LIVE DECOMPOSE: research then content for Blake")
    import app.agents.marketing.director as dmod
    _orig = dmod.llm

    def _llm_fb(*a, **kw):
        kw = dict(kw)
        try:
            resp = _orig(*a, **kw)
            if (resp.choices[0].message.content or "").strip():
                return resp
        except Exception as e:
            print(f"(primary llm failed: {e})")
        print("(retrying with deepseek…)")
        kw["provider_override"] = "deepseek"
        kw.pop("reasoning_effort", None)
        return _orig(*a, **kw)

    dmod.llm = _llm_fb
    director = MarketingDirector.__new__(MarketingDirector)
    director.company_id = "probe-co"
    director.node = {
        "id": "dir1", "role": "marketing_director", "name": "Taylor",
        "department_id": "d1",
    }
    director.depth = 0
    director._agents = types.SimpleNamespace(
        get_by_department=lambda dept_id: [a for a in AGENTS if a["role"] != "marketing_director"],
        get_company=lambda cid: {"name": "Zavorik"},
    )
    director._memory = types.SimpleNamespace()
    director._recall_brand_profile = lambda: None
    director._active_delegations = None

    plan, _ = director._decompose_task({"task": TASK})
    dmod.llm = _orig
    if plan.get("error"):
        print("DECOMPOSE FAILED:", json.dumps(plan, indent=2)[:600])
        subs = []
    else:
        subs = plan.get("sub_tasks") or []
        for i, s in enumerate(subs, 1):
            print(f"  {i}. [{s.get('role')}] depends_on={s.get('depends_on')!r}")
            print(f"     {(s.get('task') or '')[:180]}")

    roles = [s.get("role") for s in subs]
    has_research = any("research" in (r or "") for r in roles)
    has_writer = any("content_writer" in (r or "") for r in roles)
    writer_depends = next(
        ((s.get("depends_on") or "") for s in subs if "content_writer" in (s.get("role") or "")),
        "",
    )
    chain_ok = has_research and has_writer and "research" in (writer_depends or "").lower()
    print(f"\nHas research_analyst?     {has_research}")
    print(f"Has content_writer?       {has_writer}")
    print(f"Writer depends_on research? {chain_ok}  (depends_on={writer_depends!r})")
    print("Handoff mechanism: director appends prior output as "
          "'Input from {role} to build on:' (up to 3000 chars).")

    # ── 3) Blake WITHOUT vs WITH research handoff ──────────────────────────
    section("3) LIVE BLAKE: without research vs with Morgan handoff")

    def write(label: str, task: str):
        blake = _wire_blake(task)
        critiques = []
        orig = blake.improve_before_showing

        def trace(copy, *, channel="", topic="", rounds=1):
            out = orig(copy, channel=channel, topic=topic, rounds=rounds)
            if (out or "").strip() != (copy or "").strip():
                critiques.append(True)
            return out

        blake.improve_before_showing = trace
        res, _ = blake._write_social_posts({
            "topic": "AI employees vs chatbots — why Zavorik",
            "platforms": ["LinkedIn"],
            "posts_per_platform": "1",
            "tone": "founder-direct, evidence-backed",
            "audience": "founders burned by chatbot demos",
        })
        posts = res.get("posts") or []
        copy = (posts[0].get("copy") if posts else "") or ""
        print(f"\n--- {label} ---")
        print(f"success={res.get('success')} posts={len(posts)} critique_rewrites={len(critiques)}")
        print(f"chars={len(copy)}")
        print(copy[:700] if copy else "(EMPTY)")
        return copy

    bare_task = "Write LinkedIn posts about Zavorik AI employees vs chatbots."
    with_research_task = (
        bare_task
        + "\n\nInput from research_analyst to build on:\n"
        + MORGAN_HANDOFF
    )

    copy_bare = write("BLAKE WITHOUT research handoff", bare_task)
    copy_rich = write("BLAKE WITH Morgan research handoff", with_research_task)

    section("4) ContentCritic scores (same critic Blake/Quinn use)")
    critic = ContentCritic()
    sources = "Zavorik AI workforce platform for founders. " + MORGAN_HANDOFF[:800]

    def score(label, copy):
        if not copy:
            print(f"{label}: no copy")
            return None
        v = critic.review(copy, sources=sources, company_name="Zavorik", channel="linkedin")
        d = v.as_dict()
        print(f"\n{label}")
        print(f"  score={d.get('score')} publishable={d.get('publishable')}")
        print(f"  findings={d.get('findings')}")
        print(f"  fix={d.get('fix')}")
        return d.get("score")

    s_bare = score("WITHOUT research", copy_bare)
    s_rich = score("WITH research handoff", copy_rich)

    section("SUMMARY")
    print("Morgan + ContentCritic?     NO — research is evidence/as-is (files + cited findings).")
    print("Blake + ContentCritic?      YES — improve_before_showing on copy fields.")
    print(f"Multi-agent research→Blake? {'YES' if chain_ok else 'PARTIAL / check plan above'}")
    print("Transfer mechanism:         depends_on + prior output pasted into next subtask.")
    if s_bare is not None and s_rich is not None:
        delta = float(s_rich) - float(s_bare)
        print(f"Critic delta (with - without research): {delta:+.1f}")
        print("Better with research?" , "YES" if delta > 0 else ("TIE" if delta == 0 else "NO this run"))


if __name__ == "__main__":
    main()
