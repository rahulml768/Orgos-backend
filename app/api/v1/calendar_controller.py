from fastapi import APIRouter, Depends, Path, Query
from typing import Optional

from app.schemas.calendar_schema import CreateCalendarItemRequest, UpdateCalendarItemRequest
from app.core.container import container
from app.core.dependencies import get_current_user_with_session
from app.core.response import success, error

router = APIRouter(prefix="/calendar", tags=["calendar"])


@router.get("/items")
def list_calendar_items(
    start: str = Query(..., description="ISO datetime range start"),
    end: str = Query(..., description="ISO datetime range end"),
    status: Optional[str] = Query(None),
    content_type: Optional[str] = Query(None),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    items = container.calendar.list_range(
        company_id, start, end, status=status, content_type=content_type,
    )
    return success(data=items)


@router.get("/items/{item_id}")
def get_calendar_item(
    item_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    item = container.calendar.get_item(company_id, item_id)
    if not item:
        return error("Item not found", status_code=404)
    return success(data=item)


@router.post("/items")
def create_calendar_item(
    body: CreateCalendarItemRequest,
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    try:
        item = container.calendar.create_item(company_id, body.model_dump(exclude_none=True))
    except ValueError as e:
        return error(str(e), status_code=400)
    return success(data=item, status_code=201)


@router.patch("/items/{item_id}")
def update_calendar_item(
    body: UpdateCalendarItemRequest,
    item_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    try:
        item = container.calendar.update_item(
            company_id, item_id, body.model_dump(exclude_none=True),
        )
    except ValueError as e:
        return error(str(e), status_code=404)
    return success(data=item)


@router.delete("/items/{item_id}")
def delete_calendar_item(
    item_id: str = Path(...),
    auth: dict = Depends(get_current_user_with_session),
):
    company_id = auth["session"]["active_company_id"]
    try:
        container.calendar.delete_item(company_id, item_id)
    except ValueError as e:
        return error(str(e), status_code=404)
    return success(message="Deleted")


# ── Google Calendar: one diary, two places ────────────────────────────────────
# Connect / Sync / Disconnect live here rather than with the generic integrations because
# what they do is calendar work: the connection is only interesting for what it puts in
# and takes out of this calendar.


@router.post("/hold")
def hold_upcoming(
    resume: bool = Query(default=False, description="true puts held slots back"),
    auth: dict = Depends(get_current_user_with_session),
):
    """Hold every upcoming slot, or release them.

    One switch because the moment this is wanted - connecting an account, going away,
    something looking wrong - is never about one post, and holding twenty-seven of them
    by hand is not a stop button.
    """
    company_id = auth["session"]["active_company_id"]
    try:
        out = container.calendar.hold_upcoming(company_id, resume=resume)
    except ValueError as e:
        return error(str(e), status_code=400)
    verb = "released" if resume else "held"
    return success(data=out, message=f"{out['changed']} slot(s) {verb}")


@router.get("/google/status")
def google_calendar_status(auth: dict = Depends(get_current_user_with_session)):
    """Whether it is connected, whose account, and when it last reconciled."""
    from app.services.scheduling.google_calendar_oauth_service import GoogleCalendarOAuthService

    return success(data=GoogleCalendarOAuthService().status(
        auth["session"]["active_company_id"]))


@router.post("/google/sync")
async def google_calendar_sync(
    direction: str = Query("both", description="both | in | out"),
    auth: dict = Depends(get_current_user_with_session),
):
    """Pull the Google diary in and push this workspace's meetings out.

    Safe to run repeatedly: rows are matched on the provider's own event id, so a second
    press reconciles rather than duplicating.
    """
    from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService

    result = await GoogleCalendarSyncService().sync(
        auth["session"]["active_company_id"],
        direction=direction if direction in ("both", "in", "out") else "both")
    if result.get("error"):
        return error(result["error"], code=result.get("code"), status_code=400)
    return success(data=result, message="Calendar synced")


@router.delete("/google")
async def google_calendar_disconnect(auth: dict = Depends(get_current_user_with_session)):
    """Hand the grant back to Google and take its diary back out of this calendar.

    Meetings this workspace created are LEFT in Google - other people hold them in their
    own calendars, and some have accepted. Only imported copies are removed here.
    """
    from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService

    result = await GoogleCalendarSyncService().disconnect(
        auth["session"]["active_company_id"])
    return success(data=result, message="Google Calendar disconnected")
