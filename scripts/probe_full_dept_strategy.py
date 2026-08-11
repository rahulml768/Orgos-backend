"""Live: does '1000 qualified leads full department strategy' produce a closed loop?"""
from __future__ import annotations

import types
from dotenv import load_dotenv

load_dotenv()

AGENTS = [
    {"id": "a1", "name": "Blake", "role": "content_writer", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Blake"},
    {"id": "a2", "name": "Quinn", "role": "social_media_manager", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Quinn"},
    {"id": "a3", "name": "Jordan", "role": "creative_designer", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Jordan"},
    {"id": "a4", "name": "Morgan", "role": "research_analyst", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Morgan"},
    {"id": "a5", "name": "Sterling", "role": "brand_strategist", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Sterling"},
    {"id": "a6", "name": "Parker", "role": "campaign_manager", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Parker"},
    {"id": "a7", "name": "Sage", "role": "demand_gen_specialist", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Sage"},
    {"id": "a8", "name": "Reese", "role": "seo_specialist", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Reese"},
    {"id": "a9", "name": "Kai", "role": "meta_ads_manager", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Kai"},
    {"id": "a10", "name": "Logan", "role": "google_ads_manager", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Logan"},
    {"id": "a11", "name": "Elliot", "role": "email_marketing_manager", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Elliot"},
    {"id": "a12", "name": "Avery", "role": "marketing_analyst", "department_id": "d1",
     "departments": {"name": "Marketing"}, "system_prompt": "Avery"},
]

TASK = (
    "US SaaS market mein Zavorik ke liye 1,000 qualified leads generate karne ki "
    "full marketing strategy banao. Research, content, SEO, ads, email, lead capture, "
    "aur weekly reporting sab include karo — department jaise kaam kare."
)


def main():
    from app.agents.marketing.director import MarketingDirector
    import app.agents.marketing.director as dmod

    _orig = dmod.llm

    def _fb(*a, **kw):
        kw = dict(kw)
        try:
            r = _orig(*a, **kw)
            if (r.choices[0].message.content or "").strip():
                return r
        except Exception as e:
            print("fail", e)
        kw["provider_override"] = "deepseek"
        kw.pop("reasoning_effort", None)
        return _orig(*a, **kw)

    dmod.llm = _fb
    d = MarketingDirector.__new__(MarketingDirector)
    d.company_id = "probe-co"
    d.node = {"id": "dir", "role": "marketing_director", "name": "Taylor",
              "department_id": "d1"}
    d.depth = 0
    d._agents = types.SimpleNamespace(
        get_by_department=lambda x: AGENTS,
        get_company=lambda c: {"name": "Zavorik"},
    )
    d._memory = types.SimpleNamespace()
    d._recall_brand_profile = lambda: None
    d._active_delegations = None

    plan, _ = d._decompose_task({"task": TASK})
    dmod.llm = _orig

    subs = plan.get("sub_tasks") or []
    print("=" * 64)
    print("LIVE DECOMPOSE: 1000 qualified leads — full department ask")
    print("=" * 64)
    print(f"sub_tasks={len(subs)}  gaps={plan.get('gaps')}")
    for i, s in enumerate(subs, 1):
        print(f"{i}. [{s.get('role')}] depends_on={s.get('depends_on')!r}")
        print(f"   {(s.get('task') or '')[:170]}")

    roles = [s.get("role") for s in subs]
    print("\nROLE ORDER:", " → ".join(roles) if roles else "(none)")
    chained = sum(1 for s in subs if s.get("depends_on"))
    print(f"chained hops: {chained}/{len(subs)}")

    vision = [
        "brand_strategist|campaign_manager",  # strategist-ish
        "research_analyst",
        "content_writer|seo_specialist",
        "meta_ads_manager|google_ads_manager|campaign_manager",
        "demand_gen_specialist",
        "marketing_analyst",
    ]
    present = set(roles)
    print("\nVision coverage:")
    for v in vision:
        opts = v.split("|")
        hit = next((o for o in opts if o in present), None)
        print(f"  {'YES' if hit else 'NO '}  {v}" + (f" → {hit}" if hit else ""))

    # Closed loop = multi-hop chain ending at analyst depending on craft, not all parallel after research
    deep = any(
        (s.get("depends_on") or "") not in ("", None, "research_analyst")
        for s in subs
    )
    print("\nVERDICT:")
    print("  Full Strategist→Research→Content→Ads→Leads→Analyst loop?",
          "NO — not enforced")
    print("  What we get today:",
          "research→parallel craft slices" if chained else "mostly parallel / thin plan")
    print("  Deep craft→craft depends (beyond research)?", "YES" if deep else "NO")


if __name__ == "__main__":
    main()
