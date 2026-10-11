"""An email Sales sent that bounced is a fact about the address - record it, and stop.

Wonderful's first email went to info@wonderful.ai, printed on its own contact page. Gmail
answered within the minute - "Address not found ... 550 5.1.1" - and nothing read it. The
lead stayed "contacted", the address stayed usable, a follow-up would have gone to the
same dead mailbox five days later, and the outreach record counted it as a company that
chose to stay silent. Bounces are what a sending mailbox's reputation is judged on, and
these go out from the founder's own.

A delivery failure notice is a protocol message, not prose: it comes from the mail
system's own sender (mailer-daemon / postmaster) and carries an enhanced status code,
where 5.x.x means permanent (RFC 3463). It is matched to the lead by the ADDRESS we sent
to - never by a name. On a match:
  - the event is recorded once (sales_events, keyed by the notice and the address);
  - the address is marked not deliverable, which every send path already refuses;
  - the lead goes back to finding a contact, with the reason;
  - the notice is filed as noise, so no inbox job treats it as something to answer.
A temporary failure (4.x.x) is left alone - the mail system is still trying.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: How far back a sweep looks for notices, and for the sends they could belong to.
WINDOW_DAYS = 14
_SYSTEM_SENDERS = ("mailer-daemon", "postmaster")
_PERMANENT = re.compile(r"\b5\.\d{1,3}\.\d{1,3}\b")
_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _notice_text(row: dict) -> str:
    raw = row.get("raw") or {}
    if isinstance(raw, str):
        return raw
    parts = [str((raw.get("preview") or {}).get("body") or ""),
             str(raw.get("TextBody") or raw.get("text") or raw.get("body") or "")]
    return re.sub(r"<[^>]+>", " ", " ".join(parts)) or json.dumps(raw, default=str)


def is_system_notice(sender: str) -> bool:
    local = str(sender or "").split("@")[0].strip().lower()
    return local in _SYSTEM_SENDERS


def bounced_addresses(text: str, sent_to: set[str]) -> list[str]:
    """Addresses we sent to that a permanent-failure notice names. [] when it is not one."""
    if not _PERMANENT.search(text or ""):
        return []
    named = {a.lower().rstrip(".") for a in _ADDRESS.findall(text or "")}
    return sorted(named & sent_to)


class BounceWatch:
    def sweep(self, *, now: datetime | None = None) -> dict:
        from app.db.client import supabase as db

        now = now or datetime.now(timezone.utc)
        since = (now - timedelta(days=WINDOW_DAYS)).isoformat()
        notices = [r for r in (db.table("inbound_emails")
                               .select("id,company_id,original_from,received_at,raw,kind")
                               .gte("received_at", since)
                               .or_(",".join(f"original_from.ilike.{s}@*" for s in _SYSTEM_SENDERS))
                               .order("received_at").limit(500).execute().data or [])
                   if is_system_notice(r.get("original_from"))]
        counts = {"notices": len(notices), "bounced": 0}
        if not notices:
            return counts
        sends: dict[str, dict[str, dict]] = {}
        for e in (db.table("sales_events").select("company_id,lead_id,payload,created_at")
                  .eq("type", "direct_sales_email").gte("created_at", since)
                  .execute().data or []):
            to = str((e.get("payload") or {}).get("to") or "").strip().lower()
            if to and e.get("lead_id"):
                sends.setdefault(str(e["company_id"]), {})[to] = e
        for notice in notices:
            company_id = str(notice.get("company_id") or "")
            ours = sends.get(company_id) or {}
            text = _notice_text(notice)
            found = bounced_addresses(text, set(ours))
            for address in found:
                if self._record(db, company_id, notice, address, ours[address], text, now):
                    counts["bounced"] += 1
            # Filed as noise only when it is OUR bounce: a newsletter can come from a
            # postmaster@ address too (a16z's does), and the triage reads those itself.
            if found and notice.get("kind") is None:
                db.table("inbound_emails").update({
                    "kind": "noise", "status": "triaged", "triaged_at": now.isoformat(),
                    "asks_for": None}).eq("id", notice["id"]).execute()
        if counts["bounced"]:
            log.info(f"bounce watch: {counts}")
        return counts

    @staticmethod
    def _record(db, company_id: str, notice: dict, address: str, send: dict, text: str,
                now: datetime) -> bool:
        lead_id = str(send.get("lead_id"))
        reason_line = next((m.group(0) for m in re.finditer(r"[^.\n]*\b5\.\d{1,3}\.\d{1,3}\b[^.\n]*",
                                                            text)), "permanent delivery failure")
        reason = " ".join(reason_line.split())[:240]
        try:
            db.table("sales_events").insert({
                "company_id": company_id, "provider": "inbox", "type": "email_bounced",
                "provider_event_id": f"bounce:{notice['id']}:{address}", "lead_id": lead_id,
                "status": "processed", "processed_at": now.isoformat(),
                "payload": {"to": address, "notice_id": notice["id"], "reason": reason,
                            "sent_at": send.get("created_at")}}).execute()
        except Exception as e:
            if "23505" in str(e) or "duplicate" in str(e).lower():
                return False                       # this notice was handled before
            raise
        lead = (db.table("leads").select("id,email,notes,qualification").eq("id", lead_id)
                .eq("company_id", company_id).execute().data or [None])[0]
        if lead and str(lead.get("email") or "").lower() == address:
            qualification = dict(lead.get("qualification") or {})
            qualification["bounce"] = {"address": address, "at": now.isoformat(), "reason": reason}
            qualification["sales_work"] = {
                **(qualification.get("sales_work") or {}), "state": "contact_missing",
                "owner": "sales_development_rep",
                "reason": f"{address} bounced ({reason[:120]}) - find another way to reach them.",
                "reviewed_at": now.isoformat(),
                "next_review_at": (now + timedelta(days=1)).isoformat()}
            note = f"{now:%Y-%m-%d} email to {address} bounced: {reason[:160]}"
            db.table("leads").update({
                "email_verified": False, "qualification": qualification,
                "notes": (str(lead.get("notes") or "") + "\n" + note).strip()[-1500:],
            }).eq("id", lead_id).eq("company_id", company_id).execute()
        log.info(f"bounce watch: {address} bounced for lead {lead_id[:8]}")
        return True
