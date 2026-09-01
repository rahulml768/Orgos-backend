"""Where a message goes, measured across the whole marketing roster.

Routing is judged one incident at a time - a sentence goes to the wrong specialist, a
rule is added, and the prompt grows. It is now about 46,000 characters and roughly forty
of its rules exist because of a single report each. Nothing measured whether the earlier
rules still earned their place, or whether the last one broke three cases nobody retested.

So this is a scoreboard rather than a set of assertions about individual sentences: the
same thirty-eight messages, every run, with a floor the suite refuses to drop below. The
floor is what was measured the day it was written (33/38), not an aspiration - a change
that moves routing UP should raise it, and one that moves it down should have to say so
out loud rather than slip past.

Two things are deliberate:

  * The misses are printed with what was wanted and what came back, because the number
    alone tells you nothing about which direction it broke in.

  * Both halves of the confusable pairs are here - a keyword that spends and a keyword
    that ranks, paid search and organic search, an ads experiment and a landing-page
    test. A prompt can score well by sending everything to one owner; these are the cases
    that catch it.

Measured against a slimmed 3,000-character prompt on the same set, the long one scored
33/38 and the short one 32/38 - a tie overall, with the long one winning exactly the
cases that spend money ("block the free search terms", "replace our worst performing ad")
and losing the ones it drops into `chat`. That is the trade this file exists to watch.

Marked `llm`: it is a model's judgement being checked, and no fake can stand in for it.
"""

import pytest

from app.agents.intent_router import IntentRouter

pytestmark = pytest.mark.llm

DEPARTMENTS = [{"id": "d1", "name": "Marketing"}, {"id": "d2", "name": "HR & People"}]

AGENTS = [
    {"name": "Logan", "role": "google_ads_manager", "department_id": "d1"},
    {"name": "Mia", "role": "meta_ads_manager", "department_id": "d1"},
    {"name": "Reese", "role": "seo_specialist", "department_id": "d1"},
    {"name": "Noa", "role": "marketing_analyst", "department_id": "d1"},
    {"name": "Blake", "role": "content_writer", "department_id": "d1"},
    {"name": "Sam", "role": "social_media_manager", "department_id": "d1"},
    {"name": "Elliot", "role": "email_marketing_manager", "department_id": "d1"},
    {"name": "Devan", "role": "demand_gen_specialist", "department_id": "d1"},
    {"name": "Bo", "role": "brand_strategist", "department_id": "d1"},
    {"name": "Rio", "role": "research_analyst", "department_id": "d1"},
    {"name": "Pia", "role": "presentation_specialist", "department_id": "d1"},
    {"name": "Cass", "role": "creative_designer", "department_id": "d1"},
    {"name": "Harper", "role": "hr_director", "department_id": "d2"},
]

#: (expected, message). `<action>` in angle brackets means no specialist should be
#: chosen and the action itself is the answer.
CASES = [
    # ── plainly one owner's work ─────────────────────────────────────────────
    ("google_ads_manager", "google ads ka pichhle hafte ka kharcha kitna tha?"),
    ("google_ads_manager", "google ads me kaunse keywords add karne chahiye, wo add kar do"),
    ("google_ads_manager", "google ads campaign ka budget 500 kar do"),
    ("google_ads_manager", "google ads ka CPA bahut high hai, kuch karo"),
    ("google_ads_manager", "google ads me wasted search terms nikal ke negative me daal do"),
    ("google_ads_manager", "google ads ka experiment result dikhao"),
    ("google_ads_manager", "hamari search ads ki ROAS kya hai"),
    ("google_ads_manager", "ad copy google policy pass karegi ya nahi, check karo"),
    ("seo_specialist", "hamari site kis keyword pe rank kar sakti hai, organic ke liye"),
    ("seo_specialist", "blog ke meta tags optimise kar do"),
    ("seo_specialist", "site ka SEO audit kar do"),
    ("marketing_analyst", "GA4 me pichhle mahine ka organic traffic kitna tha"),
    ("marketing_analyst", "search console me impressions kitne aaye"),
    ("marketing_analyst", "website pe kaunse channel se sabse zyada visitors aate hain"),
    ("meta_ads_manager", "facebook ads ka budget badha do"),
    ("meta_ads_manager", "instagram ads ki performance kaisi hai"),
    ("content_writer", "AI agents pe ek blog post likh do"),
    ("email_marketing_manager", "naye users ke liye ek welcome email sequence banao"),
    ("demand_gen_specialist", "pricing page ka conversion improve karna hai, landing page bana do"),
    ("research_analyst", "hamare competitors kya charge karte hain, pata karo"),
    ("presentation_specialist", "investor ke liye ek slide deck bana do"),
    ("creative_designer", "instagram ke liye ek carousel design kar do"),

    # ── the same word, two owners - only one of them can spend ───────────────
    ("google_ads_manager", "jo keywords hum buy kar rahe hain unka bid badha do"),
    ("seo_specialist", "jin keywords pe hum rank karte hain unki list do"),
    ("google_ads_manager", "paid search ka kharcha kam karo"),
    ("marketing_analyst", "organic search se kitna traffic aaya"),
    ("brand_strategist", "hamari positioning kya honi chahiye market me"),
    ("social_media_manager", "hamara posting calendar agle hafte ka bana do"),

    # ── said without naming the account, and the account knows the answer ────
    ("google_ads_manager", "block the free search terms"),
    ("google_ads_manager", "replace our worst performing ad"),

    # ── the ones that must NOT become somebody's task ────────────────────────
    ("<ask_media>", "linkedin pe kal ke liye ek post schedule kar do"),
    ("<chat>", "abhi kaun kis task pe kaam kar raha hai"),
    ("<chat>", "hamare open tasks kis kis ke paas hain"),
    ("<chat>", "hamara ads budget kitna hona chahiye, kya sochte ho"),
    ("<chat>", "thanks bro"),
    ("<chat>", "31 August ko main free nahi hun"),
    ("<ask_hire_track>", "ek naya content writer hire karna hai"),
    ("<propose_workflow>", "product launch ke liye poora campaign chalao - content, ads, social sab"),
]

#: A floor, not a target. The same set scored 31, 32, 31 and 33 on four runs of identical
#: code - the router's verdict is not repeatable, which this file's own subject documents.
#: So this sits below the spread on purpose: it is here to catch a change that loses
#: SEVERAL cases, and a floor set to the best run just makes the suite flaky, which is a
#: test nobody reads. Raise it when a change lifts the whole spread, not one run of it.
FLOOR = 29


def test_the_roster_gets_its_own_work():
    """Score the whole set, and refuse to grade a run where no model answered.

    Every decision here comes from a live classification, and when both providers are
    unreachable - rate limited, or the account's quota spent - the router falls back to a
    keyword heuristic that sends nearly everything to `chat`. Measured in that state the
    same set scored 15/38 twice, with an identical miss list from two different providers,
    which is the tell: those runs were not routing at all. Failing then would report a
    product regression that is really an unpaid bill, so this skips and says which it is.
    """
    hits, misses, blind = 0, [], 0
    for want, message in CASES:
        d = IntentRouter().route(message, departments=DEPARTMENTS, agents=AGENTS)
        blind += (getattr(d, "source", "") or "") == "keyword"
        got = (d.role or "").strip() or f"<{d.action}>"
        if got == want:
            hits += 1
        else:
            misses.append(f"  {message!r}\n      wanted {want}, got {got}")
    if blind > len(CASES) // 3:
        pytest.skip(f"no model answered for {blind}/{len(CASES)} messages - routing was "
                    f"not exercised (check provider quota)")
    report = "\n".join(misses)
    assert hits >= FLOOR, (
        f"routing scored {hits}/{len(CASES)}, below the floor of {FLOOR}.\n{report}"
    )
