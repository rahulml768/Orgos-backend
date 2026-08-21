"""
Push captured leads into the company's CRM.

Zavorik AI is where a lead is captured and where the attribution lives - which campaign,
keyword or post produced this person, and what the agents concluded. The CRM is where
the sales team actually works, so a lead that never reaches it does not exist for them.

Neither side is a copy of the other: the CRM gets the person, we keep the story of how
they arrived. When no CRM is connected, nothing is lost - the lead simply stays here
until one is, which is the whole reason a local row exists at all.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.repositories.integration_repository import IntegrationRepository
from app.repositories.lead_repository import LeadRepository
from app.utils.provider_utils import is_provider_connected

log = get_logger(__name__)

# Ordered by how commonly they're the sales team's home. First connected one wins -
# a company with two CRMs connected has a bigger problem than we can guess our way out of.
_CRM_PROVIDERS = ("hubspot", "zoho_crm", "pipedrive", "salesforce")


class LeadSyncService:

    def __init__(self):
        self._integrations = IntegrationRepository()
        self._leads = LeadRepository()

    def connected_crm(self, company_id: str) -> str | None:
        for provider in _CRM_PROVIDERS:
            if is_provider_connected(self._integrations, company_id, provider):
                return provider
        return None

    async def push(self, company_id: str, lead: dict) -> dict:
        """Send one lead to the connected CRM. Returns what happened, honestly."""
        provider = self.connected_crm(company_id)
        if not provider:
            return {"synced": False, "reason": "no_crm_connected"}

        action = await self._contact_action(provider)
        if not action:
            return {"synced": False, "reason": f"no create-contact action for {provider}"}

        from app.services.integrations.integration_action_service import IntegrationActionService
        result = await IntegrationActionService().execute(
            company_id, provider, action, self._contact_props(provider, lead, action),
        )

        now = datetime.now(timezone.utc).isoformat()
        if not result.get("success"):
            err = str(result.get("error"))[:300]
            self._leads.update(lead["id"], company_id,
                               {"crm_provider": provider, "crm_error": err})
            log.warning(f"lead → {provider} failed: {err}")
            return {"synced": False, "reason": err, "provider": provider}

        ref = self._extract_ref(result.get("data"))
        self._leads.update(lead["id"], company_id, {
            "crm_provider": provider, "crm_ref": ref,
            "crm_synced_at": now, "crm_error": None,
        })
        log.info(f"lead {lead.get('email')} → {provider} ({ref or 'no id returned'})")
        return {"synced": True, "provider": provider, "crm_ref": ref}

    @staticmethod
    async def _contact_action(provider: str) -> str | None:
        """Find the connector's "make a contact/lead" action.

        Asks Pipedream for the provider's live action list rather than reading a fixed
        table: only a few connectors are mirrored in the static catalog, so a hardcoded
        lookup silently reports "unsupported" for CRMs that do in fact support this.
        """
        candidates: list[tuple[str, str]] = []      # (id, human name)
        try:
            from app.services.integrations.integration_service import IntegrationService
            for a in (await IntegrationService().list_provider_actions(provider) or []):
                candidates.append(((a.get("id") or "").lower(), (a.get("name") or "").lower()))
        except Exception as e:
            log.debug(f"live action list failed for {provider}: {e}")

        # Merge rather than replace: the live list comes back capped, and the action we
        # want may sit past the cut - the curated entry is the one we know works.
        from app.data.integration_catalog import FALLBACK_ACTIONS
        for a in (FALLBACK_ACTIONS.get(provider) or []):
            candidates.append(((a.get("id") or "").lower(), (a.get("name") or "").lower()))

        # Prefer a lead over a contact where a CRM distinguishes them - an inbound form
        # fill is a lead, and dropping it straight into contacts skips their pipeline.
        for want in ("create-lead", "add-lead", "create-or-update-lead", "create-contact",
                     "create-or-update-contact", "add-person", "add-contact",
                     "create-person", "create-object"):
            spaced = want.replace("-", " ")
            for aid, name in candidates:
                if want in aid or spaced in name:
                    return aid or None
        return None

    @staticmethod
    def _contact_props(provider: str, lead: dict, action: str = "") -> dict:
        """Field names differ per CRM, so send the common spellings and let the
        connector take the ones it recognises rather than guessing wrong for all."""
        name = (lead.get("name") or "").strip()
        first, _, last = name.partition(" ")
        note_bits = [lead.get("message"), lead.get("source_detail")]
        utm = lead.get("utm") or {}
        if utm:
            note_bits.append("utm: " + ", ".join(f"{k}={v}" for k, v in utm.items()))
        note = " | ".join(b for b in note_bits if b)

        extra = {}
        if "create-object" in action:
            # Zoho writes every record type through one action, so the module has to
            # be named or the lead lands as an untyped object.
            extra = {"module": "Leads", "moduleType": "Leads"}

        return {k: v for k, v in {
            **extra,
            "email": lead.get("email"),
            "firstname": first or name or None,
            "first_name": first or name or None,
            "First_Name": first or name or None,
            "lastname": last or None,
            "last_name": last or None,
            "Last_Name": last or name or None,
            "phone": lead.get("phone"),
            "company": lead.get("company_name"),
            "Company": lead.get("company_name"),
            "lead_source": lead.get("source"),
            "Lead_Source": lead.get("source"),
            "description": note or None,
        }.items() if v}

    @staticmethod
    def _extract_ref(data) -> str | None:
        if isinstance(data, dict):
            for key in ("id", "Id", "contactId", "vid", "record_id"):
                if data.get(key):
                    return str(data[key])
            for nested in ("data", "result", "contact"):
                inner = data.get(nested)
                if isinstance(inner, list) and inner and isinstance(inner[0], dict):
                    return str(inner[0].get("id") or inner[0].get("Id") or "") or None
                if isinstance(inner, dict) and (inner.get("id") or inner.get("Id")):
                    return str(inner.get("id") or inner.get("Id"))
        return None
