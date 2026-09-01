"""Meetings and deals - the last two stages, with somewhere to live.

A close plan was a document, a won deal was a status word, and nothing could say what a deal
was worth or when it was expected. So a forecast had to be pasted in from somebody's memory,
which is the same problem the pipeline had before leads carried a stage.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository

log = get_logger(__name__)

BOOKED, HELD, NO_SHOW, CANCELLED = "booked", "held", "no_show", "cancelled"
PROPOSAL, NEGOTIATION, WON, LOST = "proposal", "negotiation", "won", "lost"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MeetingRepository(BaseRepository):
    """Deliberately thin: a calendar owns scheduling, this records that one exists."""

    def __init__(self) -> None:
        super().__init__("meetings")

    def book(self, company_id: str, *, lead_id: str, scheduled_for: str | None = None,
             conversation_id: str | None = None, provider: str = "manual",
             provider_event_ref: str | None = None, notes: str | None = None) -> dict | None:
        record = {k: v for k, v in {
            "company_id": company_id, "lead_id": lead_id,
            "conversation_id": conversation_id, "scheduled_for": scheduled_for,
            "provider": provider, "provider_event_ref": provider_event_ref,
            "notes": (notes or "").strip() or None, "status": BOOKED,
        }.items() if v is not None}
        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            if "duplicate" in str(e).lower() or "unique" in str(e).lower():
                log.info(f"meeting {provider_event_ref} already recorded")
                return None
            log.warning(f"meeting could not be booked: {e}")
            return None

    def upcoming(self, company_id: str, limit: int = 50) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("status", BOOKED)
                    .order("scheduled_for").limit(limit).execute()).data or []
        except Exception as e:
            log.warning(f"meetings unreadable: {e}")
            return []

    def for_leads(self, company_id: str, lead_ids: list[str], limit: int = 2000) -> list:
        """Meetings belonging to the given leads - used by Ads→Revenue attribution."""
        ids = [str(i) for i in (lead_ids or []) if i]
        if not ids:
            return []
        try:
            # PostgREST .in_ caps reasonably; chunk if a company ever floods the window.
            out: list = []
            for i in range(0, len(ids), 200):
                chunk = ids[i:i + 200]
                rows = (self._db.table(self._table).select("*")
                        .eq("company_id", company_id)
                        .in_("lead_id", chunk)
                        .limit(limit).execute()).data or []
                out.extend(rows)
            return out
        except Exception as e:
            log.warning(f"meetings-for-leads unreadable: {e}")
            return []

    def set_status(self, meeting_id: str, company_id: str, status: str) -> bool:
        try:
            self._db.table(self._table).update({"status": status, "updated_at": _now()}) \
                .eq("id", meeting_id).eq("company_id", company_id).execute()
            return True
        except Exception as e:
            log.warning(f"meeting status update failed: {e}")
            return False


class DealRepository(BaseRepository):

    def __init__(self) -> None:
        super().__init__("deals")

    def open(self, company_id: str, *, lead_id: str, name: str,
             value: float | None = None, currency: str = "USD",
             expected_close: str | None = None,
             proposal_report_id: str | None = None) -> dict | None:
        """Start a deal. `value` stays null unless somebody actually stated one.

        A deal worth "probably about 20k" is a deal worth nothing yet. A guessed value is
        the one number that makes a forecast confidently wrong, and this whole system exists
        to stop invented figures reading as facts.
        """
        record = {k: v for k, v in {
            "company_id": company_id, "lead_id": lead_id, "name": name,
            "value": value, "currency": currency if value is not None else None,
            "expected_close": expected_close, "stage": PROPOSAL,
            "proposal_report_id": proposal_report_id,
        }.items() if v is not None}
        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"deal could not be opened for lead {lead_id}: {e}")
            return None

    def for_lead(self, company_id: str, lead_id: str) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("lead_id", lead_id)
                    .order("created_at", desc=True).execute()).data or []
        except Exception as e:
            log.warning(f"deals unreadable: {e}")
            return []

    def for_leads(self, company_id: str, lead_ids: list[str], limit: int = 2000) -> list:
        """Deals for many leads in one (chunked) read - Ads→Revenue attribution."""
        ids = [str(i) for i in (lead_ids or []) if i]
        if not ids:
            return []
        try:
            out: list = []
            for i in range(0, len(ids), 200):
                chunk = ids[i:i + 200]
                rows = (self._db.table(self._table).select("*")
                        .eq("company_id", company_id)
                        .in_("lead_id", chunk)
                        .limit(limit).execute()).data or []
                out.extend(rows)
            return out
        except Exception as e:
            log.warning(f"deals-for-leads unreadable: {e}")
            return []

    def close(self, deal_id: str, company_id: str, *, won: bool,
              reason: str | None = None) -> dict:
        """Close a deal, and say why when it was lost.

        A lost deal with no reason teaches nothing, and win/loss analysis then has to be
        reconstructed from memory - which is where "we lose on price" comes from whether or
        not it is true.
        """
        if not won and not reason:
            return {"ok": False, "reason": "a lost deal needs a reason - it is the only "
                                           "thing win/loss analysis can learn from"}
        patch = {"stage": WON if won else LOST, "closed_at": _now(), "updated_at": _now()}
        if reason:
            patch["lost_reason"] = reason[:300]
        try:
            r = (self._db.table(self._table).update(patch)
                 .eq("id", deal_id).eq("company_id", company_id).execute())
            return {"ok": bool(r.data), "deal": (r.data or [None])[0]}
        except Exception as e:
            log.warning(f"deal close failed: {e}")
            return {"ok": False, "reason": str(e)[:150]}

    def open_value(self, company_id: str) -> dict:
        """What the open pipeline is worth - and how much of it has no number at all.

        Reporting only the total would say 40k on a pipeline of twelve deals where nine were
        never valued. The count of unvalued deals is the honest half of that sentence.
        """
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .in_("stage", [PROPOSAL, NEGOTIATION]).execute()).data or []
        except Exception as e:
            log.warning(f"deal value unreadable: {e}")
            return {"open_deals": 0, "valued": 0, "unvalued": 0, "total": 0}
        valued = [r for r in rows if r.get("value") is not None]
        return {"open_deals": len(rows), "valued": len(valued),
                "unvalued": len(rows) - len(valued),
                "total": round(sum(float(r["value"]) for r in valued), 2)}
