"""Copy that invents a pricing model for a company that has not decided one.

Measured on a real LinkedIn post. With the company fact sheet in context, Quinn used every
fact it had correctly - which departments are live, that the unshipped ones are not charged
for, that every action needs approval - and then wrote "replace the cost of hiring multiple
specialists with a predictable subscription and activate only the departments you need".

Zavorik's own answer today is "free while in early access, plans not decided". We rewrote
the pricing page that morning precisely to stop quoting a number nobody had agreed to;
this one line puts the model back.

The prompt rule alone did not stop it. Adding the rule DID remove the invented security
and guarantee claims from the same post - "end-to-end encryption", "data never leaves your
cloud environment" - but a billing SHAPE reads to a model as positioning rather than as
price, so it survived verbatim. Hence a deterministic gate beside the number gate, which
cannot see this because there is no number in it.

Narrow on purpose: it fires only when the sources contain no pricing language at all. A
company whose own material talks about plans keeps its copy untouched.
"""

import pytest

from app.agents.marketing.content_base import unsourced_billing

INVENTED = ("Replace the cost of hiring multiple specialists with a predictable "
            "subscription and activate only the departments you need.")
NO_PRICING = "We are free while you are in early access. Plans are not decided yet."


def test_the_line_that_was_actually_written_is_caught():
    found = unsourced_billing(INVENTED, NO_PRICING)
    assert any("subscription" in f for f in found)
    assert any("activate only the departments" in f for f in found)


@pytest.mark.parametrize("copy", [
    "Simple per-seat pricing that scales with you.",
    "Billed monthly, cancel any time.",
    "Only pay for what you use.",
    "Our paid plans start soon.",
])
def test_other_ways_of_describing_billing_are_caught_too(copy):
    """The shape matters, not the wording - each of these tells a buyer how they will be
    charged by a company that has not decided how it will charge."""
    assert unsourced_billing(copy, NO_PRICING)


@pytest.mark.parametrize("sources", [
    "Growth is $79 per department per month.",
    "See our pricing page for plans.",
    "Billed annually at ₹5000.",
    "Subscription starts after the trial.",
])
def test_a_company_that_does_state_its_pricing_is_left_alone(sources):
    """This gate exists for the absence of an answer, not to police companies that have
    one. Rewriting truthful pricing copy would be the same defect pointing the other way."""
    assert unsourced_billing(INVENTED, sources) == []


@pytest.mark.parametrize("copy", [
    "Marketing and HR & People are live today.",
    "Email our subscribers this week.",
    "Every AI action needs your approval.",
    "",
])
def test_copy_that_makes_no_billing_claim_is_untouched(copy):
    assert unsourced_billing(copy, NO_PRICING) == []


def test_it_is_wired_into_the_gate_the_writers_already_run():
    """A checker nothing calls is a checker that never fires."""
    import inspect

    from app.agents.marketing.content_base import ContentBaseAgent
    src = inspect.getsource(ContentBaseAgent._strip_unsourced_claims)
    assert "unsourced_billing" in src
