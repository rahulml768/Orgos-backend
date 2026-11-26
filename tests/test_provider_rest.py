"""A provider that refused for credit is benched, so calls stop waiting on it.

Measured: Cerebras 402 and the 0G router 429 ("credit limit exceeded") on every call, each
call still asking both before Groq - ~10 s lost per step. No network.
"""

from __future__ import annotations

import pytest

from app.agents.ceo.agent import _is_billing_error, _should_failover
from app.core import provider_rest as rest


@pytest.fixture(autouse=True)
def _clean():
    rest.clear()
    yield
    rest.clear()


def test_a_billing_refusal_benches_the_provider_and_the_chain_moves_on():
    rest.note_refusal("zerog", 429, '{"error":{"message":"API key credit limit exceeded"}}')
    assert rest.is_resting("zerog")
    with pytest.raises(RuntimeError) as err:
        rest.refuse_if_resting("zerog")
    assert _is_billing_error(err.value) and _should_failover(err.value)
    rest.note_refusal("cerebras", 402, "Payment required to access this resource")
    assert rest.is_resting("cerebras")


def test_a_plain_rate_limit_or_other_error_does_not_bench():
    rest.note_refusal("cerebras", 429, '{"message":"Too many requests, slow down"}')
    rest.note_refusal("cerebras", 500, "internal error")
    rest.note_refusal("cerebras", 400, "invalid tool schema")
    assert not rest.is_resting("cerebras")
    rest.refuse_if_resting("cerebras")          # does not raise


def test_the_bench_ends(monkeypatch):
    rest.note_refusal("zerog", 402, "payment required")
    now = rest.time.monotonic()
    monkeypatch.setattr(rest.time, "monotonic", lambda: now + rest.REST_BILLING_S + 1)
    assert not rest.is_resting("zerog")
    rest.refuse_if_resting("zerog")


def test_both_clients_check_the_bench_before_calling():
    for path, name in (("app/core/cerebras_client.py", "cerebras"), ("app/core/zerog_client.py", "zerog")):
        src = open(path, encoding="utf-8").read()
        assert src.count(f'refuse_if_resting("{name}")') == 3          # sync, async, stream
        assert src.count(f'note_refusal("{name}"') == 3
