"""
Fabrication gate - invented specifics must never reach a client's page.

Every case below is taken from real production output. A 1,211-word blog for a real
excavation contractor shipped with 15 invented figures, an invented employee, and
"NSDAP-certified" - a garbling of NESHAP (the EPA asbestos standard) into the acronym
of the Nazi party. The brief already carried "NEVER INVENT FACTS ABOUT THE CLIENT" in
the system prompt, and the model ignored it.

That is the whole lesson of this gate: a prompt rule is a suggestion, a code check is a
guarantee. Humanise and word-count only started working once they were enforced in code;
anti-fabrication is the same.
"""

import pytest

from app.agents.marketing.content_base import unsourced_claims

# What the NCA brief actually gave us: a topic and keywords. No client results, no
# prices, no certifications.
NCA_SOURCES = (
    "Brand: NCA Excavating. Website https://www.ncaexcavating.com/. Task: website blog. "
    "Keywords: demolition and excavation services, demolition site cleanup, residential "
    "tear-down services, lot preparation services, residential demolition contractors, "
    "site preparation for construction. Topic: What Do Homeowners Often Overlook Before "
    "Starting a Tear-Down Project? Length 1500 words."
)


@pytest.mark.parametrize("snippet,expect", [
    ("the redesign added $30,000 to the budget", "money: $30,000"),
    ("saving the owner $8,500 in labor", "money: $8,500"),
    ("cut support tickets 22 percent", "percent: 22 percent"),
    ("we diverted 85 % of demolition debris", "percent: 85 %"),
    ("qualified leads jump 68%", "percent: 68%"),
    ("our asbestos-abatement crew is NSDAP-certified", "credential: NSDAP-certified"),
    ("we are SOC2 compliant", "credential: SOC2 compliant"),
])
def test_invented_specifics_are_caught(snippet, expect):
    assert expect in unsourced_claims(snippet, NCA_SOURCES)


def test_the_nazi_acronym_is_caught():
    """The single worst line shipped: NESHAP garbled into NSDAP on a real contractor's
    blog. A credential claim is checkable and catastrophic when wrong - it must never
    depend on the model having read the brief."""
    flagged = unsourced_claims(
        "Our asbestos-abatement crew is NSDAP-certified, and we keep a log of every bag.",
        NCA_SOURCES,
    )
    assert flagged == ["credential: NSDAP-certified"]


def test_percentages_are_not_skipped():
    """Regression: the first pattern ended in `%\\b`. A word boundary between '%' and a
    space never matches, so every percentage silently passed the gate."""
    assert unsourced_claims("traffic rose 18 % last year", NCA_SOURCES) == ["percent: 18 %"]


# ── Must stay quiet when the fact is real ────────────────────────────────────
def test_sourced_number_is_allowed():
    assert unsourced_claims("we saved $12,000", "the invoice came to 12,000 dollars") == []


def test_sourced_percentage_is_allowed():
    assert unsourced_claims("leads rose 68% overall", "case study: leads rose 68%") == []


def test_sourced_credential_is_allowed():
    assert unsourced_claims("our crew is NESHAP-certified", "crew holds NESHAP certification") == []


def test_qualitative_copy_is_untouched():
    """Copy with no checkable specifics is not the gate's business."""
    assert unsourced_claims(
        "We build fast, mobile-friendly sites and stick around after launch.", "") == []


def test_empty_text():
    assert unsourced_claims("", NCA_SOURCES) == []
    assert unsourced_claims(None, NCA_SOURCES) == []


def test_duplicate_claims_reported_once():
    flagged = unsourced_claims("it cost $9,000 and again $9,000 later", NCA_SOURCES)
    assert flagged == ["money: $9,000"]
