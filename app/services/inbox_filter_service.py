"""The free tier: what can be settled without asking a model anything.

Measured before it was written, on 296 real messages from a real mailbox, which is why the
rules here are the ones they are and not the ones that sounded right.

WHAT THE MEASUREMENT SAID.

Gmail's own tabs removed 90% of that inbox for nothing, and are the wrong thing to build on:
tabs are frequently off on the Workspace accounts this feature is actually for, and then the
CATEGORY_* labels simply do not exist. The bulk headers a sender puts on its own mail -
List-Unsubscribe, List-Id, Precedence, Feedback-ID - reached the same 90% and travel with
the message, so they read identically on Gmail, Outlook or anything else.

And then the part that changed the design. Taken alone, those headers would have dropped a
Render alert saying this product's own backend had exceeded its limits, a data-breach notice
from Tally, and four login OTPs. Every one machine-sent, every one carrying bulk headers
because it left through the same infrastructure marketing does, and every one worth showing
a founder. "No human wrote it" is true of all of them and settles nothing: MACHINE-SENT and
UNWANTED are different questions, and a deploy failure lives in the gap.

So nothing here drops on one signal. Two independent ones have to agree - Gmail's
categoriser, which puts transactional mail in Primary, and the sender's own headers. On the
296 they agreed 257 times and were right every time; their 17 disagreements are exactly the
interesting cases, and those go to the model rather than the bin.

WHAT THIS TIER MAY NEVER DO. Drop on the absence of a fact. "The sender is not in their
contacts" is the most tempting rule available and the most dangerous: a customer writing for
the first time is an unknown sender by definition, so a filter built on it silently discards
precisely the person this whole feature exists to catch. Evidence a sender supplied about
itself may be dropped on; not knowing something may not.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

#: Gmail's own tabs. Present only when the account has tabs enabled, which is why they are
#: one half of an agreement and never the whole test.
CATEGORY_LABELS = {"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL",
                   "CATEGORY_UPDATES", "CATEGORY_FORUMS", "SPAM"}

#: How many rows one pass settles. Generous - this costs nothing but a read.
SWEEP_LIMIT = 200


class InboxFilter:
    """Settles what is certain, and hands everything else on rather than guessing."""

    def classify(self, row: dict, *, own_addresses: set[str] | None = None) -> dict:
        """One message: `drop` or `review`, and why.

        Never returns `surface` or `hold`. Both of those are judgements about whether a
        person cares, and nothing in this file knows that - claiming otherwise is how a
        free tier quietly becomes the thing making the decisions.
        """
        raw = row.get("raw") or {}
        sender = str(row.get("original_from") or "").strip().lower()

        if sender and sender in (own_addresses or set()):
            # This account's own mail - a digest we sent, a note the founder wrote to
            # themselves. No customer is waiting at the other end of it, so this is the one
            # single-signal drop, and it is safe for a structural reason rather than a
            # statistical one.
            return self._verdict("drop", "this account sent it")

        by_category = bool(CATEGORY_LABELS & set(raw.get("labelIds") or []))
        bulk = list((raw.get("signals") or {}).get("bulk") or [])

        if by_category and bulk:
            return self._verdict(
                "drop", f"bulk by both signals ({', '.join(bulk[:3])}, and Gmail sorted it)")
        if bulk:
            # The Render/Tally/OTP case: machine-sent, and possibly the most important
            # thing in the inbox.
            return self._verdict("review", f"machine-sent ({', '.join(bulk[:3])}), "
                                           "but Gmail left it in Primary")
        if by_category:
            return self._verdict("review", "Gmail sorted it away, but it carries no bulk "
                                           "headers of its own")
        return self._verdict("review", "nothing structural says it is bulk")

    def sweep(self, limit: int = SWEEP_LIMIT) -> dict:
        """Everything read from a mailbox and not yet settled."""
        try:
            rows = (supabase.table("inbound_emails").select("*")
                    .eq("source", "inbox").is_("attention", "null")
                    .order("received_at", desc=True)
                    .limit(limit).execute().data or [])
        except Exception as e:
            log.warning(f"inbox filter sweep: could not list: {e}")
            return {"dropped": 0, "review": 0}

        own: dict[str, set[str]] = {}
        counts = {"dropped": 0, "review": 0}
        for row in rows:
            company_id = row.get("company_id")
            if company_id not in own:
                own[company_id] = self._own_addresses(company_id)
            try:
                out = self.classify(row, own_addresses=own[company_id])
            except Exception as e:
                log.warning(f"inbox filter: {row.get('id')} raised: {e}")
                continue
            self._save(row.get("id"), out)
            counts["dropped" if out["attention"] == "drop" else "review"] += 1

        if counts["dropped"] or counts["review"]:
            log.info(f"inbox filter: {counts['dropped']} dropped, "
                     f"{counts['review']} for the model")
        return counts

    @staticmethod
    def _own_addresses(company_id: str) -> set[str]:
        """Every address this workspace sends as - filled by ReplyIdentityService from
        Gmail's own send-as list, so this is Gmail's answer rather than a guess."""
        try:
            from app.repositories.integration_repository import IntegrationRepository

            config = ((IntegrationRepository().get_by_company_and_provider(
                company_id, "gmail") or {}).get("config") or {})
        except Exception as e:
            log.warning(f"inbox filter: could not read own addresses: {e}")
            return set()
        out = {str(a).strip().lower() for a in (config.get("addresses") or [])}
        primary = str(config.get("primary_address") or "").strip().lower()
        if primary:
            out.add(primary)
        return {a for a in out if a}

    @staticmethod
    def _verdict(attention: str, reason: str) -> dict:
        return {"attention": attention, "attention_reason": reason,
                "attention_by": "structural",
                "attention_at": datetime.now(timezone.utc).isoformat()}

    @staticmethod
    def _save(email_id, fields: dict) -> None:
        try:
            supabase.table("inbound_emails").update(fields).eq("id", email_id).execute()
        except Exception as e:
            log.warning(f"inbox filter: could not save for {email_id}: {e}")
