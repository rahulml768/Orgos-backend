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
    monkeypatch.setattr(qw, "_quinn_generate_reply", lambda q, text, plat: f"reply on {plat}")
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
