"""The Team page and the Activity feed.

Team: the people (not the AI employees) in a workspace - who they are, what standing they
have, which departments they work in - with the invitations still waiting beside them.

Activity: one timeline of what happened, read from where each thing is already recorded
(tasks, approvals, invitations, the action audit log) instead of a second log that every
feature would have to remember to write to. A feature that records its work in any of those
shows up here with no extra step; one that records nowhere cannot be reported on.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

# Standing in the workspace, said the way the invite form says it.
ROLE_LABELS = {"owner": "Owner", "admin": "Admin", "manager": "PM", "member": "Executive"}


def _rows(query) -> list[dict]:
    try:
        return query.execute().data or []
    except Exception as e:
        log.warning(f"team/activity read failed: {e}")
        return []


def _name(profile: dict | None, fallback: str = "") -> str:
    profile = profile or {}
    full = f"{profile.get('first_name') or ''} {profile.get('last_name') or ''}".strip()
    return full or profile.get("email") or fallback


def _departments(company_id: str) -> dict[str, str]:
    return {d["id"]: d["name"] for d in _rows(
        supabase.table("departments").select("id,name").eq("company_id", company_id))}


def members(company_id: str, viewer_id: str | None = None) -> list[dict]:
    """Everyone in the workspace: joined members first, then pending invitations."""
    departments = _departments(company_id)
    authorities: dict[str, list[dict]] = {}
    for a in _rows(supabase.table("department_authorities").select("*")
                   .eq("company_id", company_id).eq("is_active", True)):
        title = a.get("department_role") or ("manager" if a.get("authority_type") == "head" else "member")
        authorities.setdefault(a["user_id"], []).append({
            "id": a.get("department_id"),
            "name": departments.get(a.get("department_id"), "Department"),
            "title": str(title).replace("_", " ").title(),
        })

    out: list[dict] = []
    for m in _rows(supabase.table("company_members").select("*, roles(name), users_profile(*)")
                   .eq("company_id", company_id)):
        profile = m.get("users_profile") or {}
        role = (m.get("roles") or {}).get("name") or "member"
        out.append({
            "id": m["user_id"],
            "name": _name(profile, "Teammate"),
            "email": profile.get("email"),
            "role": role,
            "role_label": ROLE_LABELS.get(role, role.replace("_", " ").title()),
            "departments": authorities.get(m["user_id"], []),
            "status": "active",
            "joined_at": m.get("joined_at") or m.get("created_at"),
            "is_you": bool(viewer_id) and m["user_id"] == viewer_id,
        })
    joined = {(p.get("email") or "").lower() for p in out}
    for inv in _rows(supabase.table("invitations").select("*, roles(name)")
                     .eq("company_id", company_id).eq("status", "pending")):
        email = (inv.get("email") or "").lower()
        if email in joined:
            continue
        role = (inv.get("roles") or {}).get("name") or "member"
        dept = departments.get(inv.get("department_id"))
        who = f"{inv.get('first_name') or ''} {inv.get('last_name') or ''}".strip()
        out.append({
            "id": inv["id"],
            "name": who or inv.get("email"),
            "email": inv.get("email"),
            "role": role,
            "role_label": ROLE_LABELS.get(role, role.replace("_", " ").title()),
            "departments": [{"id": inv.get("department_id"), "name": dept,
                             "title": str(inv.get("department_role") or "").replace("_", " ").title()}] if dept else [],
            "status": "invited",
            "joined_at": inv.get("created_at"),
            "is_you": False,
        })
    return out


def _at(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def build_feed(*, tasks: list[dict], approvals: list[dict], invitations: list[dict],
               audit: list[dict], departments: dict[str, str], people: dict[str, str],
               limit: int, before: datetime | None = None) -> list[dict]:
    """Merge the sources into one newest-first timeline. Pure: it only reads what it is given."""
    events: list[dict] = []

    def add(eid, at, actor, actor_type, verb, subject, kind, dept_id=None, detail=None, extra=None):
        when = _at(at)
        if when is None or (before and when >= before):
            return
        events.append({
            "id": eid, "at": when.isoformat(), "actor": actor or "Someone", "actor_type": actor_type,
            "verb": verb, "subject": subject or "", "kind": kind,
            "department": departments.get(dept_id) if dept_id else None,
            "detail": detail, **(extra or {}),
        })

    for t in tasks:
        who = t.get("created_by") or t.get("assigned_to")
        add(f"task-{t['id']}-new", t.get("created_at"), who, "agent", "created the task", t.get("title"), "task",
            t.get("department_id"))
        created, updated = _at(t.get("created_at")), _at(t.get("updated_at"))
        if created and updated and (updated - created).total_seconds() > 60:
            add(f"task-{t['id']}-upd", t.get("updated_at"), t.get("assigned_to") or who, "agent",
                "changed the status of the task", t.get("title"), "task", t.get("department_id"),
                extra={"to": str(t.get("status") or "").replace("_", " ")})
    for a in approvals:
        add(f"appr-{a['id']}-new", a.get("created_at"), a.get("created_by"), "agent",
            "asked for your approval of", a.get("title"), "approval", a.get("department_id"))
        if a.get("reviewed_at") and a.get("status") in ("approved", "rejected"):
            add(f"appr-{a['id']}-dec", a.get("reviewed_at"), people.get(a.get("reviewed_by")) or "A teammate",
                "human", a["status"], a.get("title"), "approval", a.get("department_id"))
    for i in invitations:
        add(f"inv-{i['id']}-new", i.get("created_at"), people.get(i.get("invited_by")) or "A teammate", "human",
            "invited", i.get("email"), "team", i.get("department_id"))
        if i.get("accepted_at"):
            add(f"inv-{i['id']}-acc", i.get("accepted_at"), i.get("email"), "human", "joined the workspace", "",
                "team", i.get("department_id"))
    for r in audit:
        add(f"audit-{r['id']}", r.get("created_at"), r.get("actor_name"),
            "human" if r.get("actor_type") == "user" else "agent" if r.get("actor_type") == "agent" else "system",
            "", r.get("summary"), "action", r.get("department_id"))

    events.sort(key=lambda e: e["at"], reverse=True)
    return events[:limit]


def _derived_feed(company_id: str, *, limit: int = 40, before: str | None = None,
                  department_id: str | None = None, kind: str | None = None) -> dict:
    """The feed assembled from tasks, approvals and invitations: what there was before the
    activity log existed, and what still answers until migration 137 has been run."""
    cutoff = _at(before)
    stamp = cutoff.isoformat() if cutoff else None
    pull = min(limit * 2, 200)

    def recent(table: str, column: str) -> list[dict]:
        q = supabase.table(table).select("*").eq("company_id", company_id)
        if department_id and table != "invitations":
            q = q.eq("department_id", department_id)
        if stamp:
            q = q.lt(column, stamp)
        return _rows(q.order(column, desc=True).limit(pull))

    people: dict[str, str] = {}
    for m in _rows(supabase.table("company_members").select("user_id, users_profile(*)")
                   .eq("company_id", company_id)):
        people[m["user_id"]] = _name(m.get("users_profile"), "A teammate")

    events = build_feed(
        tasks=recent("tasks", "updated_at") if kind in (None, "task") else [],
        approvals=recent("approvals", "created_at") if kind in (None, "approval") else [],
        invitations=recent("invitations", "created_at") if kind in (None, "team") and not department_id else [],
        audit=recent("action_audit_log", "created_at") if kind in (None, "action") else [],
        departments=_departments(company_id), people=people, limit=limit, before=cutoff,
    )
    return {"events": events, "next_before": events[-1]["at"] if len(events) >= limit else None}


def feed(company_id: str, *, limit: int = 40, before: str | None = None,
         department_id: str | None = None, kind: str | None = None) -> dict:
    """What happened, newest first, from the activity log."""
    from app.services.company import activity_log
    cutoff = _at(before)
    try:
        # The tab filter is applied here, not in the query: filtering by a list of enum values
        # fails outright when one of them is not in the database's enum yet (a migration not
        # run), and one missing value must not take the whole feed down.
        q = supabase.table("activity_log").select("*").eq("company_id", company_id)
        if department_id:
            q = q.eq("department_id", department_id)
        if cutoff:
            q = q.lt("created_at", cutoff.isoformat())
        rows = q.order("created_at", desc=True).limit(limit * 4 if kind else limit).execute().data or []
        if kind:
            wanted = set(activity_log.actions_for(kind))
            rows = [r for r in rows if r.get("action") in wanted][:limit]
    except Exception as e:  # the table does not exist until the migration has been run
        log.info(f"activity_log unavailable, using the assembled feed: {e}")
        return _derived_feed(company_id, limit=limit, before=before, department_id=department_id, kind=kind)
    departments = _departments(company_id)
    events = [activity_log.to_event(r, departments) for r in rows]
    return {"events": events, "next_before": events[-1]["at"] if len(events) >= limit else None}
