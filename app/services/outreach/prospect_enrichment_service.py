"""
Company → a person you can actually email.

Research produces target companies. Outreach needs a named human with a working
address. Nothing bridged the two, so prospect lists ended as spreadsheets: real work
that could never turn into a conversation.

Two providers do this, and they are used for what each is good at - Apollo finds
people by role, Hunter finds and verifies addresses. Verification matters more than
it looks: sending to dead addresses is what gets a sending domain blacklisted, so an
unverified address is marked as such rather than quietly passed along as fact.
"""

from __future__ import annotations
import re

from app.core.logger import get_logger
from app.repositories.integration_repository import IntegrationRepository
from app.repositories.lead_repository import LeadRepository
from app.utils.provider_utils import is_provider_connected

log = get_logger(__name__)

_FINDERS = ("apollo", "hunter")


def usable_email(value) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(
        r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", value.strip()))


class ProspectEnrichmentService:

    def __init__(self):
        self._integrations = IntegrationRepository()
        self._leads = LeadRepository()

    def available_provider(self, company_id: str) -> str | None:
        for p in _FINDERS:
            if is_provider_connected(self._integrations, company_id, p):
                return p
        return None

    async def find_contacts(self, company_id: str, *, company_name: str,
                            domain: str = "", titles: list[str] | None = None,
                            limit: int = 3) -> dict:
        """Find people at one company. Returns what was found and how it was found."""
        provider = self.available_provider(company_id)
        if not provider:
            # Nothing connected is not nothing to read: a company's own About and Team
            # pages name its people, and that is theirs to publish. No address is ever
            # built from a name there - see public_contacts.
            from app.services.outreach.public_contacts import read_company_people
            return read_company_people(company_name, domain, limit=limit)

        from app.services.integrations.integration_action_service import IntegrationActionService
        actions = IntegrationActionService()

        if provider == "apollo":
            props = {"q_organization_name": company_name, "per_page": limit}
            if domain:
                props["q_organization_domains"] = domain
            if titles:
                props["person_titles"] = titles
            result = await actions.execute(company_id, "apollo", "apollo_io-people-search", props)
            people = self._people_from_apollo(result.get("data"))
        else:
            if not domain:
                return {"success": False, "reason": "domain_required",
                        "message": f"Hunter searches by domain - {company_name} has no website "
                                   "on record, so there is nothing to search."}
            result = await actions.execute(company_id, "hunter", "hunter-domain-search",
                                           {"domain": domain, "limit": limit})
            people = self._people_from_hunter(result.get("data"))

        if not result.get("success"):
            return {"success": False, "reason": "provider_error", "provider": provider,
                    "message": str(result.get("error"))[:200]}
        if not people:
            # An empty result is a real answer: this company may simply not be listed.
            return {"success": True, "provider": provider, "contacts": [],
                    "message": f"No contacts found for {company_name} - the provider has no one "
                               "listed, which is not the same as the company having nobody."}

        return {"success": True, "provider": provider, "contacts": people[:limit]}

    async def verify_email(self, company_id: str, email: str) -> dict:
        """Is this address deliverable? Only Hunter can answer; say so when it can't."""
        if not is_provider_connected(self._integrations, company_id, "hunter"):
            return {"verified": False, "checked": False,
                    "note": "not verified - Hunter is not connected"}
        from app.services.integrations.integration_action_service import IntegrationActionService
        res = await IntegrationActionService().execute(
            company_id, "hunter", "hunter-email-verifier", {"email": email})
        if not res.get("success"):
            return {"verified": False, "checked": False, "note": str(res.get("error"))[:120]}
        data = res.get("data")
        payload = data.get('data', data) if isinstance(data, dict) else {}
        payload = payload if isinstance(payload, dict) else {}
        status = str(payload.get("status") or "").lower()
        # Unknown / accept-all is inconclusive, not evidence the address is dead.
        verified = (True if status in ('valid', 'deliverable')
                    else False if status in ('invalid', 'undeliverable', 'disposable') else None)
        return {"verified": verified, "checked": verified is not None,
                "status": status or "unknown"}

    def save_as_leads(self, company_id: str, contacts: list[dict], *,
                      company_name: str, source_detail: str = "") -> int:
        """Put found people into the pipeline so they stop being a spreadsheet.

        Marked `source='agent'` rather than 'form': these people did not raise their
        hand, and treating a prospected contact like an inbound lead would flatter every
        report that counts them.
        """
        saved = 0
        for c in contacts:
            email = (c.get("email") or "").strip()
            if not email or "@" not in email:
                continue
            row = self._leads.capture(company_id, {
                "email": email,
                "name": (c.get("name") or "").strip(),
                "company_name": company_name,
                "source": "agent",
                "source_detail": source_detail or f"prospected: {company_name}",
                "message": c.get("title") or None,
            })
            if row:
                saved += 1
        return saved

    def attach_to_lead(self, company_id: str, *, domain: str, contact: dict,
                       provider: str, verified: bool | None = None,
                       lead_id: str | None = None) -> dict:
        """Put the person onto the company's EXISTING lead row.

        Not a new row. `build_lead_list` already created one for this company, keyed on its
        domain; a second row for the person would mean one company counted twice in every
        funnel number, and the stage that row already carries - researched, qualified,
        contacted - would be left behind on the copy nobody is working.

        One contact per company, because the identity of an outbound lead here IS the
        domain. Where a provider returns several, the rest are handed back to the caller to
        report rather than quietly dropped or forced into rows that cannot exist.
        """
        lead = (self._leads.find_one(id=lead_id, company_id=company_id) if lead_id
                else self._leads.find_by_domain(company_id, domain) if domain else None)
        if not lead:
            return {"ok": False, "reason": f"no lead on file for {domain}"}
        if lead.get('do_not_contact') or lead.get('status') in (
                'contacted', 'replied', 'meeting', 'proposal', 'won', 'converted', 'lost', 'disqualified'):
            return {'ok': False, 'reason': 'lead is suppressed, closed or already in outreach'}
        raw_email = contact.get('email')
        if not usable_email(raw_email) or verified is False:
            return {"ok": False, "reason": "the provider returned no usable address"}
        email = raw_email.strip().lower()
        if lead.get('email') and lead['email'].strip().lower() != email:
            return {'ok': False, 'reason': 'lead already has a different contact; refusing to overwrite it'}
        existing = self._leads.find_by_email(company_id, email)
        if existing and existing['id'] != lead['id']:
            return {'ok': False, 'reason': 'contact already belongs to another lead'}
        if verified is None and lead.get('email') == email:
            verified = lead.get('email_verified')

        patch = {"email": email,
                 "name": (contact.get("name") or "").strip() or None,
                 "contact_title": (contact.get("title") or "").strip() or None,
                 "email_source": provider,
                 # null is not false. Nobody checked is a different fact from a verifier
                 # saying no, and a send path that treats them alike either burns the
                 # sending domain or refuses perfectly good addresses.
                 "email_verified": verified}
        patch = {k: v for k, v in patch.items() if v is not None or k == "email_verified"}
        updated = self._leads.update(lead["id"], company_id, patch)
        if not updated:
            return {"ok": False, "reason": "the lead could not be updated"}
        return {"ok": True, "lead_id": lead["id"], "email": email,
                "verified": verified, "provider": provider}

    def attach_person(self, company_id: str, *, domain: str, contact: dict,
                      lead_id: str | None = None) -> dict:
        """A named person with no address yet, onto the company's existing lead.

        What a company's own site gives more often than an address is a name and a role.
        That is worth keeping - it is who the outreach is for, and it is what an address
        lookup needs later - and it is kept as exactly that: the email stays empty, so
        nothing downstream can mistake a name for someone we are able to write to.
        """
        lead = (self._leads.find_one(id=lead_id, company_id=company_id) if lead_id
                else self._leads.find_by_domain(company_id, domain) if domain else None)
        if not lead:
            return {"ok": False, "reason": f"no lead on file for {domain}"}
        if lead.get('do_not_contact') or lead.get('status') in (
                'contacted', 'replied', 'meeting', 'proposal', 'won', 'converted', 'lost', 'disqualified'):
            return {'ok': False, 'reason': 'lead is suppressed, closed or already in outreach'}
        name = " ".join(str(contact.get("name") or "").split())
        if not name:
            return {"ok": False, "reason": "no name to record"}
        if lead.get("name") and lead["name"].strip().lower() != name.lower():
            return {'ok': False, 'reason': 'lead already has a different contact; refusing to overwrite it'}
        patch = {"name": name}
        if (contact.get("title") or "").strip():
            patch["contact_title"] = contact["title"].strip()
        if not self._leads.update(lead["id"], company_id, patch):
            return {"ok": False, "reason": "the lead could not be updated"}
        return {"ok": True, "lead_id": lead["id"], "name": name}

    # ── Provider response shapes ────────────────────────────────────────────

    @staticmethod
    def _people_from_apollo(data) -> list[dict]:
        people = []
        rows = []
        if isinstance(data, dict):
            rows = data.get("people") or data.get("contacts") or []
        elif isinstance(data, list):
            rows = data
        for p in rows:
            if not isinstance(p, dict):
                continue
            name = " ".join(x for x in [p.get("first_name"), p.get("last_name")] if x) \
                or p.get("name") or ""
            people.append({
                "name": name.strip(),
                "title": p.get("title") or p.get("headline"),
                "email": p.get("email") or "",
                "linkedin": p.get("linkedin_url"),
                # Apollo often withholds the address until it is unlocked, so an empty
                # email here means "not revealed", not "has no email".
                "email_available": bool(p.get("email")),
            })
        return people

    @staticmethod
    def _people_from_hunter(data) -> list[dict]:
        people = []
        payload = data.get("data", data) if isinstance(data, dict) else None
        emails = (payload or {}).get("emails") if isinstance(payload, dict) else None
        for e in (emails or []):
            if not isinstance(e, dict):
                continue
            name = " ".join(x for x in [e.get("first_name"), e.get("last_name")] if x)
            people.append({
                "name": name.strip(),
                "title": e.get("position"),
                "email": e.get("value") or "",
                "linkedin": e.get("linkedin"),
                "confidence": e.get("confidence"),
                "email_available": bool(e.get("value")),
            })
        return people
