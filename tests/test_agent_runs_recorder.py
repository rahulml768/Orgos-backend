"""Recording what agents did must be exact about what failed and must never get in their way."""
import queue
import time

from app.services.observability import agent_runs as ar


def test_a_tool_that_returned_an_error_is_recorded_as_failed_with_the_reason():
    ok, why = ar.outcome(({"error": "Tavily 432: usage limit"}, {"type": "error", "tool": "x"}))
    assert ok is False and "432" in why


def test_success_false_counts_as_failed_even_without_an_error_field():
    assert ar.outcome(({"success": False}, {"type": "x"}))[0] is False


def test_a_normal_result_is_recorded_as_worked():
    assert ar.outcome(({"rows": 3}, {"type": "table"})) == (True, "")


def test_odd_shapes_do_not_raise():
    assert ar.outcome("text")[0] is True
    assert ar.outcome(None)[0] is True


def test_record_enqueues_a_row_with_the_run_id(monkeypatch):
    q = queue.Queue()
    monkeypatch.setattr(ar, "_q", q)
    monkeypatch.setattr(ar, "_ensure_writer", lambda: None)
    monkeypatch.setattr(ar, "_disabled", False)
    ar.record(company_id="c1", tool="web_search", ok=False, duration_ms=1200, error="boom",
              agent_role="seo_lead", depth=1, run_id="r1")
    row = q.get_nowait()
    assert row["tool"] == "web_search" and row["ok"] is False and row["run_id"] == "r1"
    assert row["error"] == "boom" and row["duration_ms"] == 1200 and row["depth"] == 1


def test_a_full_queue_drops_rows_instead_of_blocking(monkeypatch):
    q = queue.Queue(maxsize=1)
    q.put({"x": 1})
    monkeypatch.setattr(ar, "_q", q)
    monkeypatch.setattr(ar, "_ensure_writer", lambda: None)
    monkeypatch.setattr(ar, "_disabled", False)
    before = ar._dropped
    started = time.monotonic()
    ar.record(company_id="c1", tool="t", ok=True, duration_ms=1)
    assert time.monotonic() - started < 0.5 and ar._dropped == before + 1


def test_nothing_is_recorded_without_a_company(monkeypatch):
    q = queue.Queue()
    monkeypatch.setattr(ar, "_q", q)
    monkeypatch.setattr(ar, "_disabled", False)
    ar.record(company_id=None, tool="t", ok=True, duration_ms=1)
    assert q.empty()


def test_long_errors_are_cut(monkeypatch):
    q = queue.Queue()
    monkeypatch.setattr(ar, "_q", q)
    monkeypatch.setattr(ar, "_ensure_writer", lambda: None)
    monkeypatch.setattr(ar, "_disabled", False)
    ar.record(company_id="c", tool="t", ok=False, duration_ms=1, error="x" * 5000)
    assert len(q.get_nowait()["error"]) <= 300


def test_a_delegation_row_says_who_got_the_work_and_the_brief():
    assert ar.delegation_of("delegate_to", {"target": "linkedin_specialist", "subtask": "Draft the launch post"}) == (
        "linkedin_specialist", "Draft the launch post")
    assert ar.delegation_of("delegate_to_specialist", {"role": "seo_lead", "task": "Audit the site"}) == (
        "seo_lead", "Audit the site")


def test_an_ordinary_tool_has_no_delegation_columns():
    assert ar.delegation_of("web_search", {"query": "x"}) == ("", "")
    assert ar.delegation_of("delegate_to", None) == ("", "")


def test_the_delegation_is_on_the_queued_row(monkeypatch):
    q = queue.Queue()
    monkeypatch.setattr(ar, "_q", q)
    monkeypatch.setattr(ar, "_ensure_writer", lambda: None)
    monkeypatch.setattr(ar, "_disabled", False)
    ar.record(company_id="c", tool="delegate_to", ok=True, duration_ms=9, args={"target": "kit", "subtask": "keyword brief"})
    row = q.get_nowait()
    assert row["target_role"] == "kit" and row["detail"] == "keyword brief"
