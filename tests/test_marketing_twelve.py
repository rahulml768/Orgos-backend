"""Marketing as twelve people: five roles are another person's skill, under their name."""

from app.services.departments import modules as mods


def _team(*roles):
    return [{"id": r, "role": r, "name": r.title()} for r in roles]


def test_the_founder_sees_twelve_people_when_everything_is_installed():
    everyone = [r for m in mods.MODULES["Marketing"] for r in m["roles"]]
    assert len(everyone) == 17
    assert len(mods.shown(_team(*everyone))) == 12


def test_a_skill_is_hidden_only_when_its_host_is_on_the_team():
    # Piper's decks are Jordan's; without Jordan installed the deck-maker is still visible.
    assert [e["role"] for e in mods.shown(_team("creative_designer", "presentation_specialist"))] == ["creative_designer"]
    assert [e["role"] for e in mods.shown(_team("presentation_specialist"))] == ["presentation_specialist"]


def test_the_module_picker_never_lists_a_skill_as_a_person():
    template = [{"name": r.title(), "role": r} for m in mods.MODULES["Marketing"] for r in m["roles"]]
    people = [p["role"] for m in mods.describe("Marketing", template) for p in m["people"]]
    assert not set(people) & set(mods.ABSORBED) and len(people) == 12


def _repo(monkeypatch, nodes):
    from app.repositories.agent_repository import AgentRepository
    repo = AgentRepository.__new__(AgentRepository)
    monkeypatch.setattr(AgentRepository, "get_by_department", lambda self, d, active_only=True: nodes)
    return repo


def test_naming_a_person_finds_the_person_and_their_skills_by_role(monkeypatch):
    repo = _repo(monkeypatch, [{"id": "a", "role": "presentation_specialist", "name": "Jordan"},
                               {"id": "b", "role": "creative_designer", "name": "Jordan"},
                               {"id": "c", "role": "demand_gen_specialist", "name": "Parker"},
                               {"id": "d", "role": "campaign_manager", "name": "Parker"}])
    assert repo.find_in_department("d1", "Jordan")["role"] == "creative_designer"
    assert repo.find_in_department("d1", "presentation_specialist")["id"] == "a"
    assert repo.find_in_department("d1", "Parker")["role"] == "campaign_manager"
    assert repo.find_in_department("d1", "demand_gen_specialist")["id"] == "c"
    # Nobody is called Sage any more: no guess from a list of old names.
    assert repo.find_in_department("d1", "Sage") is None


def test_a_name_another_team_still_uses_finds_that_person(monkeypatch):
    # Marketing's voice guide was once "Skylar"; HR's onboarding specialist still is.
    repo = _repo(monkeypatch, [{"id": "h1", "role": "hr_director", "name": "Harper"},
                               {"id": "h2", "role": "onboarding_specialist", "name": "Skylar"}])
    assert repo.find_in_department("hr", "Skylar")["id"] == "h2"


def test_a_hand_off_to_someone_who_left_lists_who_is_there():
    from types import SimpleNamespace
    from app.agents.base import EmployeeAgent
    team = [{"id": "t", "role": "marketing_director", "name": "Taylor"},
            {"id": "b", "role": "content_writer", "name": "Blake"},
            {"id": "q", "role": "social_media_manager", "name": "Quinn"}]
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.node = {"id": "t", "role": "marketing_director", "department_id": "m"}
    agent._agents = SimpleNamespace(find_in_department=lambda d, t: None,
                                    get_by_department=lambda d: team)
    result, event = agent._delegate({"target": "Cody", "subtask": "Write the ad copy"}, [])
    assert event["type"] == "error"
    assert result["team"] == ["content_writer (Blake)", "social_media_manager (Quinn)"]


def test_a_skill_wears_its_hosts_face():
    from app.data.agent_avatars import avatar_slug
    assert avatar_slug("presentation_specialist", "Jordan") == avatar_slug("creative_designer", "Jordan")
    assert avatar_slug("meta_ads_manager", "Parker") == avatar_slug("campaign_manager", "Parker")
