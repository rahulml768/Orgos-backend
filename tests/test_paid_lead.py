"""Parker, the campaign manager, as the paid and campaign lead: Kai, Logan, Sage and Elliot
report to her, and the Marketing director plans her as one piece."""
import pathlib

from app.services import marketing_graph
from app.services.company.initiative_runner import owner_depth
from app.services.departments.mission import LEAD_ROLES, team_of

PAID = ["meta_ads_manager", "google_ads_manager", "demand_gen_specialist", "email_marketing_manager"]
SQL = pathlib.Path("migrations/131_paid_lead.sql").read_text(encoding="utf-8")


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


def test_the_campaign_manager_leads_the_ad_channels_the_landing_page_and_the_email(monkeypatch):
    meta = _wire(monkeypatch, ["marketing_director", "campaign_manager", "account_manager"] + PAID)
    assert meta["campaign_manager"]["parent_id"] == "marketing_director"
    assert {meta[r]["parent_id"] for r in PAID} == {"campaign_manager"}
    assert meta["demand_gen_specialist"]["field"] == "Demand Gen Specialist"   # titled from the role, as before
    assert meta["account_manager"]["parent_id"] == "marketing_director"


def test_without_a_campaign_manager_email_and_landing_pages_stay_under_the_director(monkeypatch):
    meta = _wire(monkeypatch, ["marketing_director", "demand_gen_specialist",
                               "email_marketing_manager"])
    assert meta["email_marketing_manager"]["parent_id"] == "marketing_director"
    assert meta["demand_gen_specialist"]["parent_id"] == "marketing_director"


def test_the_director_plans_parker_as_one_piece_and_her_remit_names_her_team():
    nodes = [{"id": "d", "name": "Taylor", "role": "marketing_director"},
             {"id": "p", "name": "Parker", "role": "campaign_manager", "parent_id": "d",
              "system_prompt": "You are Parker, the Campaign Manager. You turn strategy into campaigns."},
             {"id": "k", "name": "Kai", "role": "meta_ads_manager", "parent_id": "p",
              "field": "Meta paid social (Facebook & Instagram)", "system_prompt": "You are Kai."},
             {"id": "e", "name": "Elliot", "role": "email_marketing_manager", "parent_id": "p",
              "field": "Email marketing & automation", "system_prompt": "You are Elliot."},
             {"id": "a", "name": "Avery", "role": "account_manager", "parent_id": "d",
              "system_prompt": "You are Avery. You own accounts."}]
    team = team_of(nodes, "marketing_director")
    assert [t["name"] for t in team] == ["Parker", "Avery"]
    assert "Kai (Meta paid social (Facebook & Instagram))" in team[0]["owns"]
    assert "Elliot (Email marketing & automation)" in team[0]["owns"]


def test_she_runs_one_level_above_the_leaves_like_every_lead():
    from app.agents.base import MAX_DELEGATION_DEPTH
    assert "campaign_manager" in LEAD_ROLES
    assert owner_depth("campaign_manager") == MAX_DELEGATION_DEPTH - 1


def test_the_migration_only_moves_two_people_under_her():
    assert "'demand_gen_specialist'" in SQL and "'email_marketing_manager'" in SQL
    assert "insert" not in SQL.lower()


def test_parker_leads_by_delegating_only_when_the_step_runner_runs_her_as_the_lead():
    from app.agents.marketing.campaign_manager import CampaignManager
    parker = object.__new__(CampaignManager)
    parker._children = [{"role": "demand_gen_specialist"}]
    parker._leading = True
    assert "a task with two parts is two delegations" in parker._delegated_task_suffix()
    parker._leading = False                 # asked by the director in chat: as she always was
    assert "two delegations" not in parker._delegated_task_suffix()
