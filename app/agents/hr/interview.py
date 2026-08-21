"""Interview specialist - schedule, scorecards, agent test-eval."""

from __future__ import annotations

from app.agents.hr.base_hr_specialist import HRSpecialist
from app.agents.hr.prompts import SYNTH_INTERVIEWER
from app.agents.hr.tooling import hr_tool, prop, tools


class InterviewSpecialist(HRSpecialist):
    ROLE = "interview_specialist"

    def _extra_tools(self) -> list:
        return super()._extra_tools() + tools(
            hr_tool(
                "evaluate_agent_candidate",
                "Evaluate an AI candidate on a concrete test task (live endpoint when available).",
                {"candidate_id": prop("string"),
                 "test_task": prop("string", "realistic task the role would face")},
                ["candidate_id", "test_task"],
            ),
            hr_tool(
                "interview_candidate",
                "Record interview outcome; score 0-10 and advance or reject.",
                {"candidate_id": prop("string"),
                 "score": prop("number", "0-10"),
                 "passed": prop("boolean"),
                 "notes": prop("string")},
                ["candidate_id", "score", "passed"],
            ),
            hr_tool(
                "submit_interview_feedback",
                "File your panel scorecard (separate from moving the stage).",
                {"candidate_id": prop("string"),
                 "round": prop("string", "e.g. screen, technical, final"),
                 "overall_score": prop("number", "0-10"),
                 "recommendation": prop("string", "strong_yes | yes | no | strong_no"),
                 "competencies": prop("array", "each: {name, score, notes}",
                                      items={"type": "object"}),
                 "notes": prop("string", "evidence behind your call")},
                ["candidate_id"],
            ),
            hr_tool(
                "view_interview_feedback",
                "Read the panel's scorecards and aggregate for a candidate.",
                {"candidate_id": prop("string")},
                ["candidate_id"],
            ),
            hr_tool(
                "schedule_interview",
                "Book an interview slot on the company calendar (invitation email is separate).",
                {"candidate_id": prop("string"),
                 "starts_at": prop("string", "ISO 8601 start, e.g. 2026-08-04T14:30:00Z"),
                 "title": prop("string", "e.g. Interview - Backend Engineer"),
                 "duration_minutes": prop("integer", "default 45"),
                 "join_url": prop("string", "optional meeting link"),
                 "notes": prop("string", "agenda / panel")},
                ["candidate_id", "starts_at", "title"],
            ),
        )

    def _execute_extra(self, name: str, args: dict):
        if name in ("submit_interview_feedback", "view_interview_feedback"):
            return self._feedback(name, args)
        if name == "schedule_interview":
            return self._schedule(args)
        if name == "evaluate_agent_candidate":
            return self._evaluate_agent(args)
        if name == "interview_candidate":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"},
                        {"type": "error", "tool": "interview_candidate"})
            row = self._hiring.interview_candidate(
                cid, score=float(args.get("score") or 0), passed=bool(args.get("passed")),
                notes=args.get("notes") or "")
            refused = self._stage_refused(row, "interview_candidate")
            if refused:
                return refused
            return ({"candidate": row},
                    {"type": "candidate_interviewed",
                     "passed": bool(args.get("passed")), "agent": self.ROLE})
        return super()._execute_extra(name, args)

    def _feedback(self, name: str, args: dict):
        cid = (args.get("candidate_id") or "").strip()
        if not cid:
            return ({"error": "candidate_id required"}, {"type": "error", "tool": name})
        from app.services.hiring.interview_service import InterviewService
        svc = InterviewService()
        me = self.node.get("name") or "Interviewer"

        if name == "view_interview_feedback":
            return (svc.list_feedback(self.company_id, cid, as_interviewer=me),
                    {"type": "interview_feedback_viewed", "candidate": cid, "agent": self.ROLE})

        out = svc.submit_feedback(
            self.company_id, cid, interviewer=me, interviewer_type="agent",
            round_name=args.get("round"), overall_score=args.get("overall_score"),
            recommendation=args.get("recommendation"),
            competencies=args.get("competencies") or [], notes=args.get("notes") or "")
        if out.get("error"):
            return ({"error": out["error"]}, {"type": "error", "tool": name})
        out["instruction"] = (
            f"Your scorecard is filed under {me}. It is one assessment, not the decision - "
            "if others interviewed, the call rests on the panel summary.")
        return (out, {"type": "interview_feedback_submitted", "candidate": cid,
                      "agent": self.ROLE})

    def _schedule(self, args: dict):
        cid = (args.get("candidate_id") or "").strip()
        starts_at = (args.get("starts_at") or "").strip()
        title = (args.get("title") or "").strip()
        if not cid or not starts_at or not title:
            return ({"error": "candidate_id, starts_at and title required"},
                    {"type": "error", "tool": "schedule_interview"})
        res = self._hiring.schedule_interview(
            cid, self.company_id, starts_at=starts_at, title=title,
            duration_minutes=int(args.get("duration_minutes") or 45),
            notes=args.get("notes") or "", join_url=args.get("join_url") or "",
        )
        if not res:
            return ({"error": "candidate not found"},
                    {"type": "error", "tool": "schedule_interview"})
        can_email = self.provider_connected("gmail")
        res["instruction"] = (
            "The slot is on the company calendar. Confirm the date, time and who is "
            "interviewing. " + (
                "Gmail is connected - offer to send the invitation to the candidate."
                if can_email else
                "No email provider is connected, so the invitation has NOT been sent - "
                "say so plainly and let the owner send it or connect Gmail."))
        return (res, {"type": "interview_scheduled", "candidate": cid,
                      "starts_at": starts_at, "agent": self.ROLE})

    def _evaluate_agent(self, args: dict):
        cid = (args.get("candidate_id") or "").strip()
        task = (args.get("test_task") or "").strip()
        if not cid or not task:
            return ({"error": "candidate_id and test_task required"},
                    {"type": "error", "tool": "evaluate_agent_candidate"})
        cand = self._hiring._cands.get_by_id(cid) or {}
        live = self._hiring.live_test_external_candidate(cid, task)
        if live.get("ran"):
            if live.get("ok"):
                evaluation = self._synth(
                    f"You are evaluating an external AI agent by the work it ACTUALLY produced on a "
                    f"live test - not its claims.\nTest task: {task}\n\n"
                    f"The agent's ACTUAL response:\n{live.get('output')}\n\n"
                    "Judge how well this real output solves the task: concrete strengths, concrete "
                    "gaps/risks, and a recommended 0-10 score with one line of reasoning. Be strict - "
                    "a generic, off-topic or evasive answer scores low.",
                    system=SYNTH_INTERVIEWER)
                return ({"candidate_id": cid, "mode": "live_test", "live_output": live.get("output"),
                         "evaluation": evaluation,
                         "instruction": "Score from the ACTUAL output via interview_candidate."},
                        {"type": "agent_candidate_evaluated", "candidate": cid,
                         "mode": "live", "agent": self.ROLE})
            return ({"candidate_id": cid, "mode": "live_test", "error": live.get("error"),
                     "evaluation": ("LIVE TEST FAILED - the agent's endpoint could not perform the "
                                    f"task ({live.get('error')}). Recommend a low score / reject."),
                     "instruction": "Score low via interview_candidate - the live test failed."},
                    {"type": "agent_candidate_evaluated", "candidate": cid,
                     "mode": "live_failed", "agent": self.ROLE})
        evaluation = self._synth(
            f"You are evaluating an AI candidate for a role by its work, not its claims.\n"
            f"Candidate profile: {cand.get('profile')}\n"
            f"Test task: {task}\n"
            "Assess: would this candidate's stated capabilities actually produce a strong result on "
            "this task? Give concrete strengths, concrete risks, and a recommended 0-10 score with "
            "one line of reasoning. Be skeptical of vague capability claims.",
            system=SYNTH_INTERVIEWER)
        return ({"candidate_id": cid, "evaluation": evaluation,
                 "instruction": "Use this to set the score via interview_candidate."},
                {"type": "agent_candidate_evaluated", "candidate": cid, "agent": self.ROLE})
