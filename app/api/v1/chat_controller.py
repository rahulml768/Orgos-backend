import json
import asyncio
from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import StreamingResponse
from app.schemas.chat_schema import (
    SendMessageRequest, SaveMemoryRequest, ExecuteActionRequest,
    ResumeAfterConnectRequest, WorkflowIntakeSubmitRequest, HireTermsIntakeSubmitRequest,
    HiringProcessIntakeSubmitRequest, WorkflowPlanApproveRequest,
    MessageFeedbackRequest, PinSessionRequest,
)
from app.core.container import container
from app.core.dependencies import (
    get_current_user_with_session, get_rbac_context, require_alex_chat, require_permission,
)
from app.core.exceptions import ForbiddenException
from app.services.company.rbac_service import RbacService
from app.core.response import success, error
from app.core.logger import get_logger

router = APIRouter(prefix="/chat", tags=["chat"])
log = get_logger(__name__)


def _guard_thread(rbac: dict, company_id: str, session_id: str | None) -> None:
    """A thread is only as open as whoever is on the other end of it.

    Alex acts for the whole company, so a thread with him needs chat.alex - and so does a
    message with no thread, or one this company does not own, because the chat service
    answers both by opening a new thread with Alex. A thread with one employee needs
    chat.employees and that employee's department: the same check as opening the chat from
    the Departments page.

    Every route that reads or writes a thread goes through this one check. The message
    routes come in pairs (plain and streamed), and a guard on one of a pair is no guard.
    """
    row = container.chat.session_row(session_id, company_id) if session_id else None
    employee_id = (row or {}).get("employee_id")
    if not employee_id:
        require_permission(rbac, "chat.alex")
        return
    require_permission(rbac, "chat.employees")
    try:
        container.employee_chat.assert_access(company_id, employee_id, rbac)
    except ValueError as e:
        raise ForbiddenException(str(e))


def _guard_department(rbac: dict, department_id: str | None) -> None:
    if rbac.get("is_full_access"):
        return
    if department_id not in (rbac.get("department_ids") or []):
        raise ForbiddenException("You can only work with your own department")


def _requester(auth: dict, rbac: dict) -> dict | None:
    """Who is talking, for the employee they talk to. None for owners and admins, whom the
    agents already address as the founder; anyone else is a teammate with a scope."""
    if rbac.get("is_full_access"):
        return None
    profile = auth.get("profile") or {}
    name = " ".join(p for p in (profile.get("first_name"), profile.get("last_name")) if p)
    return {
        "name": name or (auth.get("email") or "a teammate"),
        "department_ids": list(rbac.get("department_ids") or []),
        "departments": [d.get("name") for d in (rbac.get("departments") or []) if d.get("name")],
        "approver": bool(rbac.get("is_department_authority")),
    }

# Render (and most reverse proxies) idle-drop SSE if nothing is written for ~30–60s.
# Agent work can be silent that long; pump a comment-frame heartbeat regardless.
# Keep under ~15s — hire drafts often pause on one LLM call with no orch events.
_SSE_KEEPALIVE_S = 5.0


def _sse_json(event: dict) -> str:
    try:
        return json.dumps(event, default=str)
    except Exception:
        return json.dumps({"type": "error", "message": "event serialization failed"})


async def _sse_with_heartbeat(event_iter):
    """Yield SSE frames from an async event iterator, with idle keepalives."""
    q: asyncio.Queue = asyncio.Queue()

    async def _produce():
        try:
            async for event in event_iter:
                await q.put(("event", event))
        except Exception as e:
            log.error(f"SSE stream error: {e}")
            await q.put(("error", e))
        finally:
            await q.put(("done", None))

    producer = asyncio.create_task(_produce())
    try:
        while True:
            try:
                kind, payload = await asyncio.wait_for(q.get(), timeout=_SSE_KEEPALIVE_S)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
                continue
            if kind == "done":
                break
            if kind == "error":
                yield f"data: {_sse_json({'type': 'error', 'message': str(payload)})}\n\n"
                break
            yield f"data: {_sse_json(payload)}\n\n"
            await asyncio.sleep(0)
    finally:
        if not producer.done():
            producer.cancel()
            try:
                await producer
            except (asyncio.CancelledError, Exception):
                pass
        yield "data: [DONE]\n\n"


def _sse_response(generate):
    return StreamingResponse(
        generate,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get("/sessions")
def list_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    if RbacService().has_permission(rbac, "chat.alex"):
        page = container.chat.get_sessions(company_id, limit=limit, offset=offset)
    else:
        # Someone who cannot talk to Alex still talks to their own team. Their list is those
        # threads and nothing else - not Alex's, and not another department's.
        require_permission(rbac, "chat.employees")
        page = container.chat.get_sessions(
            company_id, limit=limit, offset=offset,
            department_ids=list(rbac.get("department_ids") or []),
        )
    return success(data=page)


@router.post("/sessions")
def create_session(
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_alex_chat),
):
    company_id = auth["session"]["active_company_id"]
    session = container.chat.create_session(company_id)
    return success(data=session, status_code=201)


@router.patch("/sessions/{session_id}/pin")
def pin_session(
    body: PinSessionRequest,
    session_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    _guard_thread(rbac, company_id, session_id)
    row = container.chat.set_pinned(session_id, company_id, body.pinned)
    if row is None:
        return error("Chat not found", status_code=404)
    return success(data={"id": session_id, "pinned_at": row.get("pinned_at")})


@router.get("/sessions/{session_id}/messages")
def get_messages(
    session_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    _guard_thread(rbac, company_id, session_id)
    messages = container.chat.get_session_messages(session_id, company_id)
    from app.services.company.growth_plan_service import recover_pending
    recover_pending(company_id, session_id, messages)
    return success(data=messages)


@router.post("/message")
def send_message(
    body: SendMessageRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    company = auth["session"].get("companies") or {}
    _guard_thread(rbac, company_id, body.session_id)
    result = container.chat.send_message(
        company_id=company_id,
        company=company,
        user_message=body.message,
        session_id=body.session_id,
        requester=_requester(auth, rbac),
    )
    return success(data=result)


@router.post("/memory")
def save_memory(
    body: SaveMemoryRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    company_id = auth["session"]["active_company_id"]
    _guard_thread(rbac, company_id, body.session_id)
    saved = container.chat.save_to_memory(
        company_id=company_id,
        content=body.content,
        session_id=body.session_id,
    )
    return success(data=saved, message="Saved to memory")


@router.post("/feedback")
def message_feedback(
    body: MessageFeedbackRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """Thumbs up/down on a reply → a durable lesson in Alex's memory.

    A rating that only increments a counter teaches nobody anything. A thumbs-down means
    the answer missed, and the useful thing to keep is WHY - so we let the model name the
    specific failure and store that as a 'learning', the same shape remember_preference
    writes, which is loaded into Alex's prompt every turn.
    """
    company_id = auth["session"]["active_company_id"]
    _guard_thread(rbac, company_id, body.session_id)
    saved = container.chat.record_feedback(
        company_id=company_id,
        verdict=body.verdict,
        content=body.content,
        session_id=body.session_id,
    )
    return success(data=saved, message="Thanks - noted")


@router.post("/message/stream")
async def send_message_stream(
    body: SendMessageRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """SSE endpoint - streams tokens one by one via text/event-stream."""
    company_id = auth["session"]["active_company_id"]
    company = auth["session"].get("companies") or {}
    _guard_thread(rbac, company_id, body.session_id)
    requester = _requester(auth, rbac)

    async def events():
        async for event in container.chat.send_message_stream(
            company_id=company_id,
            company=company,
            user_message=body.message,
            session_id=body.session_id,
            documents_enabled=body.documents_enabled,
            auto_mode=body.auto_mode,
            local_time=body.local_time,
            confirm_agent_creation=body.confirm_agent_creation,
            requester=requester,
        ):
            yield event

    return _sse_response(_sse_with_heartbeat(events()))


@router.post("/execute")
async def execute_action(
    body: ExecuteActionRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """Execute a tool action the founder has confirmed (works for any provider)."""
    company_id = auth["session"]["active_company_id"]
    # A confirmation belongs to the thread that proposed it, so it is open to whoever may
    # use that thread - and with no thread, only to someone who may act as the company.
    _guard_thread(rbac, company_id, body.session_id)
    # Claimed in the thread before anything is sent, and the outcome written back to it -
    # see services/integrations/chat_action_ledger.py.
    import asyncio
    from app.services.integrations.chat_action_ledger import ChatActionLedger
    ledger, claim = None, None
    if body.session_id:
        try:
            ledger = ChatActionLedger()
            claim = await asyncio.to_thread(
                ledger.begin, body.session_id, body.provider, body.action_name, body.props)
        except Exception as e:      # the ledger is a record; failing to read it must not block a send
            log.warning(f"chat action claim unavailable: {e}")
            ledger, claim = None, None
    if claim and claim.state == "sent":
        return success(data={"success": True, "already_sent": True, "message": claim.note})
    if claim and claim.state == "sending":
        return success(data={"success": False, "in_flight": True,
                             "error": "This is already being sent - give it a moment."})
    result = await container.integration_action.execute(
        company_id=company_id,
        provider=body.provider,
        action_name=body.action_name,
        props=body.props,
    )
    if ledger and claim:
        await asyncio.to_thread(ledger.finish, claim, body.session_id, body.provider,
                                body.action_name, body.props, result)

    # A human just said yes to these exact words. That is the only evidence that can
    # earn "don't ask me again" - so it is recorded HERE, at the confirmation, and only
    # when the send actually succeeded. Recording an attempt that failed would count a
    # message nobody received as approval of it.
    if result.get("success"):
        try:
            from app.services.workflow.playbook_service import PlaybookService
            offer = PlaybookService().record_approval(
                company_id, provider=body.provider, action_name=body.action_name,
                props=body.props, playbook_id=body.playbook_id,
            )
            if offer.get("suggest"):
                # Offered, never applied. Nothing here switches automation on.
                result["playbook_offer"] = {
                    "times": offer["times"],
                    "provider": body.provider,
                    "action_name": body.action_name,
                    "message": (
                        f"You've approved this same wording {offer['times']} times. Want me "
                        f"to save it as a playbook - and send it automatically next time?"
                    ),
                }
        except Exception as e:
            log.warning(f"approval not recorded for playbook learning: {e}")

    return success(data=result)


@router.post("/resume-after-connect")
async def resume_after_connect(
    body: ResumeAfterConnectRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """SSE - auto-continue a blocked chat task after the user connects a tool."""
    company_id = auth["session"]["active_company_id"]
    company = auth["session"].get("companies") or {}
    _guard_thread(rbac, company_id, body.session_id)
    requester = _requester(auth, rbac)

    async def events():
        async for event in container.chat.resume_after_connect_stream(
            company_id=company_id,
            company=company,
            session_id=body.session_id,
            provider=body.provider,
            documents_enabled=body.documents_enabled,
            auto_mode=body.auto_mode,
            requester=requester,
        ):
            yield event

    return _sse_response(_sse_with_heartbeat(events()))


@router.post("/workflow-intake")
def submit_workflow_intake(
    body: WorkflowIntakeSubmitRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """Start a workflow from the chat intake form after user fills required fields."""
    company_id = auth["session"]["active_company_id"]
    _guard_thread(rbac, company_id, body.session_id)
    _guard_department(rbac, body.department_id)
    try:
        result = container.chat.submit_workflow_intake(
            company_id=company_id,
            department_id=body.department_id,
            slug=body.slug,
            inputs=body.inputs,
            session_id=body.session_id,
        )
    except ValueError as e:
        return error(str(e), status_code=400)
    except Exception as e:
        log.error(f"workflow-intake error: {e}")
        return error(str(e), status_code=500)
    return success(data=result, message="Workflow started")


@router.post("/hire-terms-intake")
def submit_hire_terms_intake(
    body: HireTermsIntakeSubmitRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """Save location/comp (and optional fields) from the chat hire-terms form."""
    company_id = auth["session"]["active_company_id"]
    _guard_thread(rbac, company_id, body.session_id)
    try:
        result = container.chat.submit_hire_terms_intake(
            company_id=company_id,
            requisition_id=body.requisition_id,
            inputs=body.inputs or {},
            session_id=body.session_id,
        )
    except ValueError as e:
        return error(str(e), status_code=400)
    except Exception as e:
        log.error(f"hire-terms-intake error: {e}")
        return error(str(e), status_code=500)
    return success(data=result, message="Hire terms saved")


@router.post("/hiring-process-intake")
def submit_hiring_process_intake(
    body: HiringProcessIntakeSubmitRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """Attach the owner's hiring steps to a role - the gate the job post waits behind."""
    company_id = auth["session"]["active_company_id"]
    _guard_thread(rbac, company_id, body.session_id)
    try:
        result = container.chat.submit_hiring_process_intake(
            company_id=company_id,
            requisition_id=body.requisition_id,
            steps=body.steps or [],
            name=body.name or "",
            save_as_default=bool(body.save_as_default),
            session_id=body.session_id,
        )
    except ValueError as e:
        return error(str(e), status_code=400)
    except Exception as e:
        log.error(f"hiring-process-intake error: {e}")
        return error(str(e), status_code=500)
    return success(data=result, message="Hiring steps saved")


@router.post("/workflow-plan/approve")
def approve_workflow_plan(
    body: WorkflowPlanApproveRequest,
    auth: dict = Depends(get_current_user_with_session),
    rbac: dict = Depends(get_rbac_context),
):
    """Approve a Now Assist workflow plan and start execution."""
    company_id = auth["session"]["active_company_id"]
    _guard_thread(rbac, company_id, body.session_id)
    _guard_department(rbac, body.department_id)
    try:
        result = container.chat.approve_workflow_plan(
            company_id=company_id,
            department_id=body.department_id,
            plan=body.plan,
            session_id=body.session_id,
        )
    except ValueError as e:
        return error(str(e), status_code=400)
    except Exception as e:
        log.error(f"workflow-plan approve error: {e}")
        return error(str(e), status_code=500)
    return success(data=result, message="Workflow started")
