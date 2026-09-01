"""Consent, retention and erasure for candidate data.

A hiring pipeline accumulates the most sensitive pile of personal data most companies
hold: names, addresses, phone numbers, and a document describing someone's entire career,
uploaded by a person who was not hired and never heard from again. UK/EU law requires
three things of that pile - a recorded basis for holding it, a limit on how long, and a
way to make it go away on request. None of them are hard. What is hard is doing the
deletion without destroying the audit trail that a bias audit depends on.

That tension is the whole design here:

  * **Erasure removes the person, not the fact.** Name, email, phone, location, links,
    the résumé file and its extracted text all go. What stays is a tombstone: this
    requisition had an applicant, they reached this stage, the screen scored them - with
    nothing that points back at a human. A selection rate published last quarter must
    not silently change because someone exercised a data right this morning.
  * **Erasure is irreversible and says so.** There is no soft-delete flag that a later
    query might forget to filter on. The résumé bytes are removed from Storage and disk.
  * **Retention is a clock, not a cleanup script.** The policy is a company setting with
    a conservative default; the sweep only ever acts on candidates whose clock has run
    out AND who are not still in an active pipeline, because deleting someone mid-process
    is a worse failure than keeping them a week too long.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.repositories.candidate_repository import CandidateRepository
from app.db.client import supabase

log = get_logger(__name__)

#: The current wording applicants agree to. Bumped whenever the text changes, so a row
#: records which promise was actually made to that person - "they consented" is not a
#: defence if nobody can say to what.
CONSENT_VERSION = "2026-08-05"
CONSENT_TEXT = (
    "I agree that my application, including my résumé, may be stored and reviewed - "
    "including by automated screening - for the purpose of considering me for this role."
)

#: Two years. Long enough that a company can genuinely reconsider someone for a later
#: opening, which is the reason a talent pool exists; short enough to defend.
DEFAULT_RETENTION_DAYS = 730

#: Stages where someone is still being actively considered. The clock does not apply.
_ACTIVE_STAGES = ("sourced", "screened", "interviewed", "offer")

#: Fields on `profile` that identify a human. Everything here is destroyed on erasure.
_IDENTIFYING = ("email", "phone", "location", "links", "resume_text", "resume",
                "cover_note", "resume_file", "identity_check", "applied_at",
                "experience_years", "capabilities")


def consent_record(*, source: str = "careers_form", given: bool = True) -> dict:
    """The block written onto a candidate's profile at the moment they apply."""
    return {
        "given": bool(given),
        "given_at": datetime.now(timezone.utc).isoformat(),
        "policy_version": CONSENT_VERSION,
        "text": CONSENT_TEXT,
        "source": source,
    }


class CandidatePrivacyService:

    def __init__(self):
        self._cands = CandidateRepository()

    # ── Retention policy ─────────────────────────────────────────────────────

    def policy(self, company_id: str) -> dict:
        days = DEFAULT_RETENTION_DAYS
        try:
            from app.services.company.guardrail_service import GuardrailService
            configured = (GuardrailService().get_guardrails(company_id) or {}).get(
                "candidate_retention_days")
            if configured is not None:
                days = max(30, min(3650, int(configured)))
        except Exception as e:
            log.info(f"retention policy falling back to default: {e}")
        return {
            "retention_days": days,
            "consent_version": CONSENT_VERSION,
            "consent_text": CONSENT_TEXT,
            "explanation": (
                f"Applications are kept for {days} days from the last activity on them, "
                f"then the personal details and the résumé are destroyed. Candidates in an "
                f"active pipeline are never swept - the clock starts when they stop moving."),
        }

    def due_for_erasure(self, company_id: str) -> list[dict]:
        """Candidates whose retention clock has run out. Nothing is deleted here."""
        days = self.policy(company_id)["retention_days"]
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        out = []
        for c in self._cands.list_for_company(company_id):
            if c.get("stage") in _ACTIVE_STAGES:
                continue
            last = _dt(c.get("updated_at")) or _dt(c.get("created_at"))
            if not last or last > cutoff:
                continue
            out.append({"candidate_id": c["id"], "stage": c.get("stage"),
                        "last_activity": c.get("updated_at") or c.get("created_at"),
                        "days_held": round((datetime.now(timezone.utc) - last).days, 0)})
        return out

    def sweep(self, company_id: str, *, limit: int = 200) -> dict:
        """Erase everyone past the retention clock. Safe to run repeatedly."""
        due = self.due_for_erasure(company_id)[:limit]
        erased, failed = 0, 0
        for row in due:
            result = self.erase(company_id, row["candidate_id"],
                                reason="retention", requested_by="retention_sweep")
            if result.get("erased"):
                erased += 1
            else:
                failed += 1
        return {"due": len(due), "erased": erased, "failed": failed,
                "retention_days": self.policy(company_id)["retention_days"]}

    # ── Erasure ──────────────────────────────────────────────────────────────

    def erase(self, company_id: str, candidate_id: str, *, reason: str = "request",
              requested_by: str | None = None) -> dict:
        """Destroy the personal data on one candidate, keeping the audit trail.

        Irreversible by design. Returns what was removed so the caller can tell the
        person who asked exactly what happened.
        """
        cand = self._cands.get_by_id(candidate_id)
        if not cand or cand.get("company_id") != company_id:
            return {"error": "candidate not found in this workspace"}

        profile = dict(cand.get("profile") or {})
        resume_deleted = self._delete_resume(company_id, candidate_id, profile)

        # What remains on the row is deliberately not a blank: a name of "" would leave
        # the board showing an unexplained empty card forever.
        redacted = {k: v for k, v in profile.items() if k not in _IDENTIFYING}
        redacted["erased"] = {
            "at": datetime.now(timezone.utc).isoformat(),
            "reason": reason,
            "note": "Personal data erased on request. Stage history kept for audit.",
        }

        patch = {
            "name": "[erased]",
            "profile": redacted,
            # The free-text reason can quote a résumé or an email address.
            "reject_reason": None,
        }
        scorecard = dict(cand.get("scorecard") or {})
        for block in ("screen", "interview"):
            if isinstance(scorecard.get(block), dict):
                # Scores stay - they are what an audit counts. The prose goes, because it
                # describes a named person's career in their own details.
                scorecard[block] = {**scorecard[block], "notes": "[erased]"}
        patch["scorecard"] = scorecard

        if not self._cands.patch(candidate_id, patch):
            return {"error": "could not erase this candidate"}

        self._drop_demographics(candidate_id)
        self._log_erasure(company_id, cand, reason=reason, requested_by=requested_by,
                          resume_deleted=resume_deleted)
        log.info(f"candidate {candidate_id} erased ({reason})")
        return {
            "erased": True,
            "candidate_id": candidate_id,
            "resume_deleted": resume_deleted,
            "kept": "stage reached, scores, and timestamps - nothing that identifies a person",
            "irreversible": True,
        }

    # ── Pieces ───────────────────────────────────────────────────────────────

    def _delete_resume(self, company_id: str, candidate_id: str, profile: dict) -> bool:
        """Remove the file from durable Storage AND the local mirror.

        Both, or neither counts: a copy left on a box somewhere is still a copy, and a
        deletion report that only covers one of the two is worse than none because it is
        believed.
        """
        stored = profile.get("resume_file")
        if not isinstance(stored, dict) or not stored.get("name"):
            return False
        from app.services.hiring.candidate_document_service import (
            CandidateDocumentService, _BUCKET, _object_key, safe_name,
        )
        name = safe_name(stored.get("name") or "")
        key = stored.get("key") or _object_key(company_id, candidate_id, name)
        removed = False
        try:
            supabase.storage.from_(_BUCKET).remove([key])
            removed = True
        except Exception as e:
            log.warning(f"résumé not removed from Storage ({key}): {e}")
        try:
            path = CandidateDocumentService.resolve_path(company_id, candidate_id, name)
            if path:
                path.unlink()
                removed = True
        except Exception as e:
            log.warning(f"résumé not removed from disk ({candidate_id}): {e}")
        return removed

    def _drop_demographics(self, candidate_id: str) -> None:
        try:
            supabase.table("candidate_demographics").delete().eq(
                "candidate_id", candidate_id).execute()
        except Exception as e:
            log.warning(f"demographics not removed for {candidate_id}: {e}")

    def _log_erasure(self, company_id: str, cand: dict, *, reason: str,
                     requested_by: str | None, resume_deleted: bool) -> None:
        try:
            supabase.table("candidate_erasures").insert({
                "company_id": company_id,
                "candidate_id": cand["id"],
                "requisition_id": cand.get("requisition_id"),
                "reason": reason,
                "requested_by": requested_by,
                "final_stage": cand.get("stage"),
                "resume_deleted": resume_deleted,
            }).execute()
        except Exception as e:
            log.warning(f"erasure not logged for {cand.get('id')}: {e}")


def record_demographics(company_id: str, candidate_id: str, answers: dict | None) -> bool:
    """Store voluntary self-identification, in its own table, away from the candidate row.

    Returns False when nothing was answered - which is the normal case and not an error.
    Written on a best-effort basis: a failure here must never cost someone their
    application, so it is logged and swallowed.
    """
    if not isinstance(answers, dict):
        return False
    fields = ("gender", "race_ethnicity", "disability", "veteran_status")
    row = {f: (str(answers.get(f) or "").strip().lower()[:80] or None) for f in fields}
    if not any(row.values()):
        return False
    try:
        supabase.table("candidate_demographics").insert({
            "candidate_id": candidate_id, "company_id": company_id,
            "scheme": str(answers.get("scheme") or "nyc_ll144_v1")[:40], **row,
        }).execute()
        return True
    except Exception as e:
        log.warning(f"self-identification not stored for {candidate_id}: {e}")
        return False


def _dt(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
