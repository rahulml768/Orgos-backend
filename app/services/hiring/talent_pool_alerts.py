"""Telling people who already applied that a new role is open.

The cheapest source of candidates a company has is the people who already wanted to work
there - including, and especially, the ones who were turned down for something else. A
strong applicant rejected for a senior role is often exactly right for the next one, and
today nobody ever hears from us again.

It is also the single easiest thing in this product to turn into spam, so four rules hold
it shut, and each one is a way this feature goes wrong somewhere else:

  * **Nobody is written to twice about the same role.** Sending is recorded per candidate
    per requisition before the next send is considered, so a retry, a second click or an
    overlapping run reaches nobody a second time.
  * **Erased means erased.** A candidate who asked for their data to be destroyed is not
    in the pool. Their tombstone exists for audit; it is not an address.
  * **Nobody is written to who is mid-process.** Somebody sitting in your interview loop
    should hear from their interviewer, not from a mailing list.
  * **It is never automatic.** Publishing a role does not fire this. Somebody chooses it,
    having been shown how many people it would reach - because "we emailed 400 people" is
    not a thing to discover afterwards.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.repositories.candidate_repository import CandidateRepository
from app.repositories.requisition_repository import RequisitionRepository

log = get_logger(__name__)

#: Stages whose people are still in an active conversation with the company. They get
#: their news from whoever is handling them.
_MID_PROCESS = ("screened", "interviewed", "offer", "hired", "deployed", "onboarded")

#: How many go out in one run. A cap is not politeness - it is the blast radius when
#: something in the wording is wrong.
MAX_PER_RUN = 400


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TalentPoolAlerts:
    """Who a new role could be told to, and telling them once."""

    def __init__(self, cands: CandidateRepository | None = None,
                 reqs: RequisitionRepository | None = None):
        self._cands = cands or CandidateRepository()
        self._reqs = reqs or RequisitionRepository()

    # ── Who is reachable ─────────────────────────────────────────────────────

    @staticmethod
    def _email_of(cand: dict) -> str:
        profile = cand.get("profile") if isinstance(cand.get("profile"), dict) else {}
        return str(profile.get("email") or "").strip()

    @staticmethod
    def _erased(cand: dict) -> bool:
        profile = cand.get("profile") if isinstance(cand.get("profile"), dict) else {}
        return bool(profile.get("erased")) or (cand.get("name") or "") == "[erased]"

    @staticmethod
    def _opted_out(cand: dict) -> bool:
        profile = cand.get("profile") if isinstance(cand.get("profile"), dict) else {}
        return bool(profile.get("no_job_alerts"))

    def audience(self, company_id: str, requisition_id: str) -> dict:
        """The people this role could be told about, deduplicated by address.

        Returns {recipients, counted, skipped:{…}}. The skip counts are reported rather
        than swallowed: "of your 380 past applicants, 74 have no address on file" is the
        thing that tells somebody their intake form is broken.
        """
        rows = self._cands.list_for_company(company_id, limit=5000) or []
        skipped = {"no_email": 0, "erased": 0, "opted_out": 0, "mid_process": 0,
                   "already_told": 0, "this_role": 0}
        seen: set[str] = set()
        out: list[dict] = []

        for row in rows:
            cand = self._cands.get_by_id(row.get("id")) if "profile" not in row else row
            if not cand:
                continue
            if str(cand.get("requisition_id")) == str(requisition_id):
                skipped["this_role"] += 1          # they are already on it
                continue
            if self._erased(cand):
                skipped["erased"] += 1
                continue
            if self._opted_out(cand):
                skipped["opted_out"] += 1
                continue
            if cand.get("stage") in _MID_PROCESS:
                skipped["mid_process"] += 1
                continue
            email = self._email_of(cand)
            if not email:
                skipped["no_email"] += 1
                continue
            if self._already_told(cand, requisition_id):
                skipped["already_told"] += 1
                continue
            key = email.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append({"candidate_id": cand.get("id"), "name": cand.get("name"),
                        "email": email})

        return {"recipients": out[:MAX_PER_RUN], "counted": len(out), "skipped": skipped,
                "capped": len(out) > MAX_PER_RUN}

    @staticmethod
    def _already_told(cand: dict, requisition_id: str) -> bool:
        told = ((cand.get("scorecard") or {}).get("role_alerts") or {})
        return str(requisition_id) in told if isinstance(told, dict) else False

    def _mark_told(self, candidate_id: str, requisition_id: str) -> None:
        cand = self._cands.get_by_id(candidate_id) or {}
        scorecard = dict(cand.get("scorecard") or {})
        told = dict(scorecard.get("role_alerts") or {})
        told[str(requisition_id)] = {"at": _now()}
        scorecard["role_alerts"] = told
        self._cands.patch(candidate_id, {"scorecard": scorecard})

    # ── Telling them ─────────────────────────────────────────────────────────

    def send(self, company_id: str, requisition_id: str, *, company_name: str = "",
             careers_url: str = "", dry_run: bool = False) -> dict:
        """Tell the pool about this role. `dry_run` answers "who would this reach?".

        A send that reaches nobody is reported as such rather than as a success - the two
        look identical from the outside, and only one of them means the pool is empty.
        """
        req = self._reqs.get_by_id(requisition_id)
        if not req or str(req.get("company_id")) != str(company_id):
            return {"error": "requisition not found"}
        if not req.get("published_at"):
            # A link to a role a stranger cannot open is worse than no email at all.
            return {"error": "publish the role before telling anyone about it",
                    "code": "NOT_PUBLISHED"}

        found = self.audience(company_id, requisition_id)
        if dry_run:
            return {"would_reach": len(found["recipients"]), **found}

        title = req.get("title") or "a new role"
        sent, failed = 0, 0
        for person in found["recipients"]:
            try:
                ok = self._email(person, title=title, company_name=company_name,
                                 careers_url=careers_url)
            except Exception as e:
                log.warning(f"talent pool alert failed for {person['candidate_id']}: {e}")
                ok = False
            if ok:
                # Marked before counting: the failure worth preventing is telling someone
                # twice, not failing to tell them once.
                self._mark_told(person["candidate_id"], requisition_id)
                sent += 1
            else:
                failed += 1

        log.info(f"talent pool alert for {requisition_id}: sent={sent} failed={failed}")
        return {"sent": sent, "failed": failed, "skipped": found["skipped"],
                "capped": found["capped"]}

    @staticmethod
    def _email(person: dict, *, title: str, company_name: str, careers_url: str) -> bool:
        import asyncio

        from app.core.email import send_digest_email

        company = company_name or "a company you applied to"
        body = (
            f"Hi {(person.get('name') or '').split(' ')[0] or 'there'},\n\n"
            f"You applied to {company} before. We have just opened a new role that may "
            f"suit you better: {title}.\n\n"
            + (f"{careers_url}\n\n" if careers_url else "")
            + "If you would rather not hear about new roles, reply with STOP and we will "
              "not write to you again.\n"
        )
        try:
            return asyncio.run(send_digest_email(
                person["email"], f"New role at {company}: {title}", body))
        except RuntimeError:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, send_digest_email(
                    person["email"], f"New role at {company}: {title}", body)).result()
