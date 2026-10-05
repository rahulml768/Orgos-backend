"""A director plans achievable written output without weakening a human's format request."""
from datetime import datetime, timezone

from app.services.departments import mission


def test_director_uses_native_written_outputs_and_preserves_human_format_requirements():
    brief = mission.week_brief(
        ground="The team can research public sources. ", worth="Make the decision easier.\n",
        waits=[("nothing", "usable now"), ("an_open_decision", "needs a decision")],
        never="Nothing is published or sent.", max_items=3)
    assert "complete work written out in the reply" in brief
    assert "HTML or Markdown" in brief
    assert "content, coverage and evidence" in brief
    assert "Do not add a PDF, Word/Doc or Google Docs requirement" in brief
    assert "A format explicitly requested by a human stays required" in brief
    assert "hold the item for that dependency and ask Alex" in brief
    assert "Another format cannot satisfy the human's request" in brief


def test_requested_pdf_completion_condition_survives_validation_and_saved_handoff(monkeypatch):
    from app.repositories import initiative_repository

    saved_steps = []
    class Plans:
        def find_by_name(self, *a):
            return None

        def active(self, *a, **kw):
            return []

        def create(self, *a, **kw):
            return {"id": "plan"}

        def steps_for(self, *a):
            return {}

        def add_steps(self, initiative_id, company_id, steps):
            saved_steps.extend(steps)
            return len(steps)

    monkeypatch.setattr(initiative_repository, "InitiativeRepository", Plans)
    requested = "The founder-requested PDF with the complete sourced competitor brief."
    week = mission.validated_week({
        "mission": "Prepare the founder's requested investor research pack.",
        "work": [{"who": "research_analyst", "what": "Prepare the founder-requested PDF brief",
                  "done_when": requested, "waits_on": "nothing", "day": "2026-10-06"}],
    }, [{"name": "Morgan", "role": "research_analyst"}], ["2026-10-06"], 3,
        options=("nothing", "an_open_decision"), holds={"an_open_decision": "an open decision"})
    assert week["work"][0]["done_when"] == requested
    opened = mission.open_week({"id": "company", "timezone": "UTC"}, {"name": "Marketing"},
                               week, datetime(2026, 10, 6, tzinfo=timezone.utc))
    assert opened["initiative_id"] == "plan"
    assert f"Done when: {requested}" in saved_steps[0]["brief"]
    assert "HTML" not in saved_steps[0]["brief"]
