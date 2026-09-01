import re
from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_OPEN_STATUSES = ("new", "qualified", "contacted")

#: The order an outbound lead moves through. Position matters: it is what makes "this lead
#: skipped three stages" a thing the code can notice rather than a thing a report quietly
#: reflects. Inbound leads start at `new`, which sits alongside `researched` - a form fill
#: and a researched company are both "we know about them, nobody has qualified them".
STAGE_ORDER: dict[str, int] = {
    "new": 0, "researched": 0,
    "qualified": 1,
    "contacted": 2,
    "replied": 3,
    "meeting": 4,
    "proposal": 5,
    "won": 6, "converted": 6,
}
#: Ends of the road. A lead can reach these from anywhere - people say no at every stage.
TERMINAL_STAGES = frozenset({"disqualified", "lost"})


def _domain_of(value: str | None) -> str | None:
    """The registrable host from a URL, a domain, or an email - normalised.

    "https://www.Acme.com/about", "acme.com" and "jo@acme.com" are one company. The lead
    table keys inbound leads on email, but a researched lead deliberately has none - naming
    a person we have not found is the fabrication this system exists to avoid - so the
    company itself has to be the identity, and a name is not one: "Acme", "Acme Ltd" and
    "ACME Trailers" are three strings and one business.
    """
    v = (value or "").strip().lower()
    if not v:
        return None
    if "@" in v:
        v = v.rsplit("@", 1)[-1]
    v = re.sub(r"^[a-z]+://", "", v).split("/")[0].split("?")[0]
    v = v.removeprefix("www.").strip(". ")
    return v or None


class LeadRepository(BaseRepository):
    """Inbound leads - the handoff point between marketing and sales."""

    def __init__(self):
        super().__init__("leads")

    def capture(self, company_id: str, data: dict) -> dict | None:
        """Record a lead. A repeat submission from the same email updates the existing
        row rather than creating a second one - the same person filling a second form
        is more context about one lead, not two leads."""
        from app.services.analytics.gclid_capture import (
            merge_click_ids_into_utm, primary_gclid,
        )

        email = (data.get("email") or "").strip().lower() or None
        utm = merge_click_ids_into_utm(data.get("utm") or {}, data)
        gclid = primary_gclid(utm, gclid=data.get("gclid"))
        record = {k: v for k, v in {
            "company_id": company_id,
            "email": email,
            "name": (data.get("name") or "").strip() or None,
            "phone": (data.get("phone") or "").strip() or None,
            "company_name": (data.get("company_name") or "").strip() or None,
            "message": (data.get("message") or "").strip() or None,
            "source": (data.get("source") or "form").strip(),
            "source_detail": (data.get("source_detail") or "").strip() or None,
            "utm": utm,
            "gclid": gclid or None,
        }.items() if v is not None}

        try:
            if email:
                existing = self.find_by_email(company_id, email)
                if existing:
                    # Keep the earliest capture time; fill blanks, don't wipe good data
                    # with a later form that asked for less. Never overwrite a real
                    # gclid with empty.
                    patch = {k: v for k, v in record.items()
                             if k not in ("company_id",) and (v or not existing.get(k))}
                    if existing.get("gclid") and not patch.get("gclid"):
                        patch.pop("gclid", None)
                    if existing.get("utm") and isinstance(existing.get("utm"), dict):
                        # Merge UTM: keep prior click ids / campaign if new form stripped them.
                        merged = dict(existing["utm"])
                        merged.update({k: v for k, v in (utm or {}).items() if v})
                        patch["utm"] = merged
                    return self.update(existing["id"], company_id, patch)
            result = self._db.table(self._table).insert(record).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            # Column may not exist until migration 110 runs - retry without gclid.
            if "gclid" in str(e).lower() and "gclid" in record:
                log.warning(f"lead capture without gclid column ({e}); retrying")
                record.pop("gclid", None)
                try:
                    if email:
                        existing = self.find_by_email(company_id, email)
                        if existing:
                            patch = {k: v for k, v in record.items()
                                     if k not in ("company_id",) and (v or not existing.get(k))}
                            return self.update(existing["id"], company_id, patch)
                    result = self._db.table(self._table).insert(record).execute()
                    return result.data[0] if result.data else None
                except Exception as e2:
                    log.warning(f"lead capture failed: {e2}")
                    return None
            log.warning(f"lead capture failed: {e}")
            return None

    def find_by_email(self, company_id: str, email: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .ilike("email", (email or "").strip())
                    .limit(1).execute()).data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"lead lookup failed: {e}")
            return None

    def list_for_company(self, company_id: str, *, status: str | None = None,
                         limit: int = 200) -> list:
        try:
            q = (self._db.table(self._table).select("*")
                 .eq("company_id", company_id)
                 .order("captured_at", desc=True).limit(limit))
            if status == "open":
                q = q.in_("status", list(_OPEN_STATUSES))
            elif status:
                q = q.eq("status", status)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"lead list failed: {e}")
            return []

    def update(self, lead_id: str, company_id: str, data: dict) -> dict | None:
        data = {**data, "updated_at": datetime.now(timezone.utc).isoformat()}
        try:
            r = (self._db.table(self._table).update(data)
                 .eq("id", lead_id).eq("company_id", company_id).execute())
            return r.data[0] if r.data else None
        except Exception as e:
            log.warning(f"lead update failed: {e}")
            return None

    # ── Outbound: leads we found, not leads that found us ────────────────────

    def upsert_researched(self, company_id: str, lead: dict, *,
                          by: str = "sales_development_rep") -> dict | None:
        """Record a company research turned up, without duplicating one we already know.

        Keyed on the company's own domain rather than an email, because a researched lead
        has no email by design. Where research produced no domain the row is still written -
        losing a real finding to protect a uniqueness rule is the wrong trade - but it cannot
        be deduped, and the caller is told which of the two happened.

        An existing lead is never dragged backwards: finding a company again during research
        must not reset a lead that has already been contacted, which is exactly how a funnel
        starts reporting numbers nobody can reconcile.
        """
        domain = _domain_of(lead.get("target_domain") or lead.get("website")
                            or lead.get("email"))
        record = {k: v for k, v in {
            "company_id": company_id,
            "company_name": (lead.get("company") or lead.get("company_name") or "").strip() or None,
            "name": (lead.get("name") or "").strip() or None,
            "email": (lead.get("email") or "").strip().lower() or None,
            "target_domain": domain,
            "source": lead.get("source") or "agent",
            "source_detail": (lead.get("source_detail") or "").strip() or None,
            "notes": (lead.get("why_fit") or lead.get("notes") or "").strip() or None,
        }.items() if v is not None}

        existing = self.find_by_domain(company_id, domain) if domain else None
        if existing:
            # Fill blanks only. A later research pass that knows less must not overwrite
            # what an earlier one, or a human, already established.
            patch = {k: v for k, v in record.items()
                     if k != "company_id" and v and not existing.get(k)}
            if patch:
                self.update(existing["id"], company_id, patch)
            return {**existing, **patch, "_already_known": True}

        record["status"] = "researched"
        record["stage_changed_at"] = datetime.now(timezone.utc).isoformat()
        record["pipeline"] = [{"stage": "researched",
                               "at": record["stage_changed_at"], "by": by}]
        try:
            res = self._db.table(self._table).insert(record).execute()
            row = res.data[0] if res.data else None
            return {**row, "_already_known": False} if row else None
        except Exception as e:
            log.warning(f"lead upsert failed for {domain or record.get('company_name')}: {e}")
            return None

    def find_by_domain(self, company_id: str, domain: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .eq("target_domain", (domain or "").strip().lower())
                    .limit(1).execute()).data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"lead domain lookup failed: {e}")
            return None

    @staticmethod
    def stage_refusal(current: str | None, target: str) -> str | None:
        """Why this move is not allowed, or None if it is.

        One rule, and it is the whole reason the stages are ordered: a lead cannot jump
        forward past a stage that never happened. Marking someone `proposal` who was never
        contacted produces a funnel that reads beautifully and describes nothing, and the
        report built on it cannot be corrected because nobody can see which number is wrong.

        Everything else is allowed on purpose. Deals fall backwards - a meeting cancels, a
        reply goes cold - and a lead can be disqualified or lost from anywhere, because
        people say no at every stage.
        """
        if target in TERMINAL_STAGES:
            return None
        if target not in STAGE_ORDER:
            return f"unknown stage '{target}'"
        now = STAGE_ORDER.get(current or "new", 0)
        if current in TERMINAL_STAGES:
            now = 0                      # reviving a dead lead starts it over, not mid-way
        if STAGE_ORDER[target] > now + 1:
            # Named in the order they would have happened, so the reason reads as a
            # sequence rather than a set.
            missing = sorted({s for s, i in STAGE_ORDER.items()
                              if now < i < STAGE_ORDER[target]},
                             key=lambda s: STAGE_ORDER[s])
            return (f"cannot move from '{current or 'new'}' to '{target}' - "
                    f"{' then '.join(missing) or 'a stage'} never happened")
        return None

    def advance_stage(self, lead_id: str, company_id: str, stage: str, *,
                      by: str = "system", note: str | None = None) -> dict:
        """Move a lead, appending to its trail. Returns what happened, never raises.

        The caller is always told the outcome - a refused move that logs and returns None
        looks identical to a successful one at the call site, which is how a pipeline ends up
        half-updated with nobody aware.
        """
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("id", lead_id).eq("company_id", company_id).limit(1).execute()).data or []
        except Exception as e:
            log.warning(f"lead fetch failed: {e}")
            return {"ok": False, "reason": "lead could not be read"}
        if not rows:
            return {"ok": False, "reason": "no such lead"}
        lead = rows[0]

        refusal = self.stage_refusal(lead.get("status"), stage)
        if refusal:
            log.warning(f"stage refused for lead {lead_id}: {refusal}")
            return {"ok": False, "reason": refusal, "status": lead.get("status")}
        if lead.get("status") == stage:
            return {"ok": True, "unchanged": True, "status": stage}

        at = datetime.now(timezone.utc).isoformat()
        trail = list(lead.get("pipeline") or [])
        entry = {"stage": stage, "at": at, "by": by}
        if note:
            entry["note"] = note[:200]
        trail.append(entry)
        patch = {"status": stage, "stage_changed_at": at, "pipeline": trail}
        if stage in ("contacted", "replied"):
            patch["last_touch_at"] = at
        updated = self.update(lead_id, company_id, patch)
        if not updated:
            return {"ok": False, "reason": "update failed", "status": lead.get("status")}
        return {"ok": True, "status": stage, "from": lead.get("status")}

    def mark_do_not_contact(self, lead_id: str, company_id: str, *,
                            reason: str | None = None) -> bool:
        """Opt out, hard. Checked by every send path before it sends, whatever a model
        concluded about the message that set it."""
        patch = {"do_not_contact": True}
        if reason:
            patch["notes"] = reason[:300]
        return bool(self.update(lead_id, company_id, patch))

    def counts_by_status(self, company_id: str) -> dict:
        out: dict[str, int] = {}
        for row in self.list_for_company(company_id, limit=1000):
            s = row.get("status") or "new"
            out[s] = out.get(s, 0) + 1
        return out
