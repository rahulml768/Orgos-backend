"""
Alex's inbox - everything he said without being asked, and everything he's waiting on.

Until now these lived in three places that were really one: the daily briefing, the meeting
brief, and the question after a meeting all landed in `daily_briefings`, and the dashboard
showed whichever was newest under the heading "Alex's check-in". A 3pm meeting brief
replaced the morning briefing and wore its name.

They are not one thing, and the difference the founder cares about is not what Alex wrote -
it is whether anything is WAITING ON THEM. So this endpoint answers in two parts, and the
waiting part comes first everywhere it is shown.
"""

from fastapi import APIRouter, Depends

from app.core.dependencies import get_current_user_with_session, require_alex_chat
from app.core.logger import get_logger
from app.core.response import success
from app.schemas.alex_schema import AnswerQuestionRequest

# Alex's inbox is Alex talking to the company - who wrote in, what he is waiting on - so it
# is open to the same people who may talk back to him (the nav already hides it from the
# rest; this is the same rule where the data actually leaves).
router = APIRouter(prefix="/alex", tags=["alex"], dependencies=[Depends(require_alex_chat)])
log = get_logger(__name__)

#: What a briefing row's `kind` means to a reader. Rows written before migration 058, and
#: any kind added later without a label here, fall back to their raw kind rather than
#: vanishing - an unlabelled item is a display bug; a missing one is a lost message.
KIND_LABELS = {
    "personal_reminder": "Reminder",
    "watch_alert": "Watch update",
    "daily": "Check-in",
    "proactive_work": "Prepared for you",
    "campaign_alert": "Campaign alert",
    "meeting_prep": "Meeting prep",
    "meeting_followup": "After meeting",
    "scheduling": "Scheduling",
    "initiative": "Plan update",
    "department_report": "Team report",
}


def _item(row: dict) -> dict:
    kind = row.get("kind") or "daily"
    return {
        "id": row.get("id"),
        "kind": kind,
        "label": KIND_LABELS.get(kind, kind.replace("_", " ").title()),
        "subject_id": row.get("subject_id"),
        "content": row.get("content") or "",
        "sent_at": row.get("sent_at"),
        "opened_at": row.get("opened_at"),
    }


def _question(row: dict) -> dict:
    return {
        "id": row.get("id"),
        "question": row.get("question") or "",
        "subject_kind": row.get("subject_kind"),
        "subject_id": row.get("subject_id"),
        "subject_label": row.get("subject_label"),
        "asked_at": row.get("asked_at"),
        # Where it was asked, so the UI can say "he asked on WhatsApp" rather than
        # implying the founder missed something in an app they never opened.
        "asked_on": sorted((row.get("channel_ref") or {}).keys()),
    }


def _scheduling(row: dict) -> dict:
    """One meeting being arranged, as the founder needs to read it.

    The offered times travel with it. Without them the card says "waiting on Ritu" and the
    obvious next question - waiting on her to pick WHAT? - sends them to their sent mail,
    which is the errand this page exists to remove.
    """
    return {
        "id": row.get("id"),
        "contact": row.get("contact_name") or row.get("contact_email"),
        "address": row.get("contact_email"),
        "purpose": row.get("purpose"),
        "options": row.get("options") or [],
        "timezone": row.get("timezone"),
        "duration_minutes": row.get("duration_minutes"),
        "round": row.get("round") or 1,
        "expires_at": row.get("expires_at"),
        "asked_at": row.get("updated_at") or row.get("created_at"),
    }


@router.get("/inbox")
def inbox(limit: int = 30, auth: dict = Depends(get_current_user_with_session)):
    """The feed, plus what Alex is still waiting to hear back on.

    Both parts are best-effort and independent: open_questions arrives with migration 083,
    and a workspace that hasn't run it yet must still see its briefings rather than an
    empty page.
    """
    company_id = auth["session"]["active_company_id"]

    items: list = []
    try:
        from app.repositories.briefing_repository import BriefingRepository
        items = [_item(r) for r in BriefingRepository().list_recent(company_id, limit=limit)]
    except Exception as e:
        log.warning(f"alex inbox: briefings unreadable: {e}")

    waiting: list = []
    try:
        from app.repositories.open_question_repository import OpenQuestionRepository
        waiting = [_question(r) for r in
                   OpenQuestionRepository().unanswered(company_id, limit=10)]
    except Exception as e:
        log.debug(f"alex inbox: open questions unavailable: {e}")

    # People waiting on US - the other direction from `waiting_on_you`, which is what Alex
    # asked the founder. Best-effort like the rest: a workspace with no mailbox connected
    # simply has none, and that must not cost it the briefings.
    people: list = []
    try:
        from app.services.inbox.awaiting_reply_service import AwaitingReplyService
        people = AwaitingReplyService().with_context(company_id)
    except Exception as e:
        log.debug(f"alex inbox: awaiting replies unavailable: {e}")

    # Meetings Alex is mid-way through arranging. Belongs on this page rather than a
    # screen of its own: it is the same question the rest of the page answers - who is
    # waiting on whom - and an offer sitting unanswered for six days is exactly the kind
    # of thing that is invisible until somebody goes looking for it.
    scheduling: list = []
    try:
        from app.repositories.scheduling_request_repository import (
            SchedulingRequestRepository,
        )
        scheduling = [_scheduling(r) for r in
                      SchedulingRequestRepository().live(company_id, limit=10)]
    except Exception as e:
        log.debug(f"alex inbox: scheduling unavailable: {e}")

    return success(data={"waiting_on_you": waiting, "people_waiting": people,
                         "scheduling": scheduling, "items": items})


@router.post("/questions/{question_id}/answer")
def answer_question(question_id: str, body: AnswerQuestionRequest,
                    auth: dict = Depends(get_current_user_with_session)):
    """Answer here what Alex asked on Slack or WhatsApp.

    The answer is not just filed - it is run through Alex, exactly as a reply in the Slack
    thread would be, so it becomes tasks and commitments rather than a stored sentence
    nobody reads. Recording the answer first means a slow or failed agent run still closes
    the question: being asked the same thing twice is the failure this whole table exists
    to prevent.
    """
    company_id = auth["session"]["active_company_id"]
    from app.repositories.open_question_repository import OpenQuestionRepository

    repo = OpenQuestionRepository()
    row = repo.answer(question_id, company_id, body.answer)
    if not row:
        return success(data={"answered": False,
                             "message": "That question is already closed."})

    try:
        from app.agents.ceo.agent import _invalidate_snapshot
        _invalidate_snapshot(company_id)
    except Exception as e:
        log.debug(f"alex answer: snapshot not invalidated: {e}")

    import threading
    threading.Thread(target=_capture, args=(company_id, row, body.answer),
                     daemon=True).start()
    return success(data={"answered": True,
                         "message": "Got it - Alex is turning that into follow-ups."})


def _capture(company_id: str, question: dict, answer: str) -> None:
    """Turn the answer into real records, in the background.

    Same framing the messaging gateway uses for a thread reply, for the same reason: on its
    own, "went well, pricing by Friday" is a sentence about nothing.
    """
    # First, give the answer to whatever asked for it. Before the capture pass, because
    # this is the part that cannot be reconstructed later: an address the founder named
    # and we did not keep is a question they will be asked again.
    try:
        from app.services.question_answers import route_answer
        route_answer(company_id, question, answer)
    except Exception as e:
        log.warning(f"alex answer: routing failed: {e}")

    try:
        from app.agents.ceo.agent import CeoAgent
        from app.repositories.company_repository import CompanyRepository
        company = CompanyRepository().get_by_id(company_id)
        if not company:
            return
        label = question.get("subject_label") or "something you asked about"
        CeoAgent(company_id).run(company, history=[], user_message=(
            f"[The founder has just answered a question YOU asked them, unprompted, "
            f"about: {label}.\nWhat you asked was:\n{(question.get('question') or '')[:1200]}"
            f"\n\nCapture the outcome: track_commitment for anything either side now owes, "
            f"create_task only where they clearly want work assigned and you know the "
            f"owner, record_decision if a call was made. Do NOT invent detail they did not "
            f"give you.]\n{answer}"
        ))
    except Exception as e:
        log.warning(f"alex answer capture failed: {e}")
