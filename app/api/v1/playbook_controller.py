"""
Playbooks - approved wording, and the switch that lets it send without asking.

Every write here is the founder's own decision. Nothing in this file infers that something
should be automated, and nothing Alex does can reach it: `auto_send` moves only when a
person asks for it, which is the whole basis on which "don't ask me again" is safe to
agree to.

The listing matters as much as the switches. Automation nobody can see is how trust dies on
the first mistake - the founder needs one page that answers "what goes out without me?"
and lets them take it back in one click.
"""

from fastapi import APIRouter, Depends

from app.core.dependencies import get_current_user_with_session
from app.core.logger import get_logger
from app.core.response import success
from app.schemas.playbook_schema import (
    AutoSendRequest, SavePlaybookRequest,
)

router = APIRouter(prefix="/playbooks", tags=["playbooks"])
log = get_logger(__name__)


@router.get("")
def list_playbooks(auth: dict = Depends(get_current_user_with_session)):
    """Everything saved, so the founder can see what sends itself and stop it."""
    company_id = auth["session"]["active_company_id"]
    from app.repositories.playbook_repository import PlaybookRepository
    rows = PlaybookRepository().list_for_company(company_id)
    return success(data=[{
        "id": r.get("id"),
        "name": r.get("name"),
        "provider": r.get("provider"),
        "action_name": r.get("action_name"),
        "variables": r.get("variables") or [],
        "auto_send": bool(r.get("auto_send")),
        "times_used": r.get("times_used") or 0,
        "last_used_at": r.get("last_used_at"),
        "template": r.get("template") or {},
    } for r in rows])


@router.post("")
def save_playbook(body: SavePlaybookRequest,
                  auth: dict = Depends(get_current_user_with_session)):
    """Save wording the founder just approved.

    `auto_send` is accepted here because the caller is the founder pressing a button that
    says so. It is never derived from anything.
    """
    company_id = auth["session"]["active_company_id"]
    from app.services.workflow.playbook_service import PlaybookService
    row = PlaybookService().save_from_props(
        company_id, name=body.name, provider=body.provider,
        action_name=body.action_name, props=body.template, auto_send=body.auto_send)
    if not row:
        return success(data={"saved": False,
                             "message": f"“{body.name}” already exists - pick another name."})
    try:
        from app.agents.ceo.agent import _invalidate_snapshot
        _invalidate_snapshot(company_id)
    except Exception as e:
        log.debug(f"snapshot not invalidated after playbook save: {e}")
    return success(data={"saved": True, "id": row["id"], "name": row.get("name"),
                         "auto_send": bool(row.get("auto_send")),
                         "variables": row.get("variables") or []})


@router.patch("/{playbook_id}/auto-send")
def set_auto_send(playbook_id: str, body: AutoSendRequest,
                  auth: dict = Depends(get_current_user_with_session)):
    """Turn automatic sending on or off for one playbook.

    Off must be as easy as on - a founder who cannot revoke automation quickly will not
    grant it in the first place.
    """
    company_id = auth["session"]["active_company_id"]
    from app.repositories.playbook_repository import PlaybookRepository
    row = PlaybookRepository().set_auto_send(playbook_id, company_id, body.auto_send)
    if not row:
        return success(data={"updated": False, "message": "That playbook no longer exists."})
    try:
        from app.agents.ceo.agent import _invalidate_snapshot
        _invalidate_snapshot(company_id)
    except Exception as e:
        log.debug(f"snapshot not invalidated after auto-send change: {e}")
    log.info(f"playbook {playbook_id[:8]} auto_send -> {body.auto_send}")
    return success(data={"updated": True, "auto_send": bool(row.get("auto_send"))})


@router.delete("/{playbook_id}")
def delete_playbook(playbook_id: str,
                    auth: dict = Depends(get_current_user_with_session)):
    company_id = auth["session"]["active_company_id"]
    from app.repositories.playbook_repository import PlaybookRepository
    ok = PlaybookRepository().delete(playbook_id, company_id)
    try:
        from app.agents.ceo.agent import _invalidate_snapshot
        _invalidate_snapshot(company_id)
    except Exception as e:
        log.debug(f"snapshot not invalidated after playbook delete: {e}")
    return success(data={"deleted": ok})
