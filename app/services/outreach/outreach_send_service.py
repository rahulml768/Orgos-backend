"""
Where an outreach email actually leaves from.

Two very different routes, and picking the wrong one is expensive:

  SEQUENCE PLATFORM (Instantly, Lemlist, Reply.io, Apollo) - the right route for cold
  outreach. They own the parts that decide whether mail lands at all: inbox rotation,
  domain warmup, throttling, bounce handling, and stopping a sequence the moment
  someone replies. Zavorik AI decides WHO to contact and WHAT to say; delivery is a
  specialist problem and doing it ourselves burns the company's sending domain.

  GMAIL - correct only for genuinely one-off, personally written mail from an already
  warm mailbox. It has no warmup, no rotation, and bulk unsolicited sending through it
  risks the account the founder actually runs their business on.

So the platform is preferred whenever one is connected, and Gmail is used knowingly,
with the tradeoff stated rather than hidden.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.repositories.integration_repository import IntegrationRepository
from app.utils.provider_utils import is_provider_connected

log = get_logger(__name__)

# Ordered by how squarely each is built for cold outreach at volume.
_SEQUENCE_PLATFORMS = ("instantly", "lemlist", "reply_io", "apollo")

# Verified action per platform, and the field each expects for the campaign it goes into.
_PUSH_ACTION = {
    "instantly": ("instantly-add-lead-campaign", "campaign"),
    "lemlist": ("lemlist-add-lead-to-campaign", "campaignId"),
    "reply_io": ("reply_io-create-and-push-to-campaign", "campaignId"),
    "apollo": ("apollo_io-add-contacts-to-sequence", "sequence_id"),
}


class OutreachSendService:

    def __init__(self):
        self._integrations = IntegrationRepository()

    def connected_platform(self, company_id: str) -> str | None:
        for p in _SEQUENCE_PLATFORMS:
            if is_provider_connected(self._integrations, company_id, p):
                return p
        return None

    def route(self, company_id: str) -> dict:
        """Which route this company's outreach should take, and why."""
        platform = self.connected_platform(company_id)
        if platform:
            return {"route": "sequence", "provider": platform,
                    "why": f"{platform} is connected - it handles warmup, rotation and "
                           "reply detection"}
        if is_provider_connected(self._integrations, company_id, "gmail"):
            return {"route": "gmail", "provider": "gmail",
                    "why": "no outreach platform connected. Gmail is fine for a handful of "
                           "personally written emails from a warm mailbox, but it has no "
                           "warmup or inbox rotation - sending cold email in volume through "
                           "it risks the mailbox the business runs on"}
        return {"route": "none", "provider": None,
                "why": "nothing is connected that can send email"}

    async def push_to_sequence(self, company_id: str, provider: str, lead: dict,
                               campaign_id: str) -> dict:
        """Add one person to a campaign the platform then runs on its own schedule."""
        entry = _PUSH_ACTION.get(provider)
        if not entry:
            return {"success": False, "error": f"no push action known for {provider}"}
        action, campaign_field = entry
        if not campaign_id:
            return {"success": False,
                    "error": f"a {provider} campaign id is required - the platform sends on its "
                             "own schedule, so the campaign decides timing and follow-ups"}

        name = (lead.get("name") or "").strip()
        first, _, last = name.partition(" ")
        props = {k: v for k, v in {
            campaign_field: campaign_id,
            "email": lead.get("email"),
            "firstName": first or name or None,
            "first_name": first or name or None,
            "lastName": last or None,
            "last_name": last or None,
            "companyName": lead.get("company_name"),
            "company_name": lead.get("company_name"),
        }.items() if v}

        from app.services.integrations.integration_action_service import IntegrationActionService
        result = await IntegrationActionService().execute(company_id, provider, action, props)
        if not result.get("success"):
            log.warning(f"[outreach] {provider} push failed: {result.get('error')}")
            return {"success": False, "error": result.get("error"), "provider": provider}
        log.info(f"[outreach] {lead.get('email')} added to {provider} campaign {campaign_id}")
        return {"success": True, "provider": provider, "campaign_id": campaign_id,
                "message": f"Added to the {provider} campaign - it will send and follow up "
                           "on its own schedule."}
