"""A week is done only when its parts are; a step is held to its Done when; pictures count.

Measured: a week closed "done" with all five parts stuck; a step asking for "one teaser for
LinkedIn and one for X" came back with four LinkedIn images and none for X, and those four
were never shown to the check that called the step undelivered.
"""
import pytest

from app.services.company.initiative_runner import _done_when_rule, done_when
from app.services.company.promise_work import team_work


class _Repo:
    def __init__(self, steps, active=True):
        self.steps, self.active_ = steps, active
        self.status = None

    def steps_for(self, ids):
        return {ids[0]: self.steps}

    def active(self, company_id, limit=20):
        return [{"id": "i1", "name": "Week", "outcome": "Five posts"}] if self.active_ else []

    def set_status(self, initiative_id, company_id, status):
        self.status = status
        return {"id": initiative_id}


@pytest.mark.parametrize("steps,expected", [
    ([{"title": "a", "status": "done"}, {"title": "b", "status": "done"}], "done"),
    ([{"title": "a", "status": "done"}, {"title": "b", "status": "blocked"}], "incomplete"),
    ([{"title": "a", "status": "blocked"}, {"title": "b", "status": "blocked"}], "incomplete"),
    ([{"title": "a", "status": "pending"}], "incomplete"),
])
def test_a_week_is_done_only_when_every_part_is(monkeypatch, steps, expected):
    from app.services.departments import mission
    repo = _Repo(steps)
    monkeypatch.setattr("app.repositories.initiative_repository.InitiativeRepository", lambda: repo)
    lines = mission.close_last_week("co", {"initiative_id": "i1"})
    assert repo.status == expected and lines


def test_a_week_already_closed_is_left_alone(monkeypatch):
    from app.services.departments import mission
    repo = _Repo([{"title": "a", "status": "done"}], active=False)
    monkeypatch.setattr("app.repositories.initiative_repository.InitiativeRepository", lambda: repo)
    mission.close_last_week("co", {"initiative_id": "i1"})
    assert repo.status is None


def test_the_done_when_line_is_read_from_the_brief():
    brief = ("This part of the week is Jordan's (creative designer) - hand it to them.\n"
             "What: Create two teaser graphics.\nDone when: One for LinkedIn and one for X, "
             "both exported.\nIt serves this week's mission: posts.")
    assert done_when(brief) == "One for LinkedIn and one for X, both exported."
    rule = _done_when_rule(brief)
    assert "One for LinkedIn and one for X" in rule and "each platform" in rule
    assert "one line per part" in rule


def test_a_brief_without_a_done_when_adds_nothing():
    assert done_when("What: write a post.") == "" and _done_when_rule("What: write a post.") == ""


def test_the_pictures_a_team_made_are_part_of_its_work():
    team = team_work([{"type": "department_delegated", "agent": "Jordan", "role": "creative_designer",
                       "deliverable": "Two teasers made.", "files": [],
                       "assets": [{"asset_id": "a1", "platform": "linkedin", "prompt": "a runner",
                                   "url": "/api/v1/assets/a1/file"},
                                  {"asset_id": "a2", "platform": "twitter", "prompt": "a runner"},
                                  {"asset_id": "a1", "platform": "linkedin"}]}])
    images = [f for f in team["files"] if f.get("report_type") == "image"]
    assert [f["name"] for f in images] == ["linkedin image", "twitter image"]
    assert images[1]["url"] == "/api/v1/assets/a2/file"


def test_the_step_brief_tells_alex_to_pass_the_done_when_on():
    from app.services.company.initiative_runner import STEP_BRIEF
    assert "Done when" in STEP_BRIEF and "word for word" in STEP_BRIEF


def _jordan(task, made):
    from app.agents.marketing.creative_designer import CreativeDesigner
    j = CreativeDesigner.__new__(CreativeDesigner)
    j._task, j._generated_assets, j._plan, j._call_cache = task, made, [], {}
    return j


_TWO = "THIS STEP IS CHECKED AGAINST ITS 'DONE WHEN', PART BY PART: one for LinkedIn and one for X\n"


def test_a_picture_per_platform_is_owed_when_two_are_named():
    owed = _jordan(_TWO, [{"platform": "linkedin"}])._plan_shortfall()
    assert owed == ["design_creative for the twitter picture - asked for, not made yet"]


def test_nothing_is_owed_once_each_platform_has_its_picture():
    assert _jordan(_TWO, [{"platform": "linkedin"}, {"platform": "twitter"}])._plan_shortfall() == []


def test_one_platform_still_means_one_picture():
    assert _jordan("make an image for our LinkedIn post", [{"platform": "linkedin"}])._plan_shortfall() == []


def test_x_as_a_letter_is_not_a_platform():
    assert _jordan("PART BY PART: a LinkedIn image and section X of the brief\n", [])._pictures_owed() == []
