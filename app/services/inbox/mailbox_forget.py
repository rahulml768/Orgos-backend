"""When a mailbox is disconnected, what was read from it stops driving the workspace.

Disconnecting only stopped new reading: the mail already read kept being triaged, and the
promises found in it kept appearing in briefings as if they were the workspace's own work.
The rows stay as a record of what was read; they are closed, not deleted.
"""
from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

CLOSED_STATUS = "mailbox_disconnected"     # a commitment closed because its mailbox went away
_DROP_REASON = "Its mailbox was disconnected"
_UNSETTLED = ("surface", "review", "hold")
_PAGE = 1000
_CHUNK = 200
_QUOTE = 70           # enough of a promise's words to find it quoted, short enough to survive a wrapped line
_QUOTE_MIN = 20       # shorter than this would match memories that merely share a phrase


def forget_mailbox(company_id: str, account_ref: str | None, db=None) -> dict:
    """Close open commitments and settle unsettled mail read from this mailbox (None = every mailbox)."""
    if db is None:
        from app.db.client import supabase as db
    emails = _mailbox_emails(db, company_id, account_ref)
    ids = [e["id"] for e in emails if e.get("id")]
    threads = {e["thread_id"] for e in emails if e.get("thread_id")}
    closed = _close_commitments(db, company_id, set(ids), threads)
    out = {"emails": len(ids), "commitments_closed": len(closed),
           "emails_settled": _settle_mail(db, ids),
           "memories_retired": _retire_memories(db, company_id, [c.get("description") or "" for c in closed])}
    log.info(f"mailbox forget {str(company_id)[:8]}: {out}")
    return out


def _mailbox_emails(db, company_id: str, account_ref: str | None) -> list[dict]:
    """Every message read from this mailbox, paged so a large inbox is read whole."""
    rows: list[dict] = []
    start = 0
    while True:
        query = (db.table("inbound_emails").select("id,thread_id").eq("company_id", company_id)
                 .eq("extracted_from", "gmail"))
        if account_ref is not None:
            query = query.eq("forwarded_by", account_ref)
        page = query.range(start, start + _PAGE - 1).execute().data or []
        rows.extend(page)
        if len(page) < _PAGE:
            return rows
        start += _PAGE


def _close_commitments(db, company_id: str, email_ids: set, threads: set) -> list[dict]:
    """Open commitments whose email or thread came from this mailbox, closed with their reason."""
    if not email_ids and not threads:
        return []
    from datetime import datetime, timezone
    open_rows = (db.table("commitments").select("id,source_email_id,thread_id,description")
                 .eq("company_id", company_id).eq("status", "open").execute().data or [])
    mine = [r for r in open_rows
            if r.get("source_email_id") in email_ids or (r.get("thread_id") and r.get("thread_id") in threads)]
    stamp = datetime.now(timezone.utc).isoformat()
    for chunk in _chunks([r["id"] for r in mine]):
        (db.table("commitments").update({"status": CLOSED_STATUS, "resolved_at": stamp})
         .eq("company_id", company_id).in_("id", chunk).execute())
    return mine


def _retire_memories(db, company_id: str, quoted: list[str]) -> int:
    """Memories that quote a closed promise word for word - an old digest or run that listed it -
    stop being recalled, so a briefing cannot bring the promise back. Retired, not deleted."""
    ids: set[str] = set()
    for text in {" ".join(q.split())[:_QUOTE] for q in quoted if len(q.strip()) >= _QUOTE_MIN}:
        pattern = "%" + text.replace("\\", "").replace("%", "").strip() + "%"   # "_" may stay: it matches itself
        rows = (db.table("memories").select("id").eq("company_id", company_id).eq("status", "active")
                .ilike("content", pattern).limit(50).execute().data or [])
        ids.update(r["id"] for r in rows)
    for chunk in _chunks(sorted(ids)):
        db.table("memories").update({"status": CLOSED_STATUS}).eq("company_id", company_id).in_("id", chunk).execute()
    return len(ids)


def _settle_mail(db, email_ids: list) -> int:
    """Mail still waiting to be triaged or shown is dropped, so no sweep acts on it again."""
    settled = 0
    fields = {"attention": "drop", "attention_reason": _DROP_REASON}
    for chunk in _chunks(email_ids):
        for narrow in (lambda q: q.is_("attention", "null"), lambda q: q.in_("attention", list(_UNSETTLED))):
            rows = narrow(db.table("inbound_emails").update(fields).in_("id", chunk)).execute().data or []
            settled += len(rows)
    return settled


def _chunks(items: list) -> list[list]:
    return [items[i:i + _CHUNK] for i in range(0, len(items), _CHUNK)]
