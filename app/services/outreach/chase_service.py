"""Telling someone you have not forgotten them.

Seven people are waiting on a reply here, the oldest for a week. Every one of them wrote,
got nothing back, and has no idea whether their message arrived, was read, or was ignored.
The reply they are owed is a real answer and that is the founder's to write - but the
SILENCE is not owed to anybody, and it is the part that does the damage.

WHAT THIS DOES NOT DO IS SEND. It writes the acknowledgment and raises it, and a person
presses the button - the same shape as an inbound reply draft.

That was a deliberate step back from an earlier version that sent unattended, and the
reason is in the list itself. `AwaitingReplyService` finds "a known contact wrote and
nothing went back", which is exactly right for a dashboard and not sufficient for a send:
one of the five threads waiting here is a cold pitch from a vendor. "Apologies for the
slow reply, coming back to you shortly" is a fine thing to say to a client and an actively
bad thing to say to somebody selling to you - it reads as interest, and nothing structural
in the mailbox distinguishes the two.

So the machine does the part it is good at - noticing who has been waiting, checking
nobody already answered them, writing a sentence that promises nothing - and stops at the
judgement it cannot make: whether this particular person is owed a reply at all. That
judgement takes about a second per row from someone who knows who these people are.

NO DATE, EVER. "I'll come back to you by Friday" is a commitment the founder did not make,
to a deadline nobody chose, and it converts a small courtesy into a promise somebody has to
keep. The acknowledgment stops at "shortly".

ONCE PER THREAD. A chase that repeats is worse than no chase: the first one buys patience
and the second one spends it, and a person receiving two identical apologies learns that
neither came from a human. The marker goes down when the draft is RAISED, not when it is
sent - otherwise every tick raises another card for a thread the founder is still
thinking about.

AND IT CHECKS THE SENT FOLDER FIRST. `AwaitingReplyService` carries an honest limit - it
only sees replies that went out THROUGH this product, so a founder who answered from the
Gmail app leaves no trace in it. That is a fine caveat under a list on a dashboard and an
unacceptable one before sending: apologising for silence to somebody who was answered
yesterday is worse than the silence was. So the mailbox itself is asked before anything
goes, which closes that gap rather than warning about it.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: How long somebody waits before this is worth raising at all. Two days is the dashboard's
#: threshold for showing a thread; a card asking whether to apologise should be slower than
#: that, or it arrives while the founder was still reasonably going to answer today.
MIN_DAYS_WAITING = 3

#: Drafts raised per sweep. Nine near-identical cards at once is a list somebody clears
#: without reading, which is the same as never having asked them.
MAX_PER_SWEEP = 3

#: The approval type. The executor that actually sends is keyed on this string - see
#: ApprovalService._execute_chase_ack.
APPROVAL_TYPE = "chase_ack"

#: Where "we already chased this thread" is remembered.
MARKER = "thread_chased"
MARKER_LOOKBACK = 400


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def acknowledgment(name: str | None) -> str:
    """The whole message. Fixed wording, because that is what makes it safe to send.

    Written in the first person because it goes from the founder's own address - a note
    that refers to them in the third person from their own mailbox reads as a bot, which
    is exactly the impression the courtesy is meant to avoid.
    """
    first = (name or "").strip().split(" ")[0] if (name or "").strip() else ""
    greeting = f"Hi {first}," if first and "@" not in first else "Hi,"
    return (
        f"{greeting}\n\n"
        "Apologies for the slow reply - your message hasn't been forgotten. "
        "I'm coming back to you on it shortly.\n\n"
        "Thanks for your patience."
    )


class ChaseService:

    def __init__(self, waiting=None):
        self._waiting = waiting
        from app.repositories.memory_repository import MemoryRepository

        self._memory = MemoryRepository()

    def _awaiting(self):
        if self._waiting is None:
            from app.services.inbox.awaiting_reply_service import AwaitingReplyService

            self._waiting = AwaitingReplyService()
        return self._waiting

    # ── The sweep ────────────────────────────────────────────────────────────

    def run_for_all_companies(self) -> dict:
        """Every company, one at a time. A failure in one is not a reason to skip the rest."""
        totals = {"chased": 0, "already_answered": 0, "skipped": 0}
        try:
            from app.repositories.company_repository import CompanyRepository

            companies = CompanyRepository().get_all()
        except Exception as e:
            log.warning(f"chase: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            try:
                for k, v in self.sweep(cid).items():
                    totals[k] = totals.get(k, 0) + v
            except Exception as e:
                log.warning(f"chase failed for {cid}: {e}")
        return totals

    def sweep(self, company_id: str) -> dict:
        counts = {"drafted": 0, "already_answered": 0, "skipped": 0}
        done = self._marked(company_id)
        if done is None:
            # We cannot tell what was already chased, and a second apology is worse than
            # none - so nothing goes until the markers are readable again.
            return counts
        for row in self._awaiting().waiting(company_id, min_days=MIN_DAYS_WAITING):
            if counts["drafted"] >= MAX_PER_SWEEP:
                break
            thread = str(row.get("thread_id") or "")
            address = (row.get("address") or "").strip().lower()
            if not address or (thread and thread in done) or address in done:
                counts["skipped"] += 1
                continue

            # Resolved per thread, from the address THEY wrote to - not from whichever
            # mailbox happens to be primary. A contact wrote to the work address; a reply
            # from the personal one is a stranger answering.
            sender = self._sender(company_id, row.get("wrote_to"))
            if not sender.get("address"):
                counts["skipped"] += 1
                continue

            # The founder may have answered from their phone. Ask the mailbox, not our
            # own record of it.
            if self._already_replied(company_id, sender, address,
                                     _parse(row.get("last_message_at"))):
                # Marked as well as counted: the thread is settled, and re-checking it
                # every tick is a mailbox search per thread, forever.
                self._mark(company_id, thread or address)
                counts["already_answered"] += 1
                continue

            # Marked on RAISE, not on send - otherwise every tick raises another card for a
            # thread the founder has not decided about yet - and marked FIRST, with the save
            # checked. The memory save returns nothing rather than raising when it fails, and
            # with the mark written after the card and never checked, one morning of failed
            # saves raised the same three "waiting 3 days" cards every half hour: 39 cards
            # for 22 people in four and a half hours. Unable to remember, the sweep stops.
            mark = self._mark(company_id, thread or address)
            if not mark:
                log.warning(f"chase[{company_id[:8]}]: could not record the chase - "
                            "stopping so no one is chased twice")
                break
            if self._raise_draft(company_id, sender, row):
                counts["drafted"] += 1
            else:
                # Not raised, so not chased: the mark goes, and the next sweep tries again.
                self._unmark(mark)
                counts["skipped"] += 1

        if counts["drafted"] or counts["already_answered"]:
            log.info(f"chase[{company_id[:8]}]: {counts}")
        return counts

    # ── The checks ───────────────────────────────────────────────────────────

    def _already_replied(self, company_id: str, sender: dict, address: str,
                         since: datetime | None) -> bool:
        """Has anything gone from this mailbox to them since they wrote?

        Fails CLOSED - an unreadable mailbox counts as "already replied" and the chase is
        skipped. The cost of that is a courtesy nobody sends; the cost of the other
        mistake is apologising for silence to somebody who was answered yesterday.
        """
        try:
            import asyncio

            from app.core.container import container

            res = asyncio.run(container.integration_action.execute(
                company_id=company_id, provider="gmail",
                action_name="gmail-find-email",
                props={"query": f"to:{address}", "max_results": 5},
                account_ref=sender.get("account_ref")))
        except Exception as e:
            log.warning(f"chase: could not read the mailbox for {address}: {e}")
            return True
        if not res.get("success"):
            log.warning(f"chase: mailbox search refused for {address}: {res.get('error')}")
            return True

        for msg in ((res.get("data") or {}).get("messages")) or []:
            when = _parse(msg.get("messageTimestamp"))
            if when and (not since or when > since):
                log.info(f"chase: {address} was already answered on {when:%d %b} - "
                         f"staying quiet")
                return True
        return False

    def _raise_draft(self, company_id: str, sender: dict, row: dict) -> bool:
        """Write the acknowledgment and hand it to a person. Nothing leaves here.

        `risk_level` is high and there is no expiry, for the same reasons the inbound
        reply draft has neither: it is outward-facing and cannot be taken back, and the
        person at the other end wrote in - an approval that quietly expires is somebody
        who never heard anything at all.
        """
        subject = (row.get("subject") or "").strip()
        who = row.get("who") or row["address"]
        try:
            from app.services.workflow.approval_service import ApprovalService

            approval = ApprovalService().request_approval(
                company_id,
                title=f"Acknowledge {who}: waiting {row.get('days_waiting')} days",
                type=APPROVAL_TYPE,
                payload={
                    "to": row["address"],
                    "subject": f"Re: {subject}" if subject else "Following up",
                    "body": acknowledgment(row.get("who")),
                    # Settled now and carried, not recomputed at send time: what the
                    # founder approves has to be what goes out, including who it is from.
                    "reply_from": sender.get("address") or "",
                    "reply_account_ref": sender.get("account_ref") or "",
                    # So the reply lands inside their conversation rather than beside it.
                    "thread_id": str(row.get("thread_id") or ""),
                    "summary": f"{who} wrote {row.get('days_waiting')} days ago and has "
                               f"had nothing back. This says their message arrived and an "
                               f"answer is coming. It promises nothing else - no date, no "
                               f"claim about the answer.",
                    "customer_wrote": subject,
                },
                risk_level="high",
            )
        except Exception as e:
            log.warning(f"chase: could not raise a draft for {row['address']}: {e}")
            return False
        return bool(approval)

    @staticmethod
    def _sender(company_id: str, wrote_to: str | None) -> dict:
        """The mailbox that answers - the one THEY wrote to, or nothing.

        Not the primary. Measured on the real threads this was built against: the contact
        wrote to the work address and the primary is the personal Gmail, so a draft built
        from the primary would have apologised to him from a mailbox he has never seen.
        `find_by_address` is the same lookup inbound routing already does, and using it
        here is the difference between answering and appearing to be somebody else.

        Returns {} when the address cannot be placed, and the caller skips the thread.
        That is the same refusal `_execute_inbound_reply` makes: no settled account means
        no send, because falling back to whichever mailbox is primary is exactly the
        mistake that is invisible until the customer notices it.
        """
        target = (wrote_to or "").strip().lower()
        if not target:
            return {}
        try:
            from app.repositories.integration_repository import IntegrationRepository
            from app.utils.action_permissions import is_action_blocked

            row = IntegrationRepository().find_by_address(company_id, "gmail", target)
            if (not row or row.get("status") != "connected"
                    or is_action_blocked(row, "gmail-send-email")):
                log.info(f"chase: nothing connected can send as {target} - skipping")
                return {}
            config = row.get("config") or {}
            return {"account_ref": row.get("account_ref"),
                    "address": config.get("primary_address") or target}
        except Exception as e:
            log.warning(f"chase: sender could not be resolved for {target}: {e}")
            return {}

    # ── Once per thread ──────────────────────────────────────────────────────

    def _marked(self, company_id: str) -> set | None:
        """Threads already chased, or None when that cannot be established.

        None rather than an empty set, and the difference is the whole point: an empty set
        means "nothing has been chased yet" and lets the sweep run, while a failed read
        means "we do not know" and must stop it. Returning `set()` for both is how a
        database blip turns into every waiting contact being apologised to twice.
        """
        try:
            rows = self._memory.get_by_type(company_id, MARKER, limit=MARKER_LOOKBACK)
            return {(r.get("content") or "").strip() for r in rows}
        except Exception as e:
            log.warning(f"chase: marker read failed, staying quiet: {e}")
            return None

    def _mark(self, company_id: str, key: str) -> str:
        """Remember this thread as chased: the marker's id, or "" when it was not kept."""
        try:
            saved = self._memory.save(company_id, MARKER, title=None, content=key,
                                      source="chase")
        except Exception as e:
            log.warning(f"chase: marker write failed: {e}")
            return ""
        return str((saved or {}).get("id") or "") if isinstance(saved, dict) else ""

    def _unmark(self, mark_id: str) -> None:
        try:
            self._memory.delete_ids([mark_id])
        except Exception as e:
            log.warning(f"chase: marker {mark_id} could not be removed: {e}")
