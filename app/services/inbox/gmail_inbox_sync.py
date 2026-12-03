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

import re
from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.client import supabase
from app.services.inbox.inbound_email_service import store_message

log = get_logger(__name__)

#: Messages read in one steady-state pass. A cap rather than a page loop: this runs on the
#: same tick as everything else, and a mailbox that has gone unread for a month must not
#: turn one tick into a ten-minute job.
PAGE_LIMIT = 50

#: How many pages the first pass will walk. A week of mail does not fit in one response -
#: see below - so the backfill pages through, and this bounds it.
#:
#: Found by the first real run, twice over. A 7-day backfill returned 47 messages against a
#: cap of 50, which is not a measurement but the cap wearing a measurement's clothes: it
#: answers "at least 50" to the one question this pass exists to ask. Raising the cap then
#: returned 413 Payload Too Large, because each message carries its body and a hundred of
#: them is more than the API will return at once. The limit was never the count - it is the
#: size of the answer, and the fix for that is pages, not a bigger number.
MAX_BACKFILL_PAGES = 10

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


def display_name(value: str) -> str:
    """The name the sender put in front of their address, or "".

    `"Yash Madaan (Basecamp)" <notifications@app.basecamp.com>` → `Yash Madaan (Basecamp)`.

    This is what a person's card ends up being CALLED, so it is worth being strict about
    what counts as one. Two things are refused rather than tidied:

      An address wearing a display name - some clients write `<a@b.com> a@b.com` or repeat
      the address as the label. Storing that as a name means a card called by its own key.

      Anything derived from the address itself. The local part of a routing address
      ("rachel-dn1aqt8x4xat") looks like a name and is a token a tool generated; a card
      named from it is named by nobody.

    Returns "" for both, and the caller falls back to the address - ugly, and true.
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    # Everything before the first angle bracket is the label; with no brackets there is no
    # label at all, just a bare address.
    label = raw.split("<", 1)[0].strip() if "<" in raw else ""
    label = label.strip().strip('"').strip("'").strip()
    if not label or _ADDR.search(label):
        return ""
    return label[:120]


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

        gone = _disconnected_mailboxes(rows)
        for state in rows:
            if (state.get("company_id"), state.get("account_ref") or "") in gone:
                disable_for(state.get("company_id"), account_ref=state.get("account_ref") or "")
                log.info(f"gmail sync: {str(state.get('company_id'))[:8]} mailbox was disconnected - reading stopped")
                continue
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
        state = {**state, "last_error": None}           # this pass's own error, set by _record_error
        messages = self._fetch(company_id, state)
        stored = 0
        for msg, source in messages:
            try:
                if self._store_one(company_id, state, msg, source):
                    stored += 1
            except Exception as e:
                # One unreadable message must not cost the rest of the pass.
                log.warning(f"gmail sync: could not store a message: {e}")

        reached = not state.get("last_error")          # a pass that could not read keeps its error
        done = {
            "last_synced_at": datetime.now(timezone.utc).isoformat(),
            "last_error": state.get("last_error"),
        }
        if reached:
            done["backfill_done"] = True                # an unread backfill is not a done one
        # Only where migration 121 added the column: writing an unknown one fails the
        # whole state save, and with it `backfill_done`.
        if reached and self._reads_sent(state) and "sent_backfill_done" in state:
            done["sent_backfill_done"] = True
        self._save_state(state, done)
        if stored:
            log.info(f"gmail sync: {stored} new of {len(messages)} read "
                     f"for {str(company_id)[:8]}")
        return {"seen": len(messages), "stored": stored}

    def run_for_lead_senders(self, state: dict, *, senders, recipients) -> dict:
        """Read only known business senders addressed to this saved Sales mailbox.

        Uses the ordinary mailbox converter and durable inbound uniqueness. This
        subset does not mark a whole inbox or sent-folder backfill completed.
        """
        company_id = str(state.get("company_id") or "")
        if not company_id or not state.get("id") or state.get("enabled") is not True:
            return {"seen": 0, "stored": 0, "skipped": 1, "reason": "Mailbox reading is not enabled"}
        allowed_senders = self._exact_addresses(senders)
        allowed_recipients = self._exact_addresses(recipients)
        if not allowed_senders or not allowed_recipients:
            return {"seen": 0, "stored": 0, "skipped": 1, "reason": "No scoped business senders or mailbox recipients"}
        if len(allowed_senders) > 5000:
            raise ValueError("A scoped Sales mailbox pass accepts at most 5000 saved senders")
        days = int(state.get("backfill_days") or DEFAULT_BACKFILL_DAYS)
        if days < 1:
            raise ValueError("Mailbox backfill window must be positive")
        label = str(state.get("scope_label") or "").strip().replace("\\", "\\\\").replace('"', '\\"')
        base = f"in:inbox newer_than:{days}d" + (f' label:"{label}"' if label else "")
        to_scope = "{" + " ".join(f'to:"{address}"' for address in sorted(allowed_recipients)) + "}"
        addresses = sorted(allowed_senders)
        seen_ids = set()
        out = {"seen": 0, "matching": 0, "stored": 0, "ignored": 0, "queries": 0,
               "scope": "Saved business lead senders only", "global_backfill_advanced": False}
        # Each provider query contains at most 25 exact sender addresses and reads
        # one normal bounded page. No personal inbox or Sent query is issued.
        for offset in range(0, len(addresses), 25):
            from_scope = "{" + " ".join(f'from:"{address}"' for address in addresses[offset:offset + 25]) + "}"
            batch, _ = self._one_page(company_id, state, f"{base} {from_scope} {to_scope}", "", strict=True)
            out["queries"] += 1
            for message in batch:
                out["seen"] += 1
                sender = first_address(message.get("sender") or "")
                to_addresses = {address.lower() for address in _ADDR.findall(str(message.get("to") or ""))}
                message_id = str(message.get("messageId") or message.get("id") or "").strip()
                if (sender not in allowed_senders or not (to_addresses & allowed_recipients)
                        or not message_id or message_id in seen_ids):
                    out["ignored"] += 1
                    continue
                seen_ids.add(message_id)
                out["matching"] += 1
                if self._store_one(company_id, state, message, "inbox"):
                    out["stored"] += 1
        return out

    @staticmethod
    def _exact_addresses(values) -> set[str]:
        if not isinstance(values, (list, tuple, set, frozenset)):
            raise ValueError("Mailbox scope must be a collection of exact email addresses")
        out = set()
        for value in values:
            address = str(value).strip().lower()
            if not _ADDR.fullmatch(address):
                raise ValueError("Mailbox scope contains an invalid plain email address")
            out.add(address)
        return out

    # ── Reading ────────────────────────────────────────────────────────────────

    def _fetch(self, company_id: str, state: dict) -> list[dict]:
        """The messages this pass should look at.

        Deliberately NOT the history API yet. `GMAIL_LIST_HISTORY` is the right long-term
        mechanism and it needs a cursor this table does not have until a first pass has run;
        a dated query is correct on both passes and is one call either way at this volume.
        The cursor arrives with the filter, when the volume is known and worth optimising.
        """
        days = int(state.get("backfill_days") or DEFAULT_BACKFILL_DAYS)
        max_pages = MAX_BACKFILL_PAGES
        if state.get("backfill_done"):
            # Steady state: a short window, generously wider than the tick. Overlap is free
            # - the unique index turns a message seen twice into nothing - and a gap is not.
            # One page, because a day of mail fits in one and a tick should stay a tick.
            days, max_pages = 1, 1
        label = (state.get("scope_label") or "").strip()
        window = f"newer_than:{days}d"
        queries = [(window + (f' label:"{label}"' if label else " in:inbox"), "inbox")]

        # WHAT WE SENT, and only where the workspace turned it on (migration 115).
        #
        # This is the half of a mailbox that says who we KNOW, as opposed to who wrote to
        # us, and it is the only source of a warm path that does not depend on the other
        # person having replied. It is fetched as its own query rather than by widening
        # the first: `in:inbox` and `in:sent` are disjoint, the label scope belongs to the
        # inbox half, and a row has to know which folder it came from to be handled
        # correctly downstream. `sent_enabled` missing entirely - a database that has not
        # run 115 - reads as off, which is the same answer as declining.
        #
        # A second consent reads the same folder: `commitments_enabled` (migration 121) is
        # the yes to reading what the founder promised. Either brings sent mail in; what
        # may be done with its words is decided downstream, by which flag is on.
        if self._reads_sent(state):
            sent_window, sent_pages = window, max_pages
            if not state.get("sent_backfill_done", True):
                # The sent folder's first read gets its own backfill. The inbox finished
                # its own long ago on most workspaces, and a one-day window would start the
                # promise ledger blind to everything said last week.
                sent_window = f"newer_than:{int(state.get('backfill_days') or DEFAULT_BACKFILL_DAYS)}d"
                sent_pages = MAX_BACKFILL_PAGES
            queries.append((sent_window + " in:sent", "sent", sent_pages))

        out: list[tuple[dict, str]] = []
        for query, source, *pages in queries:
            page_token = ""
            for _ in range(pages[0] if pages else max_pages):
                batch, page_token = self._one_page(company_id, state, query, page_token)
                out.extend((m, source) for m in batch)
                if not page_token:
                    break
        return out

    @staticmethod
    def _reads_sent(state: dict) -> bool:
        return bool(state.get("sent_enabled") or state.get("commitments_enabled"))

    def _one_page(self, company_id: str, state: dict, query: str,
                  page_token: str, *, strict: bool = False) -> tuple[list[dict], str]:
        """One page of results, and the token for the next - empty when there is none."""
        args: dict = {"query": query, "max_results": PAGE_LIMIT}
        if page_token:
            args["page_token"] = page_token
        from app.core.async_bridge import run_async_safe
        from app.services.integrations.integration_action_service import IntegrationActionService

        result = run_async_safe(
            IntegrationActionService().execute(
                company_id, self.PROVIDER, "email.find", args,
                account_ref=state.get("account_ref") or None),
            default=None, label="mailbox fetch")
        if result is None:
            self._record_error(state, "could not reach the mailbox")
            if strict:
                raise RuntimeError("Scoped Sales mailbox could not be reached")
            return [], ""
        if not result.get("success"):
            log.info(f"gmail sync: mailbox unavailable - {result.get('error')}")
            self._record_error(state, str(result.get("error"))[:300])
            if strict:
                raise RuntimeError("Scoped Sales mailbox read was not confirmed")
            return [], ""

        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        if strict and (not isinstance(result.get("data"), dict)
                       or (not isinstance(data.get("messages"), list)
                           and not (data.get("messages") is None and data.get("resultSizeEstimate") == 0))):
            self._record_error(state, "mailbox response did not contain a confirmed message list")
            raise RuntimeError("Scoped Sales mailbox response was incomplete")
        messages = [m for m in (data.get("messages") or []) if isinstance(m, dict)]
        return messages, str(data.get("nextPageToken") or "")

    # ── Storing ────────────────────────────────────────────────────────────────

    def _store_one(self, company_id: str, state: dict, msg: dict,
                   source: str = "inbox") -> bool:
        """One Gmail message as a row. True if it was new.

        The headers arrive structured here, which is the quiet win of reading the mailbox:
        the forward path has to reconstruct `original_from` and `original_to` out of prose a
        mail client wrote, and gets it wrong sometimes. Here they are just fields.

        `source` IS THE WHOLE SAFETY MODEL FOR SENT MAIL. `_ADMISSIBLE` is an allowlist -
        forward, or inbox that was judged worth surfacing - so a row written as 'sent' is
        invisible to triage, extraction, identity and the reply drafter by construction,
        not by a check any of them had to remember. Write a sent message as 'inbox' and the
        system will read our own outbound mail as a customer request and draft an answer to
        it. Nothing else in this method matters as much as this argument being right.
        """
        gmail_id = str(msg.get("messageId") or msg.get("id") or "").strip()
        if not gmail_id:
            return False

        sender = first_address(msg.get("sender") or "")
        recipient = first_address(msg.get("to") or "")
        payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else {}

        stored = store_message(company_id, {
            "source": source,
            # When the customer sent it, not when we happened to read it. The column
            # defaults to now(), which is right for a forward - it arrives as it is sent -
            # and wrong for a backfill, where a week of mail all lands in one second.
            #
            # Found by the first real run: 47 messages read over a 7-day window reported as
            # "47 a day", which is the exact number this pass exists to measure, off by
            # seven. Everything ordered by received_at was wrong too, so the oldest waiting
            # message was not the one the sweeps would reach first.
            "received_at": self._sent_at(msg),
            "message_id": gmail_id,
            "rfc_message_id": self._rfc_id(payload),
            "thread_id": str(msg.get("threadId") or "") or None,
            "thread_lookedup": True,      # it came with the message; nothing to look up
            "subject": str(msg.get("subject") or "")[:500],
            "to_address": recipient or None,
            # WHICH MAILBOX THIS WAS READ FROM - not the To header, which is
            # `original_to` and can be anything a sender chose to type.
            #
            # They are the same value often enough to hide the difference, and different
            # exactly when it matters: mail bcc'd to a shared mailbox, mail forwarded into
            # it, a customer writing to an alias. With two mailboxes connected, "whose inbox
            # is this from" is the first question of every comparison between them - and it
            # cannot be recovered later from a row that never recorded it.
            "forwarded_by": (state.get("account_ref") or recipient or ""),
            # Already known, so the extract step has nothing to do - and, more to the point,
            # nothing to get wrong.
            "original_from": sender or None,
            # What to CALL them. Kept beside the address rather than instead of it: the
            # address is the identity, the name is the label, and a card needs both.
            "from_name": display_name(msg.get("sender") or "") or None,
            "original_to": recipient or None,
            # Where the sender said an answer belongs, when that is not the sender. This is
            # what separates a client's comment relayed by a project tool from genuinely
            # unanswerable machine mail - the From header makes them identical.
            "reply_to": self._reply_to(payload, sender),
            "original_subject": str(msg.get("subject") or "")[:500] or None,
            "extracted_from": "gmail",
            "raw": {"TextBody": str(msg.get("messageText") or "")[:100000],
                    "labelIds": msg.get("labelIds") or [],
                    "preview": msg.get("preview"),
                    "messageTimestamp": msg.get("messageTimestamp"),
                    # WHAT TO CALL THE PERSON WE WROTE TO. `from_name` is the sender's
                    # label and on a sent row the sender is us, so the name that matters
                    # has nowhere of its own to go. It lives here rather than being
                    # squeezed into `from_name`, where every later reader would take it
                    # for the sender and say the wrong name to the founder's face.
                    "to_name": display_name(msg.get("to") or "") or None,
                    "signals": self._signals(msg, payload)},
        })
        return stored is not None

    #: Headers a mass sender puts on its own mail. Standard, and set by the SENDER rather
    #: than by the mailbox - which is the whole reason to prefer them.
    #:
    #: The first measurement pass leaned on Gmail's category labels, and they removed 90% of
    #: one inbox for free. They are also the wrong foundation: categories come from Gmail's
    #: tabs, tabs are frequently turned off on Workspace accounts, and a business mailbox is
    #: exactly where this feature is meant to run. A filter whose cheap tier disappears on
    #: the accounts that matter is not a cheap tier.
    #:
    #: These travel with the message instead, so they work the same on Gmail, Outlook, Zoho
    #: or anything else - and, measured against this inbox, every bulk sender set at least
    #: one of them: 265 of 296, the same 90% Gmail's tabs reached, without needing tabs.
    #:
    #: THEY ARE NOT A DROP LIST, AND THE MEASUREMENT IS WHY. Of the 8 messages these caught
    #: that Gmail left in Primary, one was a Render alert saying this product's own backend
    #: had exceeded its limits, one was a data-breach notice from Tally, and four were login
    #: OTPs. All machine-sent, all carrying bulk headers because they leave through the same
    #: infrastructure marketing does, and all things a chief of staff should surface rather
    #: than bin. "No human wrote it" is true of every one of them and settles nothing.
    #:
    #: So this identifies MACHINE-SENT, which is a different question from UNWANTED, and the
    #: gap between those two is where a deploy failure lives. What the numbers support is
    #: dropping only where independent signals agree - Gmail's own categoriser puts
    #: transactional mail in Primary, so tabs and headers agreeing on "bulk" was right in
    #: all 257 cases here, and their disagreements are exactly the interesting ones.
    BULK_HEADERS = ("list-unsubscribe", "list-id", "precedence", "auto-submitted",
                    "feedback-id", "x-campaign-id", "x-mailer", "x-autoreply",
                    "x-auto-response-suppress")

    @classmethod
    def _signals(cls, msg: dict, payload: dict) -> dict:
        """The structural facts a filter may drop on, recorded at read time.

        Kept because the filter cannot be designed without them and they cannot be
        recovered later: re-reading a mailbox to find out what last week looked like is a
        second pass over everything, and the headers are free while the message is in hand.

        WHAT IS DELIBERATELY NOT HERE: anything about whether we know the sender. "Not in
        their contacts" is the single most tempting signal and the most dangerous one - a
        customer writing for the first time is an unknown sender by definition, so a rule
        built on it drops precisely the person this whole feature exists to catch. Evidence
        the sender supplied about itself may be dropped on. Absence of evidence may not.
        """
        headers = {str((h or {}).get("name") or "").lower(): str((h or {}).get("value") or "")
                   for h in (payload or {}).get("headers") or []}
        recipients = [a for a in _ADDR.findall(str(msg.get("to") or ""))]
        return {
            # Which ones, not just how many - a sender that only sets Feedback-ID is a
            # different case from one that offers an unsubscribe link, and the difference
            # matters when deciding how much each is worth trusting.
            "bulk": [h for h in cls.BULK_HEADERS if h in headers],
            # A message to one person reads differently from one to a list, whatever its
            # headers say.
            "to_count": len(recipients),
            "has_reply_to": bool(headers.get("reply-to")),
            # Was this sent to an address, or bcc'd to it? No To/Cc match is what a blast
            # looks like from the inside.
            "authenticated": "dkim=pass" in headers.get("authentication-results", "").lower(),
        }

    @staticmethod
    def _sent_at(msg: dict) -> str | None:
        """When Gmail says it arrived. None falls back to the column default (now), which
        is the honest answer when the message carries no usable timestamp."""
        raw = str(msg.get("messageTimestamp") or "").strip()
        if not raw:
            return None
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            log.debug(f"gmail sync: unreadable timestamp {raw!r}")
            return None
        return parsed.astimezone(timezone.utc).isoformat()

    @staticmethod
    def _header(payload: dict, name: str) -> str:
        """One header's value, by name, case-insensitively. Empty when absent."""
        wanted = name.lower()
        for header in (payload or {}).get("headers") or []:
            if str((header or {}).get("name") or "").lower() == wanted:
                return str(header.get("value") or "").strip()
        return ""

    @classmethod
    def _reply_to(cls, payload: dict, sender: str) -> str | None:
        """Where the sender said replies belong, when that is not the sender.

        A project tool sends every notification from one shared address and sets this to a
        per-person one that posts back into the thread. Without it, a client's comment looks
        like unanswerable machine mail - measured here, that was 15 of the 18 surfaced
        messages that appeared to be from a robot.

        Returns None when it merely repeats the sender, so the column carries only the case
        where the two differ. A copy of `original_from` in a second place is one more thing
        that can drift out of step with it and nothing that could ever be read.
        """
        address = first_address(cls._header(payload, "reply-to"))
        return address if address and address != (sender or "").lower() else None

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
                "id", state.get("id")).eq("company_id", state.get("company_id")).execute()
        except Exception as e:
            log.warning(f"gmail sync: could not save state: {e}")

    def _record_error(self, state: dict, error: str) -> None:
        """Kept on the row so a mailbox that has quietly stopped syncing can be found.
        Silence and success look identical from outside otherwise."""
        state["last_error"] = (error or "could not read the mailbox")[:300]   # the pass sees it too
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
        # Read it NOW, in the background, and say what was found. Waiting for the heartbeat
        # meant the visible result of granting mailbox access was a toggle turning green -
        # at the one moment the product can show that it already knows their work.
        try:
            from app.services.inbox.mailbox_first_read import run_async
            run_async(company_id, account_ref=account_ref)
        except Exception as e:
            # Never at the cost of the consent itself: the flag is saved either way, and
            # the sweep will pick the mailbox up on its own schedule.
            log.warning(f"gmail sync: first read could not start: {e}")
        return (res.data or [None])[0]
    except Exception as e:
        log.warning(f"gmail sync: could not enable for {company_id}: {e}")
        return None


def _disconnected_mailboxes(states: list[dict]) -> set[tuple[str, str]]:
    """(company_id, account_ref) of mailboxes whose Gmail connection the founder disconnected.
    One read for every workspace in the sweep; a mailbox with no connection row is left alone."""
    companies = sorted({str(s.get("company_id")) for s in states if s.get("company_id")})
    if not companies:
        return set()
    try:
        rows = (supabase.table("integrations").select("company_id,account_ref,status")
                .in_("company_id", companies).eq("provider", "gmail").execute().data or [])
    except Exception as e:
        log.debug(f"gmail sync: connection status unavailable ({e})")
        return set()
    return {(str(r.get("company_id")), r.get("account_ref") or "") for r in rows
            if r.get("status") == "disconnected"}


def disable_for(company_id: str, *, account_ref: str | None = "") -> bool:
    """Withdraw it; account_ref None withdraws every mailbox of the workspace. Rows already
    read stay - they are a record of what was read, and deleting them would leave the
    founder unable to see what happened."""
    try:
        query = supabase.table("gmail_sync_state").update({"enabled": False}).eq("company_id", company_id)
        if account_ref is not None:
            query = query.eq("account_ref", account_ref)
        query.execute()
        return True
    except Exception as e:
        log.warning(f"gmail sync: could not disable for {company_id}: {e}")
        return False
