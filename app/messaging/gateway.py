"""
MessagingGateway — the platform-neutral brain.

Takes a canonical InboundMessage, finds which OrgOS company it belongs to, and runs the
text through Alex exactly as the web chat does — so delegation, department routing, the
no-fabrication guards, everything, are reused, not reimplemented. Because Alex can take
longer than a chat platform's synchronous window (Slack wants a reply in 3s), it ACKs
immediately and delivers the real result via the message's `reply` callback.
"""

from __future__ import annotations

import threading

from app.messaging.events import InboundMessage, OutboundReply, Platform
from app.core.logger import get_logger

log = get_logger(__name__)


class MessagingGateway:

    def handle(self, msg: InboundMessage) -> OutboundReply:
        text = (msg.text or "").strip()
        if not text:
            return OutboundReply("Send me something to do — e.g. "
                                 "`marketing: write a launch post`.")

        # Slack enforces a 3-second reply window, so EVERYTHING that touches I/O — the
        # company lookup, Alex — happens in the background. handle() does no I/O and
        # returns the ack in milliseconds; the real answer is delivered via msg.reply.
        threading.Thread(target=self._process, args=(msg, text), daemon=True).start()
        return OutboundReply(f":robot_face: On it — _{text[:80]}_. I'll post the result here.")

    # ── internals ─────────────────────────────────────────────────────────────

    def _process(self, msg: InboundMessage, text: str) -> None:
        try:
            company = self._resolve_company(msg)
            if not company:
                msg.reply("This workspace isn't linked to an OrgOS company yet — connect "
                          "Slack from OrgOS → Integrations first.")
                return
            reply_text = self._ask_alex(company, text, msg)
        except Exception as e:
            log.error(f"messaging gateway run failed: {e}")
            reply_text = "Something went wrong handling that — try again in a moment."
        try:
            msg.reply(reply_text)
        except Exception as e:
            log.warning(f"messaging reply delivery failed: {e}")

    def _ask_alex(self, company: dict, text: str, msg: InboundMessage) -> str:
        """Run the text through Alex — the same agent the web chat uses. Returns the
        final text reply (deliverables/actions are already persisted by the agent)."""
        from app.agents.ceo_agent import CeoAgent

        company_id = company["id"]
        agent = CeoAgent(company_id)
        who = msg.user_name or "a teammate"
        framed = f"[Message from {who} via {msg.platform.value.title()}]\n{text}"
        reply, _actions = agent.run(company, history=[], user_message=framed)
        return reply or "Done."

    def _resolve_company(self, msg: InboundMessage) -> dict | None:
        """Map a platform workspace to an OrgOS company.

        First an explicit stored link (platform + workspace_id → company). If none, and
        exactly one company has this platform connected, use that — the common single-
        workspace case — so it works before any linking UI exists. Ambiguity (several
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
