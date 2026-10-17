"""The social team's channel specialists (LinkedIn, X, Instagram) and the Reddit specialist.

What a model writes for a channel is checked live; these cover what code decides: that each
role resolves to its class, that a channel specialist holds to its channel, that the Reddit
specialist only works from real thread links and never posts, and that the stored briefs the
director reads agree with the split.
"""
import pathlib
import re

import pytest

from app.agents import registry
from app.agents.marketing.social import reddit
from app.agents.marketing.social.reddit import RedditSpecialist
from app.agents.marketing.social.instagram import InstagramSpecialist
from app.agents.marketing.social.lead import SocialLead
from app.agents.marketing.social.linkedin import LinkedInSpecialist
from app.agents.marketing.social.twitter import TwitterSpecialist
from app.agents.marketing.social_media_manager import SocialMediaManager
from app.services import marketing_graph
from app.services.departments.mission import team_of

ROLES = {"social_lead": SocialLead, "linkedin_specialist": LinkedInSpecialist, "twitter_specialist": TwitterSpecialist,
         "instagram_specialist": InstagramSpecialist, "reddit_specialist": RedditSpecialist}
SQL = pathlib.Path("migrations/128_social_channel_specialists.sql").read_text(encoding="utf-8")


def bare(cls, task=""):
    agent = object.__new__(cls)
    agent._task = task
    return agent


@pytest.mark.parametrize("role,cls", ROLES.items())
def test_each_role_resolves_to_its_own_class_and_hangs_under_the_director(role, cls):
    assert registry._REGISTRY[role] is cls and cls.ROLE == role
    assert role in (marketing_graph._DIRECT_REPORTS + marketing_graph._SOCIAL
                    + (marketing_graph._SOCIAL_LEAD,))
    assert role in marketing_graph._FIELDS and role in marketing_graph._TOOLS


def test_a_channel_specialist_is_quinns_machinery_held_to_one_channel():
    for cls, label in ((LinkedInSpecialist, "LinkedIn"), (TwitterSpecialist, "X"),
                       (InstagramSpecialist, "Instagram")):
        assert issubclass(cls, SocialMediaManager)       # one queue, one approval path
        brief = bare(cls)._specialty_brief()
        assert f"You are the {label} Specialist" in brief
        assert "You are Quinn" not in brief
        assert f"YOUR CHANNEL IS {label.upper()}, AND ONLY IT" in brief


def test_a_tool_asked_to_work_on_another_channel_says_whose_job_that_is(monkeypatch):
    reached = []
    monkeypatch.setattr(SocialMediaManager, "_execute_extra",
                        lambda self, name, args: reached.append((name, args)) or ({"ok": 1}, {}))
    linkedin = bare(LinkedInSpecialist)
    refused, action = linkedin._execute_extra("schedule_social_post", {"platform": "instagram"})
    assert refused["success"] is False and "LinkedIn only" in refused["error"]
    assert action["type"] == "error" and not reached
    refused, _ = linkedin._execute_extra("adapt_posts_for_platforms",
                                         {"platforms": ["linkedin", "x"]})
    assert refused["success"] is False and not reached
    # its own channel, in any spelling, goes through to the shared pipeline
    assert linkedin._execute_extra("schedule_social_post", {"platform": "LinkedIn"}) == ({"ok": 1}, {})
    assert bare(TwitterSpecialist)._execute_extra("schedule_social_post",
                                                  {"platform": "twitter"}) == ({"ok": 1}, {})
    assert bare(TwitterSpecialist)._execute_extra("schedule_social_post", {"platform": "X"}) == ({"ok": 1}, {})
    assert len(reached) == 3


# ── Reddit ───────────────────────────────────────────────────────────────────

THREAD = "https://www.reddit.com/r/SaaS/comments/abc123/how_do_you_handle_support/"


def test_only_real_thread_links_count_as_threads():
    assert reddit._is_reddit_thread(THREAD)
    for bad in ("", "https://example.com/comments/1", "https://reddit.com/r/SaaS/",
                "not a url", "https://notreddit.com.evil.io/comments/1"):
        assert not reddit._is_reddit_thread(bad)


def test_threads_are_the_ones_the_search_returned_and_nothing_else(monkeypatch):
    monkeypatch.setattr("app.services.content.social_research_service.reddit_search",
                        lambda *a, **k: {"success": True, "posts": [
                            {"title": "real", "url": THREAD},
                            {"title": "not a thread", "url": "https://reddit.com/r/SaaS/"}]})
    result, action = bare(RedditSpecialist)._find_threads({"topic": "support tools"})
    assert [t["title"] for t in result["threads"]] == ["real"] and action["count"] == 1


def test_a_failed_search_is_said_not_filled_in(monkeypatch):
    monkeypatch.setattr("app.services.content.social_research_service.reddit_search",
                        lambda *a, **k: {"success": False, "error": "blocked"})
    result, _ = bare(RedditSpecialist)._find_threads({"topic": "x"})
    assert result["success"] is False and "Do not suggest threads" in result["instruction"]


def test_a_reply_needs_a_real_thread_link():
    result, action = bare(RedditSpecialist)._draft_reply(
        {"thread_url": "https://example.com/x", "thread_title": "t"})
    assert "reddit.com thread link" in result["error"] and action["type"] == "error"


def test_a_well_formed_link_the_search_never_returned_is_not_a_thread():
    result, action = bare(RedditSpecialist)._draft_reply(
        {"thread_url": THREAD, "thread_title": "made up"})
    assert "did not come from find_reddit_threads" in result["error"] and action["type"] == "error"


def test_a_link_the_founder_gave_in_the_request_is_allowed():
    agent = bare(RedditSpecialist, task=f"answer this one: {THREAD}")
    agent._llm_json_ctx = lambda *a, **k: {"fits": False, "why": "x", "reply": ""}
    result, _ = agent._draft_reply({"thread_url": THREAD, "thread_title": "t"})
    assert result["drafted"] is False


def test_a_thread_with_nothing_true_to_add_is_passed_on_and_nothing_is_raised(monkeypatch):
    agent = bare(RedditSpecialist, task=THREAD)
    agent._llm_json_ctx = lambda *a, **k: {"fits": False, "why": "asks about taxes", "reply": ""}
    agent._request_approval = lambda args: pytest.fail("a passed-on thread raises no approval")
    result, action = agent._draft_reply({"thread_url": THREAD, "thread_title": "t"})
    assert result["drafted"] is False and result["why_not"] == "asks about taxes"
    assert action["drafted"] is False


def test_a_drafted_reply_goes_to_the_founder_with_its_link_and_is_never_posted():
    agent = bare(RedditSpecialist)
    agent._seen_threads = {THREAD}
    asked = []
    agent._llm_json_ctx = lambda *a, **k: {
        "fits": True, "why": "they asked what we do", "mentions_company": True,
        "reply": "I work on a tool for this. Short version: ..."}
    agent._request_approval = lambda args: (
        asked.append(args) or ({"approval_id": "a1"}, {"type": "approval_requested"}))
    result, action = agent._draft_reply(
        {"thread_url": THREAD, "thread_title": "How do you handle support?", "subreddit": "SaaS"})
    assert result["drafted"] is True and action["type"] == "approval_requested"
    card = asked[0]["summary"]
    assert THREAD in card and "not posted" in card and "I work on a tool" in card
    assert "self-promotion" in card                      # it names the company, so the rule is flagged
    assert asked[0]["risk_level"] == "low"


# ── What is stored and shown to the director ─────────────────────────────────

def test_the_migration_adds_the_four_people_to_every_marketing_department():
    for role in ROLES:
        assert f"'{role}'" in SQL
    assert "department_templates dt" in SQL and "departments where name = 'Marketing'" in SQL
    assert SQL.count("not exists") >= 2                  # idempotent, both tables


def test_quinn_is_told_which_channels_are_no_longer_hers():
    was = re.search(r"was constant text := '((?:[^']|'')*)' \|\| chr\(8212\) \|\| '((?:[^']|'')*)';",
                    SQL)
    now = re.search(r"now_says constant text := '((?:[^']|'')*)';", SQL).group(1).replace("''", "'")
    stored = ("You are Quinn, the Social Media Manager. " + was.group(1) + "—" + was.group(2)
              + " Blake writes the copy; you adapt it per platform.")
    assert was.group(1).startswith("You own organic social publishing on LinkedIn")
    # what the director reads of her is the first two sentences after the name line
    owns = team_of([{"name": "Quinn", "role": "social_media_manager",
                     "system_prompt": stored.replace(was.group(1) + "—" + was.group(2), now)}],
                   "marketing_director")[0]["owns"]
    assert "Facebook, TikTok" in owns and "LinkedIn, X and Instagram each have their own" in owns
    assert "own organic social publishing on LinkedIn" not in owns


def test_each_new_person_reads_as_one_clear_remit_to_the_director():
    for role, name in (("social_lead", "Sasha"), ("linkedin_specialist", "Lena"), ("twitter_specialist", "Theo"),
                       ("instagram_specialist", "Ivy"), ("reddit_specialist", "Riley")):
        prompt = re.search(rf"'{name}',\s+'{role}',\s+'[^']*',\s+'((?:[^']|'')*)'", SQL).group(1)
        owns = team_of([{"name": name, "role": role, "system_prompt": prompt.replace("''", "'")}],
                       "marketing_director")[0]["owns"]
        assert owns.startswith("You ") and len(owns) <= 240 and "I am an AI" not in owns


# ── The lead, and who reports to whom ────────────────────────────────────────

class FakeGraph:
    def __init__(self, nodes):
        self.nodes, self.meta = nodes, {}

    def get_by_department(self, _id):
        return self.nodes

    def set_graph_meta(self, node_id, **meta):
        self.meta[node_id] = meta


def _wire(monkeypatch, roles):
    nodes = [{"id": r, "role": r, "name": r} for r in roles]
    repo = FakeGraph(nodes)
    monkeypatch.setattr(marketing_graph, "AgentRepository", lambda: repo)
    marketing_graph.wire_marketing_hierarchy("dept")
    return repo.meta


SOCIAL = ["social_media_manager", "linkedin_specialist", "twitter_specialist",
          "instagram_specialist", "reddit_specialist"]


def test_the_social_team_hangs_from_its_lead_and_the_lead_from_the_director(monkeypatch):
    meta = _wire(monkeypatch, ["marketing_director", "social_lead", "content_writer"] + SOCIAL)
    assert meta["social_lead"]["parent_id"] == "marketing_director"
    assert meta["social_lead"]["node_type"] == "manager"
    assert {meta[r]["parent_id"] for r in SOCIAL} == {"social_lead"}
    assert meta["content_writer"]["parent_id"] == "marketing_director"     # the rest is as it was


def test_a_workspace_without_a_lead_keeps_its_social_people_under_the_director(monkeypatch):
    meta = _wire(monkeypatch, ["marketing_director"] + SOCIAL)
    assert {meta[r]["parent_id"] for r in SOCIAL} == {"marketing_director"}


def _team():
    return [
        {"id": "sl", "name": "Sasha", "role": "social_lead", "parent_id": "dir",
         "system_prompt": "You are Sasha, the Social Lead. You lead the social team. You never say x."},
        {"id": "li", "name": "Lena", "role": "linkedin_specialist", "parent_id": "sl",
         "field": "Organic social - LinkedIn", "system_prompt": "You are Lena. You own LinkedIn."},
        {"id": "rd", "name": "Riley", "role": "reddit_specialist", "parent_id": "sl",
         "field": "Community - Reddit", "system_prompt": "You are Riley. You answer on Reddit."},
        {"id": "bw", "name": "Blake", "role": "content_writer", "parent_id": "dir",
         "system_prompt": "You are Blake. You write."}]


def test_the_director_plans_the_lead_not_the_lead_s_people():
    team = team_of(_team(), "marketing_director")
    assert [t["name"] for t in team] == ["Sasha", "Blake"]
    owns = team[0]["owns"]
    assert "Lena (LinkedIn)" in owns and "Riley (Reddit)" in owns   # follows who is installed
    assert "ONE item" in owns and len(owns) <= 420


def test_a_lead_with_nobody_under_them_is_an_ordinary_teammate():
    alone = [n for n in _team() if n["role"] in ("social_lead", "content_writer")]
    team = team_of(alone, "marketing_director")
    assert [t["name"] for t in team] == ["Sasha", "Blake"] and "ONE item" not in team[0]["owns"]


def test_only_a_lead_runs_one_level_above_the_leaves():
    from app.agents.base import MAX_DELEGATION_DEPTH
    from app.services.company.initiative_runner import owner_depth
    assert owner_depth("social_lead") == MAX_DELEGATION_DEPTH - 1
    for role in ("linkedin_specialist", "content_writer", "meta_ads_manager"):
        assert owner_depth(role) == MAX_DELEGATION_DEPTH


def test_the_lead_hands_work_on_and_writes_nothing():
    brief = bare(SocialLead)._specialty_brief()
    assert "You do not write posts" in brief and SocialLead._READ_ONLY_TOOLS == ("delegate_to",)
    assert "delegate_to" in bare(SocialLead)._delegated_task_suffix()


def test_the_migration_reparents_the_social_people_under_the_lead():
    assert "'social_lead'" in SQL and "set parent_id = lead.id" in SQL
    assert "'manager'" in SQL


# ── Work picked for one person goes to the team's lead ───────────────────────

def test_a_general_member_of_a_team_with_a_lead_is_redirected_to_the_lead(monkeypatch):
    from app.agents.marketing import leads
    monkeypatch.setattr(leads, "team_of_request", lambda task: "")       # no classification: by parent
    nodes = [{"id": "sl", "role": "social_lead", "name": "Sasha"},
             {"id": "q", "role": "social_media_manager", "parent_id": "sl"},
             {"id": "li", "role": "linkedin_specialist", "parent_id": "sl"},
             {"id": "cl", "role": "content_lead"},
             {"id": "b", "role": "content_writer", "parent_id": "cl"},
             {"id": "j", "role": "creative_designer", "parent_id": "cl"},
             {"id": "m", "role": "presentation_specialist", "parent_id": "cl"},
             {"id": "r", "role": "seo_specialist", "parent_id": "nobody"},
             {"id": "e", "role": "email_marketing_manager", "parent_id": "d"},
             {"id": "ra", "role": "research_analyst", "parent_id": "d"}]
    by = {n["id"]: n for n in nodes}
    assert leads.lead_for(by["q"], nodes)["name"] == "Sasha"
    assert leads.lead_for(by["b"], nodes)["id"] == "cl"
    # asked for by channel or craft: the name already did the lead's job
    for asked in ("li", "j", "m", "e"):
        assert leads.lead_for(by[asked], nodes) is None
    assert leads.lead_for(by["r"], nodes) is None          # its parent is not a lead
    assert leads.lead_for(by["ra"], nodes) is None         # research with no team named stays research
    assert leads.lead_for(None, nodes) is None
    assert leads.lead_for(by["b"], [n for n in nodes if n["id"] not in ("sl", "cl")]) is None


def test_the_request_names_the_team_whoever_was_picked(monkeypatch):
    """"LinkedIn and X posts" was picked for the content writer, and "a keyword brief plus a
    technical check" for the research analyst. The team is asked for as a choice."""
    from app.agents.marketing import leads
    nodes = [{"id": "sl", "role": "social_lead"}, {"id": "sg", "role": "seo_lead"},
             {"id": "cl", "role": "content_lead"},
             {"id": "b", "role": "content_writer", "parent_id": "cl"},
             {"id": "ra", "role": "research_analyst", "parent_id": "d"}]
    by = {n["id"]: n for n in nodes}
    answers = {"posts": "social", "brief": "seo", "dossier": "", "blog": "content"}
    monkeypatch.setattr(leads, "team_of_request",
                        lambda task: next(v for k, v in answers.items() if k in task))
    assert leads.lead_for(by["b"], nodes, "posts for linkedin")["id"] == "sl"
    assert leads.lead_for(by["ra"], nodes, "a keyword brief")["id"] == "sg"
    assert leads.lead_for(by["b"], nodes, "a blog")["id"] == "cl"
    assert leads.lead_for(by["ra"], nodes, "a competitor dossier") is None       # research is research
    assert leads.lead_for(by["b"], nodes, "a competitor dossier")["id"] == "cl"  # a writer falls back to its lead


def test_the_classification_answers_only_with_a_team_and_never_raises(monkeypatch):
    from app.agents.marketing import leads
    from app.agents.intent_router import IntentRouter
    monkeypatch.setattr(IntentRouter, "_llm_json", staticmethod(lambda prompt, max_tokens=0: {"team": "SEO"}))
    assert leads.team_of_request("keywords") == "seo"
    monkeypatch.setattr(IntentRouter, "_llm_json", staticmethod(lambda prompt, max_tokens=0: {"team": "weather"}))
    assert leads.team_of_request("x") == ""
    monkeypatch.setattr(IntentRouter, "_llm_json", staticmethod(lambda prompt, max_tokens=0: 1 / 0))
    assert leads.team_of_request("x") == "" and leads.team_of_request("  ") == ""


def test_a_lead_does_not_redirect_its_own_reports_to_itself():
    """Cora asking Blake, who reports to her: the redirect would send Cora to Cora."""
    from app.agents.marketing.leads import lead_for
    nodes = [{"id": "cl", "role": "content_lead"}, {"id": "b", "role": "content_writer", "parent_id": "cl"}]
    # lead_for names the lead; the CALLER skips it when the chosen member reports to the sender
    assert lead_for(nodes[1], nodes)["id"] == "cl"
    import inspect
    from app.agents import base
    src = inspect.getsource(base.EmployeeAgent._delegate)
    assert 'child.get("parent_id") != self.node.get("id")' in src and "self.depth <= 1" in src


def test_the_content_and_social_leads_know_to_hand_each_other_what_is_not_theirs():
    from app.agents.marketing.content.lead import ContentLead
    assert "give them to Sasha" in bare(ContentLead)._specialty_brief()
    assert "content team first" in bare(SocialLead)._specialty_brief()


def test_a_lead_is_shown_the_other_leads_so_it_can_hand_them_what_is_not_its_teams():
    """Asked for LinkedIn and X posts the content lead gave them to the content writer, because
    the social team was not on the list it chooses from."""
    from app.agents.marketing.content.lead import ContentLead

    class Repo:
        def get_by_department(self, _id):
            return [{"id": "cl", "role": "content_lead"}, {"id": "sl", "role": "social_lead", "name": "Sasha"},
                    {"id": "sg", "role": "seo_lead", "name": "Sienna", "is_active": False},
                    {"id": "b", "role": "content_writer"}]

    lead = object.__new__(ContentLead)
    lead._agents, lead.node = Repo(), {"id": "cl", "department_id": "d"}
    lead._children = [{"id": "b", "role": "content_writer"}]
    assert [p["name"] for p in lead._peer_leads()] == ["Sasha"]        # active peers only, not itself
