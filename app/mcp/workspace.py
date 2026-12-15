"""Who is calling, and what of the workspace they may see - for every MCP tool call.

A token names a person and a workspace. Their role is read again here on every call
rather than baked into the token, so removing someone, or narrowing them to one
department, takes effect on their next tool call instead of when a token expires.

Every read goes through the same rule the app uses: owners and admins see the whole
workspace; anyone else sees their own departments' work and the approvals assigned to
them. Some app list routes do not filter by department yet; this module does not repeat
that gap, because a connector can be pointed at by an assistant that reads everything
it is given.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.config import FRONTEND_URL
from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

LIST_LIMIT_MAX = 50
DELIVERABLE_CHARS = 8000


class NotAMember(Exception):
    """The token's person is no longer in the token's workspace."""


class NotAllowed(Exception):
    """The person's role in the workspace does not cover this read."""


@dataclass(frozen=True)
class Principal:
    user_id: str
    company_id: str
    rbac: dict
    profile: dict = field(default_factory=dict)
    company: dict = field(default_factory=dict)

    @property
    def full_access(self) -> bool:
        return bool(self.rbac.get("is_full_access"))

    @property
    def department_ids(self) -> set[str]:
        return {str(d) for d in (self.rbac.get("department_ids") or [])}

    def sees_department(self, department_id) -> bool:
        """Company-wide rows (no department) belong to whoever acts for the company."""
        if self.full_access:
            return True
        return bool(department_id) and str(department_id) in self.department_ids

    def auth_dict(self) -> dict:
        """The shape the chat controller's helpers read."""
        return {"user_id": self.user_id, "profile": self.profile,
                "email": self.profile.get("email") or ""}


def resolve(user_id: str, company_id: str) -> Principal:
    from app.repositories.company_repository import CompanyRepository
    from app.services.company.rbac_service import RbacService

    rbac_service = RbacService()
    ctx = rbac_service.get_access_context(company_id, user_id)
    if not ctx.get("role"):
        raise NotAMember("You are no longer a member of this Agentra workspace. "
                         "Reconnect with an account that is.")
    ctx = rbac_service.enrich_context(ctx, user_id)
    rows = supabase.table("users_profile").select("*").eq("id", user_id).limit(1).execute().data
    company = CompanyRepository().get_by_id(company_id) or {}
    return Principal(user_id=user_id, company_id=company_id, rbac=ctx,
                     profile=(rows[0] if rows else {}), company=company)


# ── Links into the app ─────────────────────────────────────────────────────────

def app_url(path: str) -> str:
    return f"{FRONTEND_URL}{path}"


def chat_url(session_id: str | None) -> str:
    return app_url(f"/chat/{session_id}" if session_id else "/chat")


APPROVALS_URL_PATH = "/approvals"


# ── Approvals ──────────────────────────────────────────────────────────────────

def _approval_view(row: dict) -> dict:
    from app.services.workflow.approval_service import ApprovalService

    payload = row.get("payload") or {}
    try:
        detail = ApprovalService._approval_detail(row.get("type") or "", payload)
    except Exception as e:  # noqa: BLE001 - a preview is never worth failing the list
        log.debug(f"approval preview unavailable: {e}")
        detail = ""
    return {
        "id": row.get("id"),
        "title": row.get("title"),
        "type": row.get("type"),
        "status": row.get("status"),
        "risk": row.get("risk_level"),
        "department": (row.get("departments") or {}).get("name"),
        "requested_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "sends_at": payload.get("send_at_label") or payload.get("send_at"),
        "preview": detail,
        "decide_in_app": app_url(APPROVALS_URL_PATH),
    }


def approvals(p: Principal, status: str | None = "pending", *, since: str | None = None,
              limit: int = 20) -> list[dict]:
    """The approvals this person may decide - the app's own visibility rule, reused."""
    from app.core.container import container

    rows = container.approval.get_approvals(p.company_id, status, user_id=p.user_id, rbac=p.rbac) or []
    if since:
        rows = [r for r in rows if _at_or_after(r.get("created_at"), since)]
    return [_approval_view(r) for r in rows[:_cap(limit)]]


def pending_count(p: Principal) -> int:
    from app.core.container import container

    try:
        return len(container.approval.get_approvals(p.company_id, "pending",
                                                    user_id=p.user_id, rbac=p.rbac) or [])
    except Exception as e:  # noqa: BLE001
        log.warning(f"mcp: pending approval count unavailable: {e}")
        return -1


# ── Tasks ──────────────────────────────────────────────────────────────────────

def _task_view(row: dict) -> dict:
    return {
        "id": row.get("id"),
        "title": row.get("title"),
        "status": row.get("status"),
        "assigned_to": row.get("assigned_to"),
        "department": row.get("department_name"),
        "due_date": row.get("due_date"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "conversation_url": chat_url(row.get("chat_session_id")) if row.get("chat_session_id") else None,
        "open_in_app": app_url("/tasks"),
    }


def tasks(p: Principal, status: str | None = None, *, limit: int = 20) -> list[dict]:
    from app.core.container import container

    rows = container.task.get_tasks(p.company_id, status) or []
    return [_task_view(r) for r in rows if p.sees_department(r.get("department_id"))][:_cap(limit)]


def task(p: Principal, task_id: str) -> dict | None:
    """One task with its deliverable, or None when it does not exist or is not theirs to
    see - the two read the same, so a guessed id reveals nothing."""
    from app.core.container import container

    row = container.task.get_task(task_id, p.company_id)
    if not row or not p.sees_department(row.get("department_id")):
        return None
    out = row.get("output") or {}
    deliverable = out.get("deliverable") if isinstance(out, dict) else None
    # The single-row read does not join the department, unlike the list.
    dept = (_department_names(p.company_id).get(str(row.get("department_id")))
            if row.get("department_id") else None)
    view = _task_view({**row, "department_name": row.get("department_name") or dept})
    text = str(deliverable or "")
    view.update({
        "description": row.get("description"),
        "made_by": out.get("agent") if isinstance(out, dict) else None,
        "deliverable": text[:DELIVERABLE_CHARS],
        "deliverable_truncated": len(text) > DELIVERABLE_CHARS,
    })
    return view


# ── Documents ──────────────────────────────────────────────────────────────────

def _department_names(company_id: str) -> dict[str, str]:
    try:
        rows = supabase.table("departments").select("id, name").eq("company_id", company_id).execute().data
        return {str(r["id"]): r.get("name") for r in rows or []}
    except Exception as e:  # noqa: BLE001
        log.debug(f"department names unavailable: {e}")
        return {}


def documents(p: Principal, category: str | None = None, *, since: str | None = None,
              limit: int = 20) -> list[dict]:
    from app.core.container import container

    rows = container.document.list_documents(p.company_id, category=category) or []
    rows = [r for r in rows if p.sees_department(r.get("department_id"))]
    if since:
        rows = [r for r in rows if _at_or_after(r.get("created_at"), since)]
    names = _department_names(p.company_id) if rows else {}
    return [{
        "id": r.get("id"),
        "name": r.get("name"),
        "file_type": r.get("file_type"),
        "category": r.get("category"),
        "department": names.get(str(r.get("department_id"))) if r.get("department_id") else None,
        "summary": r.get("summary"),
        "created_at": r.get("created_at"),
        # Generated files are served from /api/v1/deliverables behind the app's own sign-in,
        # which a connector token does not carry - so that path is not handed out as a link
        # that would only fail. External files (Google Slides...) are already full URLs.
        "url": r.get("file_url") if _is_absolute(r.get("file_url")) else None,
        "open_in_app": app_url("/documents"),
    } for r in rows[:_cap(limit)]]


# ── What else the app shows ────────────────────────────────────────────────────
# Some of the app's own pages (routines, connections, the calendar, AI visibility) do not
# check a role yet. Here the company-wide ones are the owner's and admins', and what has a
# department follows the person's departments - the rule the rest of this module keeps.

BRIEFING_CHARS = 6000
POST_CHARS = 1200


def _owner_only(p: Principal, what: str) -> None:
    if not p.full_access:
        raise NotAllowed(f"Only the workspace owner or an admin can see {what}.")


def briefings(p: Principal, kind: str | None = None, *, limit: int = 5) -> list[dict]:
    """What Alex sent unprompted, newest first: the whole workspace's for the owner and
    admins, and only what was addressed to them for anyone else."""
    from app.repositories.briefing_repository import BriefingRepository

    rows = BriefingRepository().list_recent(p.company_id, limit=LIST_LIMIT_MAX)
    rows = [r for r in rows if p.full_access or str(r.get("user_id") or "") == p.user_id]
    if kind:
        rows = [r for r in rows if (r.get("kind") or "daily") == kind.strip().lower()]
    out = []
    for r in rows[:_cap(limit)]:
        text = str(r.get("content") or "")
        out.append({"kind": r.get("kind") or "daily", "sent_at": r.get("sent_at"),
                    "content": text[:BRIEFING_CHARS], "truncated": len(text) > BRIEFING_CHARS,
                    "open_in_app": app_url("/alex")})
    return out


def team(p: Principal, department: str | None = None, *, days: int = 7) -> dict:
    """This week's plans step by step, what each department ran, and what they ask - the
    dashboard's record. Anyone not owner or admin reads one of their own departments."""
    from app.services.company.team_activity import team_activity

    names = [n for n in _department_names(p.company_id).items() if n[1]]
    mine = sorted(n for i, n in names if p.sees_department(i))
    if department:
        wanted = department.strip().casefold()
        found = next((n for _, n in names if n.casefold() == wanted), None)
        if not found or found not in mine:
            raise NotAllowed(f"No department called {department} that you can see. "
                             f"Yours: {', '.join(mine) or 'none'}.")
        department = found
    elif not p.full_access:
        if len(mine) != 1:
            raise NotAllowed(f"Name one of your departments: {', '.join(mine) or 'none'}.")
        department = mine[0]
    record = team_activity(p.company_id, days=days, department=department)
    if not p.full_access:
        # The founder's queue and the company-wide day are not a department member's to read.
        record = {k: v for k, v in record.items()
                  if k in ("as_of", "timezone", "window_days", "missions", "departments")}
    return {**record, "open_in_app": app_url("/dashboard")}


def posts(p: Principal, *, days_ahead: int = 14, status: str | None = None, limit: int = 30) -> list[dict]:
    """The posts calendar from a week back to `days_ahead` on, with drafts that have no date yet."""
    from datetime import datetime, timedelta, timezone

    from app.core.container import container

    now = datetime.now(timezone.utc)
    ahead = max(1, min(int(days_ahead or 14), 60))
    rows = container.calendar.list_range(p.company_id, (now - timedelta(days=7)).isoformat(),
                                         (now + timedelta(days=ahead)).isoformat(), status=status) or []
    rows = [r for r in rows if p.sees_department(r.get("department_id"))]
    rows.sort(key=lambda r: (r.get("scheduled_at") is None, str(r.get("scheduled_at") or "")))
    return [{
        "id": r.get("id"), "title": r.get("title"), "platform": r.get("platform"),
        "status": r.get("status"), "scheduled_at": r.get("scheduled_at"),
        "published_at": r.get("published_at"), "text": str(r.get("body") or "")[:POST_CHARS],
        "open_in_app": app_url("/planner"),
    } for r in rows[:_cap(limit)]]


def ai_visibility(p: Principal) -> dict:
    """How often AI engines name the company for its buyers' questions, week by week."""
    _owner_only(p, "AI visibility")
    from app.services.ai_visibility.service import VisibilityService

    status = VisibilityService().status(p.company_id)
    latest = status.get("latest") or None
    return {
        "tracking": bool(status.get("tracking")),
        "questions": (status.get("tracking") or {}).get("questions") or [],
        "engines": status.get("engines"),
        "history": status.get("history") or [],
        "latest": latest and {k: latest.get(k) for k in ("week_start", "score", "engines", "share_of_voice",
                                                        "gaps", "top_cited_sites", "brand_rates", "fixes")},
        "change": status.get("change"),
        "scan_running": bool(status.get("scan")),
        "open_in_app": app_url("/dashboard"),
    }


def connections(p: Principal) -> list[dict]:
    """Which accounts the workspace has connected - names and states only, never credentials."""
    _owner_only(p, "the workspace's connections")
    from app.core.container import container

    rows = container.integration.get_company_integrations(p.company_id) or []
    return [{"provider": r.get("provider"), "status": r.get("status"), "since": r.get("created_at"),
             "manage_in_app": app_url("/integrations")} for r in rows]


def routines(p: Principal) -> list[dict]:
    """The work that runs on a schedule, with how its last run went."""
    from app.services.routines.service import RoutineService

    rows = RoutineService().list(p.company_id)
    if not p.full_access:
        mine = {n.casefold() for i, n in _department_names(p.company_id).items() if n and p.sees_department(i)}
        rows = [r for r in rows if str(r.get("team") or "").casefold() in mine]
    return [{**r, "open_in_app": app_url("/routines")} for r in rows[:LIST_LIMIT_MAX]]


def _is_absolute(url) -> bool:
    return isinstance(url, str) and url.startswith(("https://", "http://"))


def _at_or_after(value, since: str) -> bool:
    """Compared as instants: Postgres trims trailing zeros from fractional seconds, so the
    strings of two times in the same second do not sort reliably."""
    from app.mcp.oauth_store import parse_ts

    try:
        when, start = parse_ts(value), parse_ts(since)
    except (TypeError, ValueError):
        return False
    return bool(when and start and when >= start)


def _cap(limit: int) -> int:
    try:
        return max(1, min(int(limit), LIST_LIMIT_MAX))
    except (TypeError, ValueError):
        return 20
