"""Keep first-contact coverage supplied between weekly Sales reviews."""
import json
from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

from app.services.outreach.sales_work import business_leads, work_due, work_state

DISCOVERY = "SALES_PROSPECT_DISCOVERY"


def _raise_if_repeating(company, dept, charter, director, status: str) -> None:
    """A stuck run that is the same wall as the last one goes to the founder - see blockers."""
    from app.services.departments.blockers import STUCK, raise_if_repeating
    if status not in STUCK:
        return
    try:
        raise_if_repeating(company, dept, charter, director, DISCOVERY)
    except Exception as e:     # asking is a courtesy; it must never fail the run itself
        from app.core.logger import get_logger
        get_logger(__name__).warning(f"[{dept.get('name')}] blocker check failed: {e}")


class ProspectDiscovery:
    def __init__(self, weekly):
        self.weekly = weekly

    def run(self, company, dept, charter, guardrails, now):
        from app.repositories.agent_repository import AgentRepository
        from app.repositories.lead_repository import LeadRepository
        from app.repositories.department_signal_repository import DepartmentSignalRepository
        from app.services.departments.weekly import _when, _zone, week_opens, week_numbers, validated_weekly

        policy = (company.get("guardrails") or {}).get("sales_delivery") or {}
        if not charter.research_role or not policy:
            return None
        store = DepartmentSignalRepository()
        last = store.latest(company["id"], dept["name"], DISCOVERY)
        if ((last or {}).get("payload") or {}).get("report_status") == "pending":
            self.weekly._publish_backlog(store, company, dept, last)
        if policy.get("enabled") is not True or not 8 <= now.astimezone(_zone(company.get("timezone"))).hour < 20:
            return None
        at = _when((last or {}).get("created_at"))
        requested = _when(policy.get("discovery_requested_at"))
        forced = bool(requested and timedelta(0) <= now-requested < timedelta(days=1)
                      and (not at or requested > at))
        if at and now-at < timedelta(days=1) and not forced:
            return None

        rows = business_leads(LeadRepository().list_for_company(company["id"], limit=2000))
        ready = [lead for lead in rows if lead.get("status") in ("new", "researched", "qualified")
                 and lead.get("email") and lead.get("email_verified") is not False
                 and not lead.get("do_not_contact") and work_due(lead, now)
                 and work_state(lead).get("state") != "fit_deferred"]
        if len(ready) >= 3 and not forced:
            return None
        opens = week_opens(now, company.get("timezone"))
        used = sum(str(lead.get("source_detail") or "").startswith("lead list:")
                   and (_when(lead.get("captured_at")) or opens-timedelta(days=1)) >= opens
                   for lead in rows)
        caps = {"max_new_prospects_per_week": 15, "max_leads_per_recovery": 3,
                **(guardrails.get("department_autonomy") or {})}
        remaining = max(0, int(caps["max_new_prospects_per_week"])-used)
        if not remaining:
            return None
        director = next((a for a in AgentRepository().get_by_department(dept["id"]) or []
                         if a.get("role") == charter.director_role), None)
        if not director:
            return None

        marker = requested.isoformat() if forced else now.astimezone(_zone(company.get("timezone"))).date().isoformat()
        signal_id = str(uuid5(NAMESPACE_URL, f"sales-discovery:{company['id']}:{dept['id']}:{marker}"))
        try:
            signal = store.record({"id": signal_id, "company_id": company["id"],
                "department": dept["name"], "kind": DISCOVERY, "decision": "new",
                "subject_ids": [], "acted_on": [], "reason": "Replenish reachable first-contact coverage",
                "payload": {"trigger": "owner_discovery" if forced else "scheduled",
                            "reachable_first_contacts": len(ready), "weekly_remaining": remaining}})
        except Exception as exc:
            if getattr(exc, "code", None) == "23505":
                return "discovery_claimed"
            raise
        if not signal:
            return "failed"
        trigger = "owner_discovery" if forced else "scheduled"
        try:
            segment = str(policy.get("buyer_segment") or "").strip()[:140]
            wanted = {"segment": segment, "how_many": min(3, remaining),
                      "why": "Reachable first-contact coverage is low; deferred or missing-contact accounts do not fill it."}
            if not segment:
                numbers = week_numbers(rows, [], now, 5)
                numbers["refill"] = {"reachable_first_contacts": len(ready), "minimum": 3}
                raw = self.weekly._decide(company, dept, charter, director, numbers, [], remaining, None)
                decision = validated_weekly(raw, remaining)
                wanted = decision.get("prospect")
                if wanted:
                    wanted["how_many"] = min(3, remaining, wanted["how_many"])
                else:
                    result = {"discovery": True, "new": 0, "left": [], "approached": [],
                              "error": decision.get("question") or "Director did not authorize a buyer segment for discovery."}
            if wanted:
                result = self.weekly._prospect(company, dept, charter, director, wanted,
                                               {**caps, "max_leads_per_recovery": 3}, now)
                result["discovery"] = True
            status = (result.get("play") or {}).get("status") or (
                "failed" if result.get("error") else "no_matches" if not result.get("new") else "done")
            payload = {"trigger": trigger, "prospecting": result, "director": director,
                       "reachable_first_contacts": len(ready), "weekly_remaining": remaining,
                       "report_status": "pending", "found": result.get("found") or [],
                       "left": result.get("left") or []}
            store.amend(signal["id"], company["id"], {"acted_on": result.get("approached") or [], "payload": payload})
            store.set_outcome(signal["id"], company["id"], status, json.dumps(result, default=str)[:1000])
            self.weekly._publish_backlog(store, company, dept, {**signal, "payload": payload})
            _raise_if_repeating(company, dept, charter, director, status)
            return "discovery_" + status
        except Exception as exc:
            payload = {"trigger": trigger, "director": director, "report_status": "pending",
                       "prospecting": {"discovery": True, "error": str(exc)}}
            store.amend(signal["id"], company["id"], {"payload": payload})
            store.set_outcome(signal["id"], company["id"], "failed", str(exc))
            self.weekly._publish_backlog(store, company, dept, {**signal, "payload": payload})
            raise
