"""Prices the product does not charge, one click from being published.

Asked to rewrite this site's own pricing page, the page WAS fetched and its own words were
in the evidence - "the Starter plan is free forever, no credit card" - and the draft came
back pricing Starter at $19/mo with 5 GB of storage, 24/7 support and "thousands of teams",
ending "the content is ready for publishing".
"""

from app.agents.marketing.content_base import ContentBaseAgent

SOURCE = (
    "Is this really free to start? Yes. The Starter plan is free forever, no credit card. "
    "One AI employee, one department. Upgrade when you're ready. Does my data train your "
    "models? Never. Can I bring my own API key? Yes."
)

DRAFT = (
    "Starter - $19 /mo. Perfect for freelancers and small teams. Unlimited users, "
    "5 GB storage, basic analytics. Growth - $49 /mo, 20 GB storage, advanced analytics. "
    "Enterprise - custom pricing, unlimited storage. All plans include 24/7 support. "
    "Join thousands of teams that trust us. 30-day money-back guarantee."
)


def test_every_invented_commercial_term_is_caught():
    found = ContentBaseAgent.unconfirmed_claims(DRAFT, SOURCE)
    for expected in ("$19 /mo", "$49 /mo", "5 GB", "20 GB", "24/7",
                     "thousands of teams", "30-day"):
        assert any(expected.lower().replace(" ", "") == c.lower().replace(" ", "")
                   or expected.lower() in c.lower()
                   for c in found), f"{expected} was not flagged: {found}"


def test_copy_that_stays_inside_the_source_flags_nothing():
    """The guard must not fire on a rewrite that respects what the page says - otherwise it
    would be noise on every good draft."""
    grounded = ("The Starter plan is free forever - no credit card, one AI employee, "
                "one department. Upgrade when you're ready.")
    assert ContentBaseAgent.unconfirmed_claims(grounded, SOURCE) == []


def test_a_figure_the_founder_supplied_is_not_invented():
    """Proof points and the offer the founder typed are sources too."""
    draft = "Trusted by 400 teams. Plans from $29/mo."
    assert ContentBaseAgent.unconfirmed_claims(draft, SOURCE) != []
    assert ContentBaseAgent.unconfirmed_claims(
        draft, SOURCE, "400 teams already onboard", "pricing starts at $29/mo") == []


def test_the_same_figure_is_reported_once():
    draft = "$19/mo for Starter. Still $19/mo next year. $19/mo forever."
    assert len(ContentBaseAgent.unconfirmed_claims(draft, SOURCE)) == 1


def test_formatting_differences_do_not_count_as_invention():
    """"$1,299" in the copy and "$1299" on the page are the same number."""
    assert ContentBaseAgent.unconfirmed_claims("It costs $1,299 per seat.",
                                               "Enterprise seats are $1299.") == []
    assert ContentBaseAgent.unconfirmed_claims("Includes 5 GB.", "Includes 5GB of storage.") == []


def test_nothing_to_check_is_not_an_accusation():
    assert ContentBaseAgent.unconfirmed_claims("", SOURCE) == []
    assert ContentBaseAgent.unconfirmed_claims("No numbers here at all.", SOURCE) == []
