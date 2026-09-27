"""Quinn's worker is not a Twitter daemon. Every loop takes the slot's platform."""


def test_scheduled_post_queues_every_platform_the_same_way(monkeypatch):
    from app.workers import quinn_worker as qw

    called: list[tuple] = []

    class FakeQuinn:
        def _execute_extra(self, name, args):
            called.append((name, dict(args)))
            return {"success": True}, {}

    monkeypatch.setattr(qw, "_build_quinn", lambda cid: FakeQuinn())
    monkeypatch.setattr(qw, "_quinn_get_trending_topic", lambda q: "topic")
    monkeypatch.setattr(qw, "_quinn_generate_tweet", lambda q, t, p: f"copy for {p}")
    monkeypatch.setattr(qw, "log_worker_action", lambda *a, **k: None)

    for plat in ("linkedin", "instagram", "facebook", "twitter"):
        called.clear()
        qw._run_scheduled_post("co-1", plat, True)
        assert called, plat
        assert called[0][0] == "schedule_social_post"
        assert called[0][1]["platform"] == plat


def test_monitor_reply_uses_the_target_platform(monkeypatch):
    from app.workers import quinn_worker as qw

    called: list[dict] = []

    class FakeQuinn:
        def _execute_extra(self, name, args):
            called.append(dict(args))
            return {"success": True}, {}

    monkeypatch.setattr(qw, "_build_quinn", lambda cid: FakeQuinn())
    monkeypatch.setattr(qw, "log_worker_action", lambda *a, **k: None)

    qw._run_monitor_reply(
        "co-1",
        {"id": "t1", "platform": "linkedin", "handle": "acme"},
        {"id": "p1", "text": "we launched"},
    )
    assert called[0]["platform"] == "linkedin"


def test_watch_pass_reads_linkedin_not_only_twitter(monkeypatch):
    from app.services.social.watch_pass import WatchPass

    wp = WatchPass()
    monkeypatch.setattr(
        WatchPass, "_fetch",
        lambda self, cid, plat, t: [{"id": "li-1", "text": "hi"}] if plat == "linkedin" else [],
    )
    marked = []
    monkeypatch.setattr(WatchPass, "_mark", lambda self, tid, newest: marked.append((tid, newest)))
    items = wp._fresh({
        "id": "t1", "company_id": "co-1", "platform": "linkedin", "handle": "acme",
    })
    assert items[0]["id"] == "li-1"
    assert marked == []
    wp._mark("t1", items[0]["id"])
    assert marked == [("t1", "li-1")]


def test_scheduling_failure_is_never_logged_as_a_saved_draft(monkeypatch):
    from types import SimpleNamespace
    from app.workers import quinn_worker as qw
    quinn = SimpleNamespace(_execute_extra=lambda *a: (
        {"success": False, "error": "Instagram requires an image"}, {}))
    monkeypatch.setattr(qw, "_build_quinn", lambda cid: quinn)
    monkeypatch.setattr(qw, "_quinn_get_trending_topic", lambda q: "A product demonstration")
    monkeypatch.setattr(qw, "_quinn_generate_tweet", lambda *a: "Save this checklist")
    logs = []
    monkeypatch.setattr(qw, "log_worker_action", lambda *a, **kw: logs.append((a, kw)))
    qw._run_scheduled_post("company", "instagram", True)
    assert logs[-1][0][5] == "failed"
    assert "requires an image" in logs[-1][1]["error_msg"]


def test_worker_logs_the_actual_gated_reply_not_an_unused_first_draft(monkeypatch):
    from types import SimpleNamespace
    from app.workers import quinn_worker as qw
    calls = []
    def reply(name, args):
        calls.append((name, args))
        return {"success": True, "reply": "We'll confirm that supported workflow."}, {}
    monkeypatch.setattr(qw, "_build_quinn", lambda cid: SimpleNamespace(_execute_extra=reply))
    logs = []
    monkeypatch.setattr(qw, "log_worker_action", lambda *a, **kw: logs.append(a))
    qw._run_monitor_reply("company", {"id": "t", "platform": "linkedin", "handle": "buyer"},
                          {"id": "p", "text": "Does it support our workflow?"})
    assert len(calls) == 1
    assert logs[-1][4] == "We'll confirm that supported workflow."
    assert logs[-1][5] == "draft"


def test_missing_product_topic_skips_generation(monkeypatch):
    from types import SimpleNamespace
    import pytest
    from app.workers import quinn_worker as qw
    quinn = SimpleNamespace(_llm_json_ctx=lambda *a: {})
    monkeypatch.setattr(qw, "_build_quinn", lambda cid: quinn)
    monkeypatch.setattr(qw, "_quinn_generate_tweet", lambda *a: pytest.fail("No product topic"))
    logs = []
    monkeypatch.setattr(qw, "log_worker_action", lambda *a, **kw: logs.append((a, kw)))
    qw._run_scheduled_post("company", "linkedin", True)
    assert "No grounded product topic" in logs[-1][1]["error_msg"]


def test_background_post_uses_channel_strategy():
    from types import SimpleNamespace
    from app.workers import quinn_worker as qw
    prompts = []
    def llm(prompt):
        prompts.append(prompt)
        return {"post_copy": "Save this product workflow checklist."}
    assert qw._quinn_generate_tweet(SimpleNamespace(_llm_json_ctx=llm), "Workflow", "instagram")
    assert "picture/carousel" in prompts[0]
    assert "evidenced problem" in prompts[0]
