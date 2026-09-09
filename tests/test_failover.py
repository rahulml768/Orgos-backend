"""Provider-failover detection - Groq malformed tool calls + rate limits must
trigger a fallback to Gemini (regression guard for the 'I'm having trouble' bug)."""
from app.agents.ceo.agent import _is_rate_limit, _is_tool_malformed, _should_failover


def test_detects_tool_use_failed():
    e = Exception("Error code: 400 - {'error': {'code': 'tool_use_failed', ...}}")
    assert _is_tool_malformed(e) is True


def test_detects_failed_to_call_function():
    assert _is_tool_malformed(Exception("Failed to call a function. Please adjust your prompt")) is True


def test_detects_schema_mismatch():
    assert _is_tool_malformed(Exception("parameters did not match schema")) is True


def test_normal_error_not_malformed():
    assert _is_tool_malformed(Exception("connection reset")) is False


def test_rate_limit_detected():
    assert _is_rate_limit(Exception("429 rate_limit_exceeded")) is True


def test_should_failover_covers_both():
    assert _should_failover(Exception("tool_use_failed")) is True
    assert _should_failover(Exception("429 quota")) is True
    assert _should_failover(Exception("some random bug")) is False


def test_depleted_gemini_credits_are_billing():
    from app.agents.ceo.agent import _is_billing_error
    assert _is_billing_error(Exception(
        "Gemini error 429: prepayment credits are depleted RESOURCE_EXHAUSTED"
    )) is True
    assert _should_failover(Exception(
        "Gemini standing aside (prepayment credits depleted / 429 RESOURCE_EXHAUSTED)"
    )) is True
