"""Marketing in modules: a company installs the parts it needs and adds the rest later.

The map of who belongs to which module is code (services/departments/modules.py). These cover
what it promises: everyone is in exactly one module, a choice installs core plus what was
picked, no choice installs everything as before, and adding a module later adds only the people
the team does not have yet.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.core.exceptions import BadRequestException
from app.services.company.onboarding_service import OnboardingService
from app.services.departments import modules as mods

EVERYONE = [
    "marketing_director", "brand_strategist", "research_analyst", "marketing_analyst",
    "content_writer", "creative_designer", "presentation_specialist", "brand_voice_specialist",
    "seo_specialist", "geo_specialist",
    "social_media_manager", "reddit_specialist",
    "campaign_manager", "meta_ads_manager", "google_ads_manager", "demand_gen_specialist",
    "email_marketing_manager"]
#: Retired roles (modules.RETIRED): the team leads, and the two SEO slices merged back into
#: Reese. The catalog template still lists them, as an older database does; they must never be
#: installed from it.
LEADS = ["content_lead", "seo_lead", "social_lead", "technical_seo_specialist", "keyword_seo_specialist",
         "longform_writer", "copywriter", "linkedin_specialist", "twitter_specialist",
         "instagram_specialist", "account_manager"]
TEMPLATE = [{"name": r.title(), "role": r, "system_prompt": f"You are {r}."} for r in EVERYONE + LEADS]


def test_every_marketing_role_is_in_exactly_one_module():
    placed = [r for m in mods.MODULES["Marketing"] for r in m["roles"]]
    assert sorted(placed) == sorted(EVERYONE) and len(placed) == len(set(placed))


def test_core_is_always_installed_and_a_choice_adds_only_what_was_picked():
    assert mods.chosen("Marketing", []) == ["core"]
    assert mods.chosen("Marketing", ["seo", "social"]) == ["core", "seo", "social"]
    assert mods.chosen("Marketing", ["seo", "no_such_module"]) == ["core", "seo"]
    assert mods.chosen("Marketing", None) == ["core", "content", "seo", "social", "paid"]   # no choice: everyone
    assert mods.chosen("Sales", ["seo"]) is None             # a department that does not come in parts


def test_a_choice_keeps_core_plus_the_picked_modules_and_anyone_the_map_does_not_know():
    extra = {"name": "New", "role": "brand_new_role", "system_prompt": "x"}
    kept = {e["role"] for e in mods.keep("Marketing", TEMPLATE + [extra], ["seo"])}
    assert {"marketing_director", "seo_specialist", "geo_specialist", "brand_new_role"} <= kept
    assert not kept & {"technical_seo_specialist", "keyword_seo_specialist"}
    assert not kept & {"social_lead", "content_lead", "seo_lead", "campaign_manager", "reddit_specialist"}
    kept_default = {e["role"] for e in mods.keep("Marketing", TEMPLATE, None)}
    assert kept_default == set(EVERYONE)              # no choice made: the whole team, no retired role
    # A department that does not come in parts installs whole - never a retired lead.
    assert len(mods.keep("Sales", TEMPLATE, ["seo"])) == len(TEMPLATE) - len(LEADS)
    assert mods.module_of("Marketing", "reddit_specialist") == "social"
    assert mods.module_of("Marketing", "brand_new_role") == "core"


def test_the_owner_is_shown_each_module_with_its_people_and_whether_it_is_installed():
    shown = mods.describe("Marketing", TEMPLATE, {"marketing_director", "seo_specialist"})
    by = {m["key"]: m for m in shown}
    assert [m["key"] for m in shown] == ["core", "content", "seo", "social", "paid"]
    assert by["core"]["always"] and by["core"]["installed"]
    assert by["seo"]["installed"] and not by["social"]["installed"]
    assert [p["role"] for p in by["social"]["people"]][0] == "social_media_manager"
    assert not any(p["role"] in LEADS for m in shown for p in m["people"])     # never offered
    assert mods.describe("Sales", TEMPLATE) is None


# ── install and add-later ────────────────────────────────────────────────────

def _service(created, departments=None, installed_roles=()):
    s = OnboardingService.__new__(OnboardingService)
    s._template_repo = MagicMock()
    s._template_repo.get_template_with_employees.return_value = {
        "id": "t1", "name": "Marketing", "department_template_employees": TEMPLATE}
    s._template_repo.get_active_templates.return_value = [
        {"id": "t1", "name": "Marketing", "department_template_employees": [dict(e) for e in TEMPLATE]}]
    s._dept_repo = MagicMock()
    s._dept_repo.get_by_company.return_value = departments or []
    s._dept_repo.create.return_value = {"id": "d1", "name": "Marketing"}
    s._dept_employee_repo = MagicMock()
    s._dept_employee_repo.create_many.side_effect = lambda rows: created.extend(r["role"] for r in rows)
    s._dept_employee_repo.create.side_effect = lambda row: created.append(row["role"])
    s._kickoff_brand_voice = MagicMock()
    return s


@pytest.fixture
def quiet(monkeypatch):
    wired = []
    monkeypatch.setattr("app.services.marketing_graph.wire_marketing_hierarchy", wired.append)
    monkeypatch.setattr("app.services.workflow.workflow_service.WorkflowService",
                        lambda: SimpleNamespace(sync_marketing_templates=lambda: None))
    monkeypatch.setattr("app.services.departments.marketing_setup.enqueue", lambda cid: None)
    # The wiring runs behind the install in production; here it runs inline so it can be asserted on.
    monkeypatch.setattr(OnboardingService, "_finish_installs_in_background",
                        classmethod(lambda cls, cid, finishing: cls._finish_installs(cid, finishing)))
    return wired


def test_installing_marketing_with_a_choice_installs_core_plus_what_was_picked(quiet):
    created = []
    _service(created).install_departments("co", ["t1"], modules=["seo"])
    assert "marketing_director" in created and "seo_specialist" in created
    assert not set(created) & {"social_lead", "content_lead", "seo_lead", "campaign_manager"}
    assert len(created) == 4 + 2                                  # core + Reese and Gia
    assert quiet == ["d1"]


def test_installing_without_a_choice_installs_the_whole_team(quiet):
    # Onboarding no longer asks which parts: Marketing installs whole (17 roles, 12 people).
    created = []
    _service(created).install_departments("co", ["t1"])
    assert sorted(created) == sorted(EVERYONE) and len(created) == 17
    assert not set(created) & set(LEADS)


def test_adding_a_module_later_adds_only_the_people_the_team_does_not_have(quiet, monkeypatch):
    created = []
    s = _service(created, departments=[{"id": "d1", "name": "Marketing"}])
    have = [{"role": r} for r in mods.wanted_roles("Marketing", ["seo"])]
    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_by_department",
                        lambda self, dept_id: have)
    out = s.add_marketing_modules("co", ["seo", "social"])
    assert sorted(created) == sorted(r for r in mods.MODULES["Marketing"][3]["roles"])   # social only
    assert out["added"] == created and quiet == ["d1"]


def test_adding_nothing_or_before_marketing_exists_is_refused(quiet, monkeypatch):
    s = _service([], departments=[{"id": "d1", "name": "Marketing"}])
    with pytest.raises(BadRequestException, match="at least one"):
        s.add_marketing_modules("co", [])
    with pytest.raises(BadRequestException, match="at least one"):
        s.add_marketing_modules("co", ["no_such_module"])
    none = _service([], departments=[])
    with pytest.raises(BadRequestException, match="Install Marketing first"):
        none.add_marketing_modules("co", ["seo"])
    assert quiet == []


def test_the_template_list_carries_marketings_modules_for_the_install_screen():
    s = _service([])
    s._template_repo.get_active_templates.return_value = [
        {"id": "t1", "name": "Marketing", "department_template_employees": [dict(e) for e in TEMPLATE]},
        {"id": "t2", "name": "Sales", "department_template_employees": []}]
    with patch("app.services.company.onboarding_service.CORE_DEPARTMENTS", {"Marketing", "Sales"}):
        got = {t["name"]: t for t in s.get_department_templates()}
    assert [m["key"] for m in got["Marketing"]["modules"]] == ["core", "content", "seo", "social", "paid"]
    assert "modules" not in got["Sales"]


# ── The chat's "Install & run" offer ─────────────────────────────────────────

def _llm(monkeypatch, answer):
    from app.agents.intent_router import IntentRouter
    monkeypatch.setattr(IntentRouter, "_llm_json",
                        staticmethod(lambda prompt, max_tokens=0: answer(prompt) if callable(answer) else answer))


def test_the_offer_ticks_the_modules_the_request_needs(monkeypatch):
    seen = []
    _llm(monkeypatch, lambda prompt: seen.append(prompt) or {"modules": ["SEO", "social", "social", "nope", "core"]})
    assert mods.suggest("Marketing", "a keyword brief and LinkedIn posts") == ["seo", "social"]
    # the model is shown the modules' own descriptions, not a list written for one request
    assert "- seo: " in seen[0] and "- paid: " in seen[0] and "- core: " not in seen[0]


def test_when_the_model_cannot_say_the_offer_still_has_something_ticked(monkeypatch):
    _llm(monkeypatch, {"modules": []})
    assert mods.suggest("Marketing", "do something") == ["content"]
    _llm(monkeypatch, {"modules": "seo"})                     # not a list
    assert mods.suggest("Marketing", "x") == ["content"]
    from app.agents.intent_router import IntentRouter
    monkeypatch.setattr(IntentRouter, "_llm_json", staticmethod(lambda prompt, max_tokens=0: 1 / 0))
    assert mods.suggest("Marketing", "x") == ["content"]
    assert mods.suggest("Marketing", "  ") == ["content"]
    assert mods.suggest("Sales", "anything") == []             # a department that does not come in parts


def test_the_chat_proposal_for_marketing_carries_its_modules_and_the_suggestion(monkeypatch):
    from app.agents.ceo.delegation import DelegationMixin as D
    _llm(monkeypatch, {"modules": ["social"]})
    template = {"name": "Marketing", "modules": mods.describe("Marketing", TEMPLATE)}
    offer = D._module_offer("Marketing", template, "write a LinkedIn post")
    assert offer["suggested_modules"] == ["social"]
    assert [m["key"] for m in offer["modules"]] == ["core", "content", "seo", "social", "paid"]
    assert "core team plus the parts this needs" in offer["summary"]
    assert D._module_offer("Sales", {"name": "Sales"}, "x") == {}          # installs whole, as before
