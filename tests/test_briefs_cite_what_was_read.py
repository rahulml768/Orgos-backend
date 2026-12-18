"""A brief cites the pages its run read, and the code a step asked for reaches the founder.

Measured on one week's plan: a competitor brief cited four pages "accessed" that day after two
web searches and no page opened - two of the addresses do not exist, a third belongs to another
company with the same name - and was marked done. An audit asked to "add structured-data blocks"
came back as three headings over nothing: its JSON-LD snippets were cleaned out of the reply.
"""
from app.agents.marketing.research_analyst import ResearchAnalyst, unread_sources
from app.agents.tool_parse import strip_embedded_tool_markup

READ = ("Research the four rivals: rival-one.example, rival-two.example\n"
        "1. Rival One - Solutions [relevance 0.8]\n   Source: https://www.rival-one.example/solutions\n   ...\n"
        "2. Rival Two pricing\n   Source: https://rival-two.example/pricing/\n   ...")


def test_cited_pages_must_be_pages_the_run_read():
    text = ("| Rival One | www.rival-one.example/solutions/ |\n"
            "| Rival Two | [pricing](http://rival-two.example/pricing) |\n"
            "| Rival Two | https://rival-two.example |\n"
            "| Rival Three | www.rival-three.example/platform/ |\n"
            "| Rival Two | www.rival-two.example/features/ |")
    assert unread_sources(text, READ) == ["www.rival-three.example/platform/", "www.rival-two.example/features/"]
    assert unread_sources("No links here, only a claim.", READ) == []


def test_a_hand_written_brief_citing_unopened_pages_is_withdrawn(monkeypatch):
    from app.agents.base import EmployeeAgent
    monkeypatch.setattr(EmployeeAgent, "_result", lambda self, o, a, d: {"output": o})
    agent = ResearchAnalyst.__new__(ResearchAnalyst)
    agent._artifacts, agent._plan = [], []
    agent._run_messages = [{"role": "user", "content": READ},
                           {"role": "assistant", "content": "Source: www.rival-three.example/platform/"}]
    out = agent._result("Rival Three hides its pricing. Source: www.rival-three.example/platform/", [], [])
    assert out["output"].startswith("No brief this time") and "rival-three.example/platform" in out["output"]
    kept = agent._result("Rival One sells to sales teams. Source: www.rival-one.example/solutions", [], [])
    assert kept["output"].startswith("Rival One") and "unread_sources" not in kept


def test_a_report_tools_own_sources_are_not_second_guessed(monkeypatch):
    from app.agents.base import EmployeeAgent
    monkeypatch.setattr(EmployeeAgent, "_result", lambda self, o, a, d: {"output": o})
    agent = ResearchAnalyst.__new__(ResearchAnalyst)
    agent._artifacts, agent._plan, agent._run_messages = [{"files": [{"name": "brief.html"}]}], [], []
    out = agent._result("See brief.html - sources: www.rival-three.example/platform/", [], [])
    assert out["output"].startswith("See brief.html")


def test_code_snippets_in_a_reply_are_kept_and_a_pasted_page_is_not():
    reply = ('#### 2.1 Home page - FAQ (JSON-LD)\n\n```html\n<script type="application/ld+json">\n'
             '{\n  "@context": "https://schema.org",\n  "@type": "FAQPage"\n}\n</script>\n```\n\n'
             '```html\n<table><tr><th>Us</th><th>Them</th></tr></table>\n```\n\n'
             '```html\n<!DOCTYPE html><html><body><h1>Report</h1></body></html>\n```\n\nDone   here.')
    shown = strip_embedded_tool_markup(reply)
    assert '"@type": "FAQPage"' in shown and '  "@context"' in shown          # indentation kept
    assert "<table><tr><th>Us</th>" in shown
    assert "<h1>Report</h1>" not in shown and "Done here." in shown
