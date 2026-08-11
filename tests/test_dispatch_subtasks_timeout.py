"""Marketing director parallel dispatch must not hang the chat on a slow specialist."""

from __future__ import annotations

import threading
import time

from app.agents.marketing.director import MarketingDirector


def test_dispatch_continues_when_one_specialist_hangs():
    """Blake hanging forever used to leave the founder stuck on Alex's 'On it' lead-in.

    Wave-1 must return after the specialist wall clock even if a worker never finishes,
    and must still keep whatever finished (Jordan).
    """
    d = MarketingDirector.__new__(MarketingDirector)
    d.ROLE = "marketing_director"
    release = threading.Event()

    def fake_delegate(args, local):
        role = (args.get("target") or "").lower()
        if "writer" in role or "blake" in role:
            release.wait(timeout=30)  # held until test ends; longer than patched wait
            local.append({"to": "content_writer", "output": "late"})
            return {"ok": True}, {"type": "delegated"}
        local.append({
            "to": "creative_designer",
            "output": "image ready",
            "assets": [{"id": "asset-1"}],
            "actions": [],
            "delegations": [],
            "artifacts": [],
            "presentations": [],
        })
        return {"ok": True}, {"type": "delegated"}

    d._delegate = fake_delegate  # type: ignore[method-assign]

    from concurrent.futures import wait as real_wait

    calls = {"n": 0}

    def wait_short(fs, timeout=None):
        calls["n"] += 1
        # Force a 0.4s wall so the hung writer lands in not_done.
        return real_wait(fs, timeout=0.4)

    import concurrent.futures as cf
    original_wait = cf.wait
    cf.wait = wait_short
    t0 = time.monotonic()
    try:
        out: list = []
        ran = d._dispatch_subtasks(
            [
                {"role": "content_writer", "task": "write caption", "depends_on": None},
                {"role": "creative_designer", "task": "make image", "depends_on": None},
            ],
            out,
        )
    finally:
        cf.wait = original_wait
        release.set()

    assert time.monotonic() - t0 < 3.0
    roles = {r.get("to") for r in ran}
    assert "creative_designer" in roles
    assert any(r.get("timed_out") for r in ran if r.get("to") == "content_writer")
    assert calls["n"] >= 1
