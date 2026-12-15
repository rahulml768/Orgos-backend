"""Premium proactive polish — subjects, quiet day, Did reconciliation."""

from __future__ import annotations

from app.services.company.proactive_service import ProactiveService
from app.services.social.digest_format import parse, subject_for


def test_subject_names_the_first_ask():
    digest = (
        "*What I did*\n- Looked at open work.\n\n"
        "*What needs you*\n"
        "- Priya has been waiting 4 days on the pricing reply\n"
        "- Approve the SEO audit scope\n"
    )
    sections = parse(digest)
    sub = subject_for("Acme - your proactive check-in", sections)
    assert "Priya" in sub
    assert "+1 more" in sub
    assert "2 things need you" not in sub


def test_subject_nothing_needs_you_when_empty_actions():
    digest = "*What I did*\n- Checked signals; all clear.\n"
    sections = parse(digest)
    sub = subject_for("Acme - morning", sections)
    assert sub.endswith("nothing needs you")


def test_reconcile_strips_invented_delegation():
    svc = ProactiveService.__new__(ProactiveService)
    digest = (
        "*What I did*\n"
        "- Analysed open hiring risk\n"
        "- I delegated the SEO audit to Reese\n"
        "- Created a task for the landing page\n\n"
        "*What needs you*\n"
        "- Confirm the pay band\n"
    )
    out = svc._reconcile_did(digest, actions=[{"type": "memory_searched"}])
    assert "delegated" not in out.lower()
    assert "created a task" not in out.lower()
    # No receipt, no section: wording filters let "Implemented the CSS plan" through.
    assert "hiring risk" not in out.lower() and "what i did" not in out.lower()
    assert "pay band" in out.lower()


def test_reconcile_replaces_model_claims_with_exact_execution_receipt():
    svc = ProactiveService.__new__(ProactiveService)
    digest = (
        "*What I did*\n"
        "- Created three launch tasks\n"
        "- Delegated the campaign to the whole marketing team\n"
        "- Wrote and published a launch plan\n\n"
        "*What needs you*\n"
        "- Confirm the launch budget\n"
    )
    out = svc._reconcile_did(
        digest,
        actions=[{"type": "deliverable_created", "title": "Launch decision brief"}],
    )

    assert "Created “Launch decision brief” and saved it in Documents." in out
    assert "three launch tasks" not in out.lower()
    assert "delegated the campaign" not in out.lower()
    assert "published a launch plan" not in out.lower()
    assert "launch budget" in out.lower()


def test_quiet_day_note_is_intentional():
    svc = ProactiveService.__new__(ProactiveService)
    svc._companies = type("C", (), {})()
    note = svc._quiet_day_note("cid", {"name": "Nucleo"})
    assert "Since yesterday" in note
    assert "Nothing new" in note
    assert "Nucleo" in note
