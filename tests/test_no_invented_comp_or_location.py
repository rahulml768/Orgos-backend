"""A salary band is not something to default.

Asked to hire, the director offered "$80k - $110k base (US market)" and "Remote-first,
US-based" as suggested defaults - to a company hiring in India. That is not a starting
point the founder nudges; it is a figure they now have to argue down, in a currency and a
market nobody mentioned, possibly several times what the role costs where they are.

The brief asked for it: "suggest a sensible default for each" covered comp and location
alongside headcount and start date. Those are not the same kind of thing. Headcount is the
owner's own choice and a wrong guess costs a word to correct. A salary band is a fact about
a market, and the only honest way to put a number beside one is to go and look it up.
"""

from app.agents.hr.director import HRDirector


def _brief() -> str:
    d = HRDirector.__new__(HRDirector)
    d.node = {"name": "Harper", "department_id": "hr"}
    d._team_lines = lambda: ""
    return d._role_brief()


def test_the_owners_own_choices_may_still_carry_a_default():
    """Work arrangement, headcount and start date are theirs to pick - offering one saves
    a round trip and costs a word to correct."""
    brief = _brief().lower()
    assert "sensible default" in brief
    for field in ("work arrangement", "headcount", "start date"):
        assert field in brief


def test_comp_and_location_are_excluded_by_name():
    brief = _brief()
    assert "COMP AND LOCATION ARE NOT YOURS TO DEFAULT" in brief


def test_the_reason_names_the_real_failure_not_just_the_rule():
    """A rule with no reason attached is one the model talks itself out of."""
    brief = _brief().lower()
    assert "market you have not looked at" in brief
    assert "country you were never told" in brief


def test_it_points_at_the_honest_way_to_get_a_number():
    """Refusing to invent is only half an answer if there is a real one available."""
    brief = _brief()
    assert "research_talent_market" in brief
    assert "real ranges from real sources" in brief


def test_inventing_a_value_is_still_forbidden_outright():
    brief = _brief()
    assert "NEVER state an unconfirmed value as a fact" in brief
    assert "invent nothing" in brief
