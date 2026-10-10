import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.core import company_fanout as fan


@pytest.fixture(autouse=True)
def clean_state():
    fan._in_flight.clear()
    fan._last_done.clear()
    yield
    fan._in_flight.clear()
    fan._last_done.clear()


def companies(n):
    return [{"id": f"c{i}"} for i in range(n)]


def test_results_are_summed_and_one_failure_costs_no_one_else():
    def call(c):
        if c["id"] == "c1":
            raise RuntimeError("boom")
        return {"woken": 1, "note": "text is ignored", "flag": True}
    with ThreadPoolExecutor(2) as pool:
        out = fan.run_per_company("job", companies(4), call, budget_seconds=5, pool=pool)
    assert out["woken"] == 3 and out["failed"] == 1 and "note" not in out and "flag" not in out


def test_twenty_companies_finish_in_a_fraction_of_the_walk():
    # Each company takes 0.2s. Walked one by one that is 4s; four at a time, about 1s.
    def call(c):
        time.sleep(0.2)
        return {"done": 1}
    started = time.monotonic()
    with ThreadPoolExecutor(4) as pool:
        out = fan.run_per_company("job", companies(20), call, budget_seconds=10, pool=pool)
    took = time.monotonic() - started
    assert out["done"] == 20 and took < 2.0


def test_the_budget_is_kept_and_the_unfinished_are_not_started_twice():
    release = threading.Event()

    def slow(c):
        release.wait(5)
        return {"done": 1}
    with ThreadPoolExecutor(2) as pool:
        started = time.monotonic()
        out = fan.run_per_company("job", companies(2), slow, budget_seconds=0.3, pool=pool)
        assert time.monotonic() - started < 1.5
        assert out["still_running"] == 2
        # Next tick, while those are still going: neither is started again.
        again = fan.run_per_company("job", companies(2), slow, budget_seconds=0.3, pool=pool)
        assert again["skipped_still_running"] == 2
        release.set()


def test_whoever_waited_longest_goes_first():
    order = []

    def call(c):
        order.append(c["id"])
        return {}
    with ThreadPoolExecutor(1) as pool:
        fan.run_per_company("job", companies(3), call, budget_seconds=5, pool=pool)
        # c0 and c1 ran most recently in a second pass that only had them...
        fan.run_per_company("job", [{"id": "c0"}, {"id": "c1"}], call, budget_seconds=5, pool=pool)
        order.clear()
        fan.run_per_company("job", companies(3), call, budget_seconds=5, pool=pool)
    # ...so c2, which has waited longest, is first this time.
    assert order[0] == "c2"


def test_each_run_gets_its_own_service_object():
    class Service:
        pass
    original = Service()
    make = fan.fresh(original)
    assert isinstance(make(), Service) and make() is not original and make() is not make()


def test_a_workspace_that_used_its_searches_is_paused_and_no_one_else_is(monkeypatch):
    from app.core import tavily_client as tv
    from app.core.token_context import clear_agent_ctx, set_agent_ctx
    monkeypatch.setattr(tv, "DAILY_SEARCHES_PER_COMPANY", 2)
    monkeypatch.setattr(tv, "TAVILY_API_KEY", "k")
    tv._spent.clear()
    calls = []

    class Resp:
        status_code = 200
        def json(self):
            return {"results": [{"title": "t", "url": "u", "content": "c", "score": 0.9}]}
    monkeypatch.setattr(tv, "_tavily_post", lambda payload: calls.append(payload["query"]) or Resp())
    monkeypatch.setattr(tv, "_cache_get", lambda key: None)
    monkeypatch.setattr(tv, "_cache_put", lambda key, value: None)
    try:
        set_agent_ctx("busy")
        assert tv.web_search("a") and tv.web_search("b")
        assert tv.web_search("c") == [] and "paused for this workspace" in tv.unavailable_reason()
        set_agent_ctx("other")
        assert tv.web_search("d") and tv.unavailable_reason() == ""
    finally:
        clear_agent_ctx()
        tv._spent.clear()
    assert calls == ["a", "b", "d"]


def test_each_company_job_runs_as_that_company():
    from app.core.token_context import get_agent_ctx
    seen = []
    with ThreadPoolExecutor(2) as pool:
        fan.run_per_company("job", companies(3), lambda c: seen.append((c["id"], get_agent_ctx().company_id)) or {},
                            budget_seconds=5, pool=pool)
    assert sorted(seen) == [("c0", "c0"), ("c1", "c1"), ("c2", "c2")]
