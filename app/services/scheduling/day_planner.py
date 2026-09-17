"""A read-only plan grounded in tasks, working hours and live busy intervals."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.services.scheduling.availability_service import AvailabilityService


def allocate(tasks, start, end, busy, estimates):
    """Priority/deadline ordered first-fit; estimates are explicit, never hidden."""
    occupied = list(busy)
    planned, unplaced = [], []
    ranks = {"urgent": 0, "high": 1, "normal": 2, "medium": 2, "low": 3}
    tasks = sorted(tasks, key=lambda t: (str(t.get("due_date") or "9999"),
                                         ranks.get(t.get("priority"), 2), str(t.get("id"))))
    for task in tasks:
        minutes = estimates.get(str(task["id"]), 30)
        length = timedelta(minutes=minutes)
        point = start
        for a, b in sorted(occupied):
            if b <= point:
                continue
            if point + length <= a:
                break
            point = max(point, b)
        item = {"task_id": task["id"], "title": task.get("title"),
                "duration_minutes": minutes, "estimated": str(task["id"]) not in estimates}
        if point + length > end:
            unplaced.append({**item, "reason": "No uninterrupted time remains in this working day."})
            continue
        planned.append({**item, "starts_at": point.isoformat(), "ends_at": (point + length).isoformat()})
        occupied.append((point, point + length))
    return planned, unplaced


def agenda_rows(start, end, planned, busy, zone=None):
    """Working-day timeline: booked, planned tasks, and unlabeled free gaps.

    Alex was inventing lunch, inbox sweep and 8am standup in the gaps. Those are
    not in the diary. Free stays unnamed so the spoken plan cannot grow extra blocks.
    """
    def stamp(dt):
        if zone is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=zone)
            return dt.astimezone(zone).isoformat()
        return dt.isoformat()

    events = []
    for a, b in busy:
        events.append({"kind": "busy", "title": "Busy",
                       "starts_at": stamp(a), "ends_at": stamp(b)})
    for item in planned:
        events.append({"kind": "task", **item,
                       "starts_at": stamp(datetime.fromisoformat(str(item["starts_at"]))),
                       "ends_at": stamp(datetime.fromisoformat(str(item["ends_at"])))})
    events.sort(key=lambda e: e["starts_at"])
    rows, cursor = [], start
    for ev in events:
        ev_start = datetime.fromisoformat(str(ev["starts_at"]))
        ev_end = datetime.fromisoformat(str(ev["ends_at"]))
        if cursor + timedelta(minutes=5) < ev_start:
            rows.append({"kind": "free", "title": None,
                         "starts_at": stamp(cursor), "ends_at": stamp(ev_start)})
        rows.append(ev)
        cursor = max(cursor, ev_end)
    if cursor + timedelta(minutes=5) < end:
        rows.append({"kind": "free", "title": None,
                     "starts_at": stamp(cursor), "ends_at": stamp(end)})
    return rows


def spoken_agenda(rows, zone):
    """One line per row in the company clock, so the model cannot dump JSON or UTC."""
    lines = []
    for row in rows:
        start = datetime.fromisoformat(str(row["starts_at"])).astimezone(zone)
        end = datetime.fromisoformat(str(row["ends_at"])).astimezone(zone)
        if row.get("kind") == "free":
            lines.append(f"{start:%H:%M}–{end:%H:%M} free")
        elif row.get("kind") == "busy":
            lines.append(f"{start:%H:%M}–{end:%H:%M} busy")
        else:
            lines.append(f"{start:%H:%M}–{end:%H:%M} {row.get('title') or 'task'}")
    return "\n".join(lines)


class DayPlanner:
    def plan(self, company_id, day, estimates=None):
        from app.services.hiring.scheduling import HiringSchedulingService
        from app.repositories.task_repository import TaskRepository
        prefs = HiringSchedulingService().get(company_id)
        if not prefs.get("configured"):
            return {"error": "Record your working hours and timezone first."}
        zone = ZoneInfo(prefs["timezone"])
        try:
            target = date.fromisoformat(str(day or "")[:10])
        except (TypeError, ValueError):
            return {"error": "Pass the date as YYYY-MM-DD in the company's timezone."}
        now = datetime.now(timezone.utc).astimezone(zone)
        if target < now.date() or target > now.date() + timedelta(days=90):
            return {"error": "Choose today or a date in the next 90 days."}
        if target.weekday() not in prefs["work_days"]:
            return {"error": "That date is outside your recorded working week."}
        start = datetime.combine(target, time.fromisoformat(prefs["work_start"]), zone)
        end = datetime.combine(target, time.fromisoformat(prefs["work_end"]), zone)
        start = max(start, now.replace(second=0, microsecond=0) + timedelta(minutes=1))
        tasks = TaskRepository().planning_tasks(company_id)
        if estimates is not None and not isinstance(estimates, dict):
            return {"error": "Estimates must map real task IDs to 15-480 whole minutes."}
        parsed = {}
        for key, value in (estimates or {}).items():
            try:
                minutes = int(value)
            except (TypeError, ValueError):
                return {"error": "Estimates must map real task IDs to 15-480 whole minutes."}
            if not 15 <= minutes <= 480:
                return {"error": "Estimates must map real task IDs to 15-480 whole minutes."}
            parsed[str(key)] = minutes
        estimates = parsed
        unknown = set(estimates) - {str(t["id"]) for t in tasks}
        if unknown:
            return {"error": "An estimate refers to a task outside this company's open task list."}
        if start >= end:
            leftover = [{"task_id": t["id"], "title": t.get("title"),
                         "duration_minutes": estimates.get(str(t["id"]), 30),
                         "estimated": str(t["id"]) not in estimates,
                         "reason": "The working day has ended."} for t in tasks]
            return {"date": day, "planned": [], "unplaced": leftover[:20], "unplaced_count": len(leftover), "agenda": [],
                    "instruction": "The working day has ended. Nothing was booked."}
        busy, partial = AvailabilityService().busy_blocks(company_id, start, end, timedelta(minutes=30))
        planned, unplaced = allocate(tasks, start, end, busy, estimates)
        agenda = agenda_rows(start, end, planned, busy, zone)
        spoken = spoken_agenda(agenda, zone)
        return {"date": day, "timezone": prefs["timezone"], "work_start": prefs["work_start"],
                "work_end": prefs["work_end"], "planned": planned, "unplaced": unplaced[:20],
                "unplaced_count": len(unplaced), "tasks_considered": len(tasks),
                "agenda": agenda, "spoken": spoken, "calendar_checked": not partial,
                "busy": [{"starts_at": a.astimezone(zone).isoformat(),
                          "ends_at": b.astimezone(zone).isoformat()} for a, b in busy],
                "instruction": (
                    "Read the `spoken` field aloud, in that order. Do not dump JSON or UTC. "
                    "Do not add lunch, inbox, standup, or any block that is not a spoken line "
                    "(even if they named one — if it is not on a line, say it is not on the calendar). "
                    "kind=free stays unnamed. Nothing sits outside work_start/work_end. "
                    "Draft only; nothing was booked. "
                    "These are company tasks; confirm ownership before treating this as the founder's personal workload. "
                    "Only the first 20 unplaced tasks are shown; unplaced_count is the full total. "
                    f"{len(unplaced)} tasks unplaced. Missing estimates use 30 minutes and are labelled. "
                    "If calendar_checked=false the plan is tentative."
                )}
