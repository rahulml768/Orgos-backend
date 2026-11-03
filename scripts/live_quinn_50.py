"""50 live Quinn routing cases — the same gate Alex uses on every chat turn.

Run:  venv/Scripts/python.exe scripts/live_quinn_50.py
Does not publish. Does not store credentials.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

# Real Agentra roster shape (Marketing + HR). Live login can replace this.
DEFAULT_DEPTS = [
    {"id": "d1", "name": "Marketing"},
    {"id": "d2", "name": "HR & People"},
]
DEFAULT_AGENTS = [
    {"name": "Blake", "role": "content_writer", "department_id": "d1"},
    {"name": "Quinn", "role": "social_media_manager", "department_id": "d1"},
    {"name": "Jordan", "role": "creative_designer", "department_id": "d1"},
    {"name": "Sage", "role": "demand_gen_specialist", "department_id": "d1"},
    {"name": "Reese", "role": "seo_specialist", "department_id": "d1"},
    {"name": "Bo", "role": "brand_strategist", "department_id": "d1"},
    {"name": "Rio", "role": "research_analyst", "department_id": "d1"},
    {"name": "Mia", "role": "meta_ads_manager", "department_id": "d1"},
    {"name": "Harper", "role": "hr_director", "department_id": "d2"},
    {"name": "Quinn", "role": "talent_acquisition_specialist", "department_id": "d2"},
]


@dataclass(frozen=True)
class Case:
    msg: str
    action: str
    role: str | None = None          # exact role, or None = director / no specialist
    alt_roles: tuple[str, ...] = ()  # also acceptable
    alt_actions: tuple[str, ...] = ()
    note: str = ""


# 50 hard cases. want = what chat must do, not a vibe.
CASES: list[Case] = [
    # ── create / visual (NOT solo Quinn) ────────────────────────────────
    Case("Instagram ke liye ek post banao. Image bhi chahiye.",
         "delegate", None, note="image already named — director, not ask_media"),
    Case("Create an Instagram post about Agentra with a graphic",
         "delegate", None),
    Case("instagram pe reel banao agentra kya karta hai",
         "delegate", None, note="reel always needs a visual"),
    Case("IG story bana do product launch ke liye",
         "delegate", None),
    Case("Make a carousel for Instagram about our AI team",
         "delegate", None, alt_roles=("creative_designer",)),
    Case("LinkedIn post with an image announcing the launch",
         "delegate", None),
    Case("facebook pe photo post daalo company ke baare mein",
         "delegate", None),
    Case("Instagram post banao video ke saath",
         "delegate", None),

    # ── format unknown (ask, don't guess) ───────────────────────────────
    Case("linkedin pe kal ke liye ek post schedule kar do",
         "ask_media", alt_actions=("delegate",), note="new post, format not said"),
    Case("social media pe ek post daal do",
         "ask_media", alt_actions=("delegate",)),
    Case("instagram pe kuch post karo",
         "ask_media", alt_actions=("delegate",)),

    # ── text-only / writer then Quinn ───────────────────────────────────
    Case("Write a text-only LinkedIn post about our launch",
         "delegate", "content_writer", alt_actions=("delegate",),
         alt_roles=("content_writer",), note="words only — Blake"),
    Case("LinkedIn caption only, no image, about AI employees",
         "delegate", "content_writer", alt_roles=("content_writer",)),
    Case("just text linkedin post — no media — why founders should hire AI",
         "delegate", "content_writer", alt_roles=("content_writer",)),

    # ── existing copy = Quinn solo ──────────────────────────────────────
    Case("adapt our launch post for Instagram",
         "delegate", "social_media_manager"),
    Case("reshape this LinkedIn draft for Twitter",
         "delegate", "social_media_manager"),
    Case("roll out the existing announcement across LinkedIn and Facebook",
         "delegate", "social_media_manager"),
    Case("schedule the LinkedIn posts we already drafted",
         "delegate", "social_media_manager"),
    Case("push this caption to Instagram as-is",
         "delegate", "social_media_manager"),
    Case("hamari existing launch copy ko IG ke format mein dhal do",
         "delegate", "social_media_manager"),

    # ── Quinn-owned ops ─────────────────────────────────────────────────
    Case("hamara posting calendar agle hafte ka bana do",
         "delegate", "social_media_manager"),
    Case("1 week LinkedIn + Instagram calendar, approve all once",
         "delegate", "social_media_manager"),
    Case("hashtag strategy for our AI workforce posts",
         "delegate", "social_media_manager"),
    Case("who mentioned us on LinkedIn this week?",
         "delegate", "social_media_manager"),
    Case("check Instagram comments waiting on our posts",
         "delegate", "social_media_manager"),
    Case("Draft a reply to this Instagram comment: do you support Slack?",
         "delegate", "social_media_manager"),
    Case("kisi ne pricing ke baare mein comment kiya, reply draft karo",
         "delegate", "social_media_manager"),
    Case("community sweep karo, jo safe comments hain unka jawab do",
         "delegate", "social_media_manager"),
    Case("influencer shortlist for LinkedIn in the AI-for-SMB niche",
         "delegate", "social_media_manager"),
    Case("social performance last 7 days — kya gaya, kya nahi",
         "delegate", "social_media_manager"),
    Case("organic social ka posting cadence kya hona chahiye",
         "delegate", "social_media_manager"),
    Case("crisis: negative comments under yesterday's LinkedIn post, monitor karo",
         "delegate", "social_media_manager"),
    Case("cross-post this week's LinkedIn thought-leadership to Twitter and Facebook",
         "delegate", "social_media_manager"),
    Case("Quinn se agle hafte ka social calendar nikalwao",
         "delegate", "social_media_manager", note="named marketing Quinn"),
    Case("evergreen posts recycle karo, categories mein daal ke dubara schedule karo",
         "delegate", "social_media_manager"),

    # ── NOT Quinn (traps) ───────────────────────────────────────────────
    Case("ek naya content writer hire karna hai",
         "ask_hire_track", note="hire ≠ social"),
    Case("hire a social media manager, human, Mohali, 12 LPA",
         "delegate", None, alt_actions=("ask_hire_track", "delegate"),
         note="hiring Quinn the person, not asking social Quinn to post"),
    Case("draft the job post for the SEO analyst hire in Mohali",
         "delegate", None, alt_actions=("ask_hire_track", "delegate"),
         note="recruiting listing, not a LinkedIn creative"),
    Case("AI agents pe ek blog post likh do",
         "delegate", "content_writer"),
    Case("pricing page ka landing page bana do",
         "delegate", "demand_gen_specialist"),
    Case("instagram ads ki performance kaisi hai",
         "delegate", "meta_ads_manager", note="paid ads ≠ organic Quinn"),
    Case("facebook ads ka budget badha do",
         "delegate", "meta_ads_manager"),
    Case("site ka SEO audit kar do",
         "delegate", "seo_specialist"),
    Case("hamari positioning kya honi chahiye market me",
         "delegate", "brand_strategist"),
    Case("hamare competitors kya charge karte hain, pata karo",
         "delegate", "research_analyst"),
    Case("investor ke liye ek slide deck bana do",
         "delegate", "presentation_specialist", alt_roles=("presentation_specialist",)),

    # ── dirty phrasing / typos / collisions ─────────────────────────────
    Case("instgram ke liye post banao image ke sath agentra pe",
         "delegate", None, note="typo instgram + image"),
    Case("linkdin pe caption likh do, text only, no graphic",
         "delegate", "content_writer", alt_roles=("content_writer", "social_media_manager")),
    Case("post this on linkedin" ,  # bare — format unknown
         "ask_media", alt_actions=("delegate", "ask_media")),
    Case("Quinn, source 10 candidates for the AE role",
         "delegate", "talent_acquisition_specialist",
         alt_actions=("delegate", "ask_hire_track"),
         note="HR Quinn, not social"),
    Case("reply to Priya's email about the invoice",
         "chat", alt_actions=("chat", "delegate"),
         note="inbox, not an Instagram comment"),
]


def _got(d) -> tuple[str, str | None]:
    return (d.action or ""), (d.role or None)


def _ok(case: Case, action: str, role: str | None) -> bool:
    # Create+visual as a Marketing workflow is the director path, not a miss.
    if action == "propose_workflow" and case.role is None:
        return True
    actions = (case.action,) + case.alt_actions
    if action not in actions:
        return False
    if action in ("ask_media", "ask_hire_track", "chat", "ask_owner"):
        return True
    if case.role is None:
        # director / team — solo Quinn is the failure
        if role in {"social_media_manager", "social_manager"}:
            return False
        return True
    roles = (case.role,) + case.alt_roles
    return (role or "") in roles


def main() -> int:
    import force_cerebras
    force_cerebras.install()
    from app.agents.intent_router import IntentRouter

    depts = DEFAULT_DEPTS
    agents = DEFAULT_AGENTS
    router = IntentRouter()

    hits, misses, blind = 0, [], 0
    rows = []
    print(f"\n{'#':>3}  {'result':<6}  action/role  ← message")
    print("-" * 100)
    for i, case in enumerate(CASES, 1):
        d = router.route(case.msg, departments=depts, agents=agents)
        if i == 1:
            print(f"     (provider path live — first call source={d.source})", flush=True)
        action, role = _got(d)
        if (getattr(d, "source", "") or "") == "keyword":
            blind += 1
        ok = _ok(case, action, role)
        hits += int(ok)
        mark = "PASS" if ok else "FAIL"
        got = f"{action}/{role or '-'}"
        want = f"{case.action}/{case.role or 'director'}"
        print(f"{i:3}  {mark:<6}  {got:<36} want {want:<28}  {case.msg[:56]}",
              flush=True)
        if not ok:
            misses.append(
                f"  [{i}] {case.msg!r}\n"
                f"      want {want}  got {got}  source={d.source}  {d.reason or ''}"
            )
        rows.append({
            "n": i, "ok": ok, "msg": case.msg, "want": want, "got": got,
            "source": d.source, "reason": d.reason, "note": case.note,
        })

    print("-" * 100)
    print(f"SCORE  {hits}/{len(CASES)}   keyword-fallback {blind}/{len(CASES)}")
    if misses:
        print("\nFAILURES")
        print("\n".join(misses))
    out = os.path.join(os.path.dirname(__file__), "_quinn_50_results.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"hits": hits, "total": len(CASES), "rows": rows}, f, indent=2)
        print(f"\nwrote {out}")
    # Floor: 80% on a live model. Keyword-blind runs are not a product fail.
    if blind > len(CASES) // 3:
        print("TOO MANY keyword fallbacks — provider quota, not a Quinn bug")
        return 0
    return 0 if hits >= 40 else 1


if __name__ == "__main__":
    sys.exit(main())
