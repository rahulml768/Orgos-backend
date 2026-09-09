"""Close-the-loop: shelf diagnoses must start a cure, not ask permission."""

from __future__ import annotations

from app.services.company.proactive_service import (
    MAX_DELEGATIONS_PER_RUN, SAFE_TOOLS, _EXECUTION_PROMPT, _REVIEW_PROMPT,
    _shelf_type_actionable, ProactiveService,
)


def test_prompt_requires_closing_shelf_loops():
    assert "CLOSE THE LOOP" in _REVIEW_PROMPT
    assert "write_deliverable a short fix" in _REVIEW_PROMPT
    assert "delegate_to_specialist" in _REVIEW_PROMPT
    assert "want me to queue them?" not in _REVIEW_PROMPT
    assert "Asking 'want me to queue the SEO fixes?'" in _REVIEW_PROMPT


def test_seo_and_ads_report_types_are_actionable():
    assert _shelf_type_actionable("seo_audit")
    assert _shelf_type_actionable("google_ads")
    assert _shelf_type_actionable("site_audit")
    assert not _shelf_type_actionable("memo")
    assert not _shelf_type_actionable("agenda")


def test_close_loop_tools_remain_in_safe_set():
    assert "delegate_to_specialist" in SAFE_TOOLS
    assert "write_deliverable" in SAFE_TOOLS
    assert "find_deliverable" in SAFE_TOOLS
    assert 0 < MAX_DELEGATIONS_PER_RUN <= 3


def test_closed_shelf_loop_detects_real_side_effects():
    svc = ProactiveService.__new__(ProactiveService)
    assert svc._closed_shelf_loop([{"type": "deliverable_created"}]) is True
    assert svc._closed_shelf_loop([{"type": "department_delegated"}]) is True
    assert svc._closed_shelf_loop([{"type": "memory_searched"}]) is False


def test_ensure_shelf_follow_through_skips_when_already_closed():
    svc = ProactiveService.__new__(ProactiveService)
    svc._actionable_shelf = lambda *_a, **_k: [  # type: ignore
        {"title": "SEO audit", "report_type": "seo", "report_id": "r1"}
    ]
    called = {"n": 0}

    def _review(*_a, **_k):
        called["n"] += 1
        return "should not run", []

    svc._review = _review  # type: ignore
    dig, acts = svc._ensure_shelf_follow_through(
        {"id": "cid"},
        "*What I did*\n- started",
        [{"type": "deliverable_created"}],
    )
    assert called["n"] == 0
    assert "started" in dig
    assert acts[0]["type"] == "deliverable_created"


def test_ensure_shelf_follow_through_runs_when_open():
    svc = ProactiveService.__new__(ProactiveService)
    svc._actionable_shelf = lambda *_a, **_k: [  # type: ignore
        {"title": "SEO audit", "report_type": "seo_audit", "report_id": "r1"}
    ]
    svc._review = lambda *a, **k: (  # type: ignore
        "*What I did*\n- Wrote fix plan and delegated Reese",
        [{"type": "deliverable_created"}, {"type": "department_delegated"}],
    )
    dig, acts = svc._ensure_shelf_follow_through(
        {"id": "cid"},
        "NOTHING_TO_REPORT",
        [{"type": "memory_searched"}],
    )
    assert "fix plan" in dig.lower()
    assert any(a.get("type") == "deliverable_created" for a in acts)


def test_execution_pass_skips_when_the_main_review_already_acted():
    svc = ProactiveService.__new__(ProactiveService)
    called = {"n": 0}

    def _review(*_a, **_k):
        called["n"] += 1
        return "should not run", []

    svc._review = _review  # type: ignore
    digest, actions = svc._ensure_one_safe_execution(
        {"id": "cid"},
        "*What I did*\n- Created a brief",
        [{"type": "deliverable_created", "title": "Brief"}],
    )

    assert called["n"] == 0
    assert "Created a brief" in digest
    assert actions[0]["type"] == "deliverable_created"


def test_executed_action_gets_a_receipt_when_model_returns_no_digest():
    svc = ProactiveService.__new__(ProactiveService)
    svc._review = lambda *_a, **_k: (_ for _ in ()).throw(  # type: ignore
        AssertionError("must not run a second pass")
    )
    digest, _ = svc._ensure_one_safe_execution(
        {"id": "cid"},
        "NOTHING_TO_REPORT",
        [{"type": "deliverable_created", "title": "Customer call prep"}],
    )

    assert "Customer call prep" in digest
    assert "saved it in Documents" in digest
    assert "NOTHING_TO_REPORT" not in digest


def test_failed_material_attempt_is_not_retried_in_another_model_pass():
    svc = ProactiveService.__new__(ProactiveService)
    called = {"n": 0}

    def _review(*_a, **_k):
        called["n"] += 1
        return "should not run", []

    svc._review = _review  # type: ignore
    original = "*What needs you*\n- The draft could not be grounded"
    digest, actions = svc._ensure_one_safe_execution(
        {"id": "cid"},
        original,
        [{"type": "error", "tool": "write_deliverable", "message": "write failed"}],
    )

    assert called["n"] == 0
    assert digest == original
    assert actions[0]["tool"] == "write_deliverable"


def test_execution_pass_retries_a_read_only_review_and_uses_real_action():
    svc = ProactiveService.__new__(ProactiveService)
    seen = {}

    def _review(company, prompt, *, max_iterations):
        seen.update(company=company, prompt=prompt, max_iterations=max_iterations)
        return (
            "*What I did*\n- Wrote the prep brief",
            [{"type": "deliverable_created", "title": "Meeting prep"}],
        )

    svc._review = _review  # type: ignore
    digest, actions = svc._ensure_one_safe_execution(
        {"id": "cid"},
        "*Since yesterday*\n- One meeting needs prep",
        [{"type": "tasks_fetched"}],
    )

    assert seen["prompt"] == _EXECUTION_PROMPT
    assert seen["max_iterations"] == 7
    assert "Wrote the prep brief" in digest
    assert [a["type"] for a in actions] == ["tasks_fetched", "deliverable_created"]


def test_execution_pass_allows_an_honest_noop():
    svc = ProactiveService.__new__(ProactiveService)
    svc._review = lambda *_a, **_k: (  # type: ignore
        "NOTHING_TO_EXECUTE", [{"type": "tasks_fetched"}]
    )
    original = "*Since yesterday*\n- Nothing material changed"
    digest, actions = svc._ensure_one_safe_execution(
        {"id": "cid"}, original, [{"type": "memory_searched"}]
    )

    assert digest == original
    assert len(actions) == 2


def test_execution_prompt_forbids_quota_filling_and_approval_busywork():
    assert "exactly ONE" in _EXECUTION_PROMPT
    assert "NOTHING_TO_EXECUTE" in _EXECUTION_PROMPT
    assert "approval count by itself is NOT work" in _EXECUTION_PROMPT
