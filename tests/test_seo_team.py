"""The SEO team: a lead over technical SEO, keyword and content SEO, and Reese.

What the specialists find and write is checked live. These cover what code decides: that each
role resolves, that each half is held to its own tools and refuses the other's, that the
director plans the lead and not the people under it, and that the stored briefs agree.
"""
import pathlib
import re

import pytest

from app.agents import registry
from app.agents.marketing.seo.geo import GeoSpecialist
from app.agents.marketing.seo.keyword import KeywordSeoSpecialist
from app.agents.marketing.seo.lead import SeoLead
from app.agents.marketing.seo.technical import TechnicalSeoSpecialist
from app.agents.marketing.seo_specialist import SeoSpecialist
from app.services import marketing_graph
from app.services.departments.mission import LEAD_ROLES, team_of

ROLES = {"seo_lead": SeoLead, "technical_seo_specialist": TechnicalSeoSpecialist,
         "keyword_seo_specialist": KeywordSeoSpecialist, "geo_specialist": GeoSpecialist}
SQL_GEO = pathlib.Path("migrations/132_geo_specialist.sql").read_text(encoding="utf-8")
SQL = pathlib.Path("migrations/129_seo_team.sql").read_text(encoding="utf-8")


def bare(cls):
    agent = object.__new__(cls)
    agent._task = ""
    return agent


@pytest.mark.parametrize("role,cls", ROLES.items())
def test_each_role_resolves_to_its_class_and_is_in_the_graph(role, cls):
    assert registry._REGISTRY[role] is cls and cls.ROLE == role
    assert role in marketing_graph._FIELDS and role in marketing_graph._TOOLS
    assert role in LEAD_ROLES or role in marketing_graph._SEO


def test_the_slices_share_no_tool_and_use_only_tools_reese_has():
    reese = {t["function"]["name"] for t in bare(SeoSpecialist)._extra_tools()}
    tech, keyword, geo = TechnicalSeoSpecialist.TOOLS, KeywordSeoSpecialist.TOOLS, GeoSpecialist.TOOLS
    assert not (tech & keyword) and not (tech & geo) and not (keyword & geo)
    assert tech <= reese and keyword <= reese and geo <= reese   # a name that is not hers would be dropped
    assert geo == {"ai_visibility_scan", "ai_crawler_check", "ai_search_audit", "eeat_audit",
                   "entity_analysis"}


def test_a_specialist_is_offered_its_own_tools_and_families_only():
    for cls in (TechnicalSeoSpecialist, KeywordSeoSpecialist, GeoSpecialist):
        agent = bare(cls)
        offered = {t["function"]["name"] for t in agent._extra_tools()}
        assert offered == set(cls.TOOLS)
        in_families = {t for _, tools in agent._capability_families().values() for t in tools}
        assert in_families <= set(cls.TOOLS) and in_families


def test_a_tool_from_the_other_half_says_whose_it_is_and_does_nothing(monkeypatch):
    reached = []
    monkeypatch.setattr(SeoSpecialist, "_execute_extra",
                        lambda self, name, args: reached.append(name) or ({"ok": 1}, {}))
    tech = bare(TechnicalSeoSpecialist)
    refused, action = tech._execute_extra("keyword_research", {"topic": "x"})
    assert refused["success"] is False and "Technical SEO Specialist work" in refused["error"]
    assert action["type"] == "error" and not reached
    assert tech._execute_extra("site_audit", {"url": "https://a.com"}) == ({"ok": 1}, {})
    assert bare(KeywordSeoSpecialist)._execute_extra("keyword_research", {}) == ({"ok": 1}, {})
    assert reached == ["site_audit", "keyword_research"]


def test_each_half_is_told_which_half_it_is_and_keeps_reeses_honesty_rules():
    brief = bare(TechnicalSeoSpecialist)._specialty_brief()
    assert "YOUR SLICE IS TECHNICAL SEO SPECIALIST, AND ONLY IT" in brief
    assert "You do NOT have real search volumes" in brief          # inherited, not rewritten


def test_the_lead_hands_work_on_and_names_blake_for_the_article():
    brief = bare(SeoLead)._specialty_brief()
    assert "You do not audit or research yourself" in brief and "Blake" in brief
    assert SeoLead._READ_ONLY_TOOLS == ("delegate_to",)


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


SEO = ["seo_specialist", "technical_seo_specialist", "keyword_seo_specialist", "geo_specialist"]


def test_the_seo_team_hangs_from_its_lead_and_the_lead_from_the_director(monkeypatch):
    meta = _wire(monkeypatch, ["marketing_director", "seo_lead", "social_lead",
                               "social_media_manager", "content_writer"] + SEO)
    assert meta["seo_lead"]["parent_id"] == "marketing_director"
    assert meta["seo_lead"]["node_type"] == "manager"
    assert {meta[r]["parent_id"] for r in SEO} == {"seo_lead"}
    assert meta["social_media_manager"]["parent_id"] == "social_lead"     # the other team is untouched
    assert meta["content_writer"]["parent_id"] == "marketing_director"


def test_a_workspace_without_a_lead_keeps_seo_under_the_director(monkeypatch):
    meta = _wire(monkeypatch, ["marketing_director"] + SEO)
    assert {meta[r]["parent_id"] for r in SEO} == {"marketing_director"}


def test_the_director_plans_two_leads_not_the_people_under_them():
    nodes = [
        {"id": "d", "name": "Taylor", "role": "marketing_director"},
        {"id": "sl", "name": "Sienna", "role": "seo_lead", "parent_id": "d",
         "system_prompt": "You are Sienna, the SEO Lead. You lead the SEO team."},
        {"id": "t", "name": "Tess", "role": "technical_seo_specialist", "parent_id": "sl",
         "field": "Technical SEO", "system_prompt": "You are Tess. You audit."},
        {"id": "k", "name": "Kit", "role": "keyword_seo_specialist", "parent_id": "sl",
         "field": "Keyword & content SEO", "system_prompt": "You are Kit. You research."},
        {"id": "r", "name": "Reese", "role": "seo_specialist", "parent_id": "sl",
         "field": "SEO - rankings reports, links and local", "system_prompt": "You are Reese."},
        {"id": "b", "name": "Blake", "role": "content_writer", "parent_id": "d",
         "system_prompt": "You are Blake. You write."}]
    team = team_of(nodes, "marketing_director")
    assert [t["name"] for t in team] == ["Sienna", "Blake"]
    owns = team[0]["owns"]
    assert "Tess (Technical SEO)" in owns and "Kit (Keyword & content SEO)" in owns
    assert "Reese (rankings reports, links and local)" in owns


def test_the_migration_adds_the_three_people_under_a_lead_and_corrects_reese():
    for role in set(ROLES) - {"geo_specialist"}:     # Gia is migration 132
        assert f"'{role}'" in SQL
    assert "set parent_id = lead.id" in SQL and SQL.count("not exists") >= 2
    was = re.search(r"was constant text := '((?:[^']|'')*)';", SQL).group(1)
    stored = ("You are Reese, the SEO Specialist. You know that great SEO is about answering "
              f"what people search for. {was} You connect organic strategy to revenue.")
    assert was in stored


@pytest.mark.parametrize("name,role", [("Sienna", "seo_lead"), ("Tess", "technical_seo_specialist"),
                                       ("Kit", "keyword_seo_specialist")])
def test_each_new_person_reads_as_one_clear_remit(name, role):
    prompt = re.search(rf"'{name}',\s+'{role}',\s+'[^']*',\s+'((?:[^']|'')*)'", SQL, re.S).group(1)
    owns = team_of([{"name": name, "role": role, "system_prompt": prompt.replace("''", "'")}],
                   "marketing_director")[0]["owns"]
    assert owns.startswith("You ") and "I am an AI" not in owns


def test_a_leads_report_carries_what_its_specialists_wrote_not_only_its_own_summary():
    """The SEO lead handed back one line about an audit and nothing of the keyword brief its
    other specialist had written. A lead's delegations travel with its answer."""
    from app.services.company.promise_work import team_work
    brief = "Keyword brief for the first article: target 'ai chief of staff', intent..." + " x" * 60
    work = team_work([{
        "type": "department_delegated", "department": "Marketing", "agent": "Sienna",
        "role": "seo_lead", "deliverable": "Audit done: 70/100.", "files": [],
        "delegations": [{"to": "keyword_seo_specialist", "name": "Kit", "output": brief}]}])
    assert "## From Sienna (seo lead), Marketing" in work["sections"]
    assert "### Kit (keyword seo specialist) wrote" in work["sections"] and "target 'ai chief" in work["sections"]


def test_the_geo_migration_adds_gia_under_the_seo_lead_only_where_there_is_one():
    assert "'geo_specialist'" in SQL_GEO and "role = 'seo_lead'" in SQL_GEO
    assert "if lead is not null" in SQL_GEO and SQL_GEO.count("not exists") >= 2     # idempotent, both tables
    said = re.search(r"said constant text := '((?:[^']|'')*)';", SQL_GEO).group(1).replace("''", "'")
    owns = team_of([{"name": "Gia", "role": "geo_specialist", "system_prompt": said}], "marketing_director")[0]["owns"]
    assert owns.startswith("You own whether AI answer engines") and "I am an AI" not in owns


def test_the_lead_names_geo_among_its_people():
    assert "GEO" in bare(SeoLead)._specialty_brief()


# ── A lead decides who its request needs before it delegates ─────────────────

def test_a_lead_names_who_the_request_needs_and_puts_it_in_front_of_the_delegation(monkeypatch):
    from app.agents.intent_router import IntentRouter
    from app.agents.marketing.leads import ChoosesWhoItNeeds

    seen = {}

    class Base:
        def run(self, task, context=""):
            seen["task"] = task
            return {"output": "ok"}

    class Lead(ChoosesWhoItNeeds, Base):
        node = {"role": "seo_lead"}
        _children = [{"role": "technical_seo_specialist", "name": "Tess", "field": "Technical SEO"},
                     {"role": "geo_specialist", "name": "Gia", "field": "GEO - AI search citations"},
                     {"role": "keyword_seo_specialist", "name": "Kit", "field": "Keyword & content SEO"}]

    prompts = []
    monkeypatch.setattr(IntentRouter, "_llm_json", staticmethod(
        lambda prompt, max_tokens=0: prompts.append(prompt) or {"roles": ["GEO_SPECIALIST", "nobody", "geo_specialist"]}))
    Lead().run("Is our site ready to be cited by ChatGPT?")
    assert "Gia (geo_specialist)" in seen["task"] and "delegate to no one else" in seen["task"]
    assert "Tess (" not in seen["task"] and seen["task"].count("Gia") == 1      # unknown and repeated names dropped
    assert "- geo_specialist: Gia - GEO - AI search citations" in prompts[0]      # decided from what each owns


def test_when_the_choice_cannot_be_made_the_task_goes_through_unchanged(monkeypatch):
    from app.agents.intent_router import IntentRouter
    from app.agents.marketing.leads import ChoosesWhoItNeeds

    class Base:
        def run(self, task, context=""):
            return task

    class Lead(ChoosesWhoItNeeds, Base):
        node = {"role": "seo_lead"}
        _children = [{"role": "geo_specialist", "name": "Gia", "field": "GEO"}]

    monkeypatch.setattr(IntentRouter, "_llm_json", staticmethod(lambda prompt, max_tokens=0: 1 / 0))
    assert Lead().run("x") == "x"
    monkeypatch.setattr(IntentRouter, "_llm_json", staticmethod(lambda prompt, max_tokens=0: {"roles": []}))
    assert Lead().run("x") == "x"
    Lead._children = []
    assert Lead().run("x") == "x"


def test_a_lead_never_sees_another_lead_of_its_own_kind_as_a_peer():
    from app.agents.marketing.seo.lead import SeoLead as L
    class Repo:
        def get_by_department(self, _id):
            return [{"id": "real", "role": "seo_lead"}, {"id": "sl", "role": "social_lead", "name": "Sasha"}]
    lead = object.__new__(L)
    lead._agents, lead.node, lead._children = Repo(), {"id": "other-copy", "role": "seo_lead", "department_id": "d"}, []
    assert [p["name"] for p in lead._peer_leads()] == ["Sasha"]


def test_a_lead_refuses_to_delegate_to_someone_the_request_does_not_need():
    """Told in writing to give the GEO question to GEO, the SEO lead gave it to technical SEO and
    the rankings specialist anyway. The choice is enforced where the delegation happens."""
    from app.agents.marketing.leads import ChoosesWhoItNeeds

    class Repo:
        def find_in_department(self, _dept, target):
            return {"gia": {"role": "geo_specialist", "parent_id": "lead"},
                    "tess": {"role": "technical_seo_specialist", "parent_id": "lead"},
                    "blake": {"role": "content_writer", "parent_id": "cora"},
                    "geo_specialist": {"role": "geo_specialist", "parent_id": "lead"}}.get(target.lower())

    reached = []

    class Base:
        def _delegate(self, args, delegations):
            reached.append(args["target"])
            return {"ok": True}, {"type": "delegated"}

    class Lead(ChoosesWhoItNeeds, Base):
        _agents, node = Repo(), {"id": "lead", "department_id": "d"}

    lead = Lead()
    lead._needed_roles = ["geo_specialist"]
    assert lead._delegate({"target": "Gia"}, [])[0] == {"ok": True}
    refused, action = lead._delegate({"target": "Tess"}, [])
    assert "technical_seo_specialist is not needed" in refused["error"] and "geo_specialist" in refused["error"]
    assert action["type"] == "error" and reached == ["Gia"]
    assert lead._delegate({"target": "Blake"}, [])[0] == {"ok": True}      # outside my team: not the choice's to refuse
    lead._needed_roles = []                                   # no choice made: nothing is gated
    assert lead._delegate({"target": "Tess"}, [])[0] == {"ok": True}
    assert lead._delegate({"target": "nobody-by-that-name"}, [])[0] == {"ok": True}   # an unknown name is Base's to refuse


def test_a_leads_answer_is_what_its_people_made_not_its_own_account_of_it(monkeypatch):
    """The lead delegated to GEO and technical SEO, then wrote "Yes, our website is ready" on
    its own authority. Alex passed that to the founder as the answer."""
    from app.agents.intent_router import IntentRouter
    from app.agents.marketing.leads import ChoosesWhoItNeeds

    class Base:
        def run(self, task, context=""):
            return {"output": "Yes, our website is ready!",
                    "delegations": [{"to": "geo_specialist", "name": "Gia", "output": "Gia found 3 gaps: ..."},
                                    {"to": "technical_seo_specialist", "name": "", "output": "Crawl is clean."},
                                    {"to": "keyword_seo_specialist", "name": "Kit", "output": "  "}]}

    class Lead(ChoosesWhoItNeeds, Base):
        node = {"role": "seo_lead"}
        _children = []

    out = Lead().run("anything")
    assert out["output"] == "## From Gia\n\nGia found 3 gaps: ...\n\n## From technical seo specialist\n\nCrawl is clean."
    assert "Yes, our website is ready" not in out["output"] and len(out["delegations"]) == 3
    # nothing delegated: the lead's own answer stands
    class Alone(ChoosesWhoItNeeds):
        node = {"role": "seo_lead"}
        _children = []
    Alone.run = lambda self, task, context="": ChoosesWhoItNeeds._hand_back_their_work({"output": "ok", "delegations": []})
    assert Alone().run("x") == {"output": "ok", "delegations": []}


def test_a_leads_run_counts_the_tools_its_people_used_not_only_its_own():
    """The SEO lead only delegates, so its own list was [delegate_to]; a true answer made of its
    specialists' audit findings was then stamped "nothing was actually changed"."""
    from app.agents.ceo.delegation import _all_tools_used
    result = {"tools_used": ["delegate_to - Hand work on", "check_signals"],
              "delegations": [
                  {"to": "geo_specialist", "tools_used": ["ai_search_audit - Check a page is citable"]},
                  {"to": "technical_seo_specialist", "tools_used": ["site_audit - Audit a site"],
                   "delegations": [{"tools_used": ["fetch_page", "site_audit - Audit a site"]}]}]}
    assert _all_tools_used(result) == [
        "delegate_to - Hand work on", "check_signals", "ai_search_audit - Check a page is citable",
        "site_audit - Audit a site", "fetch_page"]
    assert _all_tools_used({}) == [] and _all_tools_used({"tools_used": ["a"]}) == ["a"]
