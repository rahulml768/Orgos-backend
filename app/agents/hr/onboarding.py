"""Onboarding specialist - ramp plan + first task."""

from __future__ import annotations

from app.agents.hr.base_hr_specialist import HRSpecialist
from app.agents.hr.tooling import hr_tool, prop, tools


class OnboardingSpecialist(HRSpecialist):
    ROLE = "onboarding_specialist"

    def _extra_tools(self) -> list:
        return super()._extra_tools() + tools(
            hr_tool(
                "onboard_hire",
                "Onboard a deployed hire: first-week ramp plan and concrete first task.",
                {"candidate_id": prop("string"),
                 "ramp_plan": prop("string"),
                 "first_task": prop("string")},
                ["candidate_id"],
            ),
        )

    def _execute_extra(self, name: str, args: dict):
        if name == "onboard_hire":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"},
                        {"type": "error", "tool": "onboard_hire"})
            ramp = args.get("ramp_plan") or ""
            if not ramp:
                cand = self._hiring._cands.get_by_id(cid) or {}
                ramp = self._synth(
                    f"Write a crisp first-week ramp plan for a new hire named {cand.get('name')} "
                    f"({cand.get('kind')}). Day-by-day, concrete, outcomes not fluff.")
            result = self._hiring.onboard_hire(
                cid, ramp_plan=ramp, first_task=args.get("first_task") or "")
            return (result, {"type": "hire_onboarded", "candidate": cid, "agent": self.ROLE})
        return super()._execute_extra(name, args)
