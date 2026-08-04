"""Hire form / listing / sourcing must not go through Phase-2 rewrite."""

from app.agents.ceo_agent import (
    _hire_terminal_deliverable,
    _is_hire_ui_terminal,
)


def test_hire_form_action_is_terminal():
    assert _is_hire_ui_terminal([{"type": "hire_terms_intake"}]) is True
    assert _is_hire_ui_terminal([{"type": "job_post_drafted"}]) is True
    assert _is_hire_ui_terminal([{"type": "department_delegated"}]) is False


def test_hire_terminal_prefers_department_deliverable():
    actions = [
        {
            "type": "department_delegated",
            "deliverable": "Fill the hiring-details form below.",
        },
        {"type": "hire_terms_intake"},
    ]
    assert _hire_terminal_deliverable(None, actions) == "Fill the hiring-details form below."


def test_hire_terminal_fallback_when_form_only():
    assert "form" in _hire_terminal_deliverable(None, [{"type": "hire_terms_intake"}]).lower()
