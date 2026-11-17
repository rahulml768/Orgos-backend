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
    assert any("names 6 of our product's features" in f for f in found)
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
