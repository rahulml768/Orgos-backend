"""Failures observed in the persisted Alex -> writer live QA run."""

from types import SimpleNamespace

from app.agents.ceo.agent import CeoAgent
from app.agents.marketing.content_writer import ContentWriter


def test_nested_article_is_evidence_of_a_draft_without_flat_tool_names(monkeypatch):
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient",
                        lambda **kwargs: (_ for _ in ()).throw(AssertionError("no judge needed")))
    agent = CeoAgent.__new__(CeoAgent)
    reply = "Blake wrote this one (500 words).\n\n# Chair repair\n\nSend a photo before bringing the chair in."
    actions = [{"type": "department_delegated", "tools_used": [],
                "articles": [{"markdown": reply}]}]
    assert agent._claimed_a_change(reply, actions) == ""


def test_paragraph_has_a_verbatim_article_action(monkeypatch):
    monkeypatch.setattr(ContentWriter, "_finalize_content", lambda self, report, **kw: report)
    writer = ContentWriter.__new__(ContentWriter)
    writer.company_id = "qa"
    writer.node = {"name": "Blake", "role": "content_writer", "department_id": None}
    writer._job = SimpleNamespace(earlier_requests=[])
    writer._task = "Use only these facts."
    paragraph = "Cedar Bench checks loose joints and cracked rails. Send us a photo of the chair."
    monkeypatch.setattr(writer, "_llm_json_ctx", lambda *a, **k: {"paragraph": paragraph})
    writer._files = SimpleNamespace(write_doc=lambda *a, **k: {})
    writer._keep = lambda *a: None
    result, action = writer._write_paragraph("Chair repair", "Write one paragraph. Use only these facts.")
    assert action["article"]["markdown"] == result["content"] == paragraph


def test_repeated_sentence_scores_reuse_inference(monkeypatch):
    import numpy as np
    from app.services.content import predictability as pr

    calls = []
    session = SimpleNamespace(run=lambda *a: calls.append(a) or [np.zeros((1, 3, 3))])
    tokenizer = SimpleNamespace(encode=lambda text: SimpleNamespace(ids=[0, 1, 2]))
    monkeypatch.setattr(pr, "_load", lambda: (session, tokenizer, {"input_ids"}))
    pr._perplexity.cache_clear()
    try:
        first = pr._perplexity("The same sentence is checked twice.")
        assert pr._perplexity("The same sentence is checked twice.") == first
        assert len(calls) == 1
    finally:
        pr._perplexity.cache_clear()
