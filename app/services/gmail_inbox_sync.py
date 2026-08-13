"""Reading the mailbox, and doing nothing with it yet.

The forwarding flow works: a founder hands Alex one email and gets a drafted reply. The
obvious next thing is to stop making them hand it over. This is the first half of that -
the mail arrives on its own - and it deliberately stops there.

IT WRITES ROWS AND NOTHING ELSE. No triage, no draft, no approval. That is not an unfinished
edge, it is the whole point of this pass: nobody in this product has seen what a real
founder's inbox looks like in these tables. Every number that matters for the next step -
how many arrive a day, what fraction is machine-sent, how many are from a person to a
person - is unknown, and a filter designed against a guess is a filter that drops the one
email that mattered. So this collects, `scripts/inbox_report.py` reads, and the filter gets
built afterwards with the answers in hand.

The sweeps enforce it from the other side: triage, extract, identity and reply all select
`source = 'forward'`, so an inbox row is invisible to them however this behaves.

WHY IT IS OFF BY DEFAULT, AND WHY THAT IS NOT CAUTION. Composio's Gmail toolkit asks for
https://mail.google.com - the whole mailbox, including delete - and every founder who
connected Gmail in order to SEND an email granted it. Nobody reads an OAuth screen and
concludes they have agreed to have their inbox read by software. The scope being available
is not the same as having been asked, so this reads nothing until a `gmail_sync_state` row
says the workspace agreed. Deleting the row withdraws it.

WHAT IT DOES NOT DO YET: no Pub/Sub push (a heartbeat poll is enough at this volume), no
attachments, no bodies beyond what the list call returns.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.client import supabase
from app.services.inbound_email_service import store_message

log = get_logger(__name__)

#: Messages read in one pass. A cap rather than a page loop: this runs on the same tick as
#: everything else, and a mailbox that has gone unread for a month must not turn one tick
#: into a ten-minute job.
PAGE_LIMIT = 50

#: How far back the very first pass looks. Old mail is not actionable - nobody is waiting
#: on an answer to something from March - and reading years of it costs real money to
#: produce nothing.
DEFAULT_BACKFILL_DAYS = 7

_ADDR = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def first_address(value: str) -> str:
    """The first real address in a header value, lowercased.

    `Priya Nair <priya@northwind.co.uk>` is one person written three ways depending on the
    client. The address is the part that identifies them.
    """
    m = _ADDR.search(str(value or ""))
    return m.group(0).lower() if m else ""


class GmailInboxSync:

    PROVIDER = "gmail"

    def run_for_all_companies(self) -> dict:
        """Every workspace that agreed. Nothing happens for the ones that did not."""
        totals = {"companies": 0, "stored": 0, "seen": 0, "failed": 0}
        try:
            rows = (supabase.table("gmail_sync_state").select("*")
                    .eq("enabled", True).execute().data or [])
        except Exception as e:
            # Before migration 098 the table does not exist, and that is the normal state
            # of a deployment that has not run it. Silent rather than an error every tick.
            log.debug(f"gmail sync: no sync state available ({e})")
            return totals

        for state in rows:
            totals["companies"] += 1
            try:
                out = self.run_for_company(state)
            except Exception as e:
                log.warning(f"gmail sync: {state.get('company_id')} raised: {e}")
                self._record_error(state, str(e))
                totals["failed"] += 1
                continue
            totals["stored"] += out.get("stored", 0)
            totals["seen"] += out.get("seen", 0)
        if totals["stored"] or totals["failed"]:
            log.info(f"gmail sync: {totals}")
        return totals

    def run_for_company(self, state: dict) -> dict:
        """One workspace's mailbox, one pass.

        The first pass reads a bounded window and the ones after it read what changed. Both
        end the same way - rows on file, nothing acted on.
        """
        company_id = state.get("company_id")
        messages = self._fetch(company_id, state)
        stored = 0
        for msg in messages:
            try:
                if self._store_one(company_id, state, msg):
                    stored += 1
            except Exception as e:
                # One unreadable message must not cost the rest of the pass.
                log.warning(f"gmail sync: could not store a message: {e}")

        self._save_state(state, {
            "backfill_done": True,
            "last_synced_at": datetime.now(timezone.utc).isoformat(),
            "last_error": None,
        })
        if stored:
            log.info(f"gmail sync: {stored} new of {len(messages)} read "
                     f"for {str(company_id)[:8]}")
        return {"seen": len(messages), "stored": stored}

    # ── Reading ────────────────────────────────────────────────────────────────

    def _fetch(self, company_id: str, state: dict) -> list[dict]:
        """The messages this pass should look at.

        Deliberately NOT the history API yet. `GMAIL_LIST_HISTORY` is the right long-term
        mechanism and it needs a cursor this table does not have until a first pass has run;
        a dated query is correct on both passes and is one call either way at this volume.
        The cursor arrives with the filter, when the volume is known and worth optimising.
        """
        days = int(state.get("backfill_days") or DEFAULT_BACKFILL_DAYS)
        if state.get("backfill_done"):
            # Steady state: a short window, generously wider than the tick. Overlap is free
            # - the unique index turns a message seen twice into nothing - and a gap is not.
            days = 1
        label = (state.get("scope_label") or "").strip()
        query = f"newer_than:{days}d"
        if label:
            query += f' label:"{label}"'
        else:
            query += " in:inbox"

        try:
            from app.services.integration_action_service import IntegrationActionService

            result = asyncio.run(IntegrationActionService().execute(
                company_id, self.PROVIDER, "email.find",
                {"query": query, "max_results": PAGE_LIMIT},
                account_ref=state.get("account_ref") or None,
            ))
        except Exception as e:
            log.warning(f"gmail sync: fetch failed: {e}")
            self._record_error(state, str(e))
            return []
        if not result.get("success"):
            log.info(f"gmail sync: mailbox unavailable - {result.get('error')}")
            self._record_error(state, str(result.get("error"))[:300])
            return []

        data = result.get("data")
        messages = (data or {}).get("messages") if isinstance(data, dict) else None
        return [m for m in (messages or []) if isinstance(m, dict)]

    # ── Storing ────────────────────────────────────────────────────────────────

    def _store_one(self, company_id: str, state: dict, msg: dict) -> bool:
        """One Gmail message as a row. True if it was new.

        The headers arrive structured here, which is the quiet win of reading the mailbox:
        the forward path has to reconstruct `original_from` and `original_to` out of prose a
        mail client wrote, and gets it wrong sometimes. Here they are just fields.
        """
        gmail_id = str(msg.get("messageId") or msg.get("id") or "").strip()
        if not gmail_id:
            return False

        sender = first_address(msg.get("sender") or "")
        recipient = first_address(msg.get("to") or "")
        payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else {}

        stored = store_message(company_id, {
            "source": "inbox",
            "message_id": gmail_id,
            "rfc_message_id": self._rfc_id(payload),
            "thread_id": str(msg.get("threadId") or "") or None,
            "thread_lookedup": True,      # it came with the message; nothing to look up
            "subject": str(msg.get("subject") or "")[:500],
            "to_address": recipient or None,
            # Whose mailbox this is, not who sent it. The column is named for the forward
            # path, where they are the same person; here the workspace is the reason this
            # is allowed, so the account is what belongs in it.
            "forwarded_by": recipient or "",
            # Already known, so the extract step has nothing to do - and, more to the point,
            # nothing to get wrong.
            "original_from": sender or None,
            "original_to": recipient or None,
            "original_subject": str(msg.get("subject") or "")[:500] or None,
            "extracted_from": "gmail",
            "raw": {"TextBody": str(msg.get("messageText") or "")[:100000],
                    "labelIds": msg.get("labelIds") or [],
                    "preview": msg.get("preview"),
                    "messageTimestamp": msg.get("messageTimestamp")},
        })
        return stored is not None

    @staticmethod
    def _rfc_id(payload: dict) -> str | None:
        """The Message-ID the sending server stamped on it.

        What stops one customer email becoming two rows - and two replies - when it is both
        forwarded by the founder and read from their mailbox.
        """
        for header in (payload or {}).get("headers") or []:
            if str((header or {}).get("name") or "").lower() == "message-id":
                value = str(header.get("value") or "").strip().strip("<>")
                return value[:500] or None
        return None

    # ── State ──────────────────────────────────────────────────────────────────

    @staticmethod
    def _save_state(state: dict, fields: dict) -> None:
        try:
            supabase.table("gmail_sync_state").update(fields).eq(
                "id", state.get("id")).execute()
        except Exception as e:
            log.warning(f"gmail sync: could not save state: {e}")

    def _record_error(self, state: dict, error: str) -> None:
        """Kept on the row so a mailbox that has quietly stopped syncing can be found.
        Silence and success look identical from outside otherwise."""
        self._save_state(state, {"last_error": (error or "")[:300],
                                 "last_synced_at": datetime.now(timezone.utc).isoformat()})


def enable_for(company_id: str, *, account_ref: str = "", days: int = DEFAULT_BACKFILL_DAYS,
               scope_label: str = "") -> dict | None:
    """Turn mailbox reading on for one workspace.

    A function rather than a setting written by hand, because this is the consent and it
    should have exactly one way in - one that can later be called from a button, and that
    records what was agreed to (which label, how far back) rather than only that something
    was.
    """
    try:
        res = supabase.table("gmail_sync_state").upsert({
            "company_id": company_id,
            "account_ref": account_ref,
            "enabled": True,
            "backfill_days": days,
            "scope_label": scope_label or None,
        }, on_conflict="company_id,account_ref").execute()
        log.info(f"gmail sync enabled for {str(company_id)[:8]} "
                 f"({scope_label or 'inbox'}, {days}d)")
        return (res.data or [None])[0]
    except Exception as e:
        log.warning(f"gmail sync: could not enable for {company_id}: {e}")
        return None


def disable_for(company_id: str, *, account_ref: str = "") -> bool:
    """Withdraw it. Rows already read stay - they are a record of what was read, and
    deleting them would leave the founder unable to see what happened."""
    try:
        supabase.table("gmail_sync_state").update({"enabled": False}).eq(
            "company_id", company_id).eq("account_ref", account_ref).execute()
        return True
    except Exception as e:
        log.warning(f"gmail sync: could not disable for {company_id}: {e}")
        return False
