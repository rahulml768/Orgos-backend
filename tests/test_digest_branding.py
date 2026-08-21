"""Whose name is on the founder's morning mail.

Every unprompted digest used to open with this product's name, written out as a literal in
six places across three services. That is the right name for exactly one workspace - ours -
and the wrong one for every customer, whose founder opens their own morning briefing to find
a vendor's brand sitting above their own numbers. It reads as software talking about itself
rather than as their company reporting to them.

The name now comes off the company row, which is the only place it can be right for
everyone.
"""

from __future__ import annotations

import inspect

import pytest

from app.services.social.digest_delivery import brand, titled

CO = {"id": "co-1", "name": "Northwind Trading"}


# ── The name itself ─────────────────────────────────────────────────────────────

def test_the_company_name_is_used():
    assert brand(CO) == "Northwind Trading"
    assert titled(CO, "morning briefing") == "Northwind Trading - morning briefing"


@pytest.mark.parametrize("company", [None, {}, {"name": ""}, {"name": "   "}])
def test_a_company_with_no_name_gets_no_name_rather_than_a_placeholder(company):
    """An empty heading is honest. A placeholder - "Your company", "Workspace" - is a
    sentence claiming to know something nobody recorded."""
    assert brand(company) == ""
    assert titled(company, "morning briefing") == "Morning briefing"


def test_the_fallback_still_reads_as_a_heading():
    """Dropping the name must not leave a lowercase fragment where a title was."""
    assert titled({}, "weekly review") == "Weekly review"


def test_whitespace_around_a_name_does_not_reach_the_heading():
    assert titled({"name": "  Northwind  "}, "x") == "Northwind - x"


# ── Nothing hardcodes a brand any more ──────────────────────────────────────────

@pytest.mark.parametrize("module,attr", [
    ("app.services.company.proactive_service", "ProactiveService._deliver"),
    ("app.services.company.proactive_service", "ProactiveService.run_weekly_for_company"),
    ("app.services.company.briefing_service", None),
])
def test_no_product_name_is_written_into_the_digest_headers(module, attr):
    """The check that stops this coming back. Six literals across three files is what made
    it survive so long - each one looked like a one-off."""
    import importlib

    mod = importlib.import_module(module)
    if attr:
        obj = mod
        for part in attr.split("."):
            obj = getattr(obj, part)
        src = inspect.getsource(obj)
    else:
        src = inspect.getsource(mod)
    lowered = src.lower()
    for banned in ("zavorik ai -", "your zavorik ai", "orgos -"):
        assert banned not in lowered, f"{module}:{attr} still hardcodes a brand"


def test_the_daily_header_is_built_from_the_company():
    src = inspect.getsource(
        __import__("app.services.company.proactive_service", fromlist=["x"]).ProactiveService._deliver)
    assert "titled(company," in src


def test_the_default_is_not_evaluated_at_import_time():
    """A default argument is evaluated once, when the module loads - before any company
    exists. Building the header there would bake in whichever company happened to be first,
    or more likely none at all."""
    from app.services.company.proactive_service import ProactiveService

    sig = inspect.signature(ProactiveService._deliver)
    assert sig.parameters["header"].default is None
    assert sig.parameters["subject"].default is None


def test_an_explicit_header_still_wins():
    """The weekly review passes its own, and the meeting passes carry theirs."""
    src = inspect.getsource(
        __import__("app.services.company.proactive_service", fromlist=["x"]).ProactiveService._deliver)
    assert "header or " in src
    assert "subject or " in src
