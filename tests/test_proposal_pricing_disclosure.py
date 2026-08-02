"""A proposal goes to a customer with money in it. What the gate caught has to be said.

_humanize_publish already strips any hard number the sources do not support and leaves
"[PLACEHOLDER - needs a real figure]" in its place. Nothing on the proposal surfaced that,
and the hand-off asked the agent to "flag any [TO CONFIRM] pricing" - a different marker,
written by the model when it knows it has no price, not by the gate when it catches one
being invented. A proposal could reach a client with a stripped price in the pricing table
and the covering note saying nothing about it.
"""

from app.agents.marketing.content_base import ContentBaseAgent


SOURCES = ("Client: Acme Trailers. Problem: inbound leads dried up. Solution: SEO retainer. "
           "No pricing on file for this client.")


def test_a_priced_proposal_with_nothing_on_file_is_all_invention():
    draft = ("## Pricing options\n"
             "- **Starter** - audit + 4 pages: $2,500/mo\n"
             "- **Growth** - full retainer: $6,000/mo on a 12-month term\n"
             "- 30-day money-back guarantee. Trusted by hundreds of manufacturers.")
    found = ContentBaseAgent.unconfirmed_claims(draft, SOURCES)
    for expected in ("$2,500", "$6,000", "12-month", "30-day", "hundreds of"):
        assert any(expected.lower() in c.lower() for c in found), f"{expected} not caught: {found}"


def test_a_proposal_that_declines_to_price_is_clean():
    """The model doing the right thing must not be accused of inventing."""
    draft = ("## Pricing options\n- **Starter** - audit + 4 pages: [TO CONFIRM]\n"
             "- **Growth** - full retainer: [TO CONFIRM]")
    assert ContentBaseAgent.unconfirmed_claims(draft, SOURCES) == []


def test_pricing_the_client_actually_agreed_is_not_invention():
    """A figure carried in the pricing context, or recalled from company memory, is sourced -
    the gate checks against exactly what the model was shown."""
    on_file = SOURCES + " Agreed rate: $4,000/mo for a 6-month term."
    draft = "- **Retainer**: $4,000/mo on a 6-month term."
    assert ContentBaseAgent.unconfirmed_claims(draft, on_file) == []


def test_the_hand_off_cannot_stay_quiet_about_a_stripped_price():
    """Marketing discloses this on every draft; a document that goes to a customer is not
    the place to be quieter."""
    import inspect

    from app.agents.sales.account_executive import AccountExecutive

    src = inspect.getsource(AccountExecutive._write_proposal)
    assert 'report.get("placeholders")' in src
    assert 'report.get("unsourced_claims")' in src
    assert "cannot go to the client" in src
    assert "not describe it as ready to send" in src.replace("Do\n", "").replace("  ", " ")
