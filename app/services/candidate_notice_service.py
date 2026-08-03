"""Telling a candidate what happened to them.

Until now a person heard from us exactly once - "we received your application" - and then
never again unless they got an offer. The screening tick made that worse rather than
better: it reads every applicant within half an hour, so the company now KNOWS, quickly,
and still says nothing. A queue that is read and never answered is worse than one nobody
got to, because the silence is now a choice.

Two rules shape everything here.

The decision stays human; the telling does not. A person decides to reject someone. What
must never be left to a person's memory is the sentence that follows, because that is
exactly where it gets forgotten - not out of malice, but because the candidate has already
been moved off the screen.

And what we say is not what we wrote down. The internal note is written to help a
colleague decide - "no software experience of any kind" is useful there and cruel in an
inbox. So the outgoing message carries the shape of the reason, never the critique itself.
That is not softening the truth; publishing a private assessment verbatim to the person it
judges is a different act from recording it.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: Only a person can be told. An agent candidate has no inbox and no feelings about the
#: outcome, and mailing a vendor's product a rejection is not courtesy, it is a bug.
NOTIFIABLE_KINDS = frozenset({"human"})

REJECTED = "rejected"
ADVANCED = "advanced"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CandidateNoticeService:
    """Sends the message a stage change owes the candidate, exactly once."""

    def __init__(self) -> None:
        from app.repositories.candidate_repository import CandidateRepository
        from app.repositories.requisition_repository import RequisitionRepository

        self._cands = CandidateRepository()
        self._reqs = RequisitionRepository()

    # ── What a stage change owes the candidate ───────────────────────────────

    @staticmethod
    def notice_for(stage: str | None) -> str | None:
        """The message this stage owes, or None if it owes nothing.

        Deliberately short. Every internal step does not deserve an email - being told
        "you passed our automated screen" is noise, and a candidate who hears from us
        constantly stops reading. What a person actually needs to know is that they are
        still in it, or that they are not.
        """
        if stage == "rejected":
            return REJECTED
        if stage == "screened":
            return ADVANCED
        return None

    def notify(self, candidate: dict, stage: str, *, company_name: str = "") -> dict:
        """Send what this stage owes. Safe to call again - it sends once."""
        notice = self.notice_for(stage)
        if not notice:
            return {"sent": False, "reason": "this stage owes nothing"}
        if candidate.get("kind") not in NOTIFIABLE_KINDS:
            return {"sent": False, "reason": f"{candidate.get('kind')} has no inbox"}

        to = self._email_of(candidate)
        if not to:
            # Someone typed in by a recruiter may have no address. That is a gap in the
            # record, not a reason to pretend they were told.
            return {"sent": False, "reason": "no email on this candidate"}

        already = ((candidate.get("scorecard") or {}).get("notified") or {})
        if notice in already:
            return {"sent": False, "reason": "already told", "at": already[notice].get("at")}

        req = self._reqs.get_by_id(candidate.get("requisition_id")) or {}
        role = req.get("title") or "the role"
        ok = self._send(notice, to=to, name=self._first_name(candidate),
                        role=role, company=company_name or "the company",
                        candidate_id=candidate.get("id"))
        if not ok:
            return {"sent": False, "reason": "the mail server did not accept it"}

        self._mark(candidate, notice, to)
        self._record(candidate, notice, to, role)
        return {"sent": True, "notice": notice, "to": to}

    def _record(self, candidate: dict, notice: str, to: str, role: str) -> None:
        """Put the message on the candidate's thread.

        Not just for the record: when they reply, the person answering needs to see what we
        actually said to them. A reply to a message nobody can find reads as a stranger
        writing in, and gets treated like one.
        """
        try:
            from app.repositories.candidate_message_repository import (
                OUTBOUND, CandidateMessageRepository)

            subject = (f"Your application - {role}" if notice == REJECTED
                       else f"Your application is moving forward - {role}")
            CandidateMessageRepository().record(
                candidate["company_id"], candidate["id"], direction=OUTBOUND,
                kind=notice, subject=subject, address=to,
                body=f"({notice} notice for {role})")
        except Exception as e:
            log.warning(f"candidate message not threaded ({notice}): {e}")

    # ── The message ──────────────────────────────────────────────────────────

    def _send(self, notice: str, *, to: str, name: str, role: str, company: str,
              candidate_id: str | None = None) -> bool:
        import asyncio

        from app.core.email import send_candidate_advanced_email, send_candidate_rejected_email

        fn = send_candidate_rejected_email if notice == REJECTED else send_candidate_advanced_email
        kwargs = {"to": to, "applicant_name": name, "role_title": role,
                  "company_name": company, "candidate_id": candidate_id}
        try:
            # Called from sync service code and from the tick, which has no running loop.
            return asyncio.run(fn(**kwargs))
        except RuntimeError:
            # Inside a running loop (an async request handler): hand it over and let the
            # candidate's news go out without the caller waiting on SMTP.
            try:
                asyncio.get_running_loop().create_task(fn(**kwargs))
                return True
            except Exception as e:
                log.warning(f"candidate notice not queued: {e}")
                return False
        except Exception as e:
            log.warning(f"candidate notice failed: {e}")
            return False

    # ── Small pieces ─────────────────────────────────────────────────────────

    @staticmethod
    def _email_of(candidate: dict) -> str:
        profile = candidate.get("profile") or {}
        for key in ("email", "contact_email", "applicant_email"):
            value = str(profile.get(key) or "").strip()
            if "@" in value:
                return value
        return ""

    @staticmethod
    def _first_name(candidate: dict) -> str:
        return (str(candidate.get("name") or "").strip().split(" ") or ["there"])[0] or "there"

    def _mark(self, candidate: dict, notice: str, to: str) -> None:
        """Written on the candidate, so a second attempt can see the first one happened."""
        scorecard = dict(candidate.get("scorecard") or {})
        notified = dict(scorecard.get("notified") or {})
        notified[notice] = {"at": _now(), "to": to}
        scorecard["notified"] = notified
        self._cands.patch(candidate["id"], {"scorecard": scorecard})
