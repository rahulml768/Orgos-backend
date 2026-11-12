"""A joint plan never offers anything for votes or reviews, and is drafted knowing what is connected."""

from app.agents.ceo.delegation import _JOINT_PLAN_RULES, _drop_vote_incentives


def test_vote_and_review_incentives_are_left_out():
    plan = ("| Early‑bird perk | “Early‑access free trial for anyone who up‑votes us within 48 hrs.” |\n"
            "Offer a free month in exchange for a review.\n"
            "Ask people to take a look and give honest feedback.")
    out = _drop_vote_incentives(plan)
    assert "up‑votes" not in out and "in exchange for a review" not in out
    assert "honest feedback" in out


def test_an_ordinary_plan_is_untouched():
    plan = "Launch at 12:01 PT. Post on LinkedIn and X. Email early users a link to the page."
    assert _drop_vote_incentives(plan) == plan


def test_the_rules_name_tools_and_platform_bans():
    assert "CONNECTED TOOLS" in _JOINT_PLAN_RULES and "upvotes" in _JOINT_PLAN_RULES


def test_a_reward_beside_a_vote_is_left_out_and_reviewing_copy_is_not():
    plan = ("| **Copy hook** | “Your vote fuels our next feature and enters you for a giveaway.” |\n"
            "| **Pre-header** | Help us hit our launch goals - vote and unlock a special giveaway. |\n"
            "| Founder | Review the free-trial copy before Friday |\n"
            "Leave a review and get a free month.")
    out = _drop_vote_incentives(plan)
    assert "giveaway" not in out and "free month" not in out
    assert "Review the free-trial copy" in out


def test_our_own_site_is_put_right_and_others_are_left_alone():
    from app.agents.ceo.delegation import _own_site_fixed
    text = ("Landing page: https://agentra.com/launch-demo. Sign off: Agentra (agentra.io). "
            "Live site: agentra.live. Compare with sintra.ai and www.agentra.co.")
    out = _own_site_fixed(text, "https://agentra.live")
    assert "agentra.com" not in out and "agentra.io" not in out and "agentra.co" not in out
    assert "https://agentra.live/launch-demo" in out and "sintra.ai" in out


def test_asks_for_votes_become_asks_for_feedback_and_counting_votes_stays():
    from app.agents.ceo.delegation import _feedback_not_votes
    plan = ("Would you mind up‑voting us? Here's the link.\n"
            "| CTA button | “Up‑vote on Product Hunt” |\n"
            "LinkedIn: We're live! Support us with an up‑vote 👉 [PH link]\n"
            "| Metric | Up‑vote conversion target |")
    out = _feedback_not_votes(plan)
    assert "mind up" not in out and "Would you take a look" in out
    assert "See us on Product Hunt" in out and "take a look and share your feedback" in out
    assert "Up‑vote conversion target" in out


def test_tools_nobody_connected_are_said_as_kinds():
    from app.agents.ceo.delegation import _named_as_kinds
    plan = "Social snippets (ready for Buffer/Hootsuite). Send from Gmail. Track in HubSpot."
    tools = [{"name": "Buffer", "kind": "a social scheduler"},
             {"name": "Hootsuite", "kind": "a social scheduler"},
             {"name": "Gmail", "kind": "an email sender"},
             {"name": "HubSpot", "kind": "a CRM"}]
    out = _named_as_kinds(plan, tools, ["gmail"], "Plan our Product Hunt launch")
    assert "Buffer" not in out and "Hootsuite" not in out and "HubSpot" not in out
    assert "ready for a social scheduler (not connected yet))" in out
    assert "Send from Gmail" in out and "a CRM (not connected yet)" in out


def test_a_weekday_is_the_one_its_date_falls_on():
    from datetime import date
    from app.agents.ceo.delegation import _weekdays_fixed
    today = date(2026, 11, 12)
    text = ("Launch T-0 = Thursday Nov 21 2026. Copy due Tue Nov 5? No - Fri 4 Dec. "
            "Recap on Monday, December 7th.")
    out = _weekdays_fixed(text, today)
    assert "Saturday Nov 21 2026" in out          # 21 Nov 2026 is a Saturday
    assert "Fri 4 Dec" in out                     # already right
    assert "Fri Nov 5" in out                     # no year: the next 5 Nov is in 2027, a Friday
    assert "Monday, December 7th" in out          # 7 Dec 2026 is a Monday


def test_catalog_tools_nobody_connected_are_marked_and_channels_are_not():
    from app.agents.ceo.delegation import _catalog_tools_marked
    plan = ("Use the existing email tool (e.g., HubSpot). A LinkedIn carousel and an X thread. "
            "Send from Gmail. Track in Google Analytics - not connected yet.")
    out = _catalog_tools_marked(plan, ["gmail"], "Plan our Product Hunt launch")
    assert "HubSpot (not connected yet)" in out
    assert "LinkedIn carousel" in out and "Send from Gmail." in out
    assert out.count("not connected yet") == 2       # HubSpot, and Analytics left as it was
