"""Live quality probe: Blake write → critique → Quinn adapt → critic score.

Does NOT publish. Shows whether posts are real prose or broken/empty.
"""
from __future__ import annotations

import json
import types
from dotenv import load_dotenv

load_dotenv()


def _wire(agent, role: str, name: str):
    agent.company_id = "probe-co"
    agent.node = {
        "id": f"id-{role}", "role": role, "name": name,
        "department_id": "d1", "system_prompt": f"You are {name}.",
    }
    agent.depth = 0
    agent._task = (
        "Improve company reputation on LinkedIn and Instagram with posts "
        "about Zavorik — AI workforce platform for founders."
    )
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

    # Avoid deliverable / DB side effects
    agent._publish_table = lambda *a, **k: None
    agent._auto_save = lambda *a, **k: None
    agent._sample = lambda xs, n=20: xs[:n] if isinstance(xs, list) else xs
    agent.provider_connected = lambda p: False
    agent._recall_brand_profile = lambda: {
        "company_category": "AI workforce / AI employees platform",
        "company_positioning": "Hire AI teammates that actually ship work, not chatbots.",
        "core_worldview": "Founders should run a full team without hiring a full team.",
    }
    agent._brand_profile_block = lambda: (
        "BRAND: Zavorik — AI workforce platform. Positioning: AI employees that ship "
        "real work for founders. Not another chatbot."
    )
    agent._brand_voice_snippet = lambda: (
        "VOICE: direct, founder-to-founder, no corporate fluff, short punchy lines."
    )
    return agent


def _print_posts(label, posts):
    print(f"\n{'='*60}\n{label} ({len(posts)} posts)\n{'='*60}")
    for i, p in enumerate(posts[:4], 1):
        copy = (p.get("copy") or p.get("caption") or "").strip()
        print(f"\n--- #{i} {p.get('platform') or '?'} ---")
        print(f"chars: {len(copy)}")
        print(copy if copy else "(EMPTY)")
        if p.get("hashtags"):
            print(f"tags: {p.get('hashtags')}")
        # crude quality flags
        flags = []
        if len(copy) < 40:
            flags.append("TOO_SHORT")
        if "{{" in copy or "[Your" in copy or "TODO" in copy:
            flags.append("PLACEHOLDER")
        if copy.count("\n\n\n") > 2:
            flags.append("BROKEN_LAYOUT")
        ai_tells = ("delve", "landscape", "leverage", "in today's fast-paced",
                    "game-changer", "unlock the power")
        hits = [t for t in ai_tells if t in copy.lower()]
        if hits:
            flags.append("AI_FLUFF:" + ",".join(hits))
        print("flags:", ", ".join(flags) if flags else "OK")


def main():
    from app.agents.marketing.content_writer import ContentWriter
    from app.agents.marketing.social_media_manager import SocialMediaManager
    from app.services.content.content_critic import ContentCritic

    topic = "rebuilding Zavorik's reputation on social — why AI employees beat empty chatbots"

    print("1) BLAKE write_social_posts (critique wired via _llm_json_ctx)…")
    blake = _wire(ContentWriter.__new__(ContentWriter), "content_writer", "Blake")
    # Track critique improvements
    improved = []
    orig_improve = blake.improve_before_showing

    def tracing_improve(copy, *, channel="", topic="", rounds=1):
        out = orig_improve(copy, channel=channel, topic=topic, rounds=rounds)
        if (out or "").strip() != (copy or "").strip():
            improved.append({"channel": channel, "before": copy[:180], "after": (out or "")[:180]})
        return out

    blake.improve_before_showing = tracing_improve

    res, action = blake._write_social_posts({
        "topic": topic,
        "platforms": ["LinkedIn", "Instagram"],
        "posts_per_platform": "2",
        "tone": "honest founder, recovery — not PR spin",
        "audience": "founders who tried AI tools and got burned",
    })
    if res.get("error") or not res.get("success"):
        print("BLAKE FAILED:", json.dumps(res, indent=2)[:800])
        return
    posts = res.get("posts") or []
    _print_posts("BLAKE DRAFTS (after auto-critique)", posts)
    print(f"\nCritique rewrites applied: {len(improved)}")
    for r in improved[:3]:
        print(f"  channel={r['channel']}")
        print(f"  BEFORE: {r['before']}")
        print(f"  AFTER : {r['after']}")

    source_copy = "\n\n".join(
        f"[{p.get('platform')}] {p.get('copy')}" for p in posts if p.get("copy")
    )[:1500]

    print("\n2) QUINN adapt_posts_for_platforms…")
    quinn = _wire(SocialMediaManager.__new__(SocialMediaManager), "social_media_manager", "Quinn")
    q_improved = []
    q_orig = quinn.improve_before_showing

    def q_trace(copy, *, channel="", topic="", rounds=1):
        out = q_orig(copy, channel=channel, topic=topic, rounds=rounds)
        if (out or "").strip() != (copy or "").strip():
            q_improved.append(True)
        return out

    quinn.improve_before_showing = q_trace

    qres, qaction = quinn._adapt_posts_for_platforms({
        "source_topic": topic,
        "platforms": ["linkedin", "instagram"],
        "source_copy": source_copy,
    })
    if qres.get("error") or not qres.get("success"):
        print("QUINN FAILED:", json.dumps(qres, indent=2)[:800])
        return
    qposts = qres.get("posts") or []
    _print_posts("QUINN ADAPTED (after critique)", qposts)
    print(f"Quinn critique rewrites: {len(q_improved)}")
    print(f"Quinn action type: {qaction.get('type')}")

    print("\n3) ContentCritic score on best LinkedIn post…")
    sample = next((p.get("copy") for p in qposts if "link" in (p.get("platform") or "").lower()), None)
    sample = sample or (qposts[0].get("copy") if qposts else "")
    if sample:
        verdict = ContentCritic().review(
            sample,
            sources="Zavorik AI workforce platform for founders",
            company_name="Zavorik",
            channel="linkedin",
        )
        d = verdict.as_dict() if hasattr(verdict, "as_dict") else dict(verdict)
        print(f"score      : {d.get('score')}")
        print(f"publishable: {d.get('publishable')}")
        print(f"scorable   : {d.get('scorable')}")
        print(f"findings   : {d.get('findings')}")
        print(f"fix        : {d.get('fix')}")
    else:
        print("No copy to score.")

    print("\n4) QUINN schedule_social_post (LinkedIn, no image — should create approval path or soft fail)…")
    # Stub approval so we don't need a real company row
    scheduled = {"called": False}

    class FakeApproval:
        def request_approval(self, **kwargs):
            scheduled["called"] = True
            scheduled["payload"] = kwargs.get("payload")
            return {"id": "approval-probe-1", "title": kwargs.get("title")}

    import app.services.workflow.approval_service as aps
    _real = aps.ApprovalService
    aps.ApprovalService = FakeApproval  # type: ignore
    try:
        # Also stub calendar
        import app.services.scheduling.calendar_service as cal
        class FakeCal:
            def create_item(self, *a, **k):
                return {"id": "cal-1", "metadata": {}}
            def update_item(self, *a, **k):
                return {}
        cal.CalendarService = FakeCal  # type: ignore

        li_copy = sample or "Zavorik ships AI employees that do real work — not another chatbot demo."
        # Run improve path inside schedule
        sres, saction = quinn._schedule_social_post({
            "platform": "linkedin",
            "post_copy": li_copy,
            "scheduled_at": "asap",
            "campaign": "reputation recovery",
        })
        print("schedule result keys:", list(sres.keys()))
        print("success:", sres.get("success"), "error:", sres.get("error"))
        print("approval created:", scheduled["called"])
        if scheduled.get("payload"):
            pc = (scheduled["payload"].get("post_copy") or "")[:300]
            print("approved copy head:", pc)
    finally:
        aps.ApprovalService = _real

    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    blake_ok = bool(posts) and all(len((p.get("copy") or "")) > 40 for p in posts)
    quinn_ok = bool(qposts) and all(len((p.get("copy") or "")) > 40 for p in qposts)
    print(f"Blake produced real posts?     {'YES' if blake_ok else 'NO'}")
    print(f"Critique ran (Blake)?          {'YES' if improved else 'no rewrite (may already be ok)'}")
    print(f"Quinn adapted real posts?      {'YES' if quinn_ok else 'NO'}")
    print(f"Schedule path wired?           {'YES' if scheduled.get('called') else 'NO / blocked'}")


if __name__ == "__main__":
    main()
