from fastapi import APIRouter, Depends
from app.core.container import container
from app.core.dependencies import get_current_user_with_session, require_alex_chat
from app.core.response import success

# The briefing is Alex's company-wide check-in, so it goes to whoever may talk to Alex.
router = APIRouter(prefix="/briefings", tags=["briefings"], dependencies=[Depends(require_alex_chat)])


@router.get("/latest")
def latest_briefing(auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    briefing = container.briefing.get_latest(company_id)
    return success(data=briefing)


@router.post("/generate")
def generate_briefing(auth: dict = Depends(get_current_user_with_session)):
    """Manual trigger - generate a fresh briefing now (always, even if empty)."""
    company_id = auth["session"]["active_company_id"]
    user_id = auth["user_id"]
    briefing = container.briefing.generate(company_id, user_id, force=True)
    return success(data=briefing)
