"""
Manual triggers for the self-initiated passes (proactive check-in, weekly review).

They normally fire on the heartbeat - daily at the briefing hour, the review on Fridays.
These endpoints let the founder (or a demo) run one on demand instead of waiting for the
clock. Each runs in the background because a full pass - especially the weekly review,
which pulls a standup + goals + opportunities - takes longer than a request should hold;
the result lands where it always does: Slack, email, and the in-app briefing.
"""

import threading

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.dependencies import get_current_user_with_session, require_full_access_ctx
from app.core.response import error, success
from app.core.logger import get_logger

router = APIRouter(prefix="/proactive", tags=["proactive"])
log = get_logger(__name__)


def _run_bg(fn, company_id: str) -> None:
    def _work():
        try:
            fn(company_id, force=True)
        except Exception as e:
            log.warning(f"manual proactive run failed for {company_id}: {e}")
    threading.Thread(target=_work, daemon=True).start()


@router.post("/run")
def run_proactive(auth: dict = Depends(get_current_user_with_session)):
    """Run Alex's update now. Result posts to Slack + email + in-app."""
    company_id = auth["session"]["active_company_id"]
    _run_bg(_run_proactive_with_work, company_id)
    return success(data={"status": "started",
                         "message": "Alex’s update is running — it’ll land in Slack, your "
                                    "inbox, and the app shortly."})


def _run_proactive_with_work(company_id: str, *, force: bool = False) -> None:
    from app.services.company.proactive_service import ProactiveService
    from app.services.company.proactive_work_service import ProactiveWorkService
    try:
        ProactiveWorkService().run_for_company(company_id)
    except Exception as exc:
        log.warning(f"manual proactive preparation failed for {company_id}: {exc}")
    ProactiveService().run_for_company(company_id, force=force)


@router.post("/weekly")
def run_weekly(auth: dict = Depends(get_current_user_with_session)):
    """Run the weekly review now. Result posts to Slack + email + in-app."""
    company_id = auth["session"]["active_company_id"]
    from app.services.company.proactive_service import ProactiveService
    _run_bg(ProactiveService().run_weekly_for_company, company_id)
    return success(data={"status": "started",
                         "message": "Weekly review running - it pulls a full standup + goals + "
                                    "opportunities, so give it a minute; it'll land in Slack, "
                                    "your inbox, and the in-app briefing."})


@router.get("/work")
def recent_proactive_work(auth: dict = Depends(get_current_user_with_session)):
    """Prepared work and its actual processing/delivery state, scoped to this workspace."""
    from app.services.company.proactive_work_service import ProactiveWorkService
    return success(data=ProactiveWorkService.list_recent(auth["session"]["active_company_id"]))


@router.post("/work/run")
def run_proactive_work(auth: dict = Depends(get_current_user_with_session)):
    """Process the durable queue now; repeated clicks preserve normal dedupe and limits."""
    from app.services.company.proactive_work_service import ProactiveWorkService
    svc = ProactiveWorkService()
    _run_bg(lambda cid, **_: svc.run_for_company(cid), auth["session"]["active_company_id"])
    return success(data={"status": "started", "message": "Alex is checking for useful work to prepare."})


@router.post("/meetings/prep")
def run_meeting_prep(auth: dict = Depends(get_current_user_with_session)):
    """Brief the meetings coming up in the next couple of hours, now.

    `force` is deliberately NOT passed: pressing this twice should not send the same brief
    twice, and the per-meeting marker is what stops it. Nothing on the calendar in the
    window is a normal, silent outcome.
    """
    company_id = auth["session"]["active_company_id"]
    from app.services.scheduling.meeting_prep_service import MeetingPrepService
    svc = MeetingPrepService()
    _run_bg(lambda cid, **_: svc.brief_upcoming(cid), company_id)
    return success(data={"status": "started",
                         "message": "Checking what's coming up - anything worth a brief will "
                                    "land in Slack, your inbox, and the in-app briefing. If "
                                    "the next couple of hours are clear, or the invites say "
                                    "everything already, you'll hear nothing."})


@router.post("/meetings/followup")
def run_meeting_followup(auth: dict = Depends(get_current_user_with_session)):
    """Nudge on meetings that have just finished."""
    company_id = auth["session"]["active_company_id"]
    from app.services.scheduling.meeting_prep_service import MeetingPrepService
    svc = MeetingPrepService()
    _run_bg(lambda cid, **_: svc.follow_up_finished(cid), company_id)
    return success(data={"status": "started",
                         "message": "Looking at what just wrapped up - if something needs "
                                    "capturing, it'll reach you shortly."})


# ── Promises read from sent mail ─────────────────────────────────────────────
# The founder's own words, so owner/admin only: a teammate with dashboard access has not
# been given the founder's sent folder.

class PromiseSettings(BaseModel):
    enabled: bool


class PromiseClose(BaseModel):
    status: str = "done"


@router.get("/promises/settings")
def promise_settings(auth: dict = Depends(get_current_user_with_session),
                     _rbac: dict = Depends(require_full_access_ctx)):
    from app.services.inbox import sent_commitment_service as promises
    return success(data=promises.status(auth["session"]["active_company_id"]))


@router.put("/promises/settings")
def update_promise_settings(body: PromiseSettings,
                            auth: dict = Depends(get_current_user_with_session),
                            _rbac: dict = Depends(require_full_access_ctx)):
    """Consent to reading mail for promises.

    Where no mailbox is read yet, this also turns reading on for the primary Gmail account:
    the button that calls it says it reads the inbox and the sent folder.
    """
    from app.services.inbox import sent_commitment_service as promises
    company_id = auth["session"]["active_company_id"]
    result = promises.set_enabled(company_id, body.enabled)
    if body.enabled and not result["ready"]:
        return error("Promises are not set up on this server yet (migration 121).",
                     code="NOT_READY", status_code=503)
    if body.enabled and not result["enabled"]:
        return error("Connect Gmail first - promises are read from the mail you send.",
                     code="GMAIL_NOT_CONNECTED", status_code=409)
    if result["enabled"]:
        # Read now rather than on the next heartbeat, so turning it on shows something.
        _run_bg(_first_promise_read, company_id)
    return success(data=result)


def _first_promise_read(company_id: str, **_) -> None:
    from app.db.client import supabase
    from app.services.inbox.gmail_inbox_sync import GmailInboxSync
    from app.services.inbox.sent_commitment_service import SentCommitmentReader
    from app.services.company.proactive_work_service import ProactiveWorkService
    sync = GmailInboxSync()
    for state in (supabase.table("gmail_sync_state").select("*").eq("company_id", company_id)
                  .eq("enabled", True).execute().data or []):
        try:
            sync.run_for_company(state)
        except Exception as e:
            log.warning(f"first promise read: sync failed for {company_id}: {e}")
    reader = SentCommitmentReader()
    # The backfill can hold more than one pass; a few passes now, the heartbeat does the rest.
    for _ in range(4):
        if not reader.run(company_id).get("read"):
            break
    ProactiveWorkService().run_for_company(company_id)


@router.get("/promises")
def list_promises(auth: dict = Depends(get_current_user_with_session),
                  _rbac: dict = Depends(require_full_access_ctx)):
    """Open promises found in sent mail, soonest due first, with any prepared work."""
    from app.db.client import supabase
    from app.repositories.commitment_repository import CommitmentRepository
    company_id = auth["session"]["active_company_id"]
    rows = CommitmentRepository().open_from_email(company_id, limit=50)
    rows.sort(key=lambda r: (r.get("due_date") or "9999-12-31", r.get("created_at") or ""))
    keys = [f"commitment:{r['id']}" for r in rows]
    work: dict = {}
    if keys:
        for job in (supabase.table("proactive_work")
                    .select("source_key,id,status,title,summary,artifacts,completed_at,"
                            "approval_id,prepared_by")
                    .eq("company_id", company_id).in_("source_key", keys).execute().data or []):
            work[job["source_key"]] = {k: v for k, v in job.items() if k != "source_key"}
    approval_ids = [w["approval_id"] for w in work.values() if w.get("approval_id")]
    approvals: dict = {}
    if approval_ids:
        approvals = {a["id"]: a.get("status") for a in (
            supabase.table("approvals").select("id,status").eq("company_id", company_id)
            .in_("id", approval_ids).execute().data or [])}
    for w in work.values():
        # The send's own state, so the list can say "ready to send" or "sent".
        w["approval_status"] = approvals.get(w.get("approval_id"))
    return success(data=[{**r, "prepared": work.get(f"commitment:{r['id']}")} for r in rows])


@router.post("/promises/{commitment_id}/close")
def close_promise(commitment_id: str, body: PromiseClose,
                  auth: dict = Depends(get_current_user_with_session),
                  _rbac: dict = Depends(require_full_access_ctx)):
    """Mark a promise done or dropped. Company-scoped, so another workspace's id is 404."""
    from app.repositories.commitment_repository import CommitmentRepository
    if body.status not in ("done", "cancelled"):
        return error("status must be done or cancelled", code="INVALID_STATUS")
    row = CommitmentRepository().resolve(commitment_id, auth["session"]["active_company_id"],
                                         body.status)
    if not row:
        return error("Promise not found", code="NOT_FOUND", status_code=404)
    return success(data={"id": commitment_id, "status": body.status})
