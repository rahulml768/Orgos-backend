"""Assessment and the offer: everything between "worth talking to" and "we want them".

The offer lives here rather than with deployment on purpose. Making an offer is the last
act of assessment - it is the decision that came out of the interview - while deploying is
what happens after a human has approved that decision. Putting them in one module would
put the approval gate in the middle of a single class's flow, which is exactly where it
gets forgotten.

A live test is an interview too. An external agent's claims are worth nothing next to a
task it actually ran, so `live_test_external_candidate` is the same stage by a different
means, and its output is recorded as interview evidence.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.services.workflow.approval_service import ApprovalService
from app.services.hiring.common import HiringModule, merge_scorecard, now_iso

log = get_logger(__name__)


class InterviewService(HiringModule):
    """Interviews, live tests, scheduling, and the offer that follows them."""

    def _refuse(self, cand: dict, target: str) -> dict | None:
        from app.services.hiring.candidates import CandidateService
        return CandidateService(**self._repos())._refuse(cand, target)

    def _tell_candidate(self, row: dict | None) -> None:
        from app.services.hiring.candidates import CandidateService
        CandidateService(**self._repos())._tell_candidate(row)

    # ── Interview ─────────────────────────────────────────────────────────────

    def interview_candidate(self, candidate_id: str, *, score: float, passed: bool,
                            notes: str = "", evidence: dict | None = None,
                            step_key: str = "") -> dict | None:
        """One round, recorded against the step of the process it was.

        `step_key` is what makes three rounds three rounds. Without it every interview
        overwrote the same `scorecard["interview"]`, so a company running a take-home, a
        panel and a founder call ended up with one score and no memory of the first two -
        and the panel had no way to see what the take-home already established.

        The candidate stays on `interviewed` while assessment steps remain; the returned
        `next_step` is how the caller knows whether to schedule another round or move to a
        decision, instead of guessing from a stage that cannot express "round 2 of 3".
        """
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        refused = self._refuse(cand, "interviewed" if passed else "rejected")
        if refused:
            return refused

        from app.services.hiring.process import HiringProcessService

        proc = HiringProcessService(**self._repos())
        req = self._reqs.get_by_id(cand["requisition_id"]) or {}
        step = None
        if HiringProcessService.steps_of(req):
            if step_key:
                _, step = HiringProcessService.find_step(req, step_key)
            step = step or HiringProcessService.current_step(cand, req)

        scorecard = dict(cand.get("scorecard") or {})
        record = {"score": score, "notes": notes, "evidence": evidence or {},
                  "at": now_iso()}
        if step:
            record["step"] = step.get("key")
            record["step_name"] = step.get("name")
            rounds = dict(scorecard.get("interviews") or {})
            rounds[step["key"]] = record
            scorecard["interviews"] = rounds
        # Kept alongside the per-round record: everything that reads a candidate's
        # interview - the board, reporting, the screening-accuracy review - reads this key,
        # and it means "the latest round" exactly as it always did.
        scorecard["interview"] = record
        patch = {"interview_score": score, "scorecard": scorecard,
                 "stage": "interviewed" if passed else "rejected"}
        if not passed:
            patch["reject_reason"] = notes or "did not clear the interview bar"
        row = self._cands.patch(candidate_id, patch)
        if passed:
            self._reqs.set_status(cand["requisition_id"], "interviewing")
        self._tell_candidate(row)

        if row and step:
            if not passed:
                # The candidate has already been moved to rejected and already been told.
                # Advancing them here would send a second notice for one decision.
                proc.record_step_result(candidate_id, step, outcome="failed", notes=notes,
                                        evidence=evidence)
                return row
            result = proc.complete_step(candidate_id, step_key=step["key"], outcome="passed",
                                        notes=notes, evidence=evidence)
            row = result.get("candidate") or row
            nxt = result.get("next")
            if isinstance(row, dict):
                row = {**row, "next_step": nxt,
                       "assessment_remaining": bool(nxt and nxt.get("stage") == "interviewed")}
        return row

    def schedule_interview(self, candidate_id: str, company_id: str, *, starts_at: str,
                           title: str, duration_minutes: int = 45, notes: str = "",
                           join_url: str = "", step_key: str = "") -> dict | None:
        """Put a real interview on the company calendar and record it on the candidate.

        The pipeline could score and advance an interview but never arrange one, so the only
        stage that needs a time and a room was the one step nobody could take without leaving
        the product. The calendar item is written here so the slot exists even when no email
        provider is connected; sending the invitation is a separate, connected-app action."""
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        from app.services.scheduling.calendar_service import CalendarService
        from app.services.hiring.process import HiringProcessService

        # Which round this is. A booking that does not say leaves the panel guessing, and
        # the process card already recorded what this round is for and how long it runs.
        req = self._reqs.get_by_id(cand["requisition_id"]) or {}
        step = None
        if HiringProcessService.steps_of(req):
            if step_key:
                _, step = HiringProcessService.find_step(req, step_key)
            step = step or HiringProcessService.current_step(cand, req)
        if step:
            planned = (step.get("interview") or {}).get("duration_minutes")
            if planned and not duration_minutes:
                duration_minutes = planned

        # A real Google event, when the workspace has connected one: the invitation goes to
        # the candidate and the panel from Google itself, and the Meet link is minted with
        # the event rather than pasted in afterwards by whoever remembers.
        google = self._google_event(company_id, cand, title, starts_at, duration_minutes,
                                    step, notes)
        if google.get("hangoutLink") and not join_url:
            join_url = google["hangoutLink"]

        item = None
        try:
            item = CalendarService().create_item(company_id, {
                "title": title,
                "content_type": "event",
                "scheduled_for": starts_at,
                "status": "scheduled",
                "notes": notes,
                "metadata": {"kind": "interview", "candidate_id": candidate_id,
                             "requisition_id": cand.get("requisition_id"),
                             "duration_minutes": duration_minutes, "join_url": join_url,
                             "step": (step or {}).get("key"),
                             "step_name": (step or {}).get("name")},
                # Written on the row so the next sync knows this meeting already exists
                # over there. Without it the push would create a second one.
                "external_source": None,
                "external_id": google.get("id"),
                "external_link": google.get("htmlLink"),
                "external_hangout_link": google.get("hangoutLink"),
            })
        except Exception as e:
            log.warning(f"interview calendar item failed for {candidate_id}: {e}")

        booking = {"at": now_iso(), "starts_at": starts_at, "title": title,
                   "duration_minutes": duration_minutes, "join_url": join_url,
                   "calendar_item_id": (item or {}).get("id"), "notes": notes,
                   "step": (step or {}).get("key"), "step_name": (step or {}).get("name"),
                   "focus": ((step or {}).get("interview") or {}).get("focus"),
                   "panel": ((step or {}).get("interview") or {}).get("panel"),
                   "google_event_id": google.get("id"),
                   "google_link": google.get("htmlLink")}
        row = self._cands.patch(candidate_id,
                                {"scorecard": merge_scorecard(cand, "interview_booking", booking)})
        return {"candidate": row, "booking": booking, "on_calendar": bool(item),
                "step": step,
                # Said plainly either way. "Invitation sent" when nothing was sent is the
                # failure that only surfaces when nobody joins the call.
                "invited_via_google": bool(google.get("id")),
                "meet_link": google.get("hangoutLink") or join_url or None,
                "google_error": google.get("error")}

    def _google_event(self, company_id: str, cand: dict, title: str, starts_at: str,
                      duration_minutes: int, step: dict | None, notes: str) -> dict:
        """Put the interview in the company's real calendar, if one is connected.

        Best-effort by design: a workspace with no Google connection still gets a booked
        slot in here, and a Google API having a bad afternoon must not lose an interview
        time somebody already agreed. What it must never do is silently look successful -
        the error travels back with the result.
        """
        import asyncio

        from app.services.scheduling.google_calendar_oauth_service import GoogleCalendarOAuthService
        from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService

        if not GoogleCalendarOAuthService().connected(company_id):
            return {}
        interview = (step or {}).get("interview") or {}
        attendees = [e for e in [(cand.get("profile") or {}).get("email")] if e]
        attendees += [p for p in (interview.get("panel") or []) if "@" in str(p)]
        description = "\n\n".join(p for p in [
            notes,
            f"What this round is for: {interview['focus']}" if interview.get("focus") else "",
        ] if p)

        coro = GoogleCalendarSyncService().create_meeting(
            company_id, title=title, starts_at=starts_at,
            duration_minutes=duration_minutes, description=description,
            attendees=attendees, video=True)
        try:
            try:
                return asyncio.run(coro)
            except RuntimeError:
                import concurrent.futures

                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    return pool.submit(asyncio.run, coro).result()
        except Exception as e:
            log.warning(f"google interview event failed for {cand.get('id')}: {e}")
            return {"error": str(e)[:200]}

    def live_test_external_candidate(self, candidate_id: str, task: str) -> dict:
        """Run a test task against an external candidate's LIVE endpoint (the one on its
        marketplace listing) so the interview judges ACTUAL output, not just claims.
        Returns {ran, ok, output|error, vendor}. ran=False when the candidate isn't an
        external agent with an endpoint - the caller then falls back to a profile review."""
        cand = self._cands.get_by_id(candidate_id)
        if not cand or cand.get("kind") != "external_agent":
            return {"ran": False}
        listing = self._listings.get_by_id(cand["listing_id"]) if cand.get("listing_id") else None
        endpoint = (listing or {}).get("endpoint") or {}
        if not ((endpoint.get("url") or "").strip()):
            return {"ran": False}
        from app.services.integrations.marketplace_service import probe_agent_endpoint
        ok, result = probe_agent_endpoint(endpoint, name=cand.get("name") or "candidate",
                                          role="external_agent", task=task)
        return {"ran": True, "ok": ok, ("output" if ok else "error"): result,
                "vendor": (listing or {}).get("vendor")}

    # ── Offer ─────────────────────────────────────────────────────────────────

    def make_offer(self, candidate_id: str, *, terms: dict | None = None,
                   created_by: str | None = None) -> dict | None:
        """Record an offer and raise the human hire-approval gate. terms may be
        empty - comp is never fabricated; a blank number is flagged, not guessed."""
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        # The one that actually cost something: an offer to somebody nobody interviewed.
        refused = self._refuse(cand, "offer")
        if refused:
            return refused
        req = self._reqs.get_by_id(cand["requisition_id"]) or {}
        # Steps of the company's own process that were never recorded for this person.
        # Not a refusal - skipping a reference check for one candidate is a decision, and
        # a hard stop would only teach people to stop recording steps. It goes to the
        # person signing off, which is what a signature is for.
        from app.services.hiring.process import HiringProcessService

        skipped = HiringProcessService.skipped_required_steps(cand, req)
        # Timestamped like every other stage, so time-to-offer is a measurement rather
        # than something analytics has to infer from the row's last-modified date.
        row = self._cands.patch(candidate_id, {
            "stage": "offer", "offer_terms": terms or {},
            "scorecard": merge_scorecard(cand, "offer", {"at": now_iso(), "terms": terms or {}}),
        })
        self._reqs.set_status(cand["requisition_id"], "offer")
        # Human gate: the owner signs off before anyone is actually hired/deployed.
        try:
            approval = ApprovalService().request_approval(
                company_id=cand["company_id"],
                title=f"Approve hire: {cand.get('name')} for '{req.get('title')}'",
                type="workflow_gate",
                payload={"candidate_id": candidate_id, "requisition_id": cand["requisition_id"],
                         "kind": cand.get("kind"), "terms": terms or {},
                         "skipped_steps": skipped,
                         "note": "Comp/price shown as provided; blank means it still needs your input."
                                 + (f" Steps of your process not recorded for this candidate: "
                                    f"{', '.join(skipped)}." if skipped else "")},
                department_id=req.get("hr_department_id"),
                risk_level="high",
                created_by=created_by or "Devin",
            )
            if approval:
                self._reqs.attach_approval(cand["requisition_id"], approval.get("id"))
        except Exception as e:
            log.warning(f"hire approval gate failed: {e}")
        return row

    def mark_hired(self, candidate_id: str) -> dict | None:
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return None
        refused = self._refuse(cand, "hired")
        if refused:
            return refused
        row = self._cands.patch(candidate_id, {"stage": "hired"})
        if cand.get("listing_id"):
            self._listings.set_status(cand["listing_id"], "hired")
        return row
