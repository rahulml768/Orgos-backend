"""The free tier: what can be settled without asking a model anything.

Measured before it was written, on 296 real messages from a real mailbox, which is why the
rules here are the ones they are and not the ones that sounded right.

WHAT THE MEASUREMENT SAID.

Gmail's own disposable tabs removed most of that inbox for nothing, and are the wrong thing
to build on alone: tabs are frequently off on the Workspace accounts this feature is actually
for, and then the CATEGORY_* labels simply do not exist. The bulk headers a sender puts on
its own mail - List-Unsubscribe, List-Id, Precedence, Feedback-ID - travel with the message,
so they read identically on Gmail, Outlook or anything else.

And then the part that changed the design. Taken alone, those headers would have dropped a
Render alert saying this product's own backend had exceeded its limits, a data-breach notice
from Tally, and four login OTPs. Every one machine-sent, every one carrying bulk headers
because it left through the same infrastructure marketing does, and every one worth showing
a founder. "No human wrote it" is true of all of them and settles nothing: MACHINE-SENT and
UNWANTED are different questions, and a deploy failure lives in the gap.

So nothing here drops on one signal. Two independent ones have to agree: one of Gmail's
disposable categories (Promotions, Social, Forums or Spam), and the sender's own headers.
`CATEGORY_UPDATES` is deliberately excluded. A live mailbox disproved the earlier belief
that actionable transactional mail reliably stays in Primary: Render resource failures,
Supabase security notices and Gmail capacity warnings all arrived as Updates with bulk
headers. Those ambiguous messages go to the model rather than the bin.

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

#: Gmail's disposable tabs. Present only when the account has tabs enabled, which is why
#: they are one half of an agreement and never the whole test. Updates is NOT here: it is
#: also where real security, capacity, billing and service-health alerts land.
BULK_DROP_CATEGORY_LABELS = {
    "CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_FORUMS", "SPAM",
}

#: How many rows one pass settles. Generous - this costs nothing but a read.
SWEEP_LIMIT = 200

#: What a learned rule is allowed to say, enforced here as well as in the schema.
#:
#: Not redundant. The database check constraint stops `drop` being STORED; this stops it
#: being OBEYED, and the two protect against different things - a row written by a
#: migration, by hand, by a future caller, or by a schema that gets relaxed by someone who
#: does not know why it was tight. The one rule this whole design rests on should not
#: depend on every future writer having read the comment.
LEARNABLE = ("hold", "surface")


def _learned(verdict: str) -> str:
    """A rule's verdict, clamped. Anything unrecognised becomes `hold`: still visible,
    still checkable, and never the one outcome that cannot be found again."""
    v = str(verdict or "").strip().lower()
    return v if v in LEARNABLE else "hold"


class InboxFilter:
    """Settles what is certain, and hands everything else on rather than guessing."""

    def classify(self, row: dict, *, own_addresses: set[str] | None = None,
                 rules: dict[str, dict] | None = None) -> dict:
        """One message: `drop`, `hold`, `surface`, or `review` - and why.

        Three tiers in one place, in the order their evidence deserves:

            a founder's own rule   they said so. Beats everything, including structural -
                                   if they want the Render alerts, headers do not get a
                                   vote.
            structural             two independent signals agreeing that a mass sender
                                   sent this. The only tier that may DROP.
            a learned rule         a decision already made about this sender. May hold or
                                   surface, never drop.

        `review` means none of them settled it, which is the model's job and nothing here
        pretends otherwise.
        """
        raw = row.get("raw") or {}
        sender = str(row.get("original_from") or "").strip().lower()
        rules = rules or {}

        rule = rules.get(sender)
        if rule and rule.get("created_by") == "founder":
            # An explicit instruction outranks the evidence. Measured reason: transactional
            # mail that matters - a Render alert about your own backend, a breach notice -
            # carries the same bulk headers marketing does, so the structural tier would
            # drop it. A founder who has said "always show me this" must not be overruled
            # by a header the sender happens to set.
            return self._verdict(_learned(rule.get("verdict") or "surface"),
                                 rule.get("reason") or "you asked to always see this sender",
                                 by="founder", rule_id=rule.get("id"))

        if sender and sender in (own_addresses or set()):
            # This account's own mail - a digest we sent, a note the founder wrote to
            # themselves. No customer is waiting at the other end of it, so this is the one
            # single-signal drop, and it is safe for a structural reason rather than a
            # statistical one.
            return self._verdict("drop", "this account sent it")

        by_category = bool(BULK_DROP_CATEGORY_LABELS
                           & set(raw.get("labelIds") or []))
        bulk = list((raw.get("signals") or {}).get("bulk") or [])

        if by_category and bulk:
            return self._verdict(
                "drop", f"bulk by both signals ({', '.join(bulk[:3])}, and Gmail sorted it)")

        # Settled before, by a decision somebody can read and undo. This is where the work
        # actually goes: on a real business mailbox 81 of the 87 weekly messages that get
        # this far come from two addresses, and judging those again every week is paying
        # repeatedly for an answer already given.
        if rule:
            return self._verdict(_learned(rule.get("verdict")),
                                 rule.get("reason") or f"a rule for {sender}",
                                 by="learned", rule_id=rule.get("id"))

        if bulk:
            # The Render/Tally/OTP case: machine-sent, and possibly the most important
            # thing in the inbox.
            return self._verdict(
                "review", f"machine-sent ({', '.join(bulk[:3])}), but no disposable "
                          "mail category agreed")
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
        rules: dict[str, dict] = {}
        applied: list[str] = []
        counts = {"dropped": 0, "review": 0, "held": 0, "surfaced": 0}
        for row in rows:
            company_id = row.get("company_id")
            if company_id not in rules:
                from app.repositories.inbox_rule_repository import InboxRuleRepository

                # Once per workspace per pass, not once per message: fifty messages come
                # from a handful of senders, and fifty round trips to learn the same three
                # answers is how a free tier stops being free.
                rules[company_id] = InboxRuleRepository().active_rules(company_id)
            if company_id not in own:
                own[company_id] = self._own_addresses(company_id)
            try:
                out = self.classify(row, own_addresses=own[company_id],
                                    rules=rules[company_id])
            except Exception as e:
                log.warning(f"inbox filter: {row.get('id')} raised: {e}")
                continue
            rule_id = out.pop("_rule_id", None)
            if rule_id:
                applied.append(rule_id)
            self._save(row.get("id"), out)
            counts[{"drop": "dropped", "review": "review",
                    "hold": "held", "surface": "surfaced"}[out["attention"]]] += 1

        if applied:
            from app.repositories.inbox_rule_repository import InboxRuleRepository

            InboxRuleRepository().mark_applied(sorted(set(applied)))
        if any(counts.values()):
            log.info(f"inbox filter: {counts}")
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
    def _verdict(attention: str, reason: str, *, by: str = "structural",
                 rule_id: str | None = None) -> dict:
        out = {"attention": attention, "attention_reason": reason,
               "attention_by": by,
               "attention_at": datetime.now(timezone.utc).isoformat()}
        if rule_id:
            # Not stored on the email - carried back so the sweep can stamp the rule as
            # used. A rule nobody has applied in months is one whose sender has gone quiet
            # or whose reason has gone stale, and both are worth seeing before trusting it.
            out["_rule_id"] = rule_id
        return out

    @staticmethod
    def _save(email_id, fields: dict) -> None:
        try:
            supabase.table("inbound_emails").update(fields).eq("id", email_id).execute()
        except Exception as e:
            log.warning(f"inbox filter: could not save for {email_id}: {e}")
