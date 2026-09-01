"""What the hiring pipeline can move on its own, and where it has to stop.

Every other stage in this product has something working on its behalf - the campaign
guardian, the workflow watchdog, the sales event worker. Hiring had nothing. A
requisition only ever advanced because a person opened the chat and asked it to, so a
candidate sat at `sourced` until somebody remembered them.

The careers page made that worse rather than better. Before it, the only candidates in
the pipeline were ones a recruiter had just typed in, so nothing waited long. Now real
people apply on their own and land at `sourced` with nobody scheduled to look.

This moves what is waiting on OUR judgement, and nothing else:

  sourced                  we hold the resume and we hold the role spec. Judging one
                           against the other IS the screen, so it happens here.
  screened, agent+endpoint we hold the endpoint. The test is a real call and a real
                           answer, so it runs here.
  screened, anyone else    a person has to meet a person, or somebody has to decide to
                           build the thing. Neither is data we hold.
  interviewed onwards      an offer is a commitment with a number on it. It already has
                           an approval gate, and a tick must not walk through one.

The line is not "what could be automated" but "what is waiting on something we already
have". Past that line every stage is waiting on a human, and a tick that moves it is
manufacturing a decision nobody made.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from app.agents.base import GROQ_TEMPERATURE_CHAT, llm
from app.core.logger import get_logger
from app.repositories.candidate_repository import CandidateRepository
from app.repositories.requisition_repository import RequisitionRepository
from app.services.hiring.hiring_service import HiringService

log = get_logger(__name__)

#: LLM calls this may spend on one company in one tick. An import of 500 candidates must
#: not become 500 calls in a single pass; the remainder is not lost, it is simply read on
#: the next tick, and the oldest-first ordering means the longest wait is served first.
MAX_PER_TICK = 25

#: How many times one candidate may fail to be judged before the tick stops trying and
#: leaves them visible for a human. Retrying a profile the model cannot parse, every
#: thirty minutes, forever, is a bill with no outcome attached.
MAX_ATTEMPTS = 3

#: Requisitions worth working. `draft` has not opened yet and `filled`/`closed`/
#: `cancelled` are finished - screening into any of them produces a decision about a job
#: that is not being hired for.
WORKABLE = ("open", "sourcing", "screening", "interviewing", "offer")

#: The only stages this service ever acts on, so they are also the only ones worth
#: waking a company up for. Kept next to WORKABLE because the two must stay in step: a
#: stage this list forgets is a candidate the tick silently never reaches.
WAITING_STAGES = ("sourced", "screened")


class HiringTick:
    """Runs from the heartbeat. Safe to run again: stage is the idempotency key."""

    def __init__(self) -> None:
        self._hiring = HiringService()
        self._cands = CandidateRepository()
        self._reqs = RequisitionRepository()

    # ── Entry points ─────────────────────────────────────────────────────────

    def run_for_all_companies(self) -> dict:
        """Only the companies that actually have somebody waiting.

        Asking the candidates who is waiting, rather than asking each company in turn
        whether anyone is, makes a tick with nothing to do cost exactly one query. That
        matters here more than it looks: a single round trip to this database measures
        around a second, so the old shape spent the better part of ten seconds, every
        thirty minutes, to discover there was nothing to do.
        """
        totals = {"screened": 0, "advanced": 0, "held": 0, "waiting_on_a_person": 0,
                  "tested": 0, "skipped": 0, "failed": 0}
        for cid in self._cands.companies_with_waiting(WAITING_STAGES):
            try:
                result = self.run_for_company(cid)
            except Exception as e:          # one company must not stop the rest
                log.warning(f"hiring tick failed for company {cid}: {e}")
                continue
            for key in totals:
                totals[key] += result.get(key, 0)
        return totals

    def run_for_company(self, company_id: str, budget: int = MAX_PER_TICK) -> dict:
        counts = {"screened": 0, "advanced": 0, "held": 0, "waiting_on_a_person": 0,
                  "tested": 0, "skipped": 0, "failed": 0, "intake_repaired": 0}

        # Applications whose later steps never finished are picked up first: a candidate
        # with no parsed résumé is about to be screened on less than they sent, and the
        # repair is cheap next to the screen that follows it.
        try:
            from app.services.hiring.intake import ApplicationIntake

            repair = ApplicationIntake().repair_company(company_id, limit=10)
            counts["intake_repaired"] = repair.get("repaired", 0)
        except Exception as e:
            log.warning(f"intake repair pass failed: {e}")

        reqs = self._workable_reqs(company_id)
        if not reqs:
            return counts

        budget = self._screen_waiting(company_id, reqs, budget, counts)
        if budget > 0:
            self._test_waiting_agents(company_id, reqs, budget, counts)
        counts["chased"] = self._chase_overdue_steps(company_id, reqs)
        return counts

    # ── steps that have run past their own deadline ──────────────────────────

    def _chase_overdue_steps(self, company_id: str, reqs: dict) -> int:
        """Raise a task for every candidate sitting past the step's own `sla_days`.

        The company wrote that number down. Until something read it, it was a field in a
        form nobody was held to - which is worse than never asking, because it looks like
        a commitment. This is the thing that reads it.

        Chased once per breach, not once per tick: a reminder that arrives every five
        minutes is one that gets muted, and then the genuinely stalled candidate is behind
        a filter with all the others.
        """
        from app.services.hiring.process import HiringProcessService
        from app.services.workflow.task_service import TaskService

        chased = 0
        for req in reqs.values():
            if not HiringProcessService.steps_of(req):
                continue
            for cand in self._cands.list_for_requisition(req["id"]):
                if cand.get("stage") in ("rejected", "withdrawn", "hired", "deployed",
                                         "onboarded"):
                    continue
                overdue = HiringProcessService.overdue_by(cand, req)
                if not overdue:
                    continue
                step = overdue["step"]
                marker = f"{step.get('key')}:{overdue['days_at_step']}"
                sc = cand.get("scorecard") if isinstance(cand.get("scorecard"), dict) else {}
                if (sc.get("sla_chased") or {}).get(step.get("key")) == marker:
                    continue
                try:
                    TaskService().create_task(company_id, {
                        "title": f"Overdue: {cand.get('name')} — {step.get('name')}",
                        "description": (
                            f"{cand.get('name')} has been at '{step.get('name')}' for "
                            f"{overdue['days_at_step']} days; this step is meant to take "
                            f"{overdue['sla_days']}. Role: {req.get('title')}. "
                            "Move them on, or put them on hold so the clock stops."),
                        "status": "pending",
                        "department_id": req.get("hr_department_id"),
                        "source": "hiring_sla",
                    })
                    chased += 1
                    updated = dict(sc)
                    updated["sla_chased"] = {**(sc.get("sla_chased") or {}),
                                             step.get("key"): marker}
                    self._cands.patch(cand["id"], {"scorecard": updated})
                except Exception as e:
                    log.warning(f"sla chase failed for {cand.get('id')}: {e}")
        return chased

    # ── sourced → screened ───────────────────────────────────────────────────

    def _screen_waiting(self, company_id: str, reqs: dict,
                        budget: int, counts: dict) -> int:
        for cand in self._cands.waiting_at(company_id, "sourced", limit=budget * 2):
            if budget <= 0:
                break
            req = reqs.get(cand.get("requisition_id"))
            if not req:
                counts["skipped"] += 1
                continue

            if self._already_screened(cand):
                # Held for a person: the screen is done and the stage deliberately did not
                # move. Without this they sit at `sourced` and get re-screened every thirty
                # minutes forever - the same verdict, billed again each time. Counted
                # instead, because somebody waiting on a person is the thing this service
                # most needs to make visible.
                counts["waiting_on_a_person"] += 1
                continue

            evidence = self._evidence(cand)
            if not evidence:
                # A PDF that stored but yielded no text (scan / image-only) used to either
                # sit forever or get an invented AI 2/10. If the role has must-haves, that
                # is an ATS fail - nothing to match. Otherwise flag for a human, no LLM.
                handled = self._no_readable_resume(cand, req, counts)
                if not handled:
                    counts["skipped"] += 1
                continue
            if self._attempts(cand) >= MAX_ATTEMPTS:
                counts["skipped"] += 1
                continue

            budget -= 1

            # Hard ATS gate first: must-haves come from THIS role's role_spec only.
            # No static domain checklist. Empty must → skip gate and go to AI.
            # Pass rule from company guardrails (ats_strict / ats_minimum_must_match)
            # or role_spec.ats_policy override.
            from app.services.hiring.ats_skills_screen import (
                ats_reject_notes, ats_scorecard_payload, ats_verdict,
                ensure_screening_skills_on_req, format_ats_evidence,
            )
            try:
                ensure_screening_skills_on_req(req, persist=True)
            except Exception as e:
                log.warning(f"ensure screening_skills failed: {e}")
            guardrails = None
            try:
                from app.services.company.guardrail_service import GuardrailService
                guardrails = GuardrailService().get_guardrails(company_id)
            except Exception as e:
                log.warning(f"ATS guardrails load failed: {e}")
            ats = ats_verdict(
                evidence, req.get("role_spec"),
                role_title=req.get("title") or "",
                company_guardrails=guardrails,
            )
            if not ats.get("skipped") and not ats.get("passed"):
                fresh = self._cands.get_by_id(cand["id"])
                if not fresh or fresh.get("stage") != "sourced":
                    counts["skipped"] += 1
                    continue
                # The must-have checklist is a hard gate, and it ends an application on
                # its own - for a person as well as an agent. That is a deliberate
                # product decision: a role's required skills are the bar, and a candidate
                # who does not clear it is not passed to a model for a second opinion.
                #
                # It is also the ONE automatic path that can reject a human, which is why
                # the careers-page notice discloses it by name. The AI screen below never
                # does; it holds a person for a recruiter. If that difference is ever
                # collapsed, `ai_notice_service` has to be rewritten in the same commit -
                # it is a statement to applicants about how they are treated.
                self._hiring.screen_candidate(
                    cand["id"], score=0, passed=False,
                    notes=ats_reject_notes(ats), by="ats",
                    ats=ats_scorecard_payload(ats))
                counts["screened"] += 1
                counts["skipped"] += 1
                continue

            if not ats.get("skipped"):
                extra = format_ats_evidence(ats)
                if extra:
                    evidence = f"{evidence}\n\n{extra}"
                # Record pass checklist even if AI later holds them.
                self._stamp_ats(cand, ats_scorecard_payload(ats))

            verdict = self._judge(req, cand, evidence)
            if not verdict:
                self._record_attempt(cand, "the screen could not be read back as a verdict")
                counts["failed"] += 1
                continue

            fresh = self._cands.get_by_id(cand["id"])
            if not fresh or fresh.get("stage") != "sourced":
                # Judging takes seconds, and in those seconds a recruiter may have moved
                # them. Their decision is the real one; ours is thrown away.
                counts["skipped"] += 1
                continue

            score, passed, reasons = verdict
            # A score read off a document that may not be this person's cannot be allowed
            # to move them forward on its own. The screen is still recorded - the reading
            # is useful either way - but the stage does not change until someone has
            # opened the file. Advancing here is the more expensive mistake: it puts a
            # stranger's career into an interview under the applicant's name.
            identity = self._identity_flag(cand)
            if identity:
                self._hold(cand, score, f"{identity} {reasons}",
                           ats=None if ats.get("skipped") else ats_scorecard_payload(ats))
                counts["screened"] += 1
                counts["held"] += 1
                continue

            if passed or cand.get("kind") != "human":
                self._hiring.screen_candidate(cand["id"], score=score, passed=passed,
                                              notes=self._signed(reasons), by="tick",
                                              ats=None if ats.get("skipped")
                                              else ats_scorecard_payload(ats))
                counts["screened"] += 1
                counts["advanced" if passed else "skipped"] += 1
                continue

            # A machine may end an agent's candidacy - an agent is a product and a weak
            # capability match is a fact about it. A person's it may not. The screen and
            # its reasoning are written so nobody re-reads the resume, but the rejection
            # itself waits for a human: a rejection no person ever saw is the one outcome
            # a public careers page must not hand to a scheduled job.
            self._hold(cand, score, reasons,
                       ats=None if ats.get("skipped") else ats_scorecard_payload(ats))
            counts["screened"] += 1
            counts["held"] += 1
        return budget

    def _no_readable_resume(self, cand: dict, req: dict, counts: dict) -> bool:
        """Handle sourced candidates with a file but no extractable text (or empty profile).

        Returns True when this candidate was acted on (reject or hold).
        """
        profile = cand.get("profile") if isinstance(cand.get("profile"), dict) else {}
        has_file = bool(isinstance(profile.get("resume_file"), dict)
                        and profile["resume_file"].get("name"))
        if not has_file and not (profile.get("cover_note") or "").strip():
            return False

        from app.services.hiring.ats_skills_screen import (
            ats_scorecard_payload, ensure_screening_skills_on_req, normalize_skills,
        )
        try:
            ensure_screening_skills_on_req(req, persist=True)
        except Exception as e:
            log.warning(f"ensure screening_skills (empty resume) failed: {e}")

        skills = normalize_skills(req.get("role_spec"))
        note = (
            "[ATS] résumé file had no readable text (scanned/image PDF or empty extract), "
            "so must-have skills could not be matched."
        )
        if skills.get("must"):
            # Role requires skills and we cannot read the file → hard fail.
            missed = [s["label"] for s in skills["must"]]
            ats = {
                "skipped": False,
                "passed": False,
                "matched_must": [],
                "missed_must": missed,
                "matched_nice": [],
                "missed_nice": [s["label"] for s in skills.get("nice") or []],
                "adjacent_must": {},
                "must_match_pct": 0.0,
                "must_total": len(missed),
                "must_matched_count": 0,
                "policy": {"strict": True, "minimum_must_match": 100},
                "explanation": {
                    "matched": [],
                    "missing": [{"skill": s} for s in missed],
                    "adjacent": [],
                    "nice_matched": [],
                    "nice_missing": [],
                    "summary": (
                        "Matched:\n(none)\n\nMissing:\n"
                        + "\n".join(f"✗ {s}" for s in missed)
                        + "\n\nMust-have match: 0% · unreadable résumé · FAIL"
                    ),
                },
            }
            self._hiring.screen_candidate(
                cand["id"], score=0, passed=False, notes=note, by="ats",
                ats=ats_scorecard_payload(ats))
            counts["screened"] += 1
            counts["skipped"] += 1
            return True

        # No checklist on the role: do not invent an AI score from an empty file.
        self._hold(cand, 0, note + " Ask them to re-upload a text PDF, or screen by hand.")
        counts["screened"] += 1
        counts["held"] += 1
        return True

    @staticmethod
    def _identity_flag(cand: dict) -> str:
        """The one-line warning to lead a held screen with, or "" when the résumé checks out."""
        profile = cand.get("profile") if isinstance(cand.get("profile"), dict) else {}
        check = profile.get("identity_check") if isinstance(profile.get("identity_check"), dict) else {}
        if not check.get("needs_human"):
            return ""
        return f"[{check.get('headline') or 'résumé identity unverified'}]"

    def _stamp_ats(self, cand: dict, ats: dict) -> None:
        scorecard = dict(cand.get("scorecard") or {})
        scorecard["ats"] = ats
        self._cands.patch(cand["id"], {"scorecard": scorecard})
        cand["scorecard"] = scorecard

    def _hold(self, cand: dict, score: float, reasons: str, *, ats: dict | None = None) -> None:
        """Record a failing screen for a human without rejecting them."""
        scorecard = dict(cand.get("scorecard") or {})
        scorecard["screen"] = {"score": score, "notes": self._signed(reasons),
                               "at": _now(), "by": "tick", "awaiting_human": True}
        if ats:
            scorecard["ats"] = ats
        self._cands.patch(cand["id"], {"screen_score": score, "scorecard": scorecard})

    # ── screened → interviewed, for agents we can actually test ──────────────

    def _test_waiting_agents(self, company_id: str, reqs: dict,
                             budget: int, counts: dict) -> None:
        for cand in self._cands.waiting_at(company_id, "screened", limit=budget * 2):
            if budget <= 0:
                break
            req = reqs.get(cand.get("requisition_id"))
            if not req or cand.get("kind") != "external_agent":
                continue
            if self._attempts(cand) >= MAX_ATTEMPTS:
                continue

            budget -= 1
            task = self._test_task(req)
            if not task:
                self._record_attempt(cand, "no test task could be written from the role spec")
                counts["failed"] += 1
                continue

            live = self._hiring.live_test_external_candidate(cand["id"], task)
            if not live.get("ran"):
                # No endpoint to call means no evidence, and evidence is the entire reason
                # this stage exists for an agent. Left for a human rather than guessed.
                counts["skipped"] += 1
                continue
            counts["tested"] += 1

            if not live.get("ok"):
                # The failure IS the evidence: an agent that cannot run a task of its own
                # role now will not run one after it is paid for.
                self._hiring.interview_candidate(
                    cand["id"], score=0, passed=False,
                    notes=self._signed(f"live test failed - {live.get('error')}"),
                    evidence={"test_task": task, "error": live.get("error")})
                continue

            verdict = self._judge(req, cand, f"TEST TASK:\n{task}\n\n"
                                             f"WHAT IT ACTUALLY PRODUCED:\n{live.get('output')}",
                                  what="the work this agent actually produced")
            if not verdict:
                self._record_attempt(cand, "the live test could not be read back as a verdict")
                counts["failed"] += 1
                continue

            fresh = self._cands.get_by_id(cand["id"])
            if not fresh or fresh.get("stage") != "screened":
                counts["skipped"] += 1
                continue

            score, passed, reasons = verdict
            self._hiring.interview_candidate(
                cand["id"], score=score, passed=passed, notes=self._signed(reasons),
                evidence={"test_task": task, "output": (live.get("output") or "")[:4000]})
            counts["advanced" if passed else "skipped"] += 1

    # ── Judgement ────────────────────────────────────────────────────────────

    def _judge(self, req: dict, cand: dict, evidence: str,
               what: str = "this candidate") -> tuple[float, bool, str] | None:
        """Score evidence against the role spec. None means no verdict was readable."""
        spec = req.get("role_spec") or {}
        raw = self._ask(
            "You are screening for a real hire and your score decides whether a real "
            "person is read again or dropped.\n\n"
            f"ROLE: {req.get('title')}\n"
            f"ROLE SPEC: {json.dumps(spec)[:3000]}\n"
            f"HIRE TYPE: {req.get('hire_type')}\n\n"
            f"EVIDENCE about {what}:\n{evidence[:6000]}\n\n"
            "Judge ONLY what the evidence shows against what the role asks for. Something "
            "the evidence does not mention is unknown, not absent - say it is unstated "
            "rather than scoring them down for it, and never assume a fact that would "
            "make the decision easier. Weigh substance over keywords.\n\n"
            'Return JSON: {"score": 0-10, "pass": true|false, '
            '"reasons": "two or three sentences a hiring manager could act on"}')
        if not raw:
            return None
        try:
            data = json.loads(re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip())
            score = float(data["score"])
            reasons = str(data.get("reasons") or "").strip()
        except Exception:
            return None
        if not 0 <= score <= 10 or not reasons:
            # A score outside the scale, or one with no reasoning behind it, is a parse
            # that happened to succeed rather than a judgement. Treated as no verdict.
            return None
        return score, bool(data.get("pass")), reasons

    def _test_task(self, req: dict) -> str:
        return self._ask(
            "Write ONE realistic task this role would face in its first week - the kind "
            "of thing you could hand to a candidate and judge from the answer. Concrete "
            "and self-contained, no preamble, no explanation.\n\n"
            f"ROLE: {req.get('title')}\n"
            f"ROLE SPEC: {json.dumps(req.get('role_spec') or {})[:2000]}",
            system="You write sharp, concrete evaluation tasks.")[:1200]

    def _ask(self, instruction: str,
             system: str = "You are a rigorous recruiter who trusts evidence over claims.") -> str:
        try:
            resp = llm([{"role": "system", "content": system},
                        {"role": "user", "content": instruction}],
                       None, GROQ_TEMPERATURE_CHAT, max_tokens=900)
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"hiring tick: model call failed: {e}")
            return ""

    # ── Small shared pieces ──────────────────────────────────────────────────

    def _workable_reqs(self, company_id: str) -> dict:
        rows = self._reqs.list_for_company(company_id, limit=200) or []
        return {r["id"]: r for r in rows if r.get("status") in WORKABLE}

    @staticmethod
    def _evidence(cand: dict) -> str:
        """What the tick is allowed to judge on.

        Must include something to read about the person (resume / cover / links /
        capabilities). Contact fields alone used to pass the length check via
        resume_file metadata and produced fake 2/10 scores with notes like
        "no resume content" - a screen that should never have run.
        """
        profile = cand.get("profile") or {}
        if not isinstance(profile, dict):
            return str(profile) if len(str(profile).strip()) >= 40 else ""

        parts: list[str] = []
        resume = (profile.get("resume_text") or profile.get("resume") or "").strip()
        if resume:
            parts.append(f"RESUME TEXT:\n{resume[:8000]}")
        cover = (profile.get("cover_note") or "").strip()
        if cover:
            parts.append(f"COVER NOTE:\n{cover[:3000]}")
        caps = (profile.get("capabilities") or "").strip()
        if caps:
            parts.append(f"CAPABILITIES:\n{caps[:4000]}")
        links = [str(u).strip() for u in (profile.get("links") or []) if str(u or "").strip()]
        if links:
            parts.append("LINKS:\n" + "\n".join(links[:5]))

        # No substance → do not ask the model. Email/location alone is not a screen.
        if not parts:
            return ""

        bits = []
        for key in ("email", "phone", "location"):
            if profile.get(key):
                bits.append(f"{key}: {profile[key]}")
        if bits:
            parts.append("CONTACT:\n" + "\n".join(bits))
        # Stated separately from the résumé because it is the applicant's own answer, not
        # something inferred from dates - and because a role with a seniority bar should be
        # judged against a claim that can be checked rather than one nobody made.
        if profile.get("experience_years") is not None:
            parts.append(f"STATED EXPERIENCE:\n{profile['experience_years']} years "
                         f"(self-reported on the application form)")
        text = "\n\n".join(parts).strip()
        return text if len(text) >= 40 else ""

    @staticmethod
    def _already_screened(cand: dict) -> bool:
        """A screen was recorded and the stage was left where it was - on purpose."""
        return bool((cand.get("scorecard") or {}).get("screen"))

    @staticmethod
    def _attempts(cand: dict) -> int:
        auto = (cand.get("scorecard") or {}).get("auto") or {}
        return int(auto.get("attempts") or 0)

    def _record_attempt(self, cand: dict, error: str) -> None:
        scorecard = dict(cand.get("scorecard") or {})
        auto = dict(scorecard.get("auto") or {})
        auto["attempts"] = int(auto.get("attempts") or 0) + 1
        auto["last_error"] = error
        auto["at"] = _now()
        if auto["attempts"] >= MAX_ATTEMPTS:
            # Said on the record rather than left as a candidate who is simply never
            # looked at - the failure mode this whole service exists to remove.
            auto["needs_human"] = "automatic screening gave up; read this one by hand"
        scorecard["auto"] = auto
        self._cands.patch(cand["id"], {"scorecard": scorecard})

    @staticmethod
    def _signed(reasons: str) -> str:
        """Every note this writes says a machine wrote it.

        A scorecard is read later by someone deciding whether to trust it, and 'screened
        automatically' is the difference between a second opinion and a first one.
        """
        return f"[screened automatically] {reasons}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
