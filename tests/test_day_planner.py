from datetime import datetime, timedelta, timezone

from app.services.scheduling.day_planner import allocate, agenda_rows


def test_plan_fits_real_gaps_and_keeps_overflow_visible():
    start = datetime(2026, 9, 18, 9, tzinfo=timezone.utc)
    end = start + timedelta(hours=3)
    busy = [(start + timedelta(hours=1), start + timedelta(hours=2))]
    tasks = [{"id": "b", "title": "Later", "due_date": "2026-09-20"},
             {"id": "a", "title": "Urgent", "due_date": "2026-09-18"},
             {"id": "c", "title": "Large", "due_date": "2026-09-21"}]
    planned, unplaced = allocate(tasks, start, end, busy, {"a": 60, "c": 90})
    assert [p["task_id"] for p in planned] == ["a", "b"]
    assert planned[0]["starts_at"] == start.isoformat()
    assert planned[1]["starts_at"] == (start + timedelta(hours=2)).isoformat()
    assert planned[1]["estimated"] is True
    assert unplaced[0]["task_id"] == "c"


def test_plan_rejects_bad_date_without_crashing(monkeypatch):
    from app.services.hiring.scheduling import HiringSchedulingService
    from app.services.scheduling.day_planner import DayPlanner
    monkeypatch.setattr(HiringSchedulingService, "get", lambda self, cid: {
        "configured": True, "timezone": "UTC", "work_days": list(range(7)),
        "work_start": "09:00", "work_end": "18:00"})
    assert "YYYY-MM-DD" in DayPlanner().plan("c", "tomorrow")["error"]
    assert "YYYY-MM-DD" in DayPlanner().plan("c", None)["error"]


def test_plan_coerces_float_estimates(monkeypatch):
    from app.repositories.task_repository import TaskRepository
    from app.services.hiring.scheduling import HiringSchedulingService
    from app.services.scheduling.availability_service import AvailabilityService
    from app.services.scheduling.day_planner import DayPlanner
    monkeypatch.setattr(HiringSchedulingService, "get", lambda self, cid: {
        "configured": True, "timezone": "UTC", "work_days": list(range(7)),
        "work_start": "09:00", "work_end": "18:00"})
    monkeypatch.setattr(TaskRepository, "planning_tasks", lambda self, cid: [
        {"id": "a", "title": "One", "due_date": "2099-01-01", "priority": "normal"}])
    monkeypatch.setattr(AvailabilityService, "busy_blocks", lambda self, *a, **k: ([], False))
    day = (datetime.now(timezone.utc).date() + timedelta(days=1)).isoformat()
    out = DayPlanner().plan("c", day, {"a": 60.0})
    assert "error" not in out
    assert out["planned"][0]["duration_minutes"] == 60
    assert out["planned"][0]["estimated"] is False


def test_event_starting_before_day_blocks_its_remaining_duration():
    start = datetime(2026, 9, 18, 9, tzinfo=timezone.utc)
    planned, _ = allocate([{"id": "a"}], start, start + timedelta(hours=2),
                          [(start - timedelta(days=1), start + timedelta(hours=1))], {})
    assert planned[0]["starts_at"] == (start + timedelta(hours=1)).isoformat()


def test_agenda_keeps_free_gaps_unnamed_and_does_not_invent_lunch():
    start = datetime(2026, 9, 18, 10, tzinfo=timezone.utc)
    end = start + timedelta(hours=8)
    busy = [(start + timedelta(hours=0.5), start + timedelta(hours=1))]
    planned, _ = allocate([{"id": "a", "title": "Write"}], start, end, busy, {"a": 60})
    rows = agenda_rows(start, end, planned, busy)
    kinds = [r["kind"] for r in rows]
    assert "busy" in kinds and "task" in kinds and "free" in kinds
    assert all(r.get("title") not in {"Lunch", "Inbox sweep", "Stand-up", "Standup"} for r in rows)
    frees = [r for r in rows if r["kind"] == "free"]
    assert frees and all(r["title"] is None for r in frees)


def test_spoken_agenda_uses_company_clock_not_utc():
    from zoneinfo import ZoneInfo
    from app.services.scheduling.day_planner import spoken_agenda
    zone = ZoneInfo("Asia/Kolkata")
    text = spoken_agenda(
        [{"kind": "busy", "title": "Busy",
          "starts_at": "2026-09-18T05:30:00+00:00",
          "ends_at": "2026-09-18T06:00:00+00:00"}],
        zone)
    assert "11:00" in text and "11:30" in text
    assert "+00:00" not in text
    assert "Standup" not in text
