"""Transaction boundaries for taking an application.

Submitting an application is four writes to three different systems:

    create candidate  →  store résumé  →  parse résumé  →  record demographics
       (Postgres)         (Storage)         (an LLM)          (Postgres)

There is no transaction that can span those, and it is worth being precise about why,
because "wrap it in a transaction" is the answer everyone reaches for first:

  * PostgREST exposes no cross-request transaction. Four calls are four transactions.
  * Object storage is not transactional with the database under any circumstances.
  * The parse is a multi-second call to a model. Holding a database transaction open
    across a third-party network call is how a connection pool dies under load - the
    cure would take the product down more reliably than the disease.

So the boundary is drawn deliberately instead of wished for:

  **The atomic core is the candidate row.** One insert, carrying the consent record, and
  a unique index (migration 076) makes a double submit collapse into one row instead of
  racing past the duplicate check. If that insert fails, nothing else has happened yet
  and the applicant gets a plain error.

  **Everything after it is a resumable step.** Each one records its own outcome on
  `profile.intake`, so a partial application is a VISIBLE, REPAIRABLE state rather than a
  row that quietly looks complete. A recruiter sees "résumé not attached" instead of
  wondering why an applicant sent nothing; the repair pass can finish the job later.

  **The one step that can strand data compensates.** If the bytes reach Storage but the
  row that points at them does not, the bytes are deleted. An orphaned file nobody can
  reach from a candidate is a GDPR liability that no retention sweep will ever find,
  because the sweep walks candidates.

What this deliberately does NOT do is fail the application when a later step fails. The
person applied; that is the fact worth keeping. Losing their application because a model
was rate-limited would be the worse trade every time.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.logger import get_logger
from app.services.hiring.common import HiringModule

log = get_logger(__name__)

#: Steps that run after the candidate row exists, in order. Each is independently
#: recorded and independently repairable.
STEPS = ("resume_stored", "resume_parsed", "demographics_recorded")

#: After this many attempts a step stops being retried automatically and is left for a
#: person. A parse that has failed five times is not going to succeed on the sixth, and
#: a repair pass that never gives up is a loop that hides a real fault.
MAX_ATTEMPTS = 5


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def intake_state(cand: dict) -> dict:
    profile = cand.get("profile") if isinstance(cand.get("profile"), dict) else {}
    state = profile.get("intake")
    return state if isinstance(state, dict) else {}


def step_result(name: str, *, ok: bool, skipped: bool = False,
                error: str | None = None, attempts: int = 1) -> dict:
    """One step's outcome.

    `skipped` is kept apart from `ok` on purpose: "there was no résumé to store" and
    "the résumé was stored" are both fine, but only one of them means a file exists, and
    a repair pass that confuses them would chase work that was never owed.
    """
    return {"ok": ok, "skipped": skipped, "error": (error or None),
            "attempts": attempts, "at": _now()}


def pending_steps(cand: dict) -> list[str]:
    """Steps that were owed and have not succeeded, and are still worth retrying."""
    state = intake_state(cand)
    out = []
    for name in STEPS:
        result = state.get(name)
        if not isinstance(result, dict):
            # Never attempted. Only owed if the application had something for it - which
            # the step itself decides when it runs, so it is offered here.
            out.append(name)
            continue
        if result.get("ok") or result.get("skipped"):
            continue
        if int(result.get("attempts") or 0) >= MAX_ATTEMPTS:
            continue
        out.append(name)
    return out


def is_complete(cand: dict) -> bool:
    return not pending_steps(cand)


class ApplicationIntake(HiringModule):
    """Runs the post-create steps, records each one, and can finish an interrupted one."""

    # ── Running ───────────────────────────────────────────────────────────────

    def run(self, company_id: str, cand: dict, *, resume=None,
            application: dict | None = None) -> dict:
        """Every step after the candidate row exists.

        Returns the intake state. Never raises: by the time this is called the person has
        applied, and no downstream failure should turn that into a rejection.
        """
        application = application or {}
        results: dict[str, dict] = {}

        results["resume_stored"] = self._store_resume(company_id, cand, resume, application)
        # Re-read: storing rewrote the profile, and the parse step needs the text it wrote.
        fresh = self._cands.get_by_id(cand["id"]) or cand
        results["resume_parsed"] = self._parse_resume(company_id, fresh)
        results["demographics_recorded"] = self._record_demographics(
            company_id, cand["id"], application.get("demographics"))

        return self._save_state(cand["id"], results)

    def resume_pending(self, company_id: str, candidate_id: str) -> dict:
        """Finish an application whose later steps failed. Safe to call repeatedly.

        The repair pass is what turns "a partial write" from a permanent inconsistency
        into a delay. It cannot re-run the résumé upload - those bytes only existed in the
        request that failed - so that step is reported as needing the applicant, which is
        the honest answer rather than a retry that can never work.
        """
        cand = self._cands.get_by_id(candidate_id)
        if not cand or cand.get("company_id") != company_id:
            return {"error": "candidate not found in this workspace"}
        pending = pending_steps(cand)
        if not pending:
            return {"candidate_id": candidate_id, "repaired": [], "still_pending": []}

        results: dict[str, dict] = {}
        if "resume_parsed" in pending:
            results["resume_parsed"] = self._parse_resume(company_id, cand)
        if "demographics_recorded" in pending:
            # The answers were only ever in the original request; nothing to re-send.
            results["demographics_recorded"] = step_result(
                "demographics_recorded", ok=False, skipped=True,
                error="answers were not captured at submission and cannot be recovered")

        state = self._save_state(candidate_id, results)
        repaired = [k for k, v in results.items() if v.get("ok")]
        return {"candidate_id": candidate_id, "repaired": repaired,
                "still_pending": pending_steps(self._cands.get_by_id(candidate_id) or {}),
                "intake": state}

    def repair_company(self, company_id: str, *, limit: int = 50) -> dict:
        """Sweep the workspace for applications that never finished intake."""
        touched, repaired = 0, 0
        for cand in self._cands.list_for_company(company_id, limit=500):
            if touched >= limit:
                break
            if is_complete(cand):
                continue
            touched += 1
            out = self.resume_pending(company_id, cand["id"])
            if out.get("repaired"):
                repaired += 1
        return {"incomplete": touched, "repaired": repaired}

    # ── Steps ─────────────────────────────────────────────────────────────────

    def _store_resume(self, company_id: str, cand: dict, resume, application: dict) -> dict:
        if not resume:
            return step_result("resume_stored", ok=False, skipped=True)
        from app.services.hiring.candidates import CandidateService

        try:
            CandidateService(**self._repos()).attach_resume(
                company_id, cand, resume, application)
            fresh = self._cands.get_by_id(cand["id"]) or {}
            stored = (fresh.get("profile") or {}).get("resume_file")
            if not isinstance(stored, dict) or not stored.get("name"):
                return step_result("resume_stored", ok=False,
                                   error="the file did not end up on the candidate")
            return step_result("resume_stored", ok=True)
        except Exception as e:
            log.warning(f"intake: résumé step failed for {cand.get('id')}: {e}")
            return step_result("resume_stored", ok=False, error=str(e)[:200])

    def _parse_resume(self, company_id: str, cand: dict) -> dict:
        """The slow step, run and recorded on its own so a rate limit costs only itself."""
        profile = cand.get("profile") if isinstance(cand.get("profile"), dict) else {}
        text = (profile.get("resume_text") or "").strip()
        attempts = int(((intake_state(cand).get("resume_parsed") or {}).get("attempts") or 0)) + 1
        if not text:
            return step_result("resume_parsed", ok=False, skipped=True, attempts=attempts)
        if isinstance(profile.get("parsed"), dict) and profile["parsed"].get("version"):
            return step_result("resume_parsed", ok=True, attempts=attempts)
        try:
            from app.services.hiring.resume_parser import parse_resume

            parsed = parse_resume(text)
            if not parsed:
                return step_result("resume_parsed", ok=False, skipped=True, attempts=attempts)
            updated = {**profile, "parsed": parsed}
            if not self._cands.patch(cand["id"], {"profile": updated}):
                return step_result("resume_parsed", ok=False, attempts=attempts,
                                   error="parsed fields could not be written")
            self._sync_pool(cand, parsed)
            return step_result("resume_parsed", ok=True, attempts=attempts)
        except Exception as e:
            log.warning(f"intake: parse step failed for {cand.get('id')}: {e}")
            return step_result("resume_parsed", ok=False, error=str(e)[:200], attempts=attempts)

    def _record_demographics(self, company_id: str, candidate_id: str,
                             answers: dict | None) -> dict:
        """Self-identification, with the failure made visible.

        This used to be fire-and-forget, and it was the one silent failure with a second
        victim: every lost answer inflates the "did not answer" bucket in the bias audit,
        so a storage blip reads later as applicants declining to identify themselves.
        """
        if not isinstance(answers, dict) or not any(
                str(v or "").strip() for v in answers.values()):
            return step_result("demographics_recorded", ok=False, skipped=True)
        try:
            from app.services.hiring.candidate_privacy_service import record_demographics

            stored = record_demographics(company_id, candidate_id, answers)
            if not stored:
                return step_result("demographics_recorded", ok=False,
                                   error="answers were given but not stored")
            return step_result("demographics_recorded", ok=True)
        except Exception as e:
            log.warning(f"intake: demographics step failed for {candidate_id}: {e}")
            return step_result("demographics_recorded", ok=False, error=str(e)[:200])

    # ── State ─────────────────────────────────────────────────────────────────

    def _save_state(self, candidate_id: str, results: dict) -> dict:
        """Merge step outcomes onto the candidate, keeping earlier ones.

        Re-read immediately before writing because the steps themselves rewrote the
        profile - blindly merging onto the copy this method started with would drop the
        résumé text that was just extracted.
        """
        cand = self._cands.get_by_id(candidate_id) or {}
        profile = dict(cand.get("profile") or {})
        state = dict(profile.get("intake") or {})
        state.update(results)
        state["complete"] = all(
            (state.get(name) or {}).get("ok") or (state.get(name) or {}).get("skipped")
            for name in STEPS)
        state["at"] = _now()
        profile["intake"] = state
        if not self._cands.patch(candidate_id, {"profile": profile}):
            # The steps themselves already ran; only the bookkeeping was lost. Say so
            # rather than reporting a clean intake nobody can verify.
            log.warning(f"intake state not written for {candidate_id}")
        return state

    def _sync_pool(self, cand: dict, parsed: dict) -> None:
        """Carry the parse onto the pool record so a search can filter on it."""
        if not cand.get("listing_id") or not parsed:
            return
        try:
            listing = self._listings.get_by_id(cand["listing_id"]) or {}
            pool_profile = dict(listing.get("profile") or {})
            pool_profile["parsed"] = parsed
            self._listings.patch(cand["listing_id"], {"profile": pool_profile})
        except Exception as e:
            log.info(f"pool profile not updated with parsed résumé: {e}")
