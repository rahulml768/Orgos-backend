"""Pure-logic tests for Alex's safety/quality machinery + small calculators."""
from app.agents.ceo.agent import CeoAgent
from app.repositories.okr_repository import _progress
from app.core.tavily_client import format_results


# ── grounding facts (anti-hallucination ground truth) ──

def test_grounding_empty_actions():
    assert CeoAgent._grounding_facts([]) is None


def test_grounding_skips_readonly():
    actions = [{"type": "memory_searched", "query": "x"}, {"type": "okrs_fetched"}]
    assert CeoAgent._grounding_facts(actions) is None


def test_grounding_lists_real_actions():
    actions = [{"type": "task_created", "title": "Ship deck"}]
    out = CeoAgent._grounding_facts(actions)
    assert out and "Tasks created" in out and "Ship deck" in out


def test_grounding_flags_unverified():
    actions = [{"type": "task_created", "title": "Ghost", "verified": False}]
    out = CeoAgent._grounding_facts(actions)
    assert "UNCONFIRMED" in out
    assert "could NOT be verified" in out


# ── anomaly detection (ungrounded figures) ──

def test_anomaly_flags_ungrounded_figure(ceo):
    flags = ceo._detect_anomalies("We hit $250,000 in revenue.", [])
    assert "ungrounded_figures" in flags


def test_anomaly_ok_when_grounded(ceo):
    # Grounded means the figure is in what a tool returned this turn - a tool merely having
    # run proves nothing (that gate let an invented keyword table through).
    ceo._turn_evidence = ['{"revenue": 250000, "currency": "USD"}']
    flags = ceo._detect_anomalies("We hit $250,000 in revenue.", [{"type": "okrs_fetched"}])
    assert "ungrounded_figures" not in flags


def test_anomaly_flags_a_figure_no_tool_returned(ceo):
    ceo._turn_evidence = ['{"revenue": 90000}']
    flags = ceo._detect_anomalies("Revenue is $250,000, up 40% on $180,000.", [{"type": "okrs_fetched"}])
    assert "ungrounded_figures" in flags


def test_anomaly_no_figure_no_flag(ceo):
    flags = ceo._detect_anomalies("Things are going well this quarter.", [])
    assert "ungrounded_figures" not in flags


# ── reply grounding (what gets saved to memory) ──

def test_reply_too_short_not_grounded(ceo):
    assert ceo._reply_is_grounded("ok", []) is False


def test_reply_uncertain_not_grounded(ceo):
    reply = "I'm not sure about this but it might be around some number maybe."
    assert ceo._reply_is_grounded(reply, []) is False


def test_reply_all_errors_not_grounded(ceo):
    reply = "Here is a confident answer that is definitely long enough to pass the length check."
    assert ceo._reply_is_grounded(reply, [{"type": "error"}]) is False


# ── self-verification routing ──

def test_verify_unverifiable_type_returns_none(ceo):
    assert ceo._verify_action({"type": "memory_searched"}) is None


# ── OKR progress math ──

def test_progress_half():
    assert _progress({"target_value": 50, "current_value": 25}) == 50


def test_progress_full_capped():
    assert _progress({"target_value": 50, "current_value": 80}) == 100


def test_progress_no_target():
    assert _progress({"current_value": 25}) == 0


def test_progress_zero_target():
    assert _progress({"target_value": 0, "current_value": 5}) == 0


# ── tavily result formatting ──

def test_format_empty_results():
    assert "No relevant results" in format_results([])


def test_format_results_shows_title_and_source():
    out = format_results([{"title": "SEO update", "url": "https://x.com", "content": "body", "score": 0.9}])
    assert "SEO update" in out and "https://x.com" in out
