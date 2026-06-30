from fastapi import APIRouter, Depends, Path

from app.schemas.discussion_schema import CreateChannelRequest, PostMessageRequest
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error

router = APIRouter(prefix="/discussions", tags=["discussions"])


@router.get("/channels")
def list_channels(auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    channels = container.discussion.list_channels(company_id)
    return success(data=channels)


@router.post("/channels")
def create_channel(
    body: CreateChannelRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    try:
        ch = container.discussion.create_channel(
            company_id, body.name, body.department_id,
        )
    except ValueError as e:
        return error(str(e), status_code=400)
    return success(data=ch, status_code=201)


@router.get("/channels/{channel_id}/members")
def list_members(
    channel_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    try:
        members = container.discussion.list_channel_members(company_id, channel_id)
    except ValueError as e:
        return error(str(e), status_code=404)
    return success(data=members)


@router.get("/channels/{channel_id}/messages")
def list_messages(
    channel_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    try:
        messages = container.discussion.get_messages(company_id, channel_id)
    except ValueError as e:
        return error(str(e), status_code=404)
    return success(data=messages)


@router.post("/channels/{channel_id}/messages")
def post_message(
    body: PostMessageRequest,
    channel_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    user = auth.get("user") or {}
    name = user.get("first_name") or user.get("email", "You").split("@")[0]
    try:
        result = container.discussion.post_message(
            company_id, channel_id, body.content, user_name=name,
        )
    except ValueError as e:
        return error(str(e), status_code=400)
    return success(data=result)
