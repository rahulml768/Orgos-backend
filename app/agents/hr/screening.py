"""Screening specialist - score and advance/reject."""

from __future__ import annotations

from app.agents.hr.base_hr_specialist import HRSpecialist
from app.agents.hr.tooling import hr_tool, prop, tools


class ScreeningSpecialist(HRSpecialist):
    ROLE = "screening_specialist"

    def _extra_tools(self) -> list:
        return super()._extra_tools() + tools(
            hr_tool(
                "screen_candidate",
                "Score a candidate 0-10 against the role spec; advance or reject.",
                {"candidate_id": prop("string"),
                 "score": prop("number", "0-10"),
                 "passed": prop("boolean"),
                 "notes": prop("string", "why they are in or out")},
                ["candidate_id", "score", "passed"],
            ),
        )

    def _execute_extra(self, name: str, args: dict):
        if name == "screen_candidate":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"},
                        {"type": "error", "tool": "screen_candidate"})
            row = self._hiring.screen_candidate(
                cid, score=float(args.get("score") or 0), passed=bool(args.get("passed")),
                notes=args.get("notes") or "")
            refused = self._stage_refused(row, "screen_candidate")
            if refused:
                return refused
            return ({"candidate": row},
                    {"type": "candidate_screened",
                     "passed": bool(args.get("passed")), "agent": self.ROLE})
        return super()._execute_extra(name, args)
