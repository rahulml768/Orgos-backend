from types import SimpleNamespace

from app.agents.marketing.content_writer import ContentWriter
import pytest


@pytest.fixture(autouse=True)
def final_review_stub(monkeypatch):
    monkeypatch.setattr(ContentWriter, "_quality_gate", lambda self, draft="", **kw: (draft, {"editorial_status": "reviewed", "editorial_issues": []}))


def test_paragraph_revision_keeps_brief_and_exports_only_finished_copy():
    writer = object.__new__(ContentWriter)
    writer.company_id = "test-company"
    writer.node = {"department_id": "marketing"}
    writer._job = SimpleNamespace(
        earlier_requests=["Cedar Bench repairs chairs. Written estimate before repair."],
        request="One paragraph of 10 to 15 words. End: Send a photo.")
    calls, stored = [], []
    final = "Cedar Bench checks your chair and gives a written estimate. Send a photo."

    def generate(instruction, evidence, **kwargs):
        calls.append(evidence)
        return {"paragraph": "Cedar Bench repairs every chair overnight." if len(calls) == 1 else final}

    writer._llm_json_ctx = generate
    writer._files = SimpleNamespace(write_doc=lambda *args, **kwargs: stored.append(kwargs) or {})
    writer._keep = lambda result: None
    result, action = writer._write_paragraph("Chair repair", writer._job.request)
    assert result["content"] == final
    assert result["word_count_met"] is True
    assert stored[0]["markdown"] == final
    assert action["type"] == "write_blog_post"
    assert "Written estimate before repair" in calls[1]
    assert "overnight" not in calls[1].split("Candidate, NOT a factual source:")[0]


def test_run_on_paragraph_gets_a_sentence_edit_before_export():
    writer = object.__new__(ContentWriter)
    writer.company_id = "test-company"
    writer.node = {"department_id": "marketing"}
    writer._job = SimpleNamespace(earlier_requests=[])
    run_on = " ".join(["repair"] * 65) + ". Send a photo."
    edited = "Cedar Bench repairs chairs. We provide a written estimate before repair. Send a photo."
    replies = iter([run_on, run_on, edited])
    writer._llm_json_ctx = lambda *a, **k: {"paragraph": next(replies)}
    stored = []
    writer._files = SimpleNamespace(write_doc=lambda *a, **k: stored.append(k) or {})
    writer._keep = lambda result: None
    result, _ = writer._write_paragraph("Chair repair", "One paragraph. End: Send a photo.")
    assert result["content"] == edited
    assert stored[0]["markdown"] == edited
