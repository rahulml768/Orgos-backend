"""Approvals on the founder's phone.

The counterpart to `slack_service`, and named to match it so a caller asking "put this
approval in front of them" reads the same either way. Slack is where a founder works;
WhatsApp is where they already are - and an approval is the one thing that genuinely cannot
proceed without them, so it is worth reaching both.

WHAT DIFFERS FROM SLACK, and none of it is cosmetic:

  A SENT MESSAGE CANNOT BE EDITED. Slack's card rewrites itself into its own outcome, which
  is what stops it looking pending forever. Here the buttons stay on screen after a tap, so
  the outcome arrives as a new message and the decision path has to expect a second tap.

  META'S 24-HOUR RULE. Free-form messages are only allowed within a day of the founder's
  last message to us. Outside that window this is REJECTED - so a workspace whose founder
  has not written in a week gets nothing here, and Slack, email and the app are what carry
  the approval. Sending reliably outside the window needs a Meta-approved template, which
  is a setup step on their side, not something this code can work around.

  THERE IS NO CHANNEL. Slack posts to a room the whole team can see. This goes to one
  person's phone - the company owner - because that is the only identity WhatsApp gives us
  and the only one the decision path can check on the way back in.

FIRE AND FORGET. Nothing here may raise: an approval that failed to reach WhatsApp is still
in the app and still in Slack, and taking down the request that created it would turn a
missed notification into lost work.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

#: What the buttons say. Two, not three: Meta allows three and the temptation is to add
#: "Open in app", which is not a decision and would sit next to two that are - the one
#: shaped like an escape hatch is the one that gets tapped.
APPROVE_LABEL = "Approve"
REJECT_LABEL = "Reject"

#: Body room. Meta's own limit is 1024 and the adapter truncates to it; this is smaller on
#: purpose, because the body of an approval is read on a phone with two buttons under it and
#: a wall of text pushes them off the screen. The detail lives in the app.
BODY_ROOM = 700


def post_approval_card(company_id: str, *, approval_id: str, title: str,
                       risk: str = "", detail: str = "") -> bool:
    """Put an approval on the owner's phone with Approve/Reject buttons.

    Returns True only if Meta accepted it. False covers every ordinary reason it did not -
    not configured, no phone on the profile, outside the 24-hour window - and the caller
    treats all of them the same way, because the approval is already visible elsewhere.
    """
    if not (company_id and approval_id and title):
        return False
    try:
        from app.messaging.adapters.whatsapp import (button_id, configured, send_buttons,
                                                     sent_message_id)
        if not configured():
            log.debug("whatsapp approval: not configured - nothing sent")
            return False

        phone = _owner_phone(company_id)
        if not phone:
            log.debug(f"whatsapp approval: no phone for the owner of {str(company_id)[:8]}")
            return False

        res = send_buttons(
            phone, _body(title, risk, detail),
            [(button_id("approve", approval_id), APPROVE_LABEL),
             (button_id("reject", approval_id), REJECT_LABEL)],
        )
        if sent_message_id(res):
            return True
        err = ((res or {}).get("error") or {})
        # Warning rather than debug: an approval that reached nobody's phone for a week
        # looks exactly like one that was never meant to. Outside Meta's window this is
        # expected, and saying which it was is the point.
        log.warning(f"whatsapp approval not delivered - {err.get('message') or res}. "
                    f"Outside Meta's 24-hour window this is expected.")
        return False
    except Exception as e:
        log.warning(f"whatsapp approval card failed: {e}")
        return False


def _owner_phone(company_id: str) -> str:
    try:
        from app.repositories.company_repository import CompanyRepository
        from app.services.digest_delivery import owner_phone

        company = CompanyRepository().get_by_id(company_id)
        return owner_phone((company or {}).get("owner_id") or "")
    except Exception as e:
        log.debug(f"whatsapp approval: owner lookup failed: {e}")
        return ""


def _body(title: str, risk: str, detail: str) -> str:
    """What they read before deciding.

    The title leads because it is the decision; risk is named only when it is high, since a
    label on every message stops being information; and the detail is whatever the approval
    type could say for itself, trimmed - the full thing is in the app, and this has to leave
    room for the buttons.
    """
    lines = [f"*Approval needed*\n{title.strip()}"]
    if (risk or "").strip().lower() == "high":
        lines.append("Risk: high")
    if (detail or "").strip():
        lines.append(detail.strip())
    body = "\n\n".join(lines)
    return body if len(body) <= BODY_ROOM else body[:BODY_ROOM - 1].rstrip() + "…"
