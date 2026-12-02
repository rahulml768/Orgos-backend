"""Routines: the schedule, the one start approval, the standing approval a run carries, and the workers."""
import asyncio
import threading
from datetime import datetime, time, timezone

import pytest

from app.core import standing_approval as sa
from app.services.routines import assistant, release as releasing, report
from app.services.routines.cadence import Cadence, CadenceError, parse_time
from app.services.routines.executor import RoutineExecutor, RunOutcome
from app.services.routines.repository import RoutineLimitReached
from app.services.routines.service import RoutineError, RoutineService
from app.services.routines.worker import RoutineWorker

UTC = timezone.utc


def _at(*args):
    return datetime(*args, tzinfo=UTC)


# ── cadence ──────────────────────────────────────────────────────────────────

def test_daily_runs_later_today_or_tomorrow():
    cad = Cadence.build("daily", "09:00", "Asia/Kolkata")
    assert cad.next_after(_at(2026, 12, 2, 2, 0)) == _at(2026, 12, 2, 3, 30)     # 09:00 IST
    assert cad.next_after(_at(2026, 12, 2, 3, 30)) == _at(2026, 12, 3, 3, 30)    # strictly after


def test_weekly_lands_on_its_weekday():
    cad = Cadence.build("weekly", "9:30 pm", "UTC", weekday="monday")
    nxt = cad.next_after(_at(2026, 12, 2, 12, 0))                                 # a Wednesday
    assert nxt == _at(2026, 12, 7, 21, 30) and nxt.weekday() == 0


def test_monthly_uses_its_day_every_month():
    cad = Cadence.build("monthly", "08:00", "UTC", month_day=28)
    assert cad.next_after(_at(2027, 2, 28, 9, 0)) == _at(2027, 3, 28, 8, 0)


def test_a_time_skipped_by_dst_still_runs():
    cad = Cadence.build("daily", "02:30", "America/New_York")
    nxt = cad.next_after(_at(2027, 3, 14, 5, 0))                                  # spring-forward day
    assert nxt.date().isoformat() == "2027-03-14"


@pytest.mark.parametrize("kind,kw", [("hourly", {}), ("weekly", {}), ("monthly", {"month_day": 31})])
def test_bad_schedules_are_refused(kind, kw):
    with pytest.raises(CadenceError):
        Cadence.build(kind, "09:00", "UTC", **kw)


def test_times_and_zones_are_validated():
    assert parse_time("9") == time(9, 0) and parse_time("9:30 pm") == time(21, 30)
    with pytest.raises(CadenceError):
        parse_time("soon")
    with pytest.raises(CadenceError):
        Cadence.build("daily", "09:00", "Mars/Base")


def test_schedule_reads_plainly():
    assert Cadence.build("weekly", "09:00", "UTC", weekday=0).describe() == "Every Monday at 09:00 (UTC)"


# ── service ──────────────────────────────────────────────────────────────────

class FakeRepo:
    def __init__(self):
        self.rows, self.runs, self.finished, self.cap = {}, [], [], 10

    def create(self, **kw):
        live = [r for r in self.rows.values() if r["status"] in ("pending", "active", "paused")]
        if len(live) >= kw["max_active"]:
            raise RoutineLimitReached()
        rid = f"r{len(self.rows) + 1}"
        row = {"id": rid, "company_id": kw["company_id"], "title": kw["title"], "brief": kw["brief"],
               "team": kw["team"], "cadence": kw["cadence"], "weekday": kw["weekday"],
               "month_day": kw["month_day"], "run_at": kw["run_at"], "timezone": kw["timezone"],
               "status": kw["status"], "next_run_at": kw["next_run_at"].isoformat()}
        self.rows[rid] = row
        return dict(row)

    def list_for_company(self, company_id, live_only=True):
        return [dict(r) for r in self.rows.values() if r["company_id"] == company_id
                and (not live_only or r["status"] != "cancelled")]

    def get(self, company_id, rid):
        row = self.rows.get(rid)
        return dict(row) if row and row["company_id"] == company_id else None

    def find_live_by_title(self, company_id, title):
        return next((dict(r) for r in self.rows.values() if r["company_id"] == company_id
                     and r["status"] in ("pending", "active", "paused")
                     and r["title"].lower() == title.lower()), None)

    def update(self, company_id, rid, fields):
        self.rows[rid].update(fields)
        return dict(self.rows[rid])

    def status_of(self, rid):
        return self.rows[rid]["status"]

    def runs_for(self, company_id, rid, limit=10):
        return [r for r in self.runs if r["routine_id"] == rid][-limit:]

    def latest_runs(self, company_id):
        return {r["routine_id"]: r for r in self.runs}


NOW = _at(2026, 12, 2, 12, 0)


def _service(repo=None, asked=None):
    svc = RoutineService(repo or FakeRepo(), clock=lambda: NOW)
    svc._ask_to_start = lambda company_id, row, cad: (asked.append(row["id"]) if asked is not None else None) or "appr-1"
    return svc


def _create(svc, **kw):
    args = dict(title="Weekly post", brief="One LinkedIn post on what shipped", cadence="weekly",
                run_at="09:00", tz="UTC", weekday="monday")
    args.update(kw)
    return svc.create("co-1", **args)


def test_a_new_routine_waits_for_its_one_approval():
    asked = []
    routine = _create(_service(asked=asked))
    assert routine["status"] == "pending" and routine["approval_id"] == "appr-1"
    assert asked == [routine["id"]]


def test_someone_who_may_approve_starts_it_by_creating_it():
    asked = []
    routine = _create(_service(asked=asked), approved=True)
    assert routine["status"] == "active" and asked == []


def test_approving_starts_it_from_now_and_only_once():
    repo = FakeRepo()
    svc = _service(repo)
    routine = _create(svc)
    started = svc.activate("co-1", routine["id"])
    assert started["status"] == "routine_started"
    assert repo.rows[routine["id"]]["status"] == "active"
    assert repo.rows[routine["id"]]["next_run_at"] == _at(2026, 12, 7, 9, 0).isoformat()
    with pytest.raises(RoutineError):
        svc.activate("co-1", routine["id"])


def test_turning_the_start_down_cancels_it():
    repo = FakeRepo()
    svc = _service(repo)
    routine = _create(svc)
    svc.decline("co-1", routine["id"])
    assert repo.rows[routine["id"]]["status"] == "cancelled"


def test_same_title_is_returned_not_doubled():
    svc = _service()
    first = _create(svc)
    again = _create(svc, title="weekly POST")
    assert again["duplicate"] and again["id"] == first["id"]


def test_the_cap_is_said_plainly():
    svc = _service()
    from app.services.routines import settings
    for i in range(settings.MAX_ACTIVE):
        _create(svc, title=f"Routine {i}")
    with pytest.raises(RoutineError, match="cancel one first"):
        _create(svc, title="One more")


def test_pause_resume_cancel_follow_the_status_rules():
    repo = FakeRepo()
    svc = _service(repo)
    rid = _create(svc, approved=True)["id"]
    assert svc.pause("co-1", rid)["status"] == "paused"
    with pytest.raises(RoutineError):
        svc.pause("co-1", rid)
    assert svc.resume("co-1", rid)["status"] == "active"
    assert repo.rows[rid]["lease_token"] is None
    assert svc.cancel("co-1", rid)["status"] == "cancelled"
    with pytest.raises(RoutineError):
        svc.resume("co-1", rid)


def test_another_company_cannot_touch_it():
    svc = _service()
    rid = _create(svc, approved=True)["id"]
    with pytest.raises(RoutineError, match="No such routine"):
        svc.pause("co-2", rid)


# ── the standing approval ────────────────────────────────────────────────────

def test_outside_a_run_nothing_is_stamped():
    payload, goes = sa.stamp("co-1", "social_post", {"post_copy": "hi"})
    assert payload == {"post_copy": "hi"} and goes is False


def test_inside_a_run_its_items_are_stamped_to_go_out():
    with sa.held(sa.Standing("co-1", "run-1", "Weekly post")):
        payload, goes = sa.stamp("co-1", "social_post", {"post_copy": "hi"})
    assert goes and payload["routine_run"] == "run-1" and payload["routine_auto"] is True


def test_spending_and_new_routines_still_wait_for_the_founder():
    with sa.held(sa.Standing("co-1", "run-1", "t")):
        _, ads = sa.stamp("co-1", "ads_budget_change", {"budget": 50})
        _, paid = sa.stamp("co-1", "social_post", {"post_copy": "hi", "budget": "1,000"})
        _, start = sa.stamp("co-1", "routine_start", {"routine_id": "r9"})
    assert not ads and not paid and not start


def test_another_companys_items_are_never_stamped():
    with sa.held(sa.Standing("co-1", "run-1", "t")):
        payload, goes = sa.stamp("co-2", "social_post", {"post_copy": "hi"})
    assert not goes and "routine_run" not in payload


def test_a_finished_run_stamps_nothing_even_from_a_reused_thread():
    standing = sa.Standing("co-1", "run-1", "t")
    with sa.held(standing):
        pass
    sa.adopt(standing)                                       # a stale copy a pool thread kept
    assert sa.current("co-1") is None


def test_an_agent_on_another_thread_carries_the_run():
    seen = {}
    with sa.held(sa.Standing("co-1", "run-1", "t")) as standing:
        def teammate():
            seen["before"] = sa.current("co-1")               # new threads start empty
            sa.adopt(standing)                                # what BaseAgent.run does
            seen["after"] = sa.current("co-1")
        t = threading.Thread(target=teammate)
        t.start()
        t.join()
    assert seen["before"] is None and seen["after"].run_id == "run-1"


def test_request_approval_stamps_and_skips_the_cards(monkeypatch):
    from app.services.workflow.approval_service import ApprovalService
    created, cards = [], []

    class Repo:
        def create(self, company_id, title, type_, payload, **kw):
            created.append(payload)
            return {"id": "a1", "payload": payload}

        def get_by_id(self, aid, cid):
            return {"id": aid, "payload": created[-1]}

        def update_routing(self, *a, **k):
            return {}

    svc = ApprovalService.__new__(ApprovalService)
    svc._approvals = Repo()
    svc._authorities = type("A", (), {"get_department_head": lambda *a: None})()
    svc._companies = type("C", (), {"find_one": lambda *a, **k: {"owner_id": "u1"}})()
    monkeypatch.setattr("app.services.company.activity_log.record", lambda *a, **k: None)
    monkeypatch.setattr("app.services.company.audit_service.AuditService.log", lambda *a, **k: None)
    monkeypatch.setattr("app.services.social.slack_service.post_approval_card", lambda *a, **k: cards.append(1))
    monkeypatch.setattr("app.services.social.slack_service.notify", lambda *a, **k: cards.append(1))
    monkeypatch.setattr("app.services.social.whatsapp_service.post_approval_card", lambda *a, **k: cards.append(1))
    with sa.held(sa.Standing("co-1", "run-1", "t")):
        svc.request_approval("co-1", "Post", "social_post", {"platform": "linkedin", "post_copy": "A real post."})
    assert created[-1]["routine_run"] == "run-1" and cards == []
    svc.request_approval("co-1", "Post", "social_post", {"platform": "linkedin", "post_copy": "A real post."})
    assert "routine_run" not in created[-1] and cards                # outside a run the founder is asked


# ── release ──────────────────────────────────────────────────────────────────

def test_release_sends_the_runs_items_and_holds_money(monkeypatch):
    rows = [{"id": "a1", "title": "Post", "type": "social_post", "approval_stage": "department_authority",
             "payload": {"routine_auto": True}},
            {"id": "a2", "title": "Raise budget", "type": "ads_budget_change", "payload": {"routine_auto": False}}]
    reviewed, routed = [], []
    monkeypatch.setattr(releasing, "raised_by", lambda cid, rid: rows)

    class Repo:
        def update_routing(self, aid, cid, fields):
            routed.append((aid, fields))

    class Service:
        def review_approval(self, aid, cid, status, feedback, *, decided_by=None):
            reviewed.append((aid, status, decided_by))
            return {"execution_result": {"status": "published"}}

    monkeypatch.setattr("app.repositories.approval_repository.ApprovalRepository", Repo)
    monkeypatch.setattr("app.services.workflow.approval_service.ApprovalService", Service)
    went, held = releasing.release("co-1", "run-1", "Weekly post")
    assert reviewed == [("a1", "approved", "Routine: Weekly post")]
    assert routed == [("a1", {"approval_stage": "ceo"})]
    assert went[0]["outcome"] == "published" and [h["id"] for h in held] == ["a2"]


# ── executor ─────────────────────────────────────────────────────────────────

def _executor(monkeypatch, raised, released):
    ex = RoutineExecutor()
    ex._ask_alex = lambda routine, company, previous, standing: (
        '{"status": "done", "summary": "Post written."}',
        [{"type": "department_delegated", "agent": "Jordan", "deliverable": "The post text " * 20}])
    monkeypatch.setattr(releasing, "raised_by", lambda cid, rid: raised)
    monkeypatch.setattr(releasing, "release", lambda cid, rid, title: released.append(rid) or
                        ([{"id": "a1", "title": "Post", "outcome": "published"}], []))
    monkeypatch.setattr("app.services.company.initiative_runner.what_was_delivered",
                        lambda *a, **k: {"delivered": "the_work", "missing": []})
    monkeypatch.setattr("app.services.company.initiative_runner.InitiativeRunner._made_since",
                        staticmethod(lambda cid, since: []))
    return ex


ROUTINE = {"id": "r1", "company_id": "co-1", "title": "Weekly post", "brief": "One post"}


def test_a_run_that_did_the_work_sends_it(monkeypatch):
    released = []
    ex = _executor(monkeypatch, [{"id": "a1", "title": "Post", "type": "social_post"}], released)
    out = ex.run(ROUTINE, {"id": "co-1"}, run_id="run-1")
    assert out.status == "done" and released == ["run-1"] and out.went_out[0]["outcome"] == "published"


def test_a_routine_stopped_mid_run_sends_nothing(monkeypatch):
    released = []
    ex = _executor(monkeypatch, [{"id": "a1", "title": "Post", "type": "social_post"}], released)
    out = ex.run(ROUTINE, {"id": "co-1"}, run_id="run-1", still_on=lambda: False)
    assert released == [] and out.went_out == [] and out.held[0]["id"] == "a1"


def test_the_scope_is_off_once_the_run_returns(monkeypatch):
    ex = _executor(monkeypatch, [], [])
    ex.run(ROUTINE, {"id": "co-1"}, run_id="run-1")
    assert sa.current("co-1") is None


# ── worker ───────────────────────────────────────────────────────────────────

class QueueRepo(FakeRepo):
    def __init__(self, routine):
        super().__init__()
        self.rows[routine["id"]] = routine
        self.claimable, self.started, self.recorded = [routine], set(), []

    def claim_due(self, lease):
        return dict(self.claimable.pop()) if self.claimable else None

    def start_run(self, routine, scheduled_for, worker):
        key = (routine["id"], scheduled_for)
        if key in self.started:
            return None
        self.started.add(key)
        return {"id": f"run-{len(self.started)}"}

    def finish_run(self, run_id, **kw):
        self.recorded.append((run_id, kw))

    def extend_lease(self, *a):
        return True

    def finish(self, rid, token, next_run, ok, error=""):
        self.finished.append((rid, token, next_run, ok, error))
        return True


def _due():
    return {"id": "r1", "company_id": "co-1", "title": "Weekly post", "brief": "One post",
            "cadence": "weekly", "weekday": 0, "month_day": None, "run_at": "09:00:00",
            "timezone": "UTC", "status": "active", "next_run_at": "2026-11-30T09:00:00+00:00",
            "lease_token": "tok-1"}


class Executor:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    def run(self, routine, company, *, run_id, previous=None, still_on=lambda: True):
        self.calls.append((run_id, still_on()))
        if self.fail:
            raise RuntimeError("model down")
        return RunOutcome("done", summary="Post written.", went_out=[{"id": "a1", "title": "Post"}])


def _worker(repo, executor, told):
    return RoutineWorker("w1", repo=repo, executor=executor, clock=lambda: NOW,
                         deliver=lambda *a, **k: told.append(k), load_company=lambda cid: {"id": cid})


def test_a_worker_runs_records_reports_and_advances():
    repo, ex, told = QueueRepo(_due()), Executor(), []
    assert asyncio.run(_worker(repo, ex, told).tick()) is True
    assert ex.calls == [("run-1", True)]
    assert repo.recorded[0][1]["status"] == "done" and repo.recorded[0][1]["went_out"]
    rid, token, nxt, ok, _ = repo.finished[0]
    assert (rid, token, ok) == ("r1", "tok-1", True) and nxt == _at(2026, 12, 7, 9, 0)
    assert told[0]["next_run"].startswith("Mon 07 Dec 2026")


def test_an_occurrence_already_run_is_skipped_not_repeated():
    repo, ex, told = QueueRepo(_due()), Executor(), []
    repo.started.add(("r1", "2026-11-30T09:00:00+00:00"))
    asyncio.run(_worker(repo, ex, told).tick())
    assert ex.calls == [] and told == [] and repo.finished[0][3] is True


def test_a_crashed_run_is_counted_and_reported(monkeypatch):
    monkeypatch.setattr(releasing, "raised_by", lambda cid, rid: [{"id": "a9", "title": "Post"}])
    repo, told = QueueRepo(_due()), []
    asyncio.run(_worker(repo, Executor(fail=True), told).tick())
    assert repo.recorded[0][1]["status"] == "failed" and repo.recorded[0][1]["held"][0]["id"] == "a9"
    assert repo.finished[0][3] is False and "model down" in repo.finished[0][4]


def test_an_empty_queue_is_idle():
    repo = QueueRepo(_due())
    repo.claimable = []
    assert asyncio.run(_worker(repo, Executor(), []).tick()) is False


def test_many_workers_share_one_queue_without_running_twice():
    repo, ex, told = QueueRepo(_due()), Executor(), []
    repo.claimable = [_due(), _due()]                        # the same occurrence claimed twice

    async def both():
        await asyncio.gather(_worker(repo, ex, told).tick(), _worker(repo, ex, told).tick())
    asyncio.run(both())
    assert len(ex.calls) == 1 and len(repo.finished) == 2


# ── Alex's tool and the report ───────────────────────────────────────────────

def test_the_tool_uses_the_company_zone_and_a_morning_default():
    svc = _service()
    out = assistant.handle("co-1", {"action": "create", "title": "Monthly report", "brief": "Competitor report",
                                    "cadence": "monthly", "month_day": 1},
                           service=svc, timezone_of=lambda cid: "Asia/Kolkata")
    assert out["routine"]["timezone"] == "Asia/Kolkata" and out["routine"]["run_at"] == "09:00"
    assert out["time_was_assumed"] and "one approval" in out["note"]


def test_the_tool_says_errors_and_finds_routines_by_title():
    svc = _service()
    assert "error" in assistant.handle("co-1", {"action": "create", "title": "x", "brief": "y",
                                                "cadence": "weekly"}, service=svc, timezone_of=lambda c: "UTC")
    rid = _create(svc, approved=True)["id"]
    assert assistant.handle("co-1", {"action": "pause", "title": "weekly"}, service=svc)["routine"]["id"] == rid
    assert "error" in assistant.handle("co-1", {"action": "explode"}, service=svc)


def test_the_report_says_what_went_out_what_failed_and_what_waits():
    out = RunOutcome("done", summary="Post written.",
                     went_out=[{"title": "LinkedIn post", "outcome": "published"},
                               {"title": "X post", "outcome": "error", "message": "X not connected"}],
                     held=[{"title": "Raise budget"}])
    body = report.compose({"title": "Weekly post"}, out, schedule="Every Monday", next_run="Mon 07 Dec")
    assert "Went out:\n- LinkedIn post" in body and "X post: X not connected" in body
    assert "1 item waits in Approvals" in body and report.needs_attention(out)
    assert not report.needs_attention(RunOutcome("done", went_out=[{"title": "p", "outcome": "published"}]))


# ── the brief ────────────────────────────────────────────────────────────────

def test_a_brief_keeps_its_lines_and_bullets():
    svc = _service()
    brief = "Each week:\r\n- one LinkedIn post   \n- one X post\n\n\n\nUse this week's release notes."
    routine = _create(svc, brief=brief)
    assert routine["brief"] == "Each week:\n- one LinkedIn post\n- one X post\n\nUse this week's release notes."


def test_a_long_brief_fits_and_a_longer_one_is_refused_not_cut():
    from app.services.routines import settings
    svc = _service()
    assert len(_create(svc, brief="x" * settings.BRIEF_MAX)["brief"]) == settings.BRIEF_MAX
    with pytest.raises(RoutineError, match="limit is 10,000"):
        _create(svc, title="Too long", brief="x" * (settings.BRIEF_MAX + 1))


def test_alex_is_told_when_a_brief_is_too_long():
    out = assistant.handle("co-1", {"action": "create", "title": "Big job", "brief": "x" * 10001,
                                    "cadence": "daily"}, service=_service(), timezone_of=lambda c: "UTC")
    assert "document" in out["error"] and "routine" not in out


def test_the_list_carries_each_routines_last_run():
    repo = FakeRepo()
    svc = _service(repo)
    rid = _create(svc, approved=True)["id"]
    repo.runs.append({"routine_id": rid, "status": "done", "summary": "Post written.", "started_at": "2026-11-30",
                      "went_out": [{"outcome": "published"}, {"outcome": "error"}], "approvals": [{"id": "a"}]})
    last = svc.list("co-1")[0]["last_run"]
    assert last == {"status": "done", "summary": "Post written.", "started_at": "2026-11-30",
                    "went_out": 1, "failed": 1, "held": 1}


def test_a_worker_waits_quietly_until_the_migration_is_applied():
    class Missing(QueueRepo):
        calls = 0

        def claim_due(self, lease):
            Missing.calls += 1
            raise RuntimeError("{'code': 'PGRST202', 'message': 'Could not find the function claim_due_routine'}")

    async def run_briefly():
        stop = asyncio.Event()
        worker = RoutineWorker("w1", repo=Missing(_due()), executor=Executor(), poll_seconds=0.01)
        task = asyncio.create_task(worker.serve(stop))
        await asyncio.sleep(0.2)                     # many polls' worth, but the setup wait is long
        stop.set()
        await task
    asyncio.run(run_briefly())
    assert Missing.calls == 1
