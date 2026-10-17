"""The content team: a lead over the writers, the voice, the designer and the deck-maker.

What the writers produce is checked live. These cover what code decides: that each role
resolves, that each writer is held to its slice of Blake's tools and refuses the rest, that the
reporting lines are right (and fall back when there is no lead), and that the director plans the
lead and not the people under it.
"""
import pathlib
import re

import pytest

from app.agents import registry
from app.agents.marketing.content.copywriter import Copywriter
from app.agents.marketing.content.lead import ContentLead
from app.agents.marketing.content.longform import LongformWriter
from app.agents.marketing.content_writer import ContentWriter
from app.services import marketing_graph
from app.services.departments.mission import LEAD_ROLES, team_of

ROLES = {"content_lead": ContentLead, "longform_writer": LongformWriter, "copywriter": Copywriter}
SQL = pathlib.Path("migrations/130_content_team.sql").read_text(encoding="utf-8")


def bare(cls):
    agent = object.__new__(cls)
    agent._task = ""
    return agent


@pytest.mark.parametrize("role,cls", ROLES.items())
def test_each_role_resolves_to_its_class_and_is_in_the_graph(role, cls):
    assert registry._REGISTRY[role] is cls and cls.ROLE == role
    assert role in marketing_graph._FIELDS and role in marketing_graph._TOOLS
    assert role in LEAD_ROLES or role in marketing_graph._CONTENT


def test_the_slices_share_only_the_case_study_and_use_only_tools_blake_has():
    blake = {t["function"]["name"] for t in bare(ContentWriter)._extra_tools()}
    assert LongformWriter.TOOLS & Copywriter.TOOLS == {"write_case_study"}   # it is both jobs
    assert LongformWriter.TOOLS <= blake and Copywriter.TOOLS <= blake


def test_a_writer_is_offered_its_own_tools_and_families_only():
    for cls in (LongformWriter, Copywriter):
        agent = bare(cls)
        assert {t["function"]["name"] for t in agent._extra_tools()} == set(cls.TOOLS)
        in_families = {t for _, tools in agent._capability_families().values() for t in tools}
        assert in_families and in_families <= set(cls.TOOLS)


def test_work_outside_a_slice_says_whose_it_is_and_does_nothing(monkeypatch):
    reached = []
    monkeypatch.setattr(ContentWriter, "_execute_extra",
                        lambda self, name, args: reached.append(name) or ({"ok": 1}, {}))
    refused, action = bare(Copywriter)._execute_extra("write_blog_post", {})
    assert refused["success"] is False and "Copywriter work" in refused["error"]
    assert action["type"] == "error" and not reached
    assert bare(Copywriter)._execute_extra("write_ad_copy", {}) == ({"ok": 1}, {})
    assert bare(LongformWriter)._execute_extra("write_blog_post", {}) == ({"ok": 1}, {})
    assert reached == ["write_ad_copy", "write_blog_post"]


def test_the_brief_names_the_slice_and_keeps_blakes_own_rules():
    brief = bare(LongformWriter)._specialty_brief()
    assert "YOUR SLICE IS LONG-FORM WRITER, AND ONLY IT" in brief
    assert "Blake" in brief                                      # the rest of his brief is inherited


def test_the_lead_hands_work_on_and_writes_nothing():
    brief = bare(ContentLead)._specialty_brief()
    assert "do not write, design or build decks" in brief and "designer" in brief
    assert ContentLead._READ_ONLY_TOOLS == ("delegate_to",)


class FakeGraph:
    def __init__(self, nodes):
        self.nodes, self.meta = nodes, {}

    def get_by_department(self, _id):
        return self.nodes

    def set_graph_meta(self, node_id, **meta):
        self.meta[node_id] = meta


def _wire(monkeypatch, roles):
    repo = FakeGraph([{"id": r, "role": r, "name": r} for r in roles])
    monkeypatch.setattr(marketing_graph, "AgentRepository", lambda: repo)
    marketing_graph.wire_marketing_hierarchy("dept")
    return repo.meta


CONTENT = list(marketing_graph._CONTENT)


def test_the_content_people_hang_from_their_lead_and_the_lead_from_the_director(monkeypatch):
    meta = _wire(monkeypatch, ["marketing_director", "content_lead", "email_marketing_manager",
                               "seo_lead", "seo_specialist"] + CONTENT)
    assert meta["content_lead"]["parent_id"] == "marketing_director"
    assert meta["content_lead"]["node_type"] == "manager"
    assert {meta[r]["parent_id"] for r in CONTENT} == {"content_lead"}
    assert meta["email_marketing_manager"]["parent_id"] == "marketing_director"
    assert meta["seo_specialist"]["parent_id"] == "seo_lead"             # the other teams are untouched


def test_a_workspace_without_a_content_lead_is_wired_as_before(monkeypatch):
    meta = _wire(monkeypatch, ["marketing_director"] + CONTENT)
    assert {meta[r]["parent_id"] for r in CONTENT} == {"marketing_director"}
    assert meta["creative_designer"]["field"] == "Creative Designer"        # no KeyError on any of them


def test_the_director_plans_the_lead_not_the_people_under_it():
    nodes = [
        {"id": "d", "name": "Taylor", "role": "marketing_director"},
        {"id": "cl", "name": "Cora", "role": "content_lead", "parent_id": "d",
         "system_prompt": "You are Cora, the Content Lead. You lead the content team."},
        {"id": "w", "name": "Wren", "role": "longform_writer", "parent_id": "cl",
         "field": "Long-form content", "system_prompt": "You are Wren. You write."},
        {"id": "b", "name": "Blake", "role": "content_writer", "parent_id": "cl",
         "field": "Content - short social copy and the calendar", "system_prompt": "You are Blake."},
        {"id": "j", "name": "Jordan", "role": "creative_designer", "parent_id": "cl",
         "field": "Creative Designer", "system_prompt": "You are Jordan."},
        {"id": "e", "name": "Elliot", "role": "email_marketing_manager", "parent_id": "d",
         "system_prompt": "You are Elliot. You run email."}]
    team = team_of(nodes, "marketing_director")
    assert [t["name"] for t in team] == ["Cora", "Elliot"]
    owns = team[0]["owns"]
    assert "Wren (Long-form content)" in owns and "Blake (short social copy and the calendar)" in owns
    assert "Jordan (Creative Designer)" in owns


def test_the_migration_adds_three_people_under_a_lead():
    for role in ROLES:
        assert f"'{role}'" in SQL
    assert "set parent_id = lead.id" in SQL and SQL.count("not exists") >= 2
    for role in ("content_writer", "creative_designer", "presentation_specialist"):
        assert f"'{role}'" in SQL


@pytest.mark.parametrize("name,role", [("Cora", "content_lead"), ("Wren", "longform_writer"),
                                       ("Cody", "copywriter")])
def test_each_new_person_reads_as_one_clear_remit(name, role):
    prompt = re.search(rf"'{name}',\s+'{role}',\s+'[^']*',\s+'((?:[^']|'')*)'", SQL, re.S).group(1)
    owns = team_of([{"name": name, "role": role, "system_prompt": prompt.replace("''", "'")}],
                   "marketing_director")[0]["owns"]
    assert owns.startswith("You ") and "I am an AI" not in owns


def test_a_person_under_a_lead_resolves_to_the_lead_so_the_founders_plan_still_starts():
    """The plan the founder was shown names Blake and Jordan. Under Cora they are not on the
    director's list, and their tasks were reported as "nobody on the team was named for it"."""
    from app.services.departments.mission import member_named
    nodes = [
        {"id": "d", "name": "Taylor", "role": "marketing_director"},
        {"id": "cl", "name": "Cora", "role": "content_lead", "parent_id": "d",
         "system_prompt": "You are Cora, the Content Lead. You lead the content team."},
        {"id": "b", "name": "Blake", "role": "content_writer", "parent_id": "cl", "field": "Content"},
        {"id": "j", "name": "Jordan", "role": "creative_designer", "parent_id": "cl", "field": "Design"},
        {"id": "m", "name": "Morgan", "role": "presentation_specialist", "parent_id": "cl", "field": "Decks"},
        {"id": "r", "name": "Morgan", "role": "research_analyst", "parent_id": "d",
         "system_prompt": "You are Morgan. You research."}]
    team = team_of(nodes, "marketing_director")
    cora = next(t for t in team if t["role"] == "content_lead")
    assert {c["name"] for c in cora["covers"]} == {"Blake", "Jordan", "Morgan"}
    assert all("covers" not in t for t in team if t["role"] != "content_lead")   # only leads carry it
    assert member_named("Blake (Content & copywriting)", team) is cora
    assert member_named("Jordan, creative_designer", team) is cora
    assert member_named("Morgan (presentation specialist)", team) is cora
    # a person on the list is still found directly - two Morgans are not one person
    assert member_named("Morgan (research_analyst)", team)["role"] == "research_analyst"
    assert member_named("Nobody Here", team) is None
