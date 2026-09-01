"""Earning the right to send without asking.

The rule this service exists to hold: **automatic sending is a property of a PLAYBOOK, and
of nothing else.** Not of an email "type", not of a risk score, not of a model's judgement
about what looks routine.

That is not caution for its own sake. A category is unbounded - "meeting confirmations" is
whatever an LLM writes next time, under a heading the founder once approved. A playbook is
bounded: the founder approved the exact sentence, and only the variables move. You can say
in advance what will go out, which is the only basis on which "don't ask me again" is a
safe thing to agree to.

And the trust is earned from evidence, never inferred. A classifier deciding "is this
routine?" is wrong sometimes, and the two ways of being wrong do not cost the same: a false
"needs approval" costs one click, a false "routine" sends an investor an email nobody read.
So the signal is what the founder has actually, repeatedly approved - which is a fact, not
a guess.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.repositories.playbook_repository import (
    ApprovedSendRepository, PlaybookRepository, TRUST_THRESHOLD,
)
from app.services.workflow import playbook_text as text

log = get_logger(__name__)


class PlaybookService:

    def __init__(self) -> None:
        self._playbooks = PlaybookRepository()
        self._sends = ApprovedSendRepository()

    # ── Recording what was approved ──────────────────────────────────────────

    def record_approval(self, company_id: str, *, provider: str, action_name: str,
                        props: dict, playbook_id: str | None = None) -> dict:
        """A human just confirmed this send. File it, and say whether it has now earned
        an offer to automate.

        Returns {"suggest": bool, "times": int, ...} - the caller surfaces the offer; this
        never acts on it. Nothing here turns automation ON.
        """
        skeleton = text.message_skeleton(props)
        self._sends.record(company_id, provider=provider, action_name=action_name,
                           skeleton=skeleton, props=props, playbook_id=playbook_id)

        if playbook_id:
            # A playbook being used is not fresh evidence for automating that playbook -
            # it would count its own successes and offer after three uses of something
            # the founder is already happy to confirm each time.
            self._playbooks.mark_used(playbook_id)
            return {"suggest": False, "reason": "sent from an existing playbook"}

        matches = self._matching_approvals(company_id, provider, action_name, skeleton)
        times = len(matches)
        if times < TRUST_THRESHOLD:
            return {"suggest": False, "times": times, "needed": TRUST_THRESHOLD}

        log.info(f"playbook: same wording approved {times}x for {action_name} - "
                 f"offering to save it")
        return {
            "suggest": True,
            "times": times,
            "provider": provider,
            "action_name": action_name,
            "props": props,
        }

    def _matching_approvals(self, company_id: str, provider: str, action_name: str,
                            skeleton: str) -> list[dict]:
        """Past approvals whose WORDING matches this one.

        Matched on shape, not on subject or topic: five emails that all say "meeting" but
        say different things are five different emails, and offering to automate them as a
        group would be automating something nobody approved.
        """
        rows = self._sends.recent(company_id, provider, action_name)
        return [r for r in rows
                if text.is_same_shape(skeleton, r.get("skeleton") or "")]

    # ── Using a playbook ─────────────────────────────────────────────────────

    def prepare(self, company_id: str, name_or_id: str, variables: dict) -> dict:
        """Fill a playbook's wording. Returns what to do with it, and never decides to send.

        `auto_send` is reported, not obeyed, because whether a filled message actually
        leaves is the caller's decision and belongs where the send happens - one place, not
        two.
        """
        book = (self._playbooks.get(name_or_id, company_id)
                or self._playbooks.find_by_name(company_id, name_or_id))
        if not book:
            return {"found": False, "error": f"No playbook called “{name_or_id}”."}

        template = book.get("template") or {}
        filled: dict = {}
        missing: list[str] = []
        for field, value in template.items():
            if not isinstance(value, str):
                filled[field] = value
                continue
            filled[field], gaps = text.fill(value, variables)
            missing.extend(gaps)

        missing = list(dict.fromkeys(missing))
        if missing:
            # Refused rather than sent with holes: a message reading "Hi {{name}}" is the
            # exact failure the placeholder gate exists to stop, and blanking the hole only
            # turns it into "Hi ,".
            return {"found": True, "ready": False, "playbook_id": book["id"],
                    "name": book.get("name"), "missing": missing,
                    "error": f"Still need: {', '.join(missing)}."}

        return {
            "found": True, "ready": True,
            "playbook_id": book["id"], "name": book.get("name"),
            "provider": book.get("provider"), "action_name": book.get("action_name"),
            "props": filled,
            "auto_send": bool(book.get("auto_send")),
        }

    # ── Creating one ─────────────────────────────────────────────────────────

    def save_from_props(self, company_id: str, *, name: str, provider: str,
                        action_name: str, props: dict,
                        auto_send: bool = False) -> dict | None:
        """Turn a message the founder just approved into reusable wording.

        The template is stored as given - whoever saves it decides which parts become
        {{variables}}. Guessing that automatically would mean guessing which name in the
        text is the recipient and which is the company, and getting it wrong bakes a
        stranger's name into every future send.
        """
        template = {k: v for k, v in (props or {}).items() if isinstance(v, str)}
        variables: list[str] = []
        for value in template.values():
            for v in text.extract_variables(value):
                if v not in variables:
                    variables.append(v)
        return self._playbooks.create(
            company_id, name=name, provider=provider, action_name=action_name,
            template=template, variables=variables, auto_send=auto_send)

    def list_for_prompt(self, company_id: str) -> list[dict]:
        """What Alex should know exists, trimmed to what he needs to choose one."""
        return [
            {"id": b.get("id"), "name": b.get("name"),
             "variables": b.get("variables") or [],
             "auto_send": bool(b.get("auto_send")),
             "action_name": b.get("action_name")}
            for b in self._playbooks.list_for_company(company_id, limit=15)
        ]
