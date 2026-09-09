"""The community pass on its own clock: read comments and DMs, answer, link leads.

WHY THIS IS NOT PART OF THE DAILY REVIEW ANY MORE. It used to run inside the proactive
pass, which is gated to once per company per day. That is the right cadence for a
briefing and the wrong one for a stranger asking what something costs: the answer went
out the following morning, and the lead was opened a day after the person had already
gone somewhere else. Buying intent has a shelf life measured in hours.

WHY RUNNING IT 48 TIMES A DAY IS AFFORDABLE. The sweep is idempotent by construction -
`_already_handled` drops every comment it has answered before - so a tick with no new
comments does a platform read and stops. The expensive part, classification, only happens
for comments nobody has seen yet, which is the same total work per day as before, spread
out. A workspace with no social account connected returns immediately.

WHAT IT DELIBERATELY DOES NOT DO. It does not write the digest. The founder-facing
summary stays in the daily review, which now reads the day's interactions out of the
database rather than out of this pass's return value - otherwise the briefing would
report only whatever happened in the last half hour before it ran.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)


class CommunityPass:
    """Comments, DMs and lead linking for one company, or for every company."""

    def run_for_company(self, company_id: str, *, company: dict | None = None) -> dict:
        """One full pass. Never raises: it runs from the heartbeat, beside other jobs."""
        out: dict = {"replied": [], "waiting": [], "not_connected": [],
                     "dm_replied": [], "dm_waiting": [], "dm_not_connected": []}
        try:
            from app.services.social.social_comments_service import SocialCommentsService

            svc = SocialCommentsService(company_id)
            out = svc.sweep()
            dms = svc.sweep_dms()
            out["dm_replied"] = dms.get("replied") or []
            out["dm_waiting"] = dms.get("waiting") or []
            out["dm_not_connected"] = dms.get("not_connected") or []
            if out["dm_not_connected"]:
                log.warning(
                    f"community[{company_id[:8]}]: DMs not readable on "
                    f"{', '.join(out['dm_not_connected'])} "
                    f"(Instagram/Facebook DMs need Composio; LinkedIn has no messaging API)")
        except Exception as e:
            log.warning(f"community pass skipped for {company_id}: {e}")
            return out

        # Its own try, so a lead that will not capture cannot stop comments being
        # answered. Reading and replying is the job; the lead is what we get for it.
        try:
            from app.services.social.social_lead_service import SocialLeadService

            out["leads"] = SocialLeadService(company_id).sweep(
                company_name=(company or {}).get("name") or "")
        except Exception as e:
            log.warning(f"social lead linking skipped for {company_id}: {e}")
            out["leads"] = {"created": [], "updated": [], "signals": [], "asked": []}

        leads = out.get("leads") or {}
        if any((out.get("replied"), out.get("dm_replied"),
                leads.get("created"), leads.get("asked"))):
            log.info(
                f"community[{company_id[:8]}]: {len(out.get('replied') or [])} answered, "
                f"{len(out.get('dm_replied') or [])} DMs answered, "
                f"{len(leads.get('created') or [])} leads, "
                f"{len(leads.get('asked') or [])} asked for contact")
        return out

    def run_for_all_companies(self) -> dict:
        """Every company with a social account connected. One bad workspace skips itself."""
        totals = {"companies": 0, "replied": 0, "leads": 0, "asked": 0, "dm_skipped": 0}
        try:
            from app.repositories.company_repository import CompanyRepository

            companies = CompanyRepository().get_all() or []
        except Exception as e:
            log.warning(f"community pass could not list companies: {e}")
            return totals

        for company in companies:
            cid = company.get("id")
            if not cid:
                continue
            try:
                out = self.run_for_company(cid, company=company)
            except Exception as e:
                log.warning(f"community pass failed for {cid}: {e}")
                continue
            leads = out.get("leads") or {}
            totals["companies"] += 1
            totals["replied"] += len(out.get("replied") or [])
            totals["leads"] += len(leads.get("created") or [])
            totals["asked"] += len(leads.get("asked") or [])
            totals["dm_skipped"] += len(out.get("dm_not_connected") or [])
        return totals
