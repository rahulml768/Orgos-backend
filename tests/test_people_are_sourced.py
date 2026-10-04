"""A person or a contact detail in the work has to have been read somewhere.

Measured: asked for a prospect list with no tool that finds one, the sales team returned
ten companies each with a founder's name, an address shaped firstname.lastname@domain and a
LinkedIn profile. None of it was in anything they had read. These cover the check that
replaces the instruction, and the honest source that replaces the guess: the company's own
public pages.
"""
from app.agents.base import EmployeeAgent
from app.services.content.people_checks import (
    contacts_in, named_in, unsourced_contacts, unsourced_organisations, unsourced_people,
    without, without_lines,
)
from app.services.outreach import public_contacts
from app.services.outreach.public_contacts import people_on, read_company_people

READ = """Search result: Orange Owl is a B2B SaaS marketing agency in Hyderabad.
Founder Vivek Goel writes about inbound. Contact: hello@orangeowl.in
Profile: https://www.linkedin.com/in/vivek-goel-oo/  Phone +91 98765 43210"""


# ── the comparison ──────────────────────────────────────────────────────────

def test_what_was_read_is_not_flagged_however_it_is_formatted():
    text = "Vivek Goel <HELLO@orangeowl.in>, linkedin.com/in/vivek-goel-oo, +91-98765-43210"
    assert unsourced_contacts(text, READ) == []


def test_an_address_a_profile_and_a_number_nobody_read_are_all_flagged():
    text = ("| Rivia.ai | Ananya Patel | ananya.patel@rivia.ai | "
            "https://www.linkedin.com/in/ananyapatel | +1 415 555 0100 |")
    assert unsourced_contacts(text, READ) == [
        "ananya.patel@rivia.ai", "https://www.linkedin.com/in/ananyapatel", "+1 415 555 0100"]


def test_an_address_built_from_a_real_name_is_still_not_one_that_was_read():
    # The founder is real and was read; the address in his name was made up.
    assert unsourced_contacts("vivek.goel@orangeowl.in", READ) == ["vivek.goel@orangeowl.in"]


def test_a_date_or_a_price_is_not_mistaken_for_a_phone_number():
    assert contacts_in("Due 2026-10-09, budget 120000, ref 4471-2290-11") == []


def test_names_are_compared_on_letters_alone_and_single_words_are_never_judged():
    assert named_in("vivek  GOEL", READ)
    assert unsourced_people(["Vivek Goel", "Ananya Patel", "Vivek", "James Thompson"], READ) == [
        "Ananya Patel", "James Thompson"]


def test_removal_takes_the_longest_match_first_and_leaves_the_rest_alone():
    text = "Ananya Patel (ananya.patel@rivia.ai) leads Rivia.ai; Vivek Goel leads Orange Owl."
    out = without(text, ["ananya.patel@rivia.ai"], ["Ananya Patel"], missing="(still to be found)")
    assert "ananya" not in out.lower() and "Vivek Goel leads Orange Owl." in out
    assert out.count("(still to be found)") == 2


# ── the agent ───────────────────────────────────────────────────────────────

def _agent(names_people=True, read=READ, people=None, prospects=None):
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.node = {"name": "Sam", "role": "sales_analyst"}
    agent._NAMES_PEOPLE = names_people
    agent._run_messages = [
        {"role": "system", "content": "You are Sam."},
        {"role": "tool", "content": read},
        # What the model itself wrote is never evidence for itself.
        {"role": "assistant", "content": "Ananya Patel ananya.patel@rivia.ai"},
    ]
    agent._people_named = lambda text: list(people or [])
    agent._prospects_named = lambda text: list(prospects or [])
    return agent


def test_an_agents_own_words_do_not_count_as_something_it_read():
    assert "ananya.patel@rivia.ai" not in _agent()._read_this_run()
    assert "hello@orangeowl.in" in _agent()._read_this_run()


def test_invented_people_and_contacts_are_taken_out_of_the_result(monkeypatch):
    # The rewrite is a model's and may ignore the request; the removal must not depend on it.
    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    agent = _agent(people=["Vivek Goel", "Ananya Patel"])
    out = agent._ground_people(
        "1. Orange Owl - Vivek Goel - hello@orangeowl.in\n"
        "2. Rivia.ai - Ananya Patel - ananya.patel@rivia.ai")
    assert "Vivek Goel - hello@orangeowl.in" in out
    assert "Ananya Patel" not in out and "ananya.patel@rivia.ai" not in out
    assert "Rivia.ai" in out and "(still to be found)" in out


def test_work_with_nothing_invented_is_returned_untouched():
    text = "Orange Owl - Vivek Goel - hello@orangeowl.in"
    assert _agent(people=["Vivek Goel"])._ground_people(text) == text


def test_an_agent_that_does_not_name_people_to_reach_is_left_alone():
    text = "Write to ananya.patel@rivia.ai"
    assert _agent(names_people=False)._ground_people(text) == text
    assert _agent(names_people=False)._unread_contacts_in({"to": "ananya.patel@rivia.ai"}) == []


def test_a_tool_is_never_handed_a_contact_nobody_read():
    agent = _agent()
    assert agent._unread_contacts_in({"to": "ananya.patel@rivia.ai", "subject": "Hi"}) == [
        "ananya.patel@rivia.ai"]
    assert agent._unread_contacts_in({"to": "hello@orangeowl.in"}) == []


def test_every_sales_agent_and_the_lead_researcher_are_held_to_it():
    from app.agents.marketing.research_analyst import ResearchAnalyst
    from app.agents.sales.account_executive import AccountExecutive
    from app.agents.sales.director import SalesDirector
    from app.agents.sales.outreach_specialist import OutreachSpecialist
    from app.agents.sales.sales_analyst import SalesAnalyst
    from app.agents.sales.sdr import SalesDevelopmentRep

    for cls in (SalesDirector, SalesDevelopmentRep, SalesAnalyst, OutreachSpecialist,
                AccountExecutive, ResearchAnalyst):
        assert cls._NAMES_PEOPLE is True, cls.__name__


# ── the honest source: the company's own pages ──────────────────────────────

PAGES = [
    {"url": "https://acme.io/", "text": "Acme builds billing tools. Talk to us: hello@acme.io",
     "links": [], "addresses": ["hello@acme.io"]},
    {"url": "https://acme.io/team",
     "text": "Our team. Priya Nair, Chief Executive Officer priya@acme.io. Tom Reyes, Head of Sales.",
     "links": [], "addresses": ["priya@acme.io"]},
]


def test_only_people_the_pages_name_are_kept_each_with_the_page_it_was_on():
    kept = people_on(PAGES, [
        {"name": "Priya Nair", "title": "Chief Executive Officer", "email": "priya@acme.io"},
        {"name": "Tom Reyes", "title": "Head of Sales", "email": "tom.reyes@acme.io"},   # built
        {"name": "Dana Whitfield", "title": "CTO", "email": ""},                         # invented
    ])
    by_name = {c["name"]: c for c in kept["contacts"]}
    assert set(by_name) == {"Priya Nair", "Tom Reyes"}
    assert by_name["Priya Nair"]["email"] == "priya@acme.io"
    assert by_name["Priya Nair"]["source_url"] == "https://acme.io/team"
    # A name the page gives with no address stays a name: the built address is dropped.
    assert by_name["Tom Reyes"]["email"] == "" and not by_name["Tom Reyes"]["email_available"]


def test_an_address_that_belongs_to_nobody_is_the_companys_and_is_said_to_be():
    kept = people_on(PAGES, [{"name": "Priya Nair", "title": "", "email": "priya@acme.io"}])
    assert kept["company_addresses"] == [{"email": "hello@acme.io", "source_url": "https://acme.io/"}]


def test_a_title_the_page_does_not_state_is_not_kept():
    kept = people_on(PAGES, [{"name": "Tom Reyes", "title": "VP Revenue", "email": ""}])
    assert kept["contacts"][0]["title"] == ""


def test_the_model_can_only_open_links_that_are_on_the_home_page_of_the_same_site(monkeypatch):
    home = {"url": "https://acme.io/", "text": "Acme", "addresses": [], "links": [
        {"url": "https://acme.io/team", "text": "Team"},
        {"url": "https://other.com/team", "text": "Partner"}]}
    opened = []

    def fake_read(url):
        opened.append(url)
        return home if url.rstrip("/") == "https://acme.io" else {
            "url": url, "text": "Priya Nair, CEO", "links": [], "addresses": []}

    monkeypatch.setattr(public_contacts, "read_page", fake_read)
    pages = public_contacts.company_pages(
        "acme.io", lambda links: ["https://evil.example/x", "https://other.com/team",
                                  "https://acme.io/team"])
    assert [p["url"] for p in pages] == ["https://acme.io/", "https://acme.io/team"]
    assert "https://evil.example/x" not in opened and "https://other.com/team" not in opened


def test_reading_a_company_returns_what_the_pages_say_and_nothing_more(monkeypatch):
    monkeypatch.setattr(public_contacts, "company_pages", lambda domain, choose: PAGES)
    out = read_company_people("Acme", "acme.io", ask=lambda system, user: {"people": [
        {"name": "Priya Nair", "title": "Chief Executive Officer", "email": "priya@acme.io"},
        {"name": "Jordan Blake", "title": "Founder", "email": "jordan@acme.io"}]})
    assert out["success"] and out["provider"] == "website"
    assert [c["name"] for c in out["contacts"]] == ["Priya Nair"]
    assert out["pages_read"] == ["https://acme.io/", "https://acme.io/team"]


def test_no_website_on_record_is_said_not_worked_around():
    out = read_company_people("Acme", "", ask=lambda s, u: {})
    assert not out["success"] and out["reason"] == "domain_required"


# ── who the work is handed to ───────────────────────────────────────────────

def _director(reply, team):
    import json
    from types import SimpleNamespace

    from app.agents.sales.director import SalesDirector

    d = SalesDirector.__new__(SalesDirector)
    d.node = {"id": "dana", "role": "sales_director", "department_id": "sales"}
    d._build_team_brief = lambda: "  - Jordan [sales_development_rep]: finding prospects"
    d._agents = SimpleNamespace(find_in_department=lambda dept, key: team.get(key))
    return d, SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=json.dumps(reply)))])


TEAM = {"sales_analyst": {"id": "sam", "role": "sales_analyst"},
        "sales_development_rep": {"id": "jordan", "role": "sales_development_rep"}}


def test_work_handed_to_the_wrong_teammate_is_moved_to_its_owner(monkeypatch):
    d, resp = _director({"chosen_fits": False, "owner": "sales_development_rep"}, TEAM)
    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: resp)
    moved = d._owner_on_second_look(TEAM["sales_analyst"], "Compile a list of target companies")
    assert moved["role"] == "sales_development_rep"


def test_a_choice_that_fits_or_a_doubtful_second_look_changes_nothing(monkeypatch):
    for reply in ({"chosen_fits": True, "owner": "sales_development_rep"},
                  {"chosen_fits": False, "owner": "nobody_by_this_name"},
                  {"chosen_fits": False, "owner": "sales_analyst"},
                  {}):
        d, resp = _director(reply, TEAM)
        monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: resp)
        assert d._owner_on_second_look(TEAM["sales_analyst"], "Forecast the quarter") is None, reply


def test_a_failed_second_look_leaves_the_directors_choice_alone(monkeypatch):
    d, _ = _director({}, TEAM)
    monkeypatch.setattr("app.agents.base.llm",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("provider down")))
    assert d._owner_on_second_look(TEAM["sales_analyst"], "Compile a list") is None


def test_directors_that_were_not_measured_misrouting_are_left_as_they_were():
    from app.agents.base import EmployeeAgent
    assert EmployeeAgent._SECOND_LOOK_AT_HANDOFFS is False


# ── companies put forward as prospects ──────────────────────────────────────

def test_a_prospect_company_nobody_found_is_flagged_even_when_it_is_one_word():
    read = "Lead list: BrandRank.ai (brandrank.ai), Genspark, Alembic - from the research."
    assert unsourced_organisations(
        ["BrandRank.ai", "Genspark", "Clay", "PulseMetrics", "SoloFounder.ai (example)", "AI"],
        read) == ["Clay", "PulseMetrics", "SoloFounder.ai (example)"]


def test_an_invented_company_loses_its_whole_entry_not_just_its_name():
    table = "\n".join([
        "| 1 | Genspark | genspark.io | funded 2024 |",
        "| 2 | PulseMetrics | pulsemetrics.io | Series A, hiring analysts |",
        "Notes: contacts still to be found.",
    ])
    out = without_lines(table, ["PulseMetrics"])
    assert "Genspark" in out and "Notes:" in out
    assert "pulsemetrics" not in out.lower() and "hiring analysts" not in out


def test_a_director_cannot_add_companies_to_what_the_research_found(monkeypatch):
    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    read = "delegate_to result: lead list - Genspark (genspark.io), Alembic (alembicdata.com)."
    agent = _agent(read=read, prospects=["Genspark", "Alembic", "PulseMetrics", "ScaleUp Labs"])
    out = agent._ground_people("\n".join([
        "| 1 | Genspark | genspark.io |",
        "| 2 | Alembic | alembicdata.com |",
        "| 3 | PulseMetrics | pulsemetrics.io |",
        "| 4 | ScaleUp Labs | scaleuplabs.com |",
    ]))
    assert "Genspark" in out and "Alembic" in out
    assert "PulseMetrics" not in out and "ScaleUp Labs" not in out


def test_a_sales_director_presents_what_the_specialists_delivered_not_a_retelling():
    """The SDR found three real companies; the director's write-up dropped them and listed
    five of its own. The founder gets what was delivered, as it was written."""
    from app.agents.sales.director import SalesDirector

    d = SalesDirector.__new__(SalesDirector)
    d.node = {"id": "dana", "name": "Dana", "role": "sales_director"}
    d._children = [{"id": "jordan"}, {"id": "casey"}]
    d._run_messages = [{"role": "tool", "content": "Genspark genspark.io | Alembic alembicdata.com"}]
    d._people_named = lambda text: []
    d._prospects_named = lambda text: ["Genspark", "Alembic"]
    d._close_sandbox = lambda: None
    d._save_memory = lambda task, output: None
    d._changed_something = lambda: False
    d._tools_used_described = lambda: []
    delegations = [
        {"to": "sales_development_rep", "name": "Jordan",
         "output": "Lead list from research: Genspark (genspark.io), Alembic (alembicdata.com). "
                   "Contacts are still to be found."},
        {"to": "outreach_specialist", "name": "Casey",
         "output": "Three-step sequence drafted for the lead list above, saved as a draft."},
    ]
    out = d._result("Outreach package: FinTechPulse, EcoGrow Labs and BrightMedia are ready.",
                    [], delegations)["output"]
    assert "**Jordan:**" in out and "**Casey:**" in out
    assert "Genspark (genspark.io)" in out and "Three-step sequence drafted" in out
    assert "FinTechPulse" not in out
