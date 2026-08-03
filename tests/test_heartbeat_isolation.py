"""One broken job must not silence the heartbeat.

Every tick runs seven independent features. They used to share one import block and one
try, which meant a dependency missing on a new machine - an RSS parser was enough - took
down the briefing, the guardian, monitoring and hiring with it. The symptom of that is
nothing happening, which is the failure nobody files a bug about.

Written with asyncio.run rather than pytest-asyncio: nothing else in this suite is async,
and a test file is a poor reason to add a plugin to everyone's install.
"""

import asyncio

import pytest

from app import main


class _Stub:
    """Answers to whatever method the heartbeat asks for.

    What is being tested is which jobs got a turn, not what their methods are called -
    naming them here would make the test fail the day a service renames one, for a
    reason that has nothing to do with isolation.
    """

    def __init__(self, *, raises=False, result=None):
        self.raises = raises
        self.result = result
        self.calls = 0

    def __getattr__(self, _name):
        def call(*_args):
            self.calls += 1
            if self.raises:
                raise RuntimeError("this job is broken")
            return self.result
        return call


def _stop_after_one_tick():
    async def sleep(_seconds):
        raise asyncio.CancelledError()
    return sleep


# ── _step: the failure of one job ────────────────────────────────────────────

def test_a_job_that_raises_returns_nothing_instead_of_propagating():
    stub = _Stub(raises=True)
    assert asyncio.run(main._step("broken", stub, "run")) is None
    assert stub.calls == 1


def test_a_disabled_job_is_simply_not_run():
    """A feature that could not be built is off, not a crash at every tick."""
    assert asyncio.run(main._step("missing", None, "run")) is None


def test_shutdown_is_not_swallowed_as_a_job_failure():
    """Cancellation is the process stopping - swallowing it would hang shutdown."""
    class Cancels:
        def run(self):
            raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main._step("cancelling", Cancels(), "run"))


def test_a_working_job_returns_its_result():
    assert asyncio.run(main._step("fine", _Stub(result={"posted": 2}), "run")) == {"posted": 2}


# ── _service: the feature that cannot be built ───────────────────────────────

def test_an_unbuildable_service_is_none_rather_than_an_exception():
    assert main._service("nonsense", "app.services.does_not_exist", "Nope") is None


def test_a_real_service_is_built():
    assert main._service("hiring", "app.services.hiring_tick_service", "HiringTick")


# ── The tick as a whole ──────────────────────────────────────────────────────

def test_a_broken_job_does_not_skip_the_jobs_after_it(monkeypatch):
    """The whole point: the guardian failing must not cost hiring its turn."""
    built = {}

    def fake_service(label, module, cls):
        built[label] = _Stub(raises=(label == "campaign guardian"), result={})
        return built[label]

    monkeypatch.setattr(main, "_service", fake_service)
    monkeypatch.setattr(main.asyncio, "sleep", _stop_after_one_tick())

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main._heartbeat_loop())

    assert built["campaign guardian"].calls == 1        # it ran, and it failed
    assert built["org monitoring"].calls == 1           # and everything downstream
    assert built["hiring"].calls == 1                   # still got its turn
    assert built["conversation recall"].calls == 1


def test_every_job_being_unbuildable_still_leaves_a_running_heartbeat(monkeypatch):
    """A machine missing every optional dependency should tick, not die on import."""
    monkeypatch.setattr(main, "_service", lambda *a: None)
    monkeypatch.setattr(main.asyncio, "sleep", _stop_after_one_tick())

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main._heartbeat_loop())
