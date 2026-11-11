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


def test_naming_a_person_finds_the_person_and_an_old_name_finds_the_skill(monkeypatch):
    from app.repositories.agent_repository import AgentRepository
    nodes = [{"id": "a", "role": "presentation_specialist", "name": "Jordan"},
             {"id": "b", "role": "creative_designer", "name": "Jordan"},
             {"id": "c", "role": "demand_gen_specialist", "name": "Parker"},
             {"id": "d", "role": "campaign_manager", "name": "Parker"}]
    repo = AgentRepository.__new__(AgentRepository)
    monkeypatch.setattr(AgentRepository, "get_by_department", lambda self, d, active_only=True: nodes)
    assert repo.find_in_department("d1", "Jordan")["role"] == "creative_designer"
    assert repo.find_in_department("d1", "presentation_specialist")["id"] == "a"
    assert repo.find_in_department("d1", "Parker")["role"] == "campaign_manager"
    assert repo.find_in_department("d1", "Sage")["role"] == "demand_gen_specialist"   # an old prompt's name
    assert repo.find_in_department("d1", "Piper")["role"] == "presentation_specialist"


def test_a_skill_wears_its_hosts_face():
    from app.data.agent_avatars import avatar_slug
    assert avatar_slug("presentation_specialist", "Jordan") == avatar_slug("creative_designer", "Jordan")
    assert avatar_slug("meta_ads_manager", "Parker") == avatar_slug("campaign_manager", "Parker")
