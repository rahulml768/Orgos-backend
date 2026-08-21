"""People ops - offer gate + deploy."""

from __future__ import annotations

from app.agents.hr.base_hr_specialist import HRSpecialist
from app.agents.hr.prompts import GROUNDED_RECORDS, PEOPLE_OPS_ACTION, compose
from app.agents.hr.tooling import hr_tool, prop, tools


class PeopleOpsSpecialist(HRSpecialist):
    ROLE = "people_ops_specialist"

    def _role_brief(self) -> str:
        return compose(GROUNDED_RECORDS, PEOPLE_OPS_ACTION)

    def _extra_tools(self) -> list:
        return super()._extra_tools() + tools(
            hr_tool(
                "make_offer",
                "Extend an offer and raise the human hire-approval gate. Terms must be provided values only.",
                {"candidate_id": prop("string"),
                 "terms": prop("object", "e.g. {comp, start_date, notes}")},
                ["candidate_id"],
            ),
            hr_tool(
                "draft_offer_letter",
                "Draft the offer letter for a human hire; blanks stay blank (never invent salary).",
                {"candidate_id": prop("string"),
                 "terms": prop("object", "provided values only")},
                ["candidate_id"],
            ),
            hr_tool(
                "deploy_hire",
                "Deploy an approved hire (native agent live / human invite prep / external entitlement).",
                {"candidate_id": prop("string")},
                ["candidate_id"],
            ),
        )

    def _execute_extra(self, name: str, args: dict):
        if name == "make_offer":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"},
                        {"type": "error", "tool": "make_offer"})
            row = self._hiring.make_offer(
                cid, terms=args.get("terms") or {}, created_by=self.node.get("name"))
            refused = self._stage_refused(row, "make_offer")
            if refused:
                return refused
            return ({"candidate": row, "note": "Hire-approval gate raised for the owner."},
                    {"type": "offer_made", "candidate": cid, "agent": self.ROLE})
        if name == "draft_offer_letter":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"},
                        {"type": "error", "tool": "draft_offer_letter"})
            from app.services.hiring.offer_service import OfferService
            out = OfferService().draft_offer(
                self.company_id, cid, args.get("terms") or {},
                created_by=self.node.get("name"))
            if out.get("error"):
                return ({"error": out["error"]}, {"type": "error", "tool": "draft_offer_letter"})
            offer = out.get("offer") or {}
            out["instruction"] = (
                "The letter is drafted and waiting for the owner. "
                + ("Every term is filled in - the owner can send it once the hire is approved."
                   if out.get("ready_to_send") else
                   "Tell the owner plainly which terms are still blank and ask for them - do NOT "
                   "fill them in yourself. The letter cannot be sent until they are supplied."))
            return ({k: v for k, v in out.items() if k != "offer"} | {
                "offer_id": offer.get("id"), "version": offer.get("version")},
                {"type": "offer_letter_drafted", "candidate": cid, "agent": self.ROLE})
        if name == "deploy_hire":
            cid = (args.get("candidate_id") or "").strip()
            if not cid:
                return ({"error": "candidate_id required"},
                        {"type": "error", "tool": "deploy_hire"})
            result = self._hiring.deploy_hire(cid)
            return (result, {"type": "hire_deployed", "candidate": cid, "agent": self.ROLE})
        return super()._execute_extra(name, args)
