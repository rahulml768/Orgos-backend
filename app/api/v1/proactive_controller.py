"""
Manual triggers for the self-initiated passes (proactive check-in, weekly review).

They normally fire on the heartbeat — daily at the briefing hour, the review on Fridays.
These endpoints let the founder (or a demo) run one on demand instead of waiting for the
clock. Each runs in the background because a full pass — especially the weekly review,
which pulls a standup + goals + opportunities — takes longer than a request should hold;
the result lands where it always does: Slack, email, and the in-app briefing.
"""

import threading

from fastapi import APIRouter, Depends

from app.core.dependencies import get_current_user_with_session
from app.core.response import success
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
    """Run the daily proactive check-in now. Result posts to Slack + email + in-app."""
    company_id = auth["session"]["active_company_id"]
    from app.services.proactive_service import ProactiveService
    _run_bg(ProactiveService().run_for_company, company_id)
    return success(data={"status": "started",
                         "message": "Proactive check-in running — the result will arrive in "
                                    "Slack, your inbox, and the in-app briefing shortly."})


@router.post("/weekly")
def run_weekly(auth: dict = Depends(get_current_user_with_session)):
    """Run the weekly review now. Result posts to Slack + email + in-app."""
    company_id = auth["session"]["active_company_id"]
    from app.services.proactive_service import ProactiveService
    _run_bg(ProactiveService().run_weekly_for_company, company_id)
    return success(data={"status": "started",
                         "message": "Weekly review running — it pulls a full standup + goals + "
                                    "opportunities, so give it a minute; it'll land in Slack, "
                                    "your inbox, and the in-app briefing."})
