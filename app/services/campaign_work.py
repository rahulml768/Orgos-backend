"""Persist campaign production work as assigned tasks and linked calendar drafts."""

from datetime import datetime, timedelta, timezone

from app.repositories.agent_repository import AgentRepository
from app.repositories.task_repository import TaskRepository
from app.services.scheduling.calendar_service import CalendarService


def campaign_roster(company_id):
    return AgentRepository().get_all_by_company(company_id)


def _description(slot):
    lines = [f"{label}: {slot[key]}" for key, label in
             (("activity", "Activity"), ("asset", "Asset"), ("owner", "Owner"),
              ("channel", "Channel"), ("week", "Week")) if slot.get(key)]
    brief = slot.get("brief") or {}
    if isinstance(brief, dict):
        for key, value in brief.items():
            if value:
                text = ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)
                lines.append(f"{key.replace('_', ' ').capitalize()}: {text}")
    return "\n\n".join(lines)


def save_campaign_work(company_id, department_id, campaign, slots, *, roster, author):
    tasks = TaskRepository()
    calendar = CalendarService()
    saved, errors = [], []
    for slot in slots:
        task = None
        try:
            owner = str(slot.get("owner") or "").strip().casefold()
            node = next((n for n in roster if owner and owner in {
                str(n.get("name") or "").casefold(), str(n.get("role") or "").casefold()}), None)
            if not node:
                raise ValueError(f"Owner {slot.get('owner') or 'missing'} is not an active company specialist")
            activity = str(slot.get("activity") or "").strip()
            if not activity:
                raise ValueError("An activity is required")
            week = int(slot.get("week") or 1)
            if not 1 <= week <= 12:
                raise ValueError("Week must be between 1 and 12")
            # Identity includes the whole campaign/activity; do not merge distinct work
            # because titles were truncated to a display length.
            title = f"{campaign} / week {week} / {slot.get('channel') or 'creative'} / {activity}"
            existing = tasks.find_many(company_id=company_id, source="campaign", title=title)
            description = _description(slot)
            if existing:
                task = existing[0]
                if task.get("description") != description:
                    if task.get("status") != "pending":
                        raise ValueError("This task has already started; review its current work before replacing the brief")
                    updated = tasks.update(task["id"], company_id, {
                        "description": description,
                        "assigned_to": node.get("name") or node["role"],
                        "department_id": node.get("department_id") or department_id,
                    })
                    if not updated:
                        raise ValueError("Revised task brief could not be saved")
                    task = updated
            else:
                due = (datetime.now(timezone.utc) + timedelta(weeks=week - 1)).date().isoformat()
                task = tasks.create(company_id, {
                    "title": title, "description": description,
                    "status": "pending", "workspace_status": "active", "source": "campaign",
                    "assigned_to": node.get("name") or node["role"],
                    "department_id": node.get("department_id") or department_id,
                    "due_date": due,
                })
            if not task or not task.get("id"):
                raise ValueError("Task could not be saved")
            existing_items = calendar._repo.find_many(company_id=company_id, task_id=task["id"])
            if existing_items and existing_items[0].get("body") != task.get("description"):
                calendar.update_item(company_id, existing_items[0]["id"], {
                    "body": task.get("description"),
                    "metadata": {**(existing_items[0].get("metadata") or {}),
                                 "owner": task.get("assigned_to")},
                })
            item = existing_items[0] if existing_items else calendar.create_item(company_id, {
                "title": title, "content_type": "campaign", "status": "draft",
                "platform": slot.get("channel"), "department_id": department_id,
                "task_id": task["id"], "body": task.get("description") or "",
                "scheduled_at": f"{task['due_date']}T09:00:00+00:00" if task.get("due_date") else None,
                "author_name": author, "author_role": "campaign_manager",
                "metadata": {"campaign": campaign, "owner": task.get("assigned_to"),
                             "purpose": "production_task"},
            })
            saved.append({"task_id": task["id"], "calendar_item_id": item["id"],
                          "owner": task.get("assigned_to"), "status": task.get("status")})
        except Exception as exc:
            errors.append({"activity": slot.get("activity"), "error": str(exc),
                           "task_id": task.get("id") if task else None})
    return {"assignments": saved, "errors": errors}
