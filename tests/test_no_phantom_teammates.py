"""A company with nobody hired must not be told about colleagues it does not have.

The rules and tool descriptions name the seeded roster ("delegate to seo_specialist
(Reese)", "Blake (writes), Quinn (publishes)") because that is how roles are disambiguated
once a team exists. On a workspace with zero departments the model borrowed one: a
proactive digest offered to "cue Reese (our SEO specialist)". Reese does not work there -
nobody does - and the founder has no way to tell that from the digest.

Saying "those are only labels" did not hold; two later lines use the names as facts. So
the names are removed instead.
"""

from __future__ import annotations

from unittest.mock import patch

from app.agents.ceo import prompt as ceo_prompt
from app.agents.ceo.agent import build_system_prompt

ROSTER = frozenset({"Reese", "Blake", "Quinn", "Jordan", "Sage"})
COMPANY = {"name": "Nucleo", "website": "https://nucleo.com"}
STAFF = [{"name": "Blake", "role": "content_writer",
          "departments": {"name": "Marketing"}}]


def _prompt(employees):
    with patch.object(ceo_prompt, "_template_roster_names", return_value=ROSTER):
        return build_system_prompt(COMPANY, [], [], all_employees=employees)


def test_no_roster_name_survives_when_nobody_is_hired():
    prompt = _prompt([])
    for name in ROSTER:
        assert name not in prompt, f"{name} leaked into a prompt for an empty company"


def test_the_routing_advice_survives_the_removal():
    """Taking the names out must not take the instruction out with them."""
    prompt = _prompt([])
    assert "seo_specialist" in prompt
    assert "delegate_to_specialist" in prompt
    assert "a specialist" in prompt


def test_the_prompt_says_plainly_that_there_is_nobody():
    assert "Team: NOBODY" in _prompt([])


def test_names_are_kept_for_a_company_that_actually_has_the_team():
    prompt = _prompt(STAFF)
    assert "Reese" in prompt
    assert "Blake (content_writer)" in prompt
    assert "Team: NOBODY" not in prompt


def test_an_unreadable_template_table_does_not_break_the_prompt():
    """The strip is a safety net, not a dependency - if templates cannot be read the
    prompt must still build."""
    with patch.object(ceo_prompt, "_template_roster_names", return_value=frozenset()):
        assert build_system_prompt(COMPANY, [], [], all_employees=[])
