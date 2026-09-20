"""
MessagingGateway - the platform-neutral brain.

Takes a canonical InboundMessage, finds which Zavorik AI company it belongs to, and runs the
text through Alex exactly as the web chat does - so delegation, department routing, the
no-fabrication guards, everything, are reused, not reimplemented. Because Alex can take
longer than a chat platform's synchronous window (Slack wants a reply in 3s), it ACKs
immediately and delivers the real result via the message's `reply` callback.
"""

from __future__ import annotations

import threading

from app.messaging import threads
from app.messaging.events import InboundMessage, MessageKind, OutboundReply, Platform
from app.core.logger import get_logger

log = get_logger(__name__)


#: Shortest thing treated as a whole national number. Below this, a "match" on the end of
#: a number is a coincidence rather than a person.
_MIN_NATIONAL_DIGITS = 8


def _same_number(stored: str, incoming: str) -> bool:
    """Are these the same phone, allowing for a missing country code?

    Meta always sends the full international number (`917307835248`). A founder typing
    their own number into a profile writes it the way they say it out loud - in India,
    ten digits with no `91` - and an exact match then fails silently: the message arrives,
    no profile claims it, and Alex says nothing. Nothing in the product looks broken,
    which is what makes it expensive.

    So the shorter one is allowed to be the tail of the longer one. That is deliberately
    loose, and it is safe because of what happens next: two profiles matching one number
    makes `_owner_for_number` refuse to guess rather than pick. A near-collision costs a
    message; guessing would cost somebody else's company.
    """
    if not stored or not incoming:
        return False
    if stored == incoming:
        return True
    short, long = sorted((stored, incoming), key=len)
    return len(short) >= _MIN_NATIONAL_DIGITS and long.endswith(short)


class MessagingGateway:

    def handle(self, msg: InboundMessage) -> OutboundReply:
        text = (msg.text or "").strip()
        if not text:
            return OutboundReply("Send me something to do - e.g. "
                                 "`marketing: write a launch post`.")

        # The same message twice means the platform retried a slow ack, not that the user
        # asked twice - running it again would double the work it does in the real world.
        if threads.seen_event(msg.platform.value, msg.event_id):
            log.info(f"messaging: dropped duplicate delivery {msg.event_id}")
            return OutboundReply("")

        # Slack enforces a 3-second reply window, so EVERYTHING that touches I/O - the
        # company lookup, Alex - happens in the background. handle() does no I/O and
        # returns the ack in milliseconds; the real answer is delivered via msg.reply.
        threading.Thread(target=self._process, args=(msg, text), daemon=True).start()

        # A slash command is a form submission: the platform is holding a spinner and
        # needs words back. A mention or DM is conversation - the receipt is msg.ack()
        # (an emoji on their message), so a chat bubble saying "on it" is just noise
        # before the answer lands.
        if msg.kind is MessageKind.COMMAND:
            return OutboundReply(f":robot_face: On it - _{text[:80]}_. "
                                 "I'll post the result here.")
        return OutboundReply("")

    def handle_interactivity(self, data: dict) -> None:
        """A button decision on an approval card. Slack needs a 200 within 3s but the
        action itself (publishing a post, launching a campaign) can take longer, so this
        acks by returning immediately and does the work - decision + real execution + card
        rewrite - in the background."""
        threading.Thread(target=self._process_decision, args=(data,), daemon=True).start()

    def _process_decision(self, data: dict) -> None:
        from app.messaging.adapters.slack import replace_via_response_url
        response_url = data.get("response_url") or ""
        who = data.get("user_name") or "a teammate"
        decision = data.get("decision")
        title = (data.get("title") or "request").strip()
        try:
            company_id = self._company_id_for_workspace(data.get("workspace_id") or "")
            if not company_id:
                replace_via_response_url(response_url,
                    ":warning: This workspace isn't linked to a Zavorik AI company.")
                return
            # Asked for, not decided. The card is deliberately NOT rewritten: it is still
            # pending, and replacing it with "editing…" would remove the two buttons the
            # reviewer needs the moment the new draft lands.
            if decision == "edit":
                self._ask_slack_edit(company_id, data)
                return

            status = "approved" if decision == "approve" else "rejected"
            from app.services.workflow.approval_service import ApprovalService
            # No RBAC gate here: the click already came from an authenticated member of the
            # workspace this company owns. Production can map the Slack identity to a Zavorik AI
            # user for finer control; for now the workspace boundary is the authority.
            result = ApprovalService().review_approval(
                data.get("approval_id"), company_id, status,
                feedback=f"via Slack by {who}", reviewer_id=None, rbac=None,
                via_slack=True,
            )
            replace_via_response_url(response_url,
                                     self._decision_outcome(status, who, title, result))
        except Exception as e:
            log.error(f"approval decision handling failed: {e}")
            replace_via_response_url(response_url,
                ":warning: Couldn't complete that just now - open Zavorik AI → Approvals to finish.")

    @staticmethod
    def _decision_outcome(status: str, who: str, title: str, result: dict | None) -> str:
        if status == "rejected":
            return f":x: *Rejected* by {who}\n_{title}_"
        exec_result = (result or {}).get("execution_result") or {}
        st = (exec_result.get("status") or "").replace("_", " ")
        link = exec_result.get("link")
        tail = f"\n:point_right: {st}" if st else ""
        if link:
            tail += f" - {link}"
        return f":white_check_mark: *Approved* by {who}\n_{title}_{tail}"

    def _company_id_for_workspace(self, workspace_id: str) -> str | None:
        from app.messaging.links import resolve_company_id
        return resolve_company_id("slack", workspace_id) if workspace_id else None

    # ── The same decision, arriving from a phone ──────────────────────────────

    def handle_whatsapp_decision(self, data: dict) -> None:
        """An Approve/Reject tap from WhatsApp. Backgrounded for the same reason Slack's
        is: Meta retries anything that is not a fast 200, and executing an approved action
        takes longer than that."""
        threading.Thread(target=self._process_whatsapp_decision,
                         args=(data,), daemon=True).start()

    def _process_whatsapp_decision(self, data: dict) -> None:
        """Decide an approval from a tapped button, having first established who tapped it.

        THE AUTHORITY IS DIFFERENT FROM SLACK'S AND HAS TO BE. There, the click arrives from
        an authenticated member of a workspace that is linked to one company, so the
        workspace is the boundary. Here the only fact is a phone number, and our business
        number is shared by every company on the deployment - so the PERSON is the identity,
        exactly as `_company_for_whatsapp` already treats them.

        BUT THE COMPANY IS NOT INFERRED, and that is the one place this is simpler than an
        ordinary message. A chat message does not say which workspace it is about, so that
        path has five fallbacks. An approval names its own company, so the question here is
        narrower and answerable: is this approval inside a company this person owns? If it
        is not, they may not decide it - no guessing, no most-recent-workspace.

        ALREADY DECIDED IS ITS OWN ANSWER. A WhatsApp message cannot be edited, so the card
        keeps its buttons after a tap and can be tapped again - by the same person wondering
        if it worked, or by someone scrolling back a week later. `review_approval` is a no-op
        on anything not pending, so nothing runs twice; what this adds is SAYING so, because
        a second tap that answers nothing reads as the button being broken.
        """
        from app.messaging.adapters.whatsapp import send_text

        sender = data.get("sender") or ""
        who = data.get("user_name") or "you"
        decision = data.get("decision")
        approval_id = data.get("approval_id") or ""
        status = "approved" if decision == "approve" else "rejected"

        try:
            owner = self._owner_for_number(sender)
            if not owner:
                # Same words the message path uses for an unrecognised number. A different
                # sentence here would read as a different problem.
                send_text(sender, "I don't recognise this number. Add it to your profile "
                                  "in Zavorik AI and message me again.")
                return

            company, approval = self._approval_for_owner(owner, approval_id)
            if not approval:
                send_text(sender, "I can't find that approval on any of your workspaces - "
                                  "it may have been removed. Open Zavorik AI → Approvals.")
                return

            current = (approval.get("status") or "").lower()
            title = (approval.get("title") or "that request").strip()
            if current != "pending":
                send_text(sender, f"That one was already {current}.\n_{title}_")
                return

            # EDIT IS NOT A DECISION, and this is the branch that keeps it from becoming
            # one. It answers with a question and stops - the approval stays exactly as
            # pending as it was, and what the founder types next is picked up by the
            # message path and turned into a revision.
            if decision == "edit":
                self._remember_edit_intent(owner, company, approval_id)
                send_text(sender,
                          f"What should I change?\n_{title}_\n\n"
                          "Reply with the change in your own words - \"say Friday not "
                          "Thursday\", \"drop the last line\" - and I'll redraft it and "
                          "send it back for approval. Nothing goes out until you approve.")
                return

            from app.services.workflow.approval_service import ApprovalService
            result = ApprovalService().review_approval(
                approval_id, company, status,
                feedback=f"via WhatsApp by {who}", reviewer_id=None, rbac=None,
            )
            send_text(sender, self._whatsapp_outcome(status, title, result))
        except Exception as e:
            log.error(f"whatsapp approval decision failed: {e}")
            send_text(sender, "Something went wrong finishing that - open Zavorik AI → "
                              "Approvals and it'll still be there.")

    @staticmethod
    def _ask_slack_edit(company_id: str, data: dict) -> None:
        """Ask for the change in a thread under the card, and remember what it is about.

        A THREAD, not a modal. Slack's modal would let them retype the whole email, which
        sounds better and is the wrong trade here: it needs views.open, a view_submission
        route and a second way for text to reach an approval, all to serve an edit that is
        usually six words. A threaded reply reuses the path that already carries answers on
        both platforms, so WhatsApp and Slack behave the same and there is one thing to fix
        if it breaks.
        """
        try:
            from app.messaging.adapters.slack import post_message_full
            from app.repositories.open_question_repository import OpenQuestionRepository

            channel = data.get("channel_id") or ""
            ts = data.get("message_ts") or ""
            approval_id = data.get("approval_id") or ""
            if not (channel and ts and approval_id):
                log.warning("slack edit: no thread to ask in - ignoring the tap")
                return

            post_message_full(
                channel,
                "What should I change? Reply in this thread in your own words - "
                "_\"say Friday not Thursday\"_, _\"drop the last line\"_ - and I'll "
                "redraft it and put it back here for approval. Nothing goes out until "
                "you approve.",
                thread_ts=ts)

            repo = OpenQuestionRepository()
            stale = repo.find_open_for_channel("slack", channel, "approval_edit")
            if stale:
                repo.answer(stale["id"], stale.get("company_id") or company_id,
                            "(superseded - a newer edit was started)")
            repo.ask(company_id, "What should I change?",
                     subject_kind="approval_edit", subject_id=approval_id,
                     subject_label="an approval",
                     refs={"slack": {"channel_id": channel, "thread_id": ts}})
        except Exception as e:
            log.warning(f"slack edit request failed: {e}")

    @staticmethod
    def _remember_edit_intent(owner_id: str, company_id: str, approval_id: str) -> None:
        """Record that the next thing this person types is a change to this approval.

        Written to `open_questions` rather than held in memory, for the reason every other
        state in this path is: the founder taps Edit, gets distracted, answers twenty minutes
        later from a phone that reconnected to a different server. An in-process dict loses
        that; a row does not.

        A previous, unanswered edit request on the same approval is closed first. Otherwise
        the unique key holds the old row, the new question is silently dropped, and the reply
        lands on a request from an hour ago.
        """
        try:
            from app.repositories.open_question_repository import OpenQuestionRepository
            from app.services.social.digest_delivery import owner_phone

            phone = owner_phone(owner_id)
            if not phone:
                return
            repo = OpenQuestionRepository()
            stale = repo.find_open_for_channel("whatsapp", phone, "approval_edit")
            if stale:
                repo.answer(stale["id"], stale.get("company_id") or company_id,
                            "(superseded - a newer edit was started)")
            repo.ask(company_id, "What should I change?",
                     subject_kind="approval_edit", subject_id=approval_id,
                     subject_label="an approval",
                     refs={"whatsapp": {"channel_id": phone}})
        except Exception as e:
            # Not fatal to the tap: the founder has already been asked. Worst case their
            # reply is treated as an ordinary message and Alex answers it in chat.
            log.warning(f"could not record the edit request: {e}")

    @staticmethod
    def _approval_for_owner(owner_id: str, approval_id: str) -> tuple[str | None, dict | None]:
        """(company_id, approval) if this approval sits in a company they own, else (None, None).

        Looked up by walking their companies rather than by reading the approval and
        trusting the company_id on it: the id came off a button, and an approval fetched by
        id alone would let anyone holding one decide it. Asking each of their companies for
        it means membership is proved by the lookup succeeding.
        """
        from app.repositories.approval_repository import ApprovalRepository
        from app.repositories.company_repository import CompanyRepository

        if not (owner_id and approval_id):
            return None, None
        try:
            companies = CompanyRepository().get_by_owner(owner_id) or []
        except Exception as e:
            log.warning(f"whatsapp: company lookup failed: {e}")
            return None, None
        repo = ApprovalRepository()
        for c in companies:
            cid = str(c.get("id") or "")
            if not cid:
                continue
            try:
                found = repo.get_by_id(approval_id, cid)
            except Exception:
                continue
            if found:
                return cid, found
        return None, None

    @staticmethod
    def _whatsapp_outcome(status: str, title: str, result: dict | None) -> str:
        """What happened, as a new message - there is no card to rewrite."""
        if status == "rejected":
            return f"Rejected. Nothing was sent.\n_{title}_"
        exec_result = (result or {}).get("execution_result") or {}
        st = (exec_result.get("status") or "").replace("_", " ")
        link = exec_result.get("link")
        tail = f"\n{st}" if st else ""
        if link:
            tail += f" - {link}"
        return f"Approved.\n_{title}_{tail}"

    # ── internals ─────────────────────────────────────────────────────────────

    def _process(self, msg: InboundMessage, text: str) -> None:
        # Before anything visible happens. A thread reply reaches us only because it MIGHT
        # answer something we asked there - if it doesn't, we were never part of that
        # conversation, and even the "seen" emoji would be the bot announcing it reads
        # every thread in the channel.
        question = None
        if msg.thread_reply:
            question = self._question_for_thread(msg)
            if not question:
                return

        try:
            msg.ack()
        except Exception as e:
            log.debug(f"messaging ack failed (non-fatal): {e}")
        try:
            company, problem = self._resolve_company(msg, question)
            if not company:
                if problem:
                    msg.reply(problem)
                return
            reply_text, actions, job = self._ask_alex(company, text, msg, question)
            threads.remember(msg.platform.value, msg.thread_id, text, reply_text)
            if question:
                self._close_question(question, company, text)
        except Exception as e:
            log.error(f"messaging gateway run failed: {e}")
            reply_text = "Something went wrong handling that - try again in a moment."
            company, actions, job = None, [], None
        try:
            msg.reply(reply_text)
        except Exception as e:
            log.warning(f"messaging reply delivery failed: {e}")
        if company:
            self._send_files(company, msg, actions)
        # After the reply, never before it. This is a copy for the app; nothing about it is
        # worth delaying an answer already waiting on someone's phone.
        if company:
            self._mirror(company, msg, text, reply_text, job)

    @staticmethod
    def _mirror(company: dict, msg: InboundMessage, text: str, reply_text: str,
                job=None) -> None:
        """Write the exchange into the app's chat, so a phone conversation is not a
        conversation that only exists on the phone.

        Keyed on `channel_id` - the person - rather than `thread_id`. On WhatsApp a reply
        to a specific message sets `thread_id` to that message, and keying on it would
        start a fresh session every time someone long-pressed an answer to respond to it.
        """
        try:
            from app.messaging import mirror

            ref = mirror.conversation_ref(msg.platform.value, msg.channel_id)
            mirror.mirror_turn(company.get("id"), ref, text, reply_text,
                               platform=msg.platform.value, user_name=msg.user_name,
                               job_file=(job.to_persist() if job is not None else None))
        except Exception as e:
            # `mirror_turn` guards itself, so this catches what it cannot: an import that
            # fails, a signature that drifts. Belt and braces on purpose - the answer has
            # already been delivered, and the only thing left to lose here is the webhook.
            log.warning(f"chat mirror failed: {e}")

    # ── Answers to things Alex asked ──────────────────────────────────────────

    @staticmethod
    def _question_for_thread(msg: InboundMessage) -> dict | None:
        """The unanswered question asked right here, if this is somewhere we asked one.

        "Here" is a Slack thread or the WhatsApp message being replied to. Same call for
        both - the gateway does not know or care which platform it is holding.
        """
        try:
            from app.repositories.open_question_repository import OpenQuestionRepository
            repo = OpenQuestionRepository()
            found = repo.find_open_for_ref(
                msg.platform.value, msg.channel_id, msg.thread_id)
            if found:
                return found
            # Nothing threaded. One kind of question is still answerable: the edit we just
            # asked for, because the founder tapped a button seconds ago and is now typing.
            # Kept to that kind - see find_open_for_channel - so an untethered "yes" cannot
            # land on some other question that happens to be open on this number.
            return repo.find_open_for_channel(
                msg.platform.value, msg.channel_id, "approval_edit")
        except Exception as e:
            # Fail closed. A lookup that errored is not permission to answer in a thread
            # we may have nothing to do with.
            log.warning(f"messaging: open-question lookup failed, ignoring thread: {e}")
            return None

    @staticmethod
    def _close_question(question: dict, company: dict, answer: str) -> None:
        """A reply in the thread we asked in IS the answer - no judgement call needed, so
        this is closed deterministically rather than left to the model to remember.

        Closing is only half of it. Some answers are worth more than being marked answered:
        the founder naming which address a customer reply may be sent from is a fact that has
        to be RECORDED, and `route_answer` is what records it. This is the third way to
        answer a question - the Alex page and Alex's own tool already routed, and this one
        did not - so answering in Slack or on a phone closed the question and threw the
        answer away.

        That failure is silent and permanent, which is why it is worth the extra call: the
        unique index on (company_id, subject_kind, subject_id) has no "still open" predicate,
        so an answered question occupies its key forever. The address is never asked for
        again and never recorded, and every future customer email to that mailbox waits on a
        question nobody will ever be asked.
        """
        try:
            from app.repositories.open_question_repository import OpenQuestionRepository
            OpenQuestionRepository().answer(question["id"], company["id"], answer)
            from app.agents.ceo.agent import _invalidate_snapshot
            _invalidate_snapshot(company["id"])
        except Exception as e:
            log.warning(f"messaging: could not close open question: {e}")

        # Separately guarded, and after the close. The founder has already been told their
        # answer landed; a handler that fails here must not undo that, and must not stop the
        # reply they are waiting on.
        try:
            from app.services.question_answers import route_answer

            route_answer(company["id"], question, answer)
        except Exception as e:
            log.warning(f"messaging: could not route the answer: {e}")

    def _ask_alex(self, company: dict, text: str, msg: InboundMessage,
                  question: dict | None = None) -> tuple[str, list[dict], object | None]:
        """Run the text through Alex - the same agent the web chat uses.

        Returns the final text reply, the actions taken, and this turn's job file. The
        actions used to be
        discarded here, which was fine while a chat reply was only ever words; it stopped
        being fine once the answer could be "here is your report", because the report
        itself is in there.
        """
        from app.agents.ceo.agent import CeoAgent

        agent = CeoAgent(company["id"])
        agent._on_progress = self._progress_bridge(msg)
        history = threads.history(msg.platform.value, msg.thread_id)
        # What the team settled on an earlier message in this same conversation. The thread
        # store above holds only text, so this comes from the mirrored session - which is
        # the same conversation, written down (agents/job_file.py).
        try:
            from app.messaging import mirror
            agent._prior_job = mirror.latest_job_file(
                company["id"], mirror.conversation_ref(msg.platform.value, msg.channel_id))
        except Exception as e:
            log.debug(f"messaging: no earlier job file ({e})")
        reply, actions = agent.run(
            company, history=history, user_message=self._frame(text, msg, question),
        )
        job = getattr(agent, "_job", None)

        # THE SAME TURN, REMEMBERED THE SAME WAY. The web chat feeds every finished turn to
        # memory capture; this path calls the agent directly and did not, so the identical
        # sentence was learned from when typed into the app and forgotten when sent from a
        # phone. A founder who works mostly on Slack was teaching Alex nothing, and nothing
        # about that was visible - the answers were fine, only the memory was empty.
        #
        # The RAW text is captured, not the framed version: the frame adds who is speaking
        # and where, which is scaffolding for the model rather than something that happened.
        self._capture(company["id"], text, reply or "")
        # The job file rides back to the caller rather than onto `self`: this gateway is a
        # module-level singleton shared by every conversation, so anything kept on it would
        # be another conversation's by the time it was read.
        return reply or "Done.", (actions or []), job

    @staticmethod
    def _capture(company_id: str, user_message: str, reply: str) -> None:
        """Hand the turn to memory capture, off the reply path.

        Reuses the web chat's own function rather than calling the ingest directly, so the
        two doors cannot drift - the length floor, the source label and the threading are
        decided in one place and apply wherever the founder happens to be typing.
        """
        try:
            from app.services.chat_service import _capture_turn
            _capture_turn(company_id, user_message, reply)
        except Exception as e:
            # Never at the cost of the reply: the founder already has their answer, and a
            # capture that failed is a quiet loss, not a broken conversation.
            log.debug(f"messaging: memory capture skipped: {e}")

    @staticmethod
    def _send_files(company: dict, msg: InboundMessage, actions: list[dict]) -> None:
        """Attach whatever this turn produced, where the platform can carry attachments.

        A reply that says "the spreadsheet is ready" and attaches nothing is, to someone
        on a phone, a report they do not have - the download link behind it needs the app,
        a login, and a laptop, which is the exact journey WhatsApp exists to remove.

        Only files belonging to THIS company are resolvable: the path comes from the
        company we resolved for this sender, never from the artifact's url, so a malformed
        or crafted url resolves to nothing rather than to somebody else's report.
        """
        from app.services.content import deliverable_files

        company_id = company.get("id")
        sent: set[str] = set()
        for action in actions or []:
            for f in (action.get("files") or []):
                name = f.get("name") or ""
                if not name or name in sent:
                    continue
                try:
                    path = deliverable_files.from_url(company_id, f.get("url") or "")
                    if not path:
                        continue
                    msg.send_file(str(path), name)
                    sent.add(name)
                except Exception as e:
                    log.warning(f"messaging file send failed for {name}: {e}")
        if sent:
            log.info(f"messaging: sent {len(sent)} file(s) to {msg.platform.value}")

    @staticmethod
    def _progress_bridge(msg: InboundMessage):
        """Turn Alex's orchestration events into the live status line in chat. Shows only
        milestones a human cares about - who picked the work up - and drops the rest, so
        the message updates a few meaningful times rather than flickering. Deduped so the
        same line isn't re-sent."""
        last = {"line": ""}

        def line_for(p: dict) -> str:
            event = p.get("event")
            if event == "node_start":
                who = p.get("agent") or (p.get("role") or "").replace("_", " ")
                dept = p.get("department")
                if who and dept:
                    return f"{dept} · {who} is on it…"
                if who:
                    return f"{who} is on it…"
            if event == "activity":
                return (p.get("message") or "").strip()
            return ""

        def bridge(p: dict) -> None:
            line = line_for(p)
            if line and line != last["line"]:
                last["line"] = line
                msg.progress(line)

        return bridge

    @staticmethod
    def _frame(text: str, msg: InboundMessage, question: dict | None = None) -> str:
        """Tell Alex where he is. Slack is a public room with a scroll-back, not the
        dashboard - the same answer that reads as thorough on a web page reads as a wall
        of text in a channel, so the medium has to reach the prompt."""
        who = msg.user_name or "a teammate"
        where = msg.platform.value.title()
        if msg.kind is MessageKind.COMMAND:
            return f"[Message from {who} via {where}]\n{text}"
        if question:
            # Without this the answer arrives as a sentence about nothing - "went well,
            # they want pricing by Friday" with no idea what "they" refers to.
            label = question.get("subject_label") or "something you asked about"
            return (
                f"[{where} thread reply from {who}. THIS IS THE ANSWER TO A QUESTION YOU "
                f"ASKED THEM, unprompted, about: {label}.\n"
                f"What you asked was:\n{(question.get('question') or '')[:1200]}\n\n"
                f"So read their message as the answer to exactly that, and do what a chief "
                f"of staff does with it: capture the outcome. Turn what they tell you into "
                f"real records - track_commitment for anything either side now owes, "
                f"create_task only where they clearly want work assigned and you know the "
                f"owner, record_decision if a call was made, remember_preference or "
                f"search-worthy memory for what you learned about these people. Then "
                f"confirm in one or two lines what you logged. Do NOT re-ask what they just "
                f"answered, and do NOT invent detail they did not give you - if something "
                f"important is still missing, ask for that ONE thing.]\n{text}"
            )
        if msg.platform is Platform.WHATSAPP:
            # A phone, usually one-handed, often mid-something-else. The same answer that
            # reads as thorough on a dashboard is an unreadable scroll here, and there is
            # no formatting to fall back on.
            return (
                f"[WhatsApp message from {who}, on their PHONE. Answer in a few short lines "
                f"- this is a text message, not a document. No headers, no tables, no "
                f"markdown; WhatsApp has *bold* and _italics_ and nothing else. If the full "
                f"answer is genuinely long, give the part that matters now and offer the "
                f"rest.\n"
                f"If they're asking to move to another workspace, tell them to reply with "
                f"just that workspace's name on its own - one word, no app, and it "
                f"switches. Don't offer to switch it yourself; you can't.]\n{text}"
            )
        return (
            f"[{where} message from {who}. You are replying inside a chat conversation, "
            f"so write like a colleague in chat: lead with the answer, keep it tight, and "
            f"skip headers unless the answer genuinely has sections. Slack supports *bold*, "
            f"_italics_, `code` and bullets - but not tables or markdown headings, so don't "
            f"reach for them.]\n{text}"
        )

    def _resolve_company(self, msg: InboundMessage,
                         question: dict | None = None) -> tuple[dict | None, str]:
        """Map an inbound message to a Zavorik AI company.

        Returns (company, what to say if there isn't one). An empty string means say
        nothing at all - some failures should not be explained to whoever is on the other
        end, because we don't know who that is.

        For Slack: an explicit stored link (platform + workspace_id → company), else the
        single-connected-workspace case, else nothing rather than a guess.
        """
        if msg.platform is Platform.WHATSAPP:
            return self._company_for_whatsapp(msg, question)

        from app.messaging.links import resolve_company_id
        company_id = resolve_company_id(msg.platform.value, msg.workspace_id)
        problem = ("This workspace isn't linked to a Zavorik AI company yet - connect "
                   "Slack from Zavorik AI → Integrations first.")
        if not company_id:
            return None, problem
        try:
            from app.repositories.company_repository import CompanyRepository
            return CompanyRepository().get_by_id(company_id), problem
        except Exception as e:
            log.warning(f"messaging: company lookup failed: {e}")
            return None, problem

    # ── WhatsApp identity ─────────────────────────────────────────────────────

    def _company_for_whatsapp(self, msg: InboundMessage,
                              question: dict | None = None) -> tuple[dict | None, str]:
        """Whose company is this number? Nobody's, unless a profile claims it.

        This is an authentication decision wearing a lookup's clothes: whatever comes back
        gets to read that company's tasks, goals and pipeline through Alex. Our business
        number is shared by every company on the deployment, so it cannot identify anyone -
        the PERSON is the identity here.

        A founder owning SEVERAL companies is the case that needs care, and it is common:
        it must not silently drop them (they'd be unreachable on WhatsApp with no idea
        why), and it must not guess (a guess shows one company's numbers under another
        company's name). Five answers, in order of how certain each is:

          1. If they're answering something Alex asked, the question itself names the
             company. Nothing to infer - this is exact, and it is the path the meeting
             follow-up loop actually runs on.
          2. If they just said a workspace's name and nothing else, that IS the answer -
             they are switching, right here, without opening anything.
          3. Whichever workspace is ACTIVE in the app, if they have it open.
          4. Otherwise the last one they demonstrably worked in, from any surface. This is
             the one that keeps WhatsApp usable for someone who hasn't opened the app in
             days - which is most people, and the reason WhatsApp is worth having.
          5. Only if all of that is empty: ask, and name the choices.
        """
        from app.repositories.company_repository import CompanyRepository
        from app.messaging.adapters.whatsapp import normalise_phone

        number = normalise_phone(msg.user_id)
        owner = self._owner_for_number(number) if number else None

        # (1) An answer to a question we asked carries its own company. Safe before the
        # sender is even resolved, because the question was found by matching THIS phone
        # and the exact message being replied to - the reference is the proof.
        if question and question.get("company_id"):
            try:
                found = CompanyRepository().get_by_id(question["company_id"])
                if found:
                    self._remember_workspace(owner, found.get("id"))
                    return found, ""
            except Exception as e:
                log.debug(f"whatsapp: company from question failed: {e}")

        unknown = ("I don't recognise this number. Add it to your profile in Zavorik AI "
                   "and message me again and I'll pick up from there.")
        if not number:
            return None, ""
        if not owner:
            return None, unknown

        try:
            companies = CompanyRepository().get_by_owner(owner) or []
        except Exception as e:
            log.warning(f"whatsapp: company lookup failed: {e}")
            return None, ""
        if not companies:
            return None, unknown

        # (2) A bare workspace name is a switch. Handled before anything else so it works
        # whether or not we asked, and whether or not the current one resolves.
        target = self._switch_target(msg.text, companies)
        if target:
            return None, self._switch_to(owner, target, companies)

        if len(companies) == 1:
            self._remember_workspace(owner, companies[0].get("id"))
            return companies[0], ""

        # (3) open in the app, then (4) wherever they last worked.
        chosen = (self._session_company(owner, companies)
                  or self._last_active_company(owner, companies))
        if chosen:
            self._remember_workspace(owner, chosen.get("id"))
            return chosen, ""

        # (5) Nothing to go on at all - a brand-new multi-workspace account. Ask, and make
        # answering one word.
        names = ", ".join(c.get("name") or "(unnamed)" for c in companies[:5])
        log.info(f"whatsapp: owner has {len(companies)} companies and nothing to pick from")
        return None, (
            f"You're on {len(companies)} workspaces: {names}.\n"
            f"Reply with the name of the one you want and I'll stay there."
        )

    # ── Which workspace, and switching between them ───────────────────────────

    @staticmethod
    def _switch_target(text: str, companies: list) -> dict | None:
        """A message that is ONLY a workspace name means "switch to that one".

        Deliberately just that - an exact match on the whole message, against names this
        person already owns. No command words, no vocabulary to maintain, and no way to
        misfire: "Canvas" is a switch, "Canvas ka revenue kya hai" is a question, and
        nothing in between has to be judged. Anything looser would have to guess whether
        a sentence mentioning a company was about switching to it, and guessing wrong
        answers the wrong workspace's data.
        """
        said = (text or "").strip().strip(".!,").casefold()
        if not said or len(said) > 60:
            return None
        for c in companies:
            if said == (c.get("name") or "").strip().casefold():
                return c
        return None

    def _switch_to(self, owner_id: str, target: dict, companies: list) -> str:
        """Move them, everywhere, and say so in a way that's one word to undo."""
        was = self._session_company(owner_id, companies) or \
            self._last_active_company(owner_id, companies)
        # The session too, not just the durable record: the priority chain puts the app
        # session ABOVE the last-active one, so a switch that only wrote the durable field
        # would be silently overruled by a stale session on the very next message.
        self._remember_workspace(owner_id, target.get("id"), set_session=True)
        name = target.get("name") or "that workspace"
        if was and str(was.get("id")) != str(target.get("id")):
            return (f"Switched to {name} - you were in {was.get('name')}. "
                    f"Say {was.get('name')} to go back.")
        return f"You're in {name}. What do you need?"

    @staticmethod
    def _remember_workspace(owner_id: str | None, company_id: str | None,
                            *, set_session: bool = False) -> None:
        """Record where this person is working. Best-effort in every direction: failing to
        remember must never cost them the answer they actually asked for."""
        if not (owner_id and company_id):
            return
        try:
            from app.repositories.user_repository import UserRepository
            UserRepository().set_last_active_company(owner_id, company_id)
        except Exception as e:
            log.debug(f"whatsapp: last-active not recorded: {e}")
        if set_session:
            try:
                from app.repositories.user_repository import UserSessionRepository
                UserSessionRepository().set_active_workspace(owner_id, company_id)
            except Exception as e:
                log.debug(f"whatsapp: session not moved: {e}")

    @staticmethod
    def _owner_for_number(number: str) -> str | None:
        """The one profile claiming this number, or None. Two candidates is not a tie to
        break - whoever comes back gets to read a company's books through Alex."""
        try:
            owners = MessagingGateway._profiles_with_phone(number)
        except Exception as e:
            log.warning(f"whatsapp: profile lookup failed: {e}")
            return None
        if len(owners) == 1:
            return owners[0]
        if owners:
            log.warning(f"whatsapp: {len(owners)} profiles share a phone number - "
                        f"refusing to guess who is messaging")
        else:
            log.info("whatsapp: message from a number no profile claims")
        return None

    @staticmethod
    def _still_theirs(company_id, companies: list) -> dict | None:
        """Membership is re-checked rather than trusted: a stored pointer at a company
        they have since left would otherwise be a way back into it."""
        if not company_id:
            return None
        for c in companies:
            if str(c.get("id")) == str(company_id):
                return c
        log.warning("whatsapp: stored workspace is not one this owner still has - ignoring")
        return None

    @classmethod
    def _session_company(cls, owner_id: str, companies: list) -> dict | None:
        """The workspace they have open in the app right now, if any."""
        try:
            from app.repositories.user_repository import UserSessionRepository
            session = UserSessionRepository().get_active_session(owner_id) or {}
        except Exception as e:
            log.debug(f"whatsapp: active session lookup skipped: {e}")
            return None
        return cls._still_theirs(session.get("active_company_id"), companies)

    @classmethod
    def _last_active_company(cls, owner_id: str, companies: list) -> dict | None:
        """Where they last actually worked, whenever that was.

        The whole point of this level: a founder who last opened the app on Monday and has
        been messaging Alex from a phone all week has no session, and telling them to go
        open the app is exactly the friction WhatsApp was added to remove.
        """
        try:
            from app.repositories.user_repository import UserRepository
            last = UserRepository().get_last_active_company(owner_id)
        except Exception as e:
            log.debug(f"whatsapp: last-active lookup skipped: {e}")
            return None
        return cls._still_theirs(last, companies)

    @staticmethod
    def _profiles_with_phone(number: str) -> list[str]:
        """Profile ids whose stored phone is this number, however it was typed in.

        Meta sends `919876543210`; a founder typed `+91 98765 43210`. Same person, two
        strings, and a plain equality match silently stops finding them - so the obvious
        spellings are tried as indexed lookups first, and only if none hit does this fall
        back to normalising every stored number in Python.

        That fallback is a full scan and is meant to be the rare path. It stays because
        being unreachable on WhatsApp because of a space in a phone number is a worse
        failure than a slow query; the real fix is normalising on write, which belongs
        wherever profiles are saved rather than here.
        """
        from app.db.client import supabase
        from app.messaging.adapters.whatsapp import normalise_phone

        variants = [number, f"+{number}"]
        try:
            rows = (supabase.table("users_profile").select("id, phone_number")
                    .in_("phone_number", variants).execute().data or [])
            if rows:
                return [r["id"] for r in rows if r.get("id")]
        except Exception as e:
            log.debug(f"whatsapp: exact phone lookup skipped: {e}")

        rows = (supabase.table("users_profile").select("id, phone_number")
                .not_.is_("phone_number", "null").execute().data or [])
        return [r["id"] for r in rows
                if r.get("id") and _same_number(normalise_phone(r.get("phone_number") or ""),
                                                number)]
