"""What one week's plan handed the founder, held to what its runs actually had.

Measured on the week of 14 Dec: a performance snapshot proposed "$200 / month" for ads that no
tool returned; a blog closed on a section crediting two AI teammates as its writers, and shipped
an FAQ heading nobody could ask; a competitor brief citing pages never opened was marked done.
"""
from app.agents.ceo.delegation_result import _has_real_deliverable
from app.agents.marketing.content_writer import without_ai_byline
from app.agents.marketing.marketing_analyst import MarketingAnalyst, unread_amounts, without_amounts
from app.agents.marketing.quality_gate import QualityGateMixin

READ = '{"kpis": {"ad_spend": 120, "traffic": {"sessions": 133}}, "note": "CPC was $1.80 last week"}'


def test_a_budget_no_tool_returned_is_taken_out():
    text = ("3. Start a small paid-search test - Allocate a modest budget (e.g., $200 / month) to a "
            "search campaign.\n4. Spend so far: $120, at $1.80 a click.\n5. Raise it to $500 a month.")
    made_up = unread_amounts(text, READ)
    assert made_up == ["$200 / month", "$500 a month"]
    fixed = without_amounts(text, made_up)
    assert "Allocate a modest budget to a search campaign." in fixed
    assert "$120" in fixed and "$1.80" in fixed and "Raise it to an amount you set." in fixed


def test_the_analysts_reply_is_cleaned_before_it_leaves(monkeypatch):
    from app.agents.marketing.content_base import ContentBaseAgent
    monkeypatch.setattr(ContentBaseAgent, "_result", lambda self, o, a, d: {"output": o})
    agent = MarketingAnalyst.__new__(MarketingAnalyst)
    agent.node, agent._run_messages = {"role": "marketing_analyst"}, [{"role": "tool", "content": READ}]
    out = agent._result("Ad spend is $120. Try a test budget (e.g., $200 / month).", [], [])
    assert out["output"] == "Ad spend is $120. Try a test budget."


def test_an_article_never_credits_the_ai_staff_as_its_writers():
    md = ("# Title\n\nIntro.\n\n## How it works\n\nBlake drafts and you approve.\n\n"
          "## Who writes and steers this guide\n\nBlake (Content Writer) drafts articles. Sterling "
          "drafts the voice.\n\n## Next step\n\nAdd your website.\n")
    out = without_ai_byline(md, ["Blake", "Sterling"])
    assert "Who writes" not in out and "Sterling" not in out
    assert "Blake drafts and you approve." in out and "## Next step" in out
    human = md.replace("Blake (Content Writer) drafts articles. Sterling drafts the voice.",
                       "Written by the founder, who ran a sales team for ten years.")
    assert without_ai_byline(human, ["Blake", "Sterling"]) == human


def test_an_faq_heading_that_is_not_a_question_goes_back():
    md = ("## Frequently Asked Questions\n\n### Does it publish without approval?\n\nNo.\n\n"
          "### What the platform was built for responsibilities\n\nIt manages work.\n\n## Next step\n\n"
          "### Not in the FAQ\n\nText.")
    faults = QualityGateMixin._faq_not_questions(md)
    assert len(faults) == 1 and "built for responsibilities" in faults[0]


def test_the_sentence_rewrite_never_touches_a_heading():
    current = "## Who it is for\n\nThe team approves each draft before it goes out to readers.\n"
    candidate = "## For whom it is\n\nThe team approves each draft before it goes out to readers.\n"
    assert QualityGateMixin._rewrite_refused(current, candidate, []) == "it changes a heading"


def test_a_rewrite_that_reads_badly_in_place_is_put_back():
    gate = QualityGateMixin.__new__(QualityGateMixin)
    old = "You can watch the departments plan and hand off work before connecting channels."
    bad = "There is the path of watching specialists plan and hand off work for your site."
    gate._rewrites_applied = [(old, bad)]
    gate._unclear_sentences = lambda text: [bad]
    assert gate._undo_unclear_rewrites(f"## Try it\n\n{bad} Then decide.") == f"## Try it\n\n{old} Then decide."


def test_grammar_corrections_are_never_applied_inside_a_heading(monkeypatch):
    from app.services.content.content_quality import ContentQuality
    text = "### What the platform built for\n\nThe team approve each draft."
    hit = lambda word, fix: {"offset": text.index(word), "length": len(word), "message": "",
                             "replacements": [{"value": fix}], "rule": {"category": {"id": "GRAMMAR", "name": "Grammar"}}}
    payload = {"language": {"code": "en-US"}, "matches": [hit("built", "was built"), hit("approve", "approves")]}
    monkeypatch.setattr(ContentQuality, "_check_chunk", staticmethod(lambda request: payload))
    q = ContentQuality.__new__(ContentQuality)
    out = q.grammar_check(text)
    assert out["corrected"] == "### What the platform built for\n\nThe team approves each draft."


def test_work_its_own_maker_took_back_is_not_delivered():
    withdrawn = {"output": "No brief this time. What I wrote cites pages that were never opened " * 3,
                 "withdrawn": True}
    assert not _has_real_deliverable(withdrawn, [], [])
    assert _has_real_deliverable({**withdrawn, "withdrawn": False}, [], [])
