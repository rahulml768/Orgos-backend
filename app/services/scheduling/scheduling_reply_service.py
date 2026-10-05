"""Reading the answer to a question we asked.

Cheap on purpose, and narrow on purpose. This does NOT read the mailbox. It reads the
handful of messages from addresses this company has an OPEN OFFER with - on a real mailbox
that is nearly always zero rows and no model call at all.

THE NARROWNESS IS ALSO THE SAFETY. A general "is this about scheduling" pass over a whole
inbox finds scheduling in a webinar newsletter, in a calendar notification, in somebody
else's thread. Requiring an open row means the only message a model is ever asked about
here is a reply to a question this product asked, of the person it asked.

WHAT IT MAY DECIDE, AND WHAT IT MAY NOT - the whole design is in this table:

    picks an offered slot   BOOK IT. Bounded by `options`: the slot must be one we put in
                            front of them, so the worst a misread can do is book the wrong
                            row from a list the founder already approved. Not a meeting
                            invented out of prose.
    declines / not now      Close it. Nothing is sent, the founder is told.
    counters with a time    The MODEL never produces the date - see `_counter` for the
                            measurement that forced that, where the same sentence resolved
                            to a Sunday. What it may do is read their words; the time
                            itself is arithmetic over the working week.
                            Inside the founder's working day and free, their proposal is
                            TAKEN (`_accept_counter`): agreeing to somebody's own suggested
                            time invents nothing, and asking "would you like the time you
                            just asked for?" is the politeness that makes an assistant
                            useless. Outside those hours it is held and the founder asked,
                            with both clocks named - their afternoon can be your midnight,
                            and only they can agree to their own night.
                            Either way the founder is told in THEIR contact's own words, so
                            a reply offering two times shows both, not only the one taken.
    anything else           Hand back. `handed_back` is not a failure state - it is the
                            honest one, and most of what a scheduling thread can turn into
                            (a change of scope, a different attendee, a question about the
                            meeting rather than its time) is nothing a model should settle.

NOTHING HERE SENDS AN EMAIL BY ITSELF except a confirmation of something already agreed.
Re-offers go back through the same gate the first offer did.

This table is the contract, and it drifted once: it said a counter was never booked long
after `_accept_counter` had been written to book one. Read on its own it argued for a
"fix" that would have removed working behaviour - so if the code below and this table ever
disagree again, the code is what runs and this is what is wrong.
"""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

#: Open offers examined per sweep. Bounded to clear a backlog steadily rather than in one
#: long tick; in practice this is a handful at most.
SWEEP_LIMIT = 25

#: The approval type for an offer the founder has to release. Raised only when
#: `scheduling_autosend` is off - see `_raise_for_approval` for why it is a row rather
#: than the chat action this used to produce. The executor is
#: ApprovalService._execute_scheduling_offer.
OFFER_APPROVAL_TYPE = "scheduling_offer"

_SYSTEM = (
    "Somebody was offered a short list of times for a meeting and has replied. Decide "
    "which of four things their reply does, and nothing else.\n\n"

    "  picked    - they accepted one of the offered times. Give its index.\n"
    "  countered - they proposed a DIFFERENT time, or a day/window that is not on the "
    "list.\n"
    "  declined  - they are not doing this, or not now.\n"
    "  unclear   - anything else: a question, a change of subject, a reply about the "
    "meeting rather than its time, or a message you cannot read confidently.\n\n"

    "PICKED MEANS ONE OF THE LISTED TIMES, NOT A TIME THAT RESEMBLES ONE. 'Tuesday works' "
    "is picked when exactly one offered time is on a Tuesday, and COUNTERED when two are - "
    "because then they have not told you which. 'Tuesday but later' is countered, not "
    "picked: they changed it.\n\n"

    "WHEN IN DOUBT, UNCLEAR. Every other verdict causes something to happen to a real "
    "person's diary - a booking, an invitation, a second email. Unclear causes a human to "
    "read it, which is never the wrong outcome, only the slower one. A reply you are 70% "
    "sure about is unclear.\n\n"

    "DO NOT INFER WILLINGNESS. Politeness is not acceptance: 'sounds good, let me check "
    "with the team' has not picked anything.\n\n"

    'Return ONLY JSON: {"verdict": str, "index": int|null, "counter": str|null, '
    '"counter_time": str|null, "counter_day": int|null, '
    '"counter_zone": str|null, "defer": str|null, '
    '"note": str}\n\n'

    "`index` is 0-based into the offered list and required for picked.\n"
    "`counter` is WHAT THEY WROTE about the time they want - their own words, quoted or "
    "close to it.\n"
    "`counter_time` is ONLY the clock time they asked for, 24-hour \"HH:MM\". \"3pm\" is "
    '"15:00". Null if they named no specific time.\n'
    "`counter_day` is 0-based into the OFFERED LIST, naming the option whose DAY they "
    "mean - so \"3pm instead\" against an offer that was all Tuesday is 0, and \"Wednesday "
    "at 3\" is the index of the Wednesday option. Null if they meant a day that is not in "
    "the offered list at all, or did not say.\n\n"

    "DO NOT RETURN A DATE, and do not try to work one out. You are asked for the day as a "
    "POINTER INTO A LIST, not as a calendar date, because that is the part you can be "
    "checked on. Given a weekday and asked for its date, models here have answered with a "
    "date two years in the past and with the wrong day of the week; the date is worked out "
    "from the list instead.\n"
    "`counter_zone` is the time zone THEY attached to their time, as an IANA name "
    "(\"Asia/Kuwait\", \"UTC\") - null when they named none, which means their time is "
    "in the meeting's own zone. Naming the zone is a lookup, not arithmetic: do NOT "
    "convert the hour into another zone, do not do the sum. Put their clock time in "
    "`counter_time` exactly as they wrote it and the zone here; the conversion is done "
    "from the calendar.\n"
    "`defer` is the stretch of time they pushed this INTO, when a decline names one - "
    "one of \"next_week\", \"week_after\", \"next_month\", or null when they named none. "
    "It is a pointer like `counter_day`, not a date, and for the same reason: which "
    "Monday that is comes from the calendar here, not from you.\n"
    "`note` is one short clause saying what they said, in their terms."
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


class SchedulingReplyService:

    def __init__(self, requests=None, avail=None):
        from app.repositories.scheduling_request_repository import (
            SchedulingRequestRepository,
        )

        self._requests = requests or SchedulingRequestRepository()
        self._avail = avail

    def _availability(self):
        if self._avail is None:
            from app.services.scheduling.availability_service import AvailabilityService

            self._avail = AvailabilityService()
        return self._avail

    # ── The sweep ────────────────────────────────────────────────────────────

    def sweep(self, limit: int = SWEEP_LIMIT) -> dict:
        counts = {"booked": 0, "reoffered": 0, "sent": 0, "declined": 0,
                  "handed_back": 0, "expired": 0, "unread": 0}

        for row in self._expire_overdue():
            counts["expired"] += 1

        # Offers that have been WRITTEN and not yet sent. Until this existed, a
        # counter-proposal produced new times, told the founder "three more are ready to
        # go out", set the row to `pending_send` - and nothing anywhere read that status.
        # The conversation dead-ended one round in, while the founder had been told it had
        # not. A round that cannot send is worse than no second round at all.
        for req in self._requests.pending_send(limit=limit):
            try:
                if self._send_offer(req):
                    counts["sent"] += 1
            except Exception as e:
                log.warning(f"scheduling: could not send offer {req.get('id')}: {e}")

        for req in self._requests.live(limit=limit):
            try:
                message = self._reply_to(req)
            except Exception as e:
                log.warning(f"scheduling reply lookup failed for {req.get('id')}: {e}")
                continue
            if not message:
                counts["unread"] += 1
                continue
            # Claimed only once there is something to act on - see the repository. Claiming
            # every live offer on the way past would leave rows marked `handling` for the
            # nearly-always case of nobody having replied yet.
            if not self._requests.claim(str(req["id"])):
                continue
            try:
                outcome = self.handle(req, message)
                if outcome == "unread":
                    # The model was unavailable, not an answer we understood. Put it back
                    # rather than leaving it claimed by a run that decided nothing.
                    self._requests.release(str(req["id"]))
                else:
                    # This answer belongs to the scheduling question WE asked. Retire it
                    # from the generic inbox lane before that lane drafts a second,
                    # unrelated response or the proactive digest reports an already-
                    # handled message as needing the founder. The heartbeat runs this
                    # sweep before generic triage; the mark is the durable boundary for
                    # direct/manual runs and later sweeps.
                    self._consume_message(req, message, outcome)
            except Exception as e:
                log.warning(f"scheduling reply handling failed for {req.get('id')}: {e}")
                continue
            if outcome in counts:
                counts[outcome] += 1

        if any(v for k, v in counts.items() if k != "unread"):
            log.info(f"scheduling replies: {counts}")
        return counts

    @staticmethod
    def _consume_message(req: dict, message: dict, outcome: str) -> None:
        """Remove an answered scheduling turn from the generic reply/proactive lane.

        `hold` here does not mean the reply was unimportant. It means the workflow that
        opened the thread has already consumed it, so there is no remaining inbox action.
        This is a recorded workflow fact, unlike a sender or subject vocabulary.
        """
        email_id = str(message.get("id") or "").strip()
        if not email_id:
            return
        now = datetime.now(timezone.utc).isoformat()
        fields = {
            "attention": "hold",
            "attention_reason": (
                f"handled by scheduling request {req.get('id')} ({outcome})"
            ),
            "attention_by": "scheduling",
            "attention_at": now,
            # Defence in depth if a caller bypasses the shared admissibility query.
            "draft_status": "skipped",
        }
        try:
            supabase.table("inbound_emails").update(fields).eq("id", email_id).execute()
        except Exception as e:
            # The meeting outcome already happened. A bookkeeping failure must not turn a
            # booked/declined meeting back into unread and replay it next tick.
            log.warning(f"scheduling: could not retire inbox message {email_id}: {e}")

    def _send_offer(self, req: dict) -> bool:
        """Put a written-but-unsent offer in front of the contact.

        Round one is sent by `propose_meeting`, in the founder's own chat turn, where it
        can be reported back to them immediately. Every round after that is written here,
        unattended, so it needs its own way out - and it goes through the SAME gate:
        `scheduling_autosend` on, or an approval card the founder decides.

        A round-two offer waiting on approval is not a failure. It is the founder being
        shown that the first attempt did not land, which is a thing they may well want to
        answer themselves.
        """
        from app.agents.ceo.agent import CeoAgent

        subject, body = CeoAgent._meeting_invite_text(
            req.get("contact_name"), req.get("purpose") or "a meeting",
            req.get("options") or [], req.get("timezone"),
            int(req.get("duration_minutes") or 30), req.get("opening_note"))
        action = self._send_email(req, subject, body)

        if action.get("type") == "tool_action_sent":
            # Records the thread when this send is the one that opened it - a re-offer on
            # a row whose first attempt never left has no thread to reply into yet.
            self._requests.mark_sent(str(req["id"]),
                                     thread_id=action.get("thread_id"),
                                     message_id=action.get("message_id"))
            return True
        if action.get("type") == "error":
            self._requests.hand_back(
                str(req["id"]), f"the follow-up could not be sent: {action.get('message')}")
            self._tell_founder(req, (
                f"I could not send new times to "
                f"{req.get('contact_name') or req['contact_email']} for "
                f"{req.get('purpose')}: {action.get('message')}. Over to you."))
        # Otherwise it is an approval card and the row stays `pending_send` until the
        # founder decides - which is the correct place for it to wait.
        return False

    def _send_email(self, req: dict, subject: str, body: str) -> dict:
        """One scheduling email out, through the gate. Returns the action envelope.

        The gate is `scheduling_autosend` - on, and it goes; off, and it becomes an
        approval card. Both are correct outcomes and the caller reads `action["type"]` to
        tell them apart, because "sent" and "waiting on a person" must never be reported
        as the same thing.
        """
        from app.agents.ceo.agent import CeoAgent
        from app.repositories.integration_repository import IntegrationRepository

        agent = CeoAgent.__new__(CeoAgent)
        agent.company_id = req["company_id"]
        agent._integrations = IntegrationRepository()

        # INSIDE THE CONVERSATION, NOT BESIDE IT. Every message after the first one is
        # about a thread already in progress: they asked "can we do 3:30?" and a reply
        # arriving as its own new email, under its own heading, reads as somebody who
        # never saw what they wrote. It also lands wherever a cold message lands - which
        # for a plain, machine-timed email to a personal address is often Promotions.
        #
        # `thread_id` is null until the first send records one, and null simply means a
        # new message: imperfect, and never wrong, the same trade `inbound_emails.thread_id`
        # makes for the forwarded pipeline.
        thread_id = str(req.get("thread_id") or "").strip()
        label = f"Email {req['contact_email']} about {req.get('purpose')}"
        if thread_id:
            action_name = "email.reply_to_thread"
            props = {"thread_id": thread_id, "recipient_email": req["contact_email"],
                     "message_body": body, "is_html": False}
        else:
            action_name = "gmail-send-email"
            props = {"to": req["contact_email"], "subject": subject, "body": body}

        # The account was settled when the conversation opened and is NOT worked out again
        # here. Re-resolving it means the address can change between the offer and the
        # confirmation, and a mid-thread change of sender reads as a stranger joining in.
        # Only the permission is re-read, because the founder may have revoked it since.
        sender = agent._scheduling_sender()
        account_ref = req.get("reply_account_ref") or sender["account_ref"]

        if req.get("created_by") == "sales":
            from app.services.outreach.sales_delivery_service import SalesDeliveryService
            delivery = SalesDeliveryService(req["company_id"])
            if delivery.enabled:
                import hashlib
                content_key = hashlib.sha256((subject + "\n" + body).encode()).hexdigest()[:20]
                result = delivery.send({"to": req["contact_email"], "subject": subject,
                                        "body": body, "thread_id": thread_id,
                                        "reply_from": req.get("reply_from") or sender["address"]},
                                       reply_id=f"schedule:{req['id']}:{content_key}", mark_inbound=False)
                return {"type": "tool_action_sent" if result.get("status") == "sent" else "error",
                        "message": result.get("message"), "delivery_id": result.get("delivery_id"),
                        "thread_id": result.get("thread_id"), "message_id": result.get("message_id")}
        if sender["autosend"]:
            _result, action = agent._auto_send_result(
                "gmail", action_name, label, props, account_ref=account_ref,
                why=f"Scheduling emails from {req.get('reply_from') or sender['address']} "
                    f"are set to send without asking in Integrations")
        else:
            action = self._raise_for_approval(req, subject, body, thread_id,
                                              account_ref, sender)
        return action

    def _raise_for_approval(self, req: dict, subject: str, body: str, thread_id: str,
                            account_ref: str | None, sender: dict) -> dict:
        """Hand it to a person - as a row, not as a chat action.

        THIS IS WHERE IT USED TO DISAPPEAR. With the gate off, this branch called
        `_prepare_tool_action`, which answers with a `tool_action_draft` envelope - and
        that envelope is only ever rendered by the chat stream. Everything in this file
        runs from a background sweep, where there is no chat turn to render into, so the
        offer was written, the row was left `pending_send`, and nothing anywhere ever
        showed it to anybody. The founder saw no card and heard nothing; the contact got
        no second round; the conversation simply stopped.

        It was invisible only because the gate happened to be ON. Turning off a permission
        should make Alex ask, not make him go quiet.

        An `approvals` row is the shape that survives having no chat: the dashboard reads
        it, `_execute_scheduling_offer` sends it on approval, and it keeps the account
        that was settled when the conversation opened.
        """
        try:
            from app.services.workflow.approval_service import ApprovalService

            approval = ApprovalService().request_approval(
                req["company_id"],
                title=f"Scheduling: {req.get('contact_name') or req['contact_email']}"
                      f" - {subject}"[:120],
                type=OFFER_APPROVAL_TYPE,
                payload={
                    "scheduling_request_id": str(req["id"]),
                    "to": req["contact_email"],
                    "subject": subject,
                    "body": body,
                    "thread_id": thread_id,
                    "reply_account_ref": account_ref or "",
                    "reply_from": req.get("reply_from") or sender.get("address") or "",
                    "summary": f"About {req.get('purpose')}. Nothing has been sent - this "
                               f"goes out only if you approve it.",
                    "customer_wrote": req.get("purpose") or "",
                },
                risk_level="high",
                **self._raised_by(req),
            )
        except Exception as e:
            log.warning(f"scheduling: could not raise an offer approval: {e}")
            return {"type": "error", "message": str(e)[:160]}
        if not approval:
            return {"type": "error", "message": "approval not created"}
        # Not "sent", and deliberately its own type: a caller that treats this as sent
        # marks the row `offered` and the reply matcher starts hunting for answers to a
        # question nobody has been asked yet.
        return {"type": "tool_action_pending_approval",
                "approval_id": str(approval.get("id") or "")}

    @staticmethod
    def _raised_by(req: dict) -> dict:
        """Whose offer this is, on the approval. One Sales opened for a lead belongs to
        Sales - shown under its department, where a Sales teammate can see it too."""
        if req.get("created_by") != "sales":
            return {"created_by": "Alex"}
        try:
            from app.services.departments.lead_replies import LeadReplies
            _company, dept, director = LeadReplies._sales(req["company_id"])
            return {"created_by": f"{(director or {}).get('name') or 'Sales'} (Sales)",
                    "department_id": str(dept["id"]) if dept else None}
        except Exception as e:
            log.debug(f"scheduling: offer not attributed to Sales: {e}")
            return {"created_by": "Sales"}

    def _confirm_booking(self, req: dict, chosen: datetime, created: dict) -> bool:
        """Answer them in words, not only with a calendar invitation.

        Google's invite does go out - `sendUpdates=all` - and for somebody who picked a
        time off a list that is arguably enough. It is not enough for somebody who ASKED a
        question: "can we do 3pm instead?" answered by a silent calendar entry is a reply
        from a machine, and the person is left to infer that the answer was yes.

        The Meet link goes in the words too. It exists on the invite, and a link somebody
        has to open a calendar entry to find is a link they ask you for later.
        """
        when = self._local(chosen, req.get("timezone"))
        zone = req.get("timezone") or "UTC"
        name = (req.get("contact_name") or "").split()[:1]
        join = created.get("hangoutLink")
        body = (
            f"Hi {name[0]}," if name else "Hi,"
        ) + (
            f"\n\n{when} ({zone}) works — I've sent a calendar invite.\n"
            + (f"\nJoining link: {join}\n" if join else "")
            + "\nSee you then."
        )
        action = self._send_email(req, f"Confirmed: {when}", body)
        return action.get("type") == "tool_action_sent"

    def _expire_overdue(self) -> list:
        """Offers nobody answered. Closed, and the founder is told they went quiet."""
        closed = []
        for req in self._requests.overdue():
            if self._requests.close(str(req["id"]), "expired"):
                closed.append(req)
                self._tell_founder(req, (
                    f"{req.get('contact_name') or req['contact_email']} never answered the "
                    f"times I offered for {req.get('purpose')}. I've stopped waiting - "
                    f"say the word and I'll try again."))
        return closed

    def _reply_to(self, req: dict) -> dict | None:
        """The newest message from this contact since we wrote to them.

        Read straight from `inbound_emails` rather than through triage: a reply naming a
        time is exactly the kind of short message triage may hold, and holding it is
        correct for the inbox and wrong for us - we asked the question.
        """
        since = req.get("updated_at") or req.get("created_at")
        rows = (supabase.table("inbound_emails").select("*")
                .eq("company_id", req["company_id"])
                .ilike("original_from", f"%{req['contact_email']}%")
                .gt("received_at", since)
                .order("received_at", desc=True)
                .limit(1).execute().data) or []
        return rows[0] if rows else None

    # ── One reply ────────────────────────────────────────────────────────────

    def handle(self, req: dict, message: dict) -> str:
        # THEY HAVE WRITTEN SINCE, SO THE OLD QUESTION IS DEAD. This message arrived after
        # the hold was placed - that is the only way it reaches here - which means the hour
        # the founder is being asked about is no longer the one being discussed. Left
        # standing, the founder answers a question the contact has already replaced, and
        # "yes" books a time nobody is still asking for.
        if (req.get("status") or "") == "needs_founder":
            self._withdraw_hold(req)
            req = {**req, "status": "handling", "chosen_slot": None}

        options = [t for t in (_parse(o) for o in (req.get("options") or [])) if t]
        if not options:
            self._requests.hand_back(str(req["id"]), "the offered times could not be read")
            return "handed_back"

        verdict = self._judge(req, message, options)
        if not verdict:
            return "unread"                    # model unavailable - try again next tick

        kind = verdict.get("verdict")
        if kind == "picked":
            return self._book(req, message, options, verdict)
        if kind == "declined":
            return self._declined(
                req, verdict, hard=self._is_hard_decline(message),
            )
        if kind == "countered":
            return self._counter(req, verdict)

        self._requests.hand_back(str(req["id"]),
                                 verdict.get("note") or "the reply needed a person")
        self._tell_founder(req, (
            f"{req.get('contact_name') or req['contact_email']} replied about "
            f"{req.get('purpose')} and I couldn't settle it: "
            f"{verdict.get('note') or 'it was not about the times'}."))
        return "handed_back"

    def _withdraw_hold(self, req: dict) -> None:
        """Take back a time-approval question the contact has overtaken. Never fatal."""
        self._requests.patch(str(req["id"]), {"status": "handling", "chosen_slot": None})
        try:
            from app.repositories.open_question_repository import OpenQuestionRepository

            repo = OpenQuestionRepository()
            for q in repo.unanswered(req["company_id"], limit=25):
                if (q.get("subject_kind") == "scheduling_confirm"
                        and str(q.get("subject_id")) == str(req["id"])):
                    repo.answer(str(q["id"]), req["company_id"],
                                "withdrawn - they wrote again with a different time")
        except Exception as e:
            log.debug(f"could not withdraw the hold question: {e}")
        self._forget_snapshot(req["company_id"])
        log.info(f"scheduling: hold withdrawn on {str(req['id'])[:8]} - the contact wrote "
                 f"again before the founder answered")

    def _judge(self, req: dict, message: dict, options: list) -> dict | None:
        from app.agents.ceo.agent import _use_primary_provider, _llm_call
        from app.services.content.content_critic import _loads

        raw_body = self._latest_reply_text(message)
        listed = "\n".join(f"  [{i}] {self._local(o, req.get('timezone'))}"
                           for i, o in enumerate(options))
        # Today is given so "Tuesday works" can be matched against the offered list - which
        # is the only date reasoning left here. It carries the YEAR because a model with no
        # year to anchor to answers from its training era, and that is how this pass once
        # produced 2024-08-21 for "Friday": a real Wednesday, two years gone.
        now_local = _now().astimezone(self._zone(req.get("timezone")))
        prompt = (
            f"Meeting: {req.get('purpose')} ({req.get('duration_minutes')} minutes)\n"
            f"Times offered (all {req.get('timezone') or 'UTC'}):\n{listed}\n"
            f"Today is {now_local:%A %d %B %Y}.\n\n"
            f"Their reply:\n{str(raw_body)[:1500]}"
        )
        try:
            resp = _llm_call(
                _use_primary_provider(), grok_fast=True,
                messages=[{"role": "system", "content": _SYSTEM},
                          {"role": "user", "content": prompt}],
                temperature=0, max_tokens=300, reasoning_effort="low",
            )
            parsed = _loads((resp.choices[0].message.content or "").strip())
        except Exception as e:
            log.warning(f"scheduling reply judge failed: {e}")
            return None

        if not isinstance(parsed, dict):
            return None
        kind = str(parsed.get("verdict") or "").strip().lower()
        if kind not in ("picked", "countered", "declined", "unclear"):
            # Anything unrecognised goes to a person. It must never fall through to a
            # verdict that touches somebody's diary.
            kind = "unclear"
        return {**parsed, "verdict": kind}

    # ── Outcomes ─────────────────────────────────────────────────────────────

    def _book(self, req: dict, message: dict, options: list, verdict: dict) -> str:
        """They picked one. Put it in the diary and invite them."""
        try:
            index = int(verdict.get("index"))
            chosen = options[index]
        except (TypeError, ValueError, IndexError):
            # The one verdict that names a specific row, without a usable row. Never
            # guessed at - "probably the first one" is a meeting nobody agreed to.
            self._requests.hand_back(str(req["id"]),
                                     "they accepted a time I could not identify")
            return "handed_back"

        # Still free? Days have passed since we offered, and the diary has moved.
        free, _taken, _partial = self._availability().filter_busy(
            req["company_id"], [chosen], int(req.get("duration_minutes") or 30))
        if not free:
            self._requests.hand_back(
                str(req["id"]), "the time they picked has since been booked here")
            self._tell_founder(req, (
                f"{req.get('contact_name') or req['contact_email']} picked "
                f"{self._local(chosen, req.get('timezone'))} for {req.get('purpose')}, but "
                f"that slot has since been taken. They have NOT been told - tell them, or "
                f"I can offer new times."))
            return "handed_back"

        created = self._put_in_diary(req, chosen)
        replied = self._confirm_booking(req, chosen, created)
        self._tell_founder(req, (
            f"{req.get('contact_name') or req['contact_email']} picked "
            f"{self._local(chosen, req.get('timezone'))} for {req.get('purpose')}. "
            + self._what_reached_them(created, replied)))
        return "booked"

    def _accept_counter(self, req: dict, wanted: datetime, in_their_words: str) -> str:
        """They asked for a time, and it is free. Take it.

        NOT offered back for them to confirm. They proposed it; agreeing to somebody's own
        proposal invents nothing, and a round trip that says "yes, would you like that
        time you just asked for?" is the kind of politeness that makes an assistant
        useless. Google's invitation carries the time in full, so if the hour was read
        wrong they see it immediately - which is the same safeguard a person has.
        """
        # THEIR AFTERNOON CAN BE YOUR MIDNIGHT. A client in Sydney or California answers
        # with a time that is perfectly ordinary where they are, and the diary here is
        # empty - so this took it, and the founder learned they had a 12:30am call after it
        # was already in their calendar and confirmed to the other person.
        #
        # Outside the working week a meeting is still allowed - it is the founder's own
        # time and refusing it means they arrange it by hand - but allowed is not the same
        # as automatic. Only they can agree to their own night, so this holds and asks,
        # with both clocks named, and nothing is confirmed to the contact meanwhile.
        outside = self._outside_working_hours(req, wanted)
        if outside:
            # Held on `chosen_slot`, which is where a settled time already lives - paired
            # with status `needs_founder` it reads exactly as what it is: the time everyone
            # has agreed to except the one person whose evening it is.
            self._requests.patch(str(req["id"]), {"status": "needs_founder",
                                                  "chosen_slot": _iso(wanted)})
            # ASKED AS A QUESTION, not said as a notice. "Say yes and I'll book it" with
            # nothing listening for the yes is worse than not offering: the founder answers,
            # believes it is handled, and the client is still waiting. This is the same row
            # the Alex page, Slack and WhatsApp already answer through - see route_answer.
            self._ask_founder(req, wanted, outside)
            self._tell_founder(req, (
                f"{req.get('contact_name') or req['contact_email']} asked for "
                f"{outside} for {req.get('purpose')} (“{in_their_words}”). "
                f"You are free then, but it is outside your working day - I have not "
                f"confirmed anything. Reply yes and I will book it and answer them."))
            return "needs_founder"

        created = self._put_in_diary(req, wanted)
        replied = self._confirm_booking(req, wanted, created)
        self._requests.patch(str(req["id"]), {"round": int(req.get("round") or 1) + 1})
        self._tell_founder(req, (
            f"{req.get('contact_name') or req['contact_email']} asked for "
            f"{self._local(wanted, req.get('timezone'))} for {req.get('purpose')} "
            f"(“{in_their_words}”) — you were free, so I took it. "
            + self._what_reached_them(created, replied)))
        return "booked"

    def _outside_working_hours(self, req: dict, wanted: datetime) -> str:
        """"Fri 22 Aug, 12:30 AM your time (5:00 PM theirs)" when it falls outside the
        working week, or "" when it does not.

        Returns the SENTENCE rather than a boolean, because what makes this usable is both
        clocks: the founder needs to see the hour they will actually be awake for, and the
        hour the other person thinks they agreed to, side by side. One without the other is
        how a midnight call gets accepted twice.
        """
        try:
            from datetime import datetime as _dt
            from app.services.hiring.scheduling import HiringSchedulingService
            prefs = HiringSchedulingService().get(req["company_id"])
            # Hours nobody recorded are not hours anyone can be outside of. Only a working
            # week the owner actually set makes a time one to hold and ask about.
            if not prefs.get("hours_recorded", prefs.get("configured")):
                return ""
            start = _dt.strptime(prefs["work_start"], "%H:%M").time()
            end = _dt.strptime(prefs["work_end"], "%H:%M").time()
            days = prefs.get("work_days") or []
        except Exception as e:
            # Unknown hours are not a reason to block a booking the founder may want; the
            # old behaviour (take it) is the safe default when we cannot tell.
            log.debug(f"working-week lookup skipped: {e}")
            return ""

        local = wanted.astimezone(self._zone(req.get("timezone")))
        inside = (local.weekday() in days
                  and start <= local.time() < end)
        if inside:
            return ""
        return self._local(wanted, req.get("timezone")) + self._their_clock(wanted, req)

    @classmethod
    def _their_clock(cls, when: datetime, req: dict) -> str:
        """" (5:00 PM Asia/Kuwait)" when their clock differs from ours, else "".

        The pair is the point. A founder reading "12:00 AM" alone cannot tell whether the
        other person knows they asked for midnight, and the answer changes what they say
        back - it is a mistake to correct, or a real request from someone whose afternoon
        it is.
        """
        zone = when.tzinfo
        if zone is None:
            return ""
        ours = cls._zone(req.get("timezone"))
        if when.astimezone(ours).utcoffset() == when.utcoffset():
            return ""
        return f" ({when:%I:%M %p} {zone})".replace(" 0", " ")

    @staticmethod
    def _what_reached_them(created: dict, replied: bool) -> str:
        """Exactly what the other person now has - never rounded up to "done".

        Four combinations and they are genuinely different: a booking they were told about
        twice, one they were told about only by Google, one where only our words went, and
        one where nothing reached them at all. The last is the one that must never be
        reported as a booking, because both sides believe something different and only the
        founder can fix it.
        """
        if created.get("id") and replied:
            return "It's in your calendar, and they have the invite and a confirmation."
        if created.get("id"):
            return ("It's in your calendar and Google sent them the invite - my "
                    "confirmation email is waiting on your approval.")
        if replied:
            return ("I've confirmed it to them in writing, but it is NOT in your Google "
                    "calendar - only recorded here, and no invitation went.")
        return ("Nothing reached them: no invitation, no confirmation. It is recorded "
                "here only, and they do not know. You'll need to tell them.")

    def holds(self, company_id: str, limit: int = 5) -> list[dict]:
        """Times waiting on the founder's word, for putting in front of them.

        `needs_founder` was a write-only state: set when a contact asked for a time
        outside the founder's working day, reported once in a message that said "reply yes
        and I will book it" - and then read by nothing. Whatever the founder replied went
        nowhere, the request never moved again, and because the status was not counted as
        open, the same contact could be sent a fresh set of times underneath the one still
        waiting.
        """
        try:
            rows = (supabase.table("scheduling_requests")
                    .select("id, contact_email, contact_name, purpose, chosen_slot, "
                            "timezone, duration_minutes")
                    .eq("company_id", company_id).eq("status", "needs_founder")
                    .order("updated_at", desc=True).limit(limit).execute().data) or []
        except Exception as e:
            log.warning(f"scheduling: could not list holds: {e}")
            return []
        out = []
        for r in rows:
            when = _parse(r.get("chosen_slot"))
            out.append({**r, "local": self._local(when, r.get("timezone")) if when else ""})
        return out

    def resolve_hold(self, company_id: str, *, accept: bool,
                     request_id: str | None = None) -> dict:
        """The founder's answer to a held time, finally acted on.

        Accepting books exactly the time that was held - not a fresh reading of what they
        meant, which is how an agreed hour turns into a different one. Declining goes back
        to the contact with new times through the same path a re-offer already uses, so
        nothing here sends an email by itself.
        """
        rows = self.holds(company_id, limit=5)
        if request_id:
            rows = [r for r in rows if str(r.get("id")) == str(request_id)]
        if not rows:
            return {"error": "no time is waiting on you", "code": "NO_HOLD"}
        hold = rows[0]
        req = self._requests.get(str(hold["id"]))
        if not req:
            return {"error": "that request is gone", "code": "NO_HOLD"}

        chosen = _parse(req.get("chosen_slot"))
        if not chosen:
            return {"error": "the held time could not be read", "code": "NO_HOLD"}

        who = req.get("contact_name") or req.get("contact_email")
        # THE SAME TWO METHODS THE OPEN-QUESTION ANSWER USES. The founder answers this in
        # whichever of the four places the question reached them, and an answer typed into
        # chat has to land exactly where an answer typed into WhatsApp does - two
        # implementations of "yes, book it" become two behaviours the moment either moves.
        out = (self.confirm_out_of_hours(company_id, str(req["id"])) if accept
               else self.decline_out_of_hours(company_id, str(req["id"])))
        if not out.get("routed"):
            return {"error": out.get("reply") or out.get("reason") or "could not settle it",
                    "code": "NO_HOLD"}
        if accept:
            return {"booked": True, "when": hold.get("local"), "who": who,
                    "said": out.get("reply"),
                    "instruction": "`said` is this turn, already written correctly: "
                                   "the time, and who it is with. Put THAT in the "
                                   "founder's own language, keeping its name and its "
                                   "time exactly."}
        return {"booked": False, "who": who, "offering": out.get("offering") or [],
                "said": out.get("reply"),
                "instruction": "`said` is this turn, already written correctly: who it "
                               "is with and what they are being offered. Put THAT in the "
                               "founder's own language, keeping its name and its times "
                               "exactly. Nothing is being asked of them here - the times "
                               "go out on the next pass and the contact picks."}

    def _put_in_diary(self, req: dict, chosen: datetime) -> dict:
        """The meeting, in Google and here. Returns Google's event, {} if it refused.

        Never raises: by the time this runs a time has been agreed between two people, and
        that agreement has to survive an outage. What it must not do is look successful
        when it is not - callers check for an id rather than assuming one.
        """
        import asyncio

        from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService

        duration = int(req.get("duration_minutes") or 30)
        created: dict = {}
        try:
            created = asyncio.run(GoogleCalendarSyncService().create_meeting(
                req["company_id"],
                title=str(req.get("purpose") or "Meeting").capitalize(),
                starts_at=_iso(chosen), duration_minutes=duration,
                description="", attendees=[req["contact_email"]], video=True,
            )) or {}
        except Exception as e:
            log.warning(f"scheduling: calendar create failed: {e}")

        item_id = None
        try:
            from app.services.scheduling.calendar_service import CalendarService

            item = CalendarService().create_item(req["company_id"], {
                "title": f"{str(req.get('purpose') or 'Meeting').capitalize()} - "
                         f"{req.get('contact_name') or req['contact_email']}",
                "content_type": "event", "status": "scheduled",
                "scheduled_at": _iso(chosen),
                "metadata": {"kind": "meeting", "chosen_by": "contact",
                             "scheduling_request_id": str(req["id"]),
                             # The purpose in the founder's own words, kept apart from the
                             # title. The title has the contact's name appended for the
                             # diary; re-offering off the title sent that name back to the
                             # person it belongs to - "Coffee - Ritu?" asked of Ritu.
                             "purpose": req.get("purpose"),
                             "duration_minutes": duration,
                             "attendees": [req["contact_email"]],
                             "ends_at": _iso(chosen + timedelta(minutes=duration)),
                             "join_url": created.get("hangoutLink")},
                "external_id": created.get("id"),
                "external_link": created.get("htmlLink"),
                "external_hangout_link": created.get("hangoutLink"),
            })
            item_id = (item or {}).get("id")
        except Exception as e:
            # The booking is theirs; a calendar row that would not write is our problem.
            log.warning(f"scheduling: meeting booked but not recorded here: {e}")

        self._requests.book(str(req["id"]), chosen_slot=_iso(chosen),
                            calendar_item_id=item_id,
                            external_event_id=created.get("id"))
        self._onto_the_pipeline(req, chosen, created)
        return created

    @staticmethod
    def _onto_the_pipeline(req: dict, chosen: datetime, created: dict) -> None:
        """A meeting with a lead is a pipeline fact too: the meeting, and the stage.

        Every booking passes here, so a call a lead arranged by answering Sales counts in
        the funnel the moment it is in the diary - not when somebody remembers to move the
        card. Never raises: the meeting is booked whatever the pipeline says.
        """
        try:
            from app.repositories.deal_repository import MeetingRepository
            from app.repositories.lead_repository import LeadRepository

            leads = LeadRepository()
            lead = leads.find_by_email(req["company_id"], req.get("contact_email") or "")
            if not lead:
                return
            MeetingRepository().book(
                req["company_id"], lead_id=str(lead["id"]), scheduled_for=_iso(chosen),
                provider="google_calendar" if created.get("id") else "manual",
                provider_event_ref=created.get("id"), notes=req.get("purpose"))
            moved = leads.advance_stage(str(lead["id"]), req["company_id"], "meeting",
                                        by="scheduling", note=str(req.get("purpose") or "")[:120])
            if not moved.get("ok"):
                log.info(f"scheduling: meeting with lead {lead['id']} booked, stage not "
                         f"moved: {moved.get('reason')}")
        except Exception as e:
            log.warning(f"scheduling: meeting booked, pipeline not updated: {e}")

    #: "8th sept", "8 September", "sept 8" - a day and a month, written out. Deliberately
    #: NOT a general date parser: no bare "8th" (which month?), no "next Friday" (that is
    #: the arithmetic the model got wrong), no numeric 08/09 (which half is the day?).
    #: Only the shape that says exactly one thing.
    _WRITTEN_DATE = re.compile(
        r"\b(?:(\d{1,2})\s*(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
        r"|(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})\s*(?:st|nd|rd|th)?)\b",
        re.IGNORECASE)

    def _day_they_named(self, text: str, tz, horizon_days: int = 60):
        """A date THEY wrote, turned into a day by arithmetic rather than by a model.

        The rule this service is built on is that the model may read a sentence and may
        not produce a date - measured, "Friday at 4pm" came back as a Sunday. That rule
        was implemented as "the day must be one we already offered", which is stricter
        than the rule itself and costs the most ordinary reply there is: "can we do 8th
        Sept instead?" resolved to nothing, so the founder was never asked and three fresh
        times went out in the same week they had just turned down.

        A day and a month spelled out in their own message is not a model's guess. It is
        read here, by regex and calendar arithmetic, and only when it says exactly one
        thing. Anything vaguer still returns None and the caller re-offers as before.
        """
        from datetime import date

        m = self._WRITTEN_DATE.search(text or "")
        if not m:
            return None
        day = int(m.group(1) or m.group(4))
        mon_word = (m.group(2) or m.group(3) or "").lower()[:3]
        months = ["jan", "feb", "mar", "apr", "may", "jun",
                  "jul", "aug", "sep", "oct", "nov", "dec"]
        if mon_word not in months or not 1 <= day <= 31:
            return None
        month = months.index(mon_word) + 1

        today = datetime.now(tz).date()
        # No year is written, so the year is arithmetic too: this one, unless that date has
        # already passed, in which case they mean the next.
        for year in (today.year, today.year + 1):
            try:
                when = date(year, month, day)
            except ValueError:
                return None
            if when >= today:
                if (when - today).days > horizon_days:
                    return None
                return when
        return None

    def _resolve_counter(self, req: dict, verdict: dict, options: list):
        """The time they asked for, built from OUR date and THEIR clock time.

        This is the whole trick, and it is what lets "3pm" be acted on at all without
        handing date arithmetic back to a model that has repeatedly got it wrong.

        Split by who knows what. The DAY is already ours: they are replying to a list we
        sent, so the candidate dates are the dates in that list - the model only points at
        one of them, and an index into three items is a thing it can be checked on. The
        CLOCK TIME is genuinely theirs and appears nowhere else, so it is read from their
        words - but "15:00" is a shape that either parses or does not, unlike a date, which
        is always plausible and sometimes two years out.

        Returns None whenever anything is unclear, and the caller falls back to offering
        fresh times. None is cheap; a wrong answer here is an invitation to the wrong hour.
        """
        raw = str(verdict.get("counter_time") or "").strip()
        if not raw:
            return None
        try:
            hour, minute = (int(p) for p in raw.split(":")[:2])
            clock = time(hour, minute)
        except (TypeError, ValueError):
            log.info(f"scheduling: unusable counter_time {raw!r}")
            return None

        # THE HOUR IS THEIRS AND SO IS THE ZONE IT IS ON. Building their clock time in
        # the founder's zone is silent and wrong by exactly the offset between them:
        # measured, "8th sept at 12:00 am UTC" was recorded as 8 Sep 00:00 IST - five and a
        # half hours out, held for the founder's approval as a time the contact never
        # asked for, and it would have gone onto an invitation under their name.
        #
        # An unreadable zone stops the whole thing rather than falling back to ours. They
        # named a zone precisely because it is not the default one; guessing at it produces
        # exactly the error above, and fresh times cost a round trip instead.
        their_zone = str(verdict.get("counter_zone") or "").strip()
        clock_tz = None
        if their_zone:
            try:
                from zoneinfo import ZoneInfo

                clock_tz = ZoneInfo(their_zone)
            except Exception:
                log.info(f"scheduling: unreadable counter_zone {their_zone!r} - not "
                         f"guessing at the hour they meant")
                return None

        tz = self._zone(req.get("timezone"))
        # A DATE IN THEIR OWN WORDS BEATS ANYTHING WE INFER. They are allowed to name a day
        # we never offered, and when they do it is not a hint - it is the answer. This used
        # to be consulted last, after the shortcut below had already decided, so "next week
        # 8th sept 3:30am Tokyo time" was booked onto the 1st: every option we had sent
        # happened to be on the 1st, and one-day-offered was read as one-day-meant. The
        # date they wrote was sitting in the same sentence, unread.
        anchor = self._day_they_named(
            str(verdict.get("counter") or verdict.get("note") or ""), clock_tz or tz)
        idx = verdict.get("counter_day")
        if not anchor and isinstance(idx, int) and 0 <= idx < len(options):
            anchor = options[idx].astimezone(tz).date()
        if not anchor:
            # No date, no pointer. Safe only when the offer left no ambiguity to point at -
            # every option on one day, which is exactly the "is tomorrow free?" case.
            days = {o.astimezone(tz).date() for o in options}
            if len(days) == 1:
                anchor = days.pop()
        if not anchor:
            return None

        when = datetime.combine(anchor, clock, tzinfo=clock_tz or tz)
        if when <= _now():
            # They named an hour that has already gone - "3pm" answered at 5pm. Not an
            # error on their part, just not a time; fresh options are the right reply.
            log.info(f"scheduling: counter {when} has already passed")
            return None
        return when

    @staticmethod
    def _latest_reply_text(message: dict) -> str:
        """Return only the new words above Gmail/Outlook's quoted conversation.

        Feeding the whole thread to the judge lets yesterday's "I'm busy" outvote
        today's "Friday works". It can also find an opt-out only because it was quoted.
        A sentence such as "On Friday I can do 3" remains because it has no ``wrote:``.
        """
        body = str(
            (message.get("raw") or {}).get("TextBody")
            or message.get("preview")
            or ""
        )
        markers = (
            r"(?ims)^\s*on\s.{1,300}?\bwrote:\s*$",
            r"(?im)^\s*-{2,}\s*original message\s*-{2,}\s*$",
            r"(?m)^\s*>+\s?",
        )
        cuts = [m.start() for pattern in markers if (m := re.search(pattern, body))]
        return body[:min(cuts)].strip() if cuts else body.strip()

    @classmethod
    def _is_hard_decline(cls, message: dict) -> bool:
        """True when they rejected the meeting itself, not merely these times.

        This cannot be left to the general ``declined`` verdict: "I'm busy" and "do
        not contact me" share that verdict but demand opposite behaviour.  Matching only
        explicit opt-out language makes the safe direction deterministic—stop writing.
        """
        body = cls._latest_reply_text(message).lower()
        body = re.sub(r"\s+", " ", body)
        return bool(re.search(
            r"\b(?:not interested|no interest)\b|"
            r"\b(?:do\s*not|don't|dont|never)\s+(?:want|wish|plan)\s+to\s+"
            r"(?:meet|connect|talk|speak|have\s+(?:a\s+)?(?:meeting|call|coffee))\b|"
            r"\b(?:please\s+)?(?:do\s*not|don't|dont)\s+"
            r"(?:contact|email|mail|write|follow\s*up|reach\s*out)\b|"
            r"\b(?:no|not)\s+(?:meeting|call|coffee)\b",
            body,
        ))

    def _declined(self, req: dict, verdict: dict, *, hard: bool = False) -> str:
        """They said no to these times. Ask when WOULD suit, once.

        Closing the thread here was the old behaviour and it loses the meeting for a
        reason nobody intended: "can't do those, I'm busy" is almost never "I don't want
        to meet you" - it is three times that did not fit. A person would write back and
        ask when does, and the machinery to handle their answer already exists: whatever
        time they name comes back through _counter, which reads it as words and checks it
        against the diary.

        ONCE, and never again. A second "when suits you?" after silence is chasing, and
        this is not the chaser. If they answer, the counter path takes it; if they do not,
        the offer expires like any other.

        No times are generated here. We have already sent three and they did not work -
        sending three more of our choosing is the reply that reads as not listening.
        """
        who = req.get("contact_name") or req["contact_email"]
        note = verdict.get("note") or ""

        # An opt-out closes immediately. Asking "what time would suit?" after "I don't
        # want to connect" is not persistence; it is ignoring a boundary, and it sends
        # another external email under the founder's name.
        if hard:
            self._requests.close(str(req["id"]), "declined")
            self._tell_founder(req, (
                f"{who} declined {req.get('purpose')}: "
                f"{note or 'they do not want to meet'}. I closed the thread and did not "
                f"send anything else."))
            return "declined"

        # THEY MAY HAVE ALREADY ANSWERED THE QUESTION BELOW. "Not this week - can we do
        # next week?" is a decline that carries its own answer, and replying to it with
        # "what would work better for you?" is the round trip that reads as not having
        # read it. Measured: they wrote "busy this week, can we catch up next week" and
        # were asked, in reply, when would suit.
        #
        # The window is theirs and the dates are ours - the same division the counter path
        # runs on. The model says which stretch of time they meant; the calendar says
        # which days those are; the diary says which of those are free.
        moved = self._offer_within(req, verdict)
        if moved:
            return moved

        # Asked once. `round` is the same counter the re-offer path uses, so a decline
        # after a counter cannot start the loop again.
        if int(req.get("round") or 1) > 1:
            self._requests.close(str(req["id"]), "declined")
            self._tell_founder(req, (
                f"{who} passed on {req.get('purpose')}: {note or 'no reason given'}. "
                f"We had already been round once, so I have left it there."))
            return "declined"

        subject = f"Re: {req.get('purpose') or 'meeting'}"
        body = (f"No problem at all - what would work better for you?\n\n"
                f"Happy to fit around your schedule; just name a day and time and I will "
                f"put it in.\n")
        action = self._send_email(req, subject, body)
        if not action or action.get("type") in ("error", "tool_action_pending_approval"):
            self._requests.close(str(req["id"]), "declined")
            self._tell_founder(req, (
                f"{who} passed on {req.get('purpose')}: {note or 'no reason given'}. "
                f"I could not write back to ask when would suit - over to you."))
            return "declined"

        # Still open, one round further on, so their answer is read by the next sweep.
        self._requests.patch(str(req["id"]), {"status": "offered",
                                              "round": int(req.get("round") or 1) + 1})
        self._tell_founder(req, (
            f"{who} could not do any of the times for {req.get('purpose')}"
            f"{(' - ' + note) if note else ''}. I have asked what would suit them "
            f"instead, and will book it when they answer."))
        return "declined"

    def _offer_within(self, req: dict, verdict: dict) -> str | None:
        """Times inside the stretch of time they named, or None if they named none.

        Returns the sweep outcome when it has re-offered, so the caller stops. None means
        this was an ordinary decline and the caller carries on asking what would suit.
        """
        from datetime import date, timedelta as _td

        which = str(verdict.get("defer") or "").strip().lower()
        if which not in ("next_week", "week_after", "next_month"):
            return None
        # Twice is the ceiling here as everywhere else in this file: a window is new
        # information and earns one more round, but a thread that keeps being pushed back
        # belongs with the founder, not in a loop.
        if int(req.get("round") or 1) > 2:
            return None

        tz = self._zone(req.get("timezone"))
        today = _now().astimezone(tz).date()
        if which == "next_month":
            first = date(today.year + (today.month == 12), (today.month % 12) + 1, 1)
        else:
            # The Monday that starts their week. `weekday()` counts Monday as 0, so this
            # lands on the next one even when today IS a Monday - which is what "next
            # week" means to the person who wrote it.
            first = today + _td(days=7 - today.weekday())
            if which == "week_after":
                first += _td(days=7)

        duration = int(req.get("duration_minutes") or 30)
        # MORE THAN THREE, BECAUSE THREE ARE ALREADY SPOKEN FOR. The window they named can
        # easily contain the times they just turned down - "next week" said to an offer
        # that was already next week - and sending the same list back is worse than
        # sending nothing: it reads as a machine that did not notice it had already asked.
        found = self._availability().open_slots(
            req["company_id"], duration_minutes=duration, count=9,
            earliest=datetime.combine(first, time(0, 0), tzinfo=tz).isoformat())
        already = {str(_parse(o) and _iso(_parse(o))) for o in (req.get("options") or [])}
        slots = [t for t in (found.get("slots") or [])
                 if str(_iso(_parse(t))) not in already][:3]
        if not slots:
            # The horizon may simply not reach that far, and an empty offer is not a
            # reason to say nothing - the ordinary "when would suit?" still applies.
            log.info(f"scheduling: nothing new free from {first} for {req.get('id')} - "
                     f"falling back to asking")
            return None

        shown = [self._local(_parse(t) if isinstance(t, str) else t, req.get("timezone"))
                 for t in slots]
        self._requests.next_round(str(req["id"]),
                                  options=[t if isinstance(t, str) else _iso(t)
                                           for t in slots],
                                  round_no=int(req.get("round") or 1) + 1)
        # THE THREAD REMEMBERS HOW FAR OUT IT HAS BEEN PUSHED. Without this, every later
        # re-offer starts from today again: measured, a contact said "not this week", then
        # "not next week either - the week after?", was moved to the week after - and the
        # moment the founder turned down a separate request, the next mail offered them
        # this week again. Twice refused, offered a third time, by a machine that had the
        # answer written down.
        floor = datetime.combine(first, time(0, 0), tzinfo=tz).isoformat()
        if floor > str(req.get("window_from") or ""):
            self._requests.patch(str(req["id"]), {"window_from": floor})
        who = req.get("contact_name") or req["contact_email"]
        self._tell_founder(req, (
            f"{who} could not do the times for {req.get('purpose')} and asked for later - "
            f"{verdict.get('note') or which.replace('_', ' ')}. I am offering "
            + ", ".join(shown) + " instead, going out on the next pass."))
        return "reoffered"

    def _counter(self, req: dict, verdict: dict) -> str:
        """They proposed their own time. We neither book it nor offer it back.

        THE MODEL DOES NOT GET TO PRODUCE A DATE. This is stronger than it first looks,
        and it is not caution for its own sake - it is what the measurements forced.

        Asked to resolve "can we do Friday at 4pm instead?", the model returned
        2024-08-21 three times out of three: a real Wednesday, two years in the past. That
        was a missing year in the prompt and it was fixed. With the year supplied it
        returned 2026-08-21 (a genuine Friday) three times - and then, on a later run of
        the same sentence, 2026-08-23. A Sunday.

        No validation catches that one. It is in the future, it is inside the horizon, it
        is a plausible business day. The only thing wrong with it is that it is not the day
        they asked for, and the first person to find out would be the contact, reading a
        time nobody meant under the founder's name.

        So the split is by what each side is reliable at. Reading a sentence and saying
        "they want a different time, they mentioned Friday afternoon" - a model does that
        well, and being loosely worded costs nothing because a person reads it. Turning a
        weekday into a calendar date - arithmetic, which `propose_slots` already does from
        the recorded working week and never gets wrong.

        What this gives up is real: when they propose a time the founder is free at, we no
        longer hand it straight back to confirm. That round trip is worth losing.
        """
        from app.repositories.scheduling_request_repository import MAX_ROUNDS

        round_no = int(req.get("round") or 1) + 1
        who = req.get("contact_name") or req["contact_email"]
        in_their_words = (verdict.get("counter") or verdict.get("note")
                          or "a different time")

        if round_no > MAX_ROUNDS:
            # READ WHAT THEY SAID BEFORE GIVING UP ON IT. The ceiling exists to stop the
            # machine going round again - not to throw away an answer. Measured: on the
            # fourth round the contact finally named a time, and it was discarded unread;
            # the founder got "over to you - their last word: ..." with nothing to act on,
            # and their "haan book kar do" then had nowhere to land.
            #
            # A named time is the opposite of a loop: it either books, or it is held and
            # the founder settles it in one word - which is what handing back was for.
            last = self._resolve_counter(
                req, verdict,
                [t for t in (_parse(o) for o in (req.get("options") or [])) if t])
            if last:
                free, _taken, _partial = self._availability().filter_busy(
                    req["company_id"], [last], int(req.get("duration_minutes") or 30))
                if free:
                    return self._accept_counter(req, last, in_their_words)
            self._requests.hand_back(str(req["id"]),
                                     f"still not settled after {MAX_ROUNDS} rounds")
            self._tell_founder(req, (
                f"{who} and I have been round {MAX_ROUNDS} times on {req.get('purpose')} "
                f"without landing a time. Over to you - their last word: "
                f"“{in_their_words}”."))
            return "handed_back"

        duration = int(req.get("duration_minutes") or 30)
        options = [t for t in (_parse(o) for o in (req.get("options") or [])) if t]
        wanted = self._resolve_counter(req, verdict, options)

        # THE TIME THEY ASKED FOR, ANSWERED. Throwing this away and replying with three
        # times of our own was the version that read as not listening: they said 3pm, we
        # can see whether 3pm is free, and answering anything else first is a worse
        # assistant than a person with the same calendar.
        if wanted:
            free, _taken, _partial = self._availability().filter_busy(
                req["company_id"], [wanted], duration)
            if free:
                return self._accept_counter(req, wanted, in_their_words)
            # Taken. Search forward FROM their time rather than from now: they told us
            # roughly when suits, and the next thing after it is the closest we can get.
            near = self._availability().open_slots(
                req["company_id"], duration_minutes=duration, count=3,
                earliest=_iso(wanted), latest=req.get("window_to"),
                                            allow_outside_hours=True)
            if not near.get("error"):
                self._requests.next_round(str(req["id"]), options=near["slots"],
                                          round_no=round_no)
                times = ", ".join(self._local(_parse(s), req.get("timezone"))
                                  for s in near["slots"])
                self._tell_founder(req, (
                    f"{who} asked for {self._local(wanted, req.get('timezone'))} for "
                    f"{req.get('purpose')} — you're busy then. I'm offering the next "
                    f"free ones: {times} — "
                    + ("going out now." if self._can_autosend(req["company_id"]) else
                       "waiting on your approval before it goes.")))
                return "reoffered"

        # Inside the bounds the founder asked for. "Is she free tomorrow?" countered and
        # then re-offered next Tuesday answers a question nobody asked - which is what
        # this did until the window was kept on the row.
        found = self._availability().open_slots(
            req["company_id"], duration_minutes=duration, count=3,
            earliest=req.get("window_from"), latest=req.get("window_to"),
                                         allow_outside_hours=True)
        if found.get("error") and found.get("code") == "NO_SLOTS" and req.get("window_to"):
            # The window is used up - they countered on the last free day of it. Widening
            # is the founder's call, not ours, so this hands back rather than quietly
            # offering days they never asked about.
            self._requests.hand_back(
                str(req["id"]), "nothing left free inside the days you asked for")
            self._tell_founder(req, (
                f"{who} wants a different time for {req.get('purpose')} — they said "
                f"“{in_their_words}” — and there is nothing free left inside the days you "
                f"asked about. Widen it and I'll try again."))
            return "handed_back"
        if found.get("error"):
            self._requests.hand_back(str(req["id"]),
                                     f"no times to re-offer: {found['error']}")
            self._tell_founder(req, (
                f"{who} wants a different time for {req.get('purpose')} - they said "
                f"“{in_their_words}” - and I have nothing free to offer instead. "
                f"Over to you."))
            return "handed_back"

        self._requests.next_round(str(req["id"]), options=found["slots"],
                                  round_no=round_no)
        # Their words, unresolved, next to our times, which are arithmetic. If what they
        # asked for is not among them, the founder can see that in one line and say so.
        times = ", ".join(self._local(_parse(s), req.get("timezone"))
                          for s in found["slots"])
        self._tell_founder(req, (
            f"{who} wants a different time for {req.get('purpose')}. They said: "
            f"“{in_their_words}”. I'm offering {times} instead — "
            + ("going out now." if self._can_autosend(req["company_id"]) else
               "waiting on your approval before it goes.")))
        return "reoffered"

    @staticmethod
    def _can_autosend(company_id: str) -> bool:
        """Only so the founder is told which of the two things is about to happen.

        Saying "ready to go out" when it is actually queued behind an approval nobody has
        opened is the specific way this goes wrong quietly: they read it as done.
        """
        try:
            from app.agents.ceo.agent import CeoAgent
            from app.repositories.integration_repository import IntegrationRepository

            agent = CeoAgent.__new__(CeoAgent)
            agent.company_id = company_id
            agent._integrations = IntegrationRepository()
            return agent._scheduling_autosend()
        except Exception:
            return False

    # ── Telling the founder ──────────────────────────────────────────────────

    def confirm_out_of_hours(self, company_id: str, request_id: str) -> dict:
        """The founder said yes to a time outside their working day. Book it and answer them.

        Reuses the ordinary booking path rather than repeating it - the contact gets the
        same confirmation, the same calendar invitation and the same round increment they
        would have got if the hour had been an ordinary one. The only thing that differed
        was who had to agree first.
        """
        req = self._requests.get(request_id)
        if not req or str(req.get("company_id")) != str(company_id):
            return {"routed": False, "reason": "that request is not on this workspace"}
        if (req.get("status") or "") != "needs_founder":
            return {"routed": False, "reason": f"already {req.get('status')}",
                    "reply": "That one has moved on since I asked - nothing to book."}
        wanted = _parse(req.get("chosen_slot"))
        if not wanted:
            return {"routed": False, "reason": "the held time is no longer readable"}

        # Between the question and the answer is a gap they did not choose, and a diary can
        # fill inside it. Checked again rather than trusted.
        free, _taken, _partial = self._availability().filter_busy(
            company_id, [wanted], int(req.get("duration_minutes") or 30))
        if not free:
            self._requests.patch(request_id, {"status": "offered", "chosen_slot": None})
            return {"routed": True,
                    "reply": "Something else went into your diary at that time while I was "
                             "waiting, so I have not booked it. Want me to offer them "
                             "another slot?"}

        created = self._put_in_diary(req, wanted)
        replied = self._confirm_booking(req, wanted, created)
        self._requests.patch(request_id, {"status": "booked",
                                          "round": int(req.get("round") or 1) + 1})
        self._forget_snapshot(company_id)
        return {"routed": True,
                "reply": f"Booked {self._local(wanted, req.get('timezone'))} with "
                         f"{req.get('contact_name') or req['contact_email']}. "
                         + self._what_reached_them(created, replied)}

    def decline_out_of_hours(self, company_id: str, request_id: str) -> dict:
        """They said no. Do not book, and do not leave the other person waiting either.

        The contact asked for a time and heard nothing back - which from their side is
        indistinguishable from being ignored. So the request goes back to open and the
        founder is offered the next step rather than the thread simply stopping.
        """
        req = self._requests.get(request_id)
        if not req or str(req.get("company_id")) != str(company_id):
            return {"routed": False, "reason": "that request is not on this workspace"}
        # OFFER, DO NOT ASK AGAIN. Putting the request back to `offered` and asking the
        # founder "want me to offer them times?" reads like progress and is not: nothing is
        # queued, so unless the founder answers a second question the contact who asked for
        # a time hears nothing at all - which from their side is being ignored. The founder
        # has already given the only answer that was needed, and it was no.
        who = req.get("contact_name") or req["contact_email"]
        self._forget_snapshot(company_id)
        duration = int(req.get("duration_minutes") or 30)
        # NOT THE SAME THREE AGAIN. They asked for a time of their own precisely because
        # the list did not suit; sending that same list back the moment the founder turns
        # their request down answers a question they did not ask, in the words of somebody
        # who was not listening. Asked for more than we need, so there is something left
        # after dropping what they have seen.
        # Never earlier than the window this thread has already been moved to - see
        # `_offer_within`. They told us twice; going back on it is the reply that reads as
        # nobody having listened.
        found = self._availability().open_slots(
            company_id, duration_minutes=duration, count=9,
            earliest=req.get("window_from"), latest=req.get("window_to"))
        already = {_iso(t) for t in (_parse(o) for o in (req.get("options") or [])) if t}
        slots = [t for t in (found.get("slots") or [])
                 if _iso(_parse(t)) not in already][:3]
        if not slots:
            self._requests.patch(request_id, {"status": "offered", "chosen_slot": None})
            return {"routed": True, "offering": [],
                    "reply": f"Left it - but I could not find other times either, so {who} "
                             f"needs to hear from you directly."}
        # open_slots hands back ISO strings; next_round stores them as they come.
        self._requests.next_round(request_id,
                                  options=[t if isinstance(t, str) else _iso(t)
                                           for t in slots],
                                  round_no=int(req.get("round") or 1) + 1)
        shown = [self._local(_parse(t) if isinstance(t, str) else t, req.get("timezone"))
                 for t in slots]
        return {"routed": True, "offering": shown,
                "reply": f"Left it. {who} is being offered " + ", ".join(shown)
                         + " instead - that goes out on the next pass."}

    @staticmethod
    def _forget_snapshot(company_id: str) -> None:
        """Drop Alex's cached prompt for this company. Never fatal."""
        try:
            from app.agents.ceo.agent import _invalidate_snapshot

            _invalidate_snapshot(company_id)
        except Exception as e:
            log.debug(f"snapshot not invalidated: {e}")

    def _ask_founder(self, req: dict, wanted: datetime, when_text: str) -> None:
        """Record the question so an answer from anywhere reaches this request.

        Without a row there is nothing for a reply to attach to, and the founder's "yes" -
        typed into whichever of the four places the message reached them - lands as an
        ordinary chat message that Alex answers politely and forgets.
        """
        try:
            from app.repositories.open_question_repository import OpenQuestionRepository
            from app.services.social.digest_delivery import owner_phone
            from app.repositories.company_repository import CompanyRepository

            company = CompanyRepository().get_by_id(req["company_id"]) or {}
            refs = {}
            phone = owner_phone(company.get("owner_id") or "")
            if phone:
                refs["whatsapp"] = {"channel_id": phone}
            OpenQuestionRepository().ask(
                req["company_id"],
                f"{req.get('contact_name') or req['contact_email']} asked for {when_text}, "
                f"which is outside your working day. Book it?",
                subject_kind="scheduling_confirm", subject_id=str(req["id"]),
                subject_label=req.get("purpose") or "a meeting",
                refs=refs or None)
            # AND ALEX HAS TO SEE IT NOW. The founder is being messaged this second and
            # will answer within the minute; the prompt is built from a snapshot that can
            # be up to its TTL old, so without this their "haan book kar do" arrives at an
            # Alex that has never heard of the hold. Measured end to end: it answered from
            # the times still on the row instead, and turned down the hour they had just
            # agreed to.
            from app.agents.ceo.agent import _invalidate_snapshot

            _invalidate_snapshot(req["company_id"])
        except Exception as e:
            log.warning(f"scheduling: could not record the confirmation question: {e}")

    def _tell_founder(self, req: dict, line: str) -> None:
        """Put it where Alex's own unprompted messages go. Best effort, never fatal.

        Through `deliver` rather than straight to the briefings table, so it reaches Slack
        and WhatsApp the same way every other thing Alex says unprompted does. A meeting
        that booked itself is still the founder's diary and their name on the invitation -
        finding out about it only by opening the app is finding out too late.
        """
        try:
            from app.repositories.company_repository import CompanyRepository
            from app.services.social.digest_delivery import deliver

            company = CompanyRepository().get_by_id(req["company_id"])
            if not company:
                return
            deliver(
                req["company_id"], company, line,
                header=":calendar: *Scheduling*\n\n",
                subject=f"Scheduling: {req.get('purpose') or 'a meeting'}",
                kind="scheduling", subject_id=str(req["id"]),
            )
        except Exception as e:
            log.debug(f"scheduling: founder not notified: {e}")

    @staticmethod
    def _zone(zone: str | None):
        from zoneinfo import ZoneInfo

        try:
            return ZoneInfo(zone) if zone else timezone.utc
        except Exception:
            return timezone.utc

    @classmethod
    def _local(cls, when: datetime, zone: str | None) -> str:
        return f"{when.astimezone(cls._zone(zone)):%a %d %b, %I:%M %p}".replace(" 0", " ")
