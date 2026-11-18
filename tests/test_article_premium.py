"""An article of ours keeps the product to its share, argues the founder's view, and is not built around a
keyword nobody named."""

from app.agents.marketing.content_writer import ContentWriter
from app.agents.marketing.quality_gate import QualityGateMixin

FEATURES = ["Task Builder", "Team Chat", "Kanban Boards", "Client Portals", "Project Management", "Reports"]


class Gate(QualityGateMixin):
    company_id = "co"

    def product_features(self, material):
        return FEATURES

    def claim_sources(self):
        return "Our Co: Task Builder, Team Chat, Kanban Boards, Client Portals, Project Management, Reports."

    def _company_name(self):
        return "Our Co"

    def _task_targets_foreign_site(self):
        return False


ADVICE = "Ask the client for the same fields every time, so the scope is complete before anyone plans. " * 6
ARTICLE = ("# Briefs\n\nA brief arrives on Monday.\n\n## Standardise intake\n" + ADVICE + "\n\n"
           "## Break the work down\nOur Co's Task Builder lists the subtasks. " + ADVICE + "\n\n"
           "## Keep the talk next to the work\nTeam Chat, Kanban Boards and Reports sit beside the tasks. "
           + ADVICE + "\n\n"
           "## Show the client\nClient Portals and Project Management keep sign-offs in one place.\n\n"
           "## Frequently Asked Questions\n### Does Our Co help?\nOur Co does.\n")


def test_an_article_naming_too_many_features_and_given_over_to_the_product_goes_back(monkeypatch):
    from app.services.content import founder_voice
    monkeypatch.setattr(founder_voice, "as_source", lambda cid: "")
    found = Gate()._our_article_faults(ARTICLE)
    assert any("names 6 of our product's features before its FAQ" in f for f in found)
    # Counted in words before the FAQ: three of the four body paragraphs are about the product.
    assert any("Paragraphs about our product are" in f and "Task Builder lists" in f for f in found)
    # A feature's name in ordinary words is not the feature.
    assert Gate._named_features("We cover project management on a kanban board.", FEATURES) == []
    assert Gate._named_features("One Kanban Board per client.", FEATURES) == ["Kanban Boards"]


def test_a_client_article_or_a_lean_one_is_left_alone(monkeypatch):
    from app.services.content import founder_voice
    monkeypatch.setattr(founder_voice, "as_source", lambda cid: "")
    lean = ("# Briefs\n\nIntro.\n\n## One\n" + ADVICE + "\n\n## Two\nOur Co's Task Builder lists subtasks.\n\n"
            "## Three\n" + ADVICE + "\n\n## Four\n" + ADVICE + "\n\nStart at ourco.example.\n")
    assert Gate()._our_article_faults(lean) == []
    client = Gate()
    client._task_targets_foreign_site = lambda: True
    assert client._our_article_faults(ARTICLE) == []


def test_an_article_of_ours_that_ends_on_its_last_faq_answer_is_sent_back_for_its_close(monkeypatch):
    from app.services.content import founder_voice
    monkeypatch.setattr(founder_voice, "as_source", lambda cid: "")
    body = "# Briefs\n\nOur Co's Task Builder lists subtasks.\n\n## Frequently Asked Questions\n### Which first?\n" + \
           "Fix the hand-off where work waits longest, then the next one. " * 15
    assert any("ends without its close" in f for f in Gate()._our_article_faults(body))
    closed = body + "\n\nTry it on your next brief at ourco.example."
    assert not any("ends without its close" in f for f in Gate()._our_article_faults(closed))


def test_with_no_keyword_named_the_topic_is_not_worked_in_as_one():
    w = ContentWriter.__new__(ContentWriter)
    topic = "How agencies turn a client brief into a project plan"
    brief = w._blog_brief(topic, topic, [], "", "professional", "", 1200)
    assert "target keyword" not in brief and "KEYWORDS: none was named" in brief
    named = w._blog_brief(topic, "client brief template", [], "", "professional", "", 1200)
    assert "target keyword 'client brief template'" in named and "goes in the H1" in named


def test_the_founders_answers_reach_an_article_of_ours_only(monkeypatch):
    from app.services.content import founder_voice
    monkeypatch.setattr(founder_voice, "as_source", lambda cid: "WHAT THE FOUNDER TOLD US IN THEIR OWN WORDS:\n- x")
    w = ContentWriter.__new__(ContentWriter)
    w.company_id = "co"
    w._task_targets_foreign_site = lambda: False
    assert w._founder_told().startswith("WHAT THE FOUNDER TOLD US")
    assert "argues the founder's view" in w._FOUNDER_BRIEF
    w._task_targets_foreign_site = lambda: True
    assert w._founder_told() == ""


def test_the_draft_carries_the_playbook_once_and_the_audit_reads_our_facts_first(monkeypatch):
    from app.services.content import prose_model
    from app.services.departments.marketing_foundation import HEADING
    w = ContentWriter.__new__(ContentWriter)
    w.company_id = "co"
    w._task_targets_foreign_site = lambda: False
    w._founder_words = lambda: ""
    w._came_apart = lambda text: False
    w._marketing_foundation_block = lambda **k: HEADING + "\nPLAYBOOK"
    sent = []
    monkeypatch.setattr(prose_model, "prose_complete", lambda messages, **k: sent.append(messages) or "# Draft")
    w._draft_article("brief", f"{HEADING}\nPLAYBOOK\nEVIDENCE", 1000)
    assert "PLAYBOOK" not in sent[-1][0]["content"] and sent[-1][1]["content"].count("PLAYBOOK") == 1
    # Material without the playbook still gets it, once, in the system prompt.
    w._draft_article("brief", "EVIDENCE", 1000)
    assert sent[-1][0]["content"].count("PLAYBOOK") == 1

    gate = Gate()
    gate._voice_guide = lambda: ""
    gate.claim_sources = lambda: "OUR FACTS: no security claims are made."
    read = {}
    gate._editorial_json = lambda system, user, **k: read.setdefault("user", user) and {"issues": []}
    gate._audit_copy("Copy.", "Write a blog", "P" * 40000 + "LATE")
    # Ahead of a long playbook that would otherwise fill the 30,000 characters the audit reads.
    assert "OUR FACTS" in read["user"].split("COPY:")[0]


def test_an_edit_of_our_article_reads_our_facts_while_other_copy_keeps_its_material():
    from types import SimpleNamespace
    from app.services.content.draft_loop import Check
    w = ContentWriter.__new__(ContentWriter)
    w._our_facts = lambda: "OUR FACTS"
    seen = []
    w._revise_copy = lambda prompt, md, brief, material, keywords: seen.append(material) or "# Fixed"
    w._coach_prompt = lambda brief, md, found: {"mode": "edit", "prompt": "Fix it."}
    w._request_text = lambda: ""
    w._save_writing_lesson = lambda lesson: None
    w._quality = SimpleNamespace(grammar_check=lambda t: {"status": "unverified"})
    w._detector_pass = lambda text, keywords: (text, {})
    w._gate_report = lambda *a, **k: {}
    for article in (True, False):
        checks = iter([Check(("Fix it.",)), Check()])
        w._check_copy = lambda md, **k: next(checks)
        out = w._quality_gate(write=lambda extra: "# Draft", material="WHOLE MATERIAL", expect_faq=article)
        assert out[0].startswith("# Fixed")
    # An edit adds no fact: an article of ours needs only what we have said; a case study keeps its material.
    assert seen == ["OUR FACTS", "WHOLE MATERIAL"]


def test_an_faq_question_its_own_answer_says_no_source_answers_is_cut():
    article = ("# Briefs\n\nBody.\n\n## Frequently Asked Questions\n\n### How fast is setup?\nThe brief becomes "
               "subtasks in seconds.\n\n### What about data security?\nSpecific security details are not listed on "
               "the site, though the platform follows typical security conventions.\n\nStart at ourco.example.")
    found = Gate._unanswered_faq(article)
    assert len(found) == 1 and "What about data security?" in found[0]
    assert Gate._unanswered_faq(article.replace("are not listed on the site, though", "are on the site, and")) == []
