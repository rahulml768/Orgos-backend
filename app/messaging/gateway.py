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
from app.messaging.events import InboundMessage, MessageKind, OutboundReply
from app.core.logger import get_logger

log = get_logger(__name__)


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
            status = "approved" if decision == "approve" else "rejected"
            from app.services.approval_service import ApprovalService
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

    # ── internals ─────────────────────────────────────────────────────────────

    def _process(self, msg: InboundMessage, text: str) -> None:
        try:
            msg.ack()
        except Exception as e:
            log.debug(f"messaging ack failed (non-fatal): {e}")
        try:
            company = self._resolve_company(msg)
            if not company:
                msg.reply("This workspace isn't linked to a Zavorik AI company yet - connect "
                          "Slack from Zavorik AI → Integrations first.")
                return
            reply_text = self._ask_alex(company, text, msg)
            threads.remember(msg.platform.value, msg.thread_id, text, reply_text)
        except Exception as e:
            log.error(f"messaging gateway run failed: {e}")
            reply_text = "Something went wrong handling that - try again in a moment."
        try:
            msg.reply(reply_text)
        except Exception as e:
            log.warning(f"messaging reply delivery failed: {e}")

    def _ask_alex(self, company: dict, text: str, msg: InboundMessage) -> str:
        """Run the text through Alex - the same agent the web chat uses. Returns the
        final text reply (deliverables/actions are already persisted by the agent)."""
        from app.agents.ceo_agent import CeoAgent

        agent = CeoAgent(company["id"])
        agent._on_progress = self._progress_bridge(msg)
        history = threads.history(msg.platform.value, msg.thread_id)
        reply, _actions = agent.run(
            company, history=history, user_message=self._frame(text, msg),
        )
        return reply or "Done."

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
    def _frame(text: str, msg: InboundMessage) -> str:
        """Tell Alex where he is. Slack is a public room with a scroll-back, not the
        dashboard - the same answer that reads as thorough on a web page reads as a wall
        of text in a channel, so the medium has to reach the prompt."""
        who = msg.user_name or "a teammate"
        where = msg.platform.value.title()
        if msg.kind is MessageKind.COMMAND:
            return f"[Message from {who} via {where}]\n{text}"
        return (
            f"[{where} message from {who}. You are replying inside a chat conversation, "
            f"so write like a colleague in chat: lead with the answer, keep it tight, and "
            f"skip headers unless the answer genuinely has sections. Slack supports *bold*, "
            f"_italics_, `code` and bullets - but not tables or markdown headings, so don't "
            f"reach for them.]\n{text}"
        )

    def _resolve_company(self, msg: InboundMessage) -> dict | None:
        """Map a platform workspace to a Zavorik AI company.

        First an explicit stored link (platform + workspace_id → company). If none, and
        exactly one company has this platform connected, use that - the common single-
        workspace case - so it works before any linking UI exists. Ambiguity (several
        companies, no link) returns None rather than guessing wrong.
        """
        from app.messaging.links import resolve_company_id
        company_id = resolve_company_id(msg.platform.value, msg.workspace_id)
        if not company_id:
            return None
        try:
            from app.repositories.company_repository import CompanyRepository
            return CompanyRepository().get_by_id(company_id)
        except Exception as e:
            log.warning(f"messaging: company lookup failed: {e}")
            return None
