"""A slot passed as a required argument is a missing fact, not an answer."""

import pytest

from app.agents.marketing.content_base import ContentBaseAgent


@pytest.mark.parametrize("value", [
    "[PLACEHOLDER - Trailer Manufacturer Name]", "[Client Name]", "{{client}}",
    "<company>", "(company name)", "TBD", "tba", "N/A", "n/a", "XXX", "???",
    "client name", "the customer's name", "PLACEHOLDER", "", "   ",
])
def test_slots_are_recognised_as_missing(value):
    """A required-argument check only asks whether something was passed, so
    "[PLACEHOLDER - Trailer Manufacturer Name]" satisfied it and the refusal never ran."""
    assert ContentBaseAgent._is_placeholder(value)


@pytest.mark.parametrize("value", [
    "Acme Trailers Inc", "Nucleo Analytics", "Bob's Trailers [East]",
    "Trailer Co (Midwest)", "3M", "X",
])
def test_real_values_pass_through(value):
    """Including names that merely contain a bracket - the slot is the whole value."""
    assert not ContentBaseAgent._is_placeholder(value)


def test_the_case_study_refuses_a_placeholder_client():
    """Given only a slot it wrote three thousand words inventing that company's founding
    story, dealer network, USDA certifications and 24-hour parts shipping."""
    from app.agents.marketing.content_writer import ContentWriter

    class _Writer(ContentWriter):
        def __init__(self):
            self.ROLE = "content_writer"

    out, meta = _Writer()._write_case_study({
        "client_name": "[PLACEHOLDER - Trailer Manufacturer Name]",
        "problem": "low organic traffic",
        "solution": "SEO overhaul",
    })
    assert meta["type"] == "error"
    assert "placeholder" in out["error"].lower()
    assert "ask the founder" in out["error"].lower()


def test_a_placeholder_in_any_required_field_is_caught():
    from app.agents.marketing.content_writer import ContentWriter

    class _Writer(ContentWriter):
        def __init__(self):
            self.ROLE = "content_writer"

    for args in (
        {"client_name": "Acme Trailers", "problem": "TBD", "solution": "SEO overhaul"},
        {"client_name": "Acme Trailers", "problem": "low traffic", "solution": "[TBD]"},
    ):
        _out, meta = _Writer()._write_case_study(args)
        assert meta["type"] == "error", args
