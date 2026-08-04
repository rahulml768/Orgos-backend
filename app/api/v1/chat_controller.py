import json
import asyncio
from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import StreamingResponse
from app.schemas.chat_schema import (
    SendMessageRequest, SaveMemoryRequest, ExecuteActionRequest,
    ResumeAfterConnectRequest, WorkflowIntakeSubmitRequest, HireTermsIntakeSubmitRequest,
    WorkflowPlanApproveRequest,
    MessageFeedbackRequest,
)
from app.core.container import container
from app.core.dependencies import get_current_user_with_session, require_alex_chat
from app.core.response import success, error
from app.core.logger import get_logger

router = APIRouter(prefix="/chat", tags=["chat"])
log = get_logger(__name__)


@router.get("/sessions")
def list_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_alex_chat),
):
    company_id = auth["session"]["active_company_id"]
    page = container.chat.get_sessions(company_id, limit=limit, offset=offset)
    return success(data=page)


@router.post("/sessions")
def create_session(
    auth: dict = Depends(get_current_user_with_session),
    _rbac: dict = Depends(require_alex_chat),
):
    company_id = auth["session"]["active_company_id"]
    session = container.chat.create_session(company_id)
    return success(data=session, status_code=201)


@router.get("/sessions/{session_id}/messages")
def get_messages(
    session_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    messages = container.chat.get_session_messages(session_id, company_id)
    return success(data=messages)


@router.post("/message")
def send_message(
    body: SendMessageRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    company = auth["session"].get("companies") or {}
    result = container.chat.send_message(
        company_id=company_id,
        company=company,
        user_message=body.message,
        session_id=body.session_id,
    )
    return success(data=result)


@router.post("/memory")
def save_memory(
    body: SaveMemoryRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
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
):
    """Thumbs up/down on a reply → a durable lesson in Alex's memory.

    A rating that only increments a counter teaches nobody anything. A thumbs-down means
    the answer missed, and the useful thing to keep is WHY - so we let the model name the
    specific failure and store that as a 'learning', the same shape remember_preference
    writes, which is loaded into Alex's prompt every turn.
    """
    company_id = auth["session"]["active_company_id"]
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
    _rbac: dict = Depends(require_alex_chat),
):
    """SSE endpoint - streams tokens one by one via text/event-stream."""
    company_id = auth["session"]["active_company_id"]
    company = auth["session"].get("companies") or {}

    async def generate():
        try:
            async for event in container.chat.send_message_stream(
                company_id=company_id,
                company=company,
                user_message=body.message,
                session_id=body.session_id,
                documents_enabled=body.documents_enabled,
                auto_mode=body.auto_mode,
                local_time=body.local_time,
                confirm_agent_creation=body.confirm_agent_creation,
            ):
                yield f"data: {json.dumps(event)}\n\n"
                # Comment-frame keepalives are ignored by EventSource clients but
                # refresh intermediary idle timers when the payload is sparse.
                if event.get("type") == "status":
                    yield ": keepalive\n\n"
                await asyncio.sleep(0)  # flush chunk to client (avoid buffering burst)
        except Exception as e:
            log.error(f"SSE stream error: {e}")
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"
        finally:
            yield "data: [DONE]\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/execute")
async def execute_action(
    body: ExecuteActionRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    """Execute a confirmed tool action via Pipedream (works for any provider)."""
    company_id = auth["session"]["active_company_id"]
    result = await container.integration_action.execute(
        company_id=company_id,
        provider=body.provider,
        action_name=body.action_name,
        props=body.props,
    )
    return success(data=result)


@router.post("/resume-after-connect")
async def resume_after_connect(
    body: ResumeAfterConnectRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    """SSE - auto-continue a blocked chat task after the user connects a tool."""
    company_id = auth["session"]["active_company_id"]
    company = auth["session"].get("companies") or {}

    async def generate():
        try:
            async for event in container.chat.resume_after_connect_stream(
                company_id=company_id,
                company=company,
                session_id=body.session_id,
                provider=body.provider,
                documents_enabled=body.documents_enabled,
                auto_mode=body.auto_mode,
            ):
                yield f"data: {json.dumps(event)}\n\n"
                await asyncio.sleep(0)
        except Exception as e:
            log.error(f"Resume-after-connect stream error: {e}")
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"
        finally:
            yield "data: [DONE]\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/workflow-intake")
def submit_workflow_intake(
    body: WorkflowIntakeSubmitRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    """Start a workflow from the chat intake form after user fills required fields."""
    company_id = auth["session"]["active_company_id"]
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
):
    """Save location/comp (and optional fields) from the chat hire-terms form."""
    company_id = auth["session"]["active_company_id"]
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


@router.post("/workflow-plan/approve")
def approve_workflow_plan(
    body: WorkflowPlanApproveRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    """Approve a Now Assist workflow plan and start execution."""
    company_id = auth["session"]["active_company_id"]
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
