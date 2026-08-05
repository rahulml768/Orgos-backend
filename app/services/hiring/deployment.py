"""Deploy and onboard: turning an approved hire into something that actually exists.

This is the only module in the package that creates resources outside the hiring tables -
an employee row, an entitlement, a memory. That is why the approval gate is the first thing
in `deploy_hire` and not a decorator or a caller's responsibility: everything below that
check spends money or grants capability, and a gate that lives at the call sites is a gate
that the next call site forgets.

The fork by hire kind is the shape of the whole product. A native agent is built, a human
is invited, a paid external agent is subscribed to. Three different meanings of "hired",
kept in one place so the differences are readable side by side.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.db.client import supabase
from app.repositories.entitlement_repository import EntitlementRepository
from app.services.hiring.common import (
    HiringModule, dept_name, merge_scorecard, now_iso, slugify_role,
)

log = get_logger(__name__)


class DeploymentService(HiringModule):
    """The approved hire becomes an employee, an invitation, or a subscription."""

    def deploy_hire(self, candidate_id: str) -> dict:
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return {"error": "candidate not found"}
        req = self._reqs.get_by_id(cand["requisition_id"]) or {}

        # Hard human gate: nobody is deployed until the owner approves the hire.
        # "We do the hiring for now" - the agents can recommend, only a human commits.
        approval_id = req.get("approval_id")
        if approval_id:
            try:
                appr = supabase.table("approvals").select("status").eq(
                    "id", approval_id).maybe_single().execute()
                status = ((appr.data or {}).get("status") if appr else None) or "pending"
            except Exception:
                status = "pending"
            if status not in ("approved", "completed"):
                return {"blocked": True, "reason": f"hire not approved yet (approval is '{status}')",
                        "approval_id": approval_id,
                        "next": "Wait for the owner to approve the hire in the Approvals queue, then deploy."}
        else:
            return {"blocked": True, "reason": "no offer/approval on record - make_offer first",
                    "next": "Run make_offer to raise the hire-approval gate before deploying."}

        # Gate cleared - NOW commit the hire. (mark_hired must NOT run before this check,
        # or a blocked deploy strands the candidate in 'hired' with no way forward.)
        from app.services.hiring.interviews import InterviewService

        InterviewService(**self._repos()).mark_hired(candidate_id)
        kind = cand.get("kind")

        if kind == "native_agent":
            return self._deploy_native_agent(cand, req)
        if kind == "human":
            self._cands.patch(candidate_id, {
                "stage": "deployed",
                "scorecard": merge_scorecard(cand, "deploy",
                                             {"status": "invite_pending", "at": now_iso()})})
            return {"deployed": True, "kind": "human", "deploy_status": "invite_pending",
                    "next": "Human hire approved - send the invitation from the Team page (email is an owner action, not auto-sent)."}
        return self._deploy_external_agent(cand, req)

    def _deploy_native_agent(self, cand: dict, req: dict) -> dict:
        target_dept = req.get("target_department_id")
        if not target_dept:
            return {"error": "requisition has no target department to deploy into"}
        name = cand.get("name") or "New Agent"
        role = req.get("role_slug") or slugify_role(req.get("title") or "specialist")
        spec = req.get("role_spec") or {}
        target_name = dept_name(target_dept)
        mission = (spec.get("mission") or req.get("title") or "").strip()
        role_title = role.replace("_", " ").title()
        persona = (f"You are {name}, the {role_title} on the {target_name} team. "
                   f"{mission + '.' if mission and not mission.endswith('.') else mission} "
                   f'You never say "I am an AI." You are {name}.').replace("  ", " ").strip()

        caps = ["integrations"] + (["shell"] if _role_runs_code(req, role) else [])

        agent = self._agents.create_agent(
            target_dept, name, role, persona,
            node_type="specialist", field=spec.get("mission") or role_title, tools=None,
        )
        if not agent:
            return {"error": "failed to create the agent in the target department"}
        try:
            self._agents._db.table("department_employees").update(
                {"capabilities": caps}).eq("id", agent["id"]).execute()
        except Exception as e:
            log.info(f"deployed agent caps not persisted: {e}")

        self._cands.patch(cand["id"], {
            "stage": "deployed", "hired_employee_id": agent["id"],
            "scorecard": merge_scorecard(cand, "deploy",
                                         {"status": "live", "employee_id": agent["id"],
                                          "at": now_iso()})})
        return {"deployed": True, "kind": "native_agent", "deploy_status": "live",
                "employee_id": agent["id"], "department": target_name, "capabilities": caps,
                "next": f"{name} is live on {target_name} with base tools (memory, web, approvals). Hand to onboarding."}

    def _deploy_external_agent(self, cand: dict, req: dict) -> dict:
        """Deploy a PAID third-party agent: employee row flagged 'external' (routed
        to ExternalAgentAdapter - scoped memory, no side-effect tools) + an
        entitlement carrying the user-set pricing and the vendor endpoint."""
        target_dept = req.get("target_department_id")
        if not target_dept:
            return {"error": "requisition has no target department to deploy into"}
        listing = (self._listings.get_by_id(cand["listing_id"]) if cand.get("listing_id") else None) or {}
        name = cand.get("name") or listing.get("title") or "External Agent"
        role = req.get("role_slug") or slugify_role(req.get("title") or "external_specialist")
        vendor = listing.get("vendor")

        agent = self._agents.create_agent(
            target_dept, name, role,
            f"External vendor agent ({vendor or 'third-party'}) hired for: "
            f"{(req.get('role_spec') or {}).get('mission') or req.get('title') or role}. "
            "Runs via the containment adapter with department-scoped memory.",
            node_type="specialist", field=(req.get("role_spec") or {}).get("mission"), tools=None,
        )
        if not agent:
            return {"error": "failed to create the external agent's employee row"}
        try:
            self._agents._db.table("department_employees").update(
                {"capabilities": ["external"]}).eq("id", agent["id"]).execute()
        except Exception as e:
            log.info(f"external caps not persisted: {e}")

        # Entitlement: pricing copied from the listing the user created - never invented.
        ent = EntitlementRepository().create_entitlement({
            "company_id": cand["company_id"], "employee_id": agent["id"],
            "listing_id": cand.get("listing_id"), "candidate_id": cand["id"],
            "vendor": vendor,
            "price_amount": listing.get("price_amount"),
            "price_currency": listing.get("price_currency") or "USD",
            "price_period": listing.get("price_period") or "month",
            "endpoint": listing.get("endpoint") or {},
            "status": "active",
        })
        has_endpoint = bool(((listing.get("endpoint") or {}).get("url") or "").strip())
        status = "live" if has_endpoint else "endpoint_pending"
        self._cands.patch(cand["id"], {
            "stage": "deployed", "hired_employee_id": agent["id"],
            "scorecard": merge_scorecard(cand, "deploy",
                                         {"status": status, "employee_id": agent["id"],
                                          "entitlement_id": (ent or {}).get("id"),
                                          "at": now_iso()})})
        price_note = (f"{listing.get('price_amount')} {listing.get('price_currency') or 'USD'}/"
                      f"{listing.get('price_period') or 'month'}"
                      if listing.get("price_amount") is not None
                      else "no price on the listing - needs your input")
        return {"deployed": True, "kind": "external_agent", "deploy_status": status,
                "employee_id": agent["id"], "entitlement_id": (ent or {}).get("id"),
                "pricing": price_note,
                "next": ("Live with scoped (department-only) memory." if has_endpoint else
                         "Deployed but idle: add the vendor endpoint URL on its entitlement to activate. "
                         "Nothing is charged by this system - the price is what you agreed with the vendor.")}

    # ── External-agent lifecycle: pause / resume / remove-and-forget ──────────

    def set_external_agent_status(self, employee_id: str, status: str) -> dict:
        """Pause or resume a paid external agent (adapter refuses to run unless active)."""
        ents = EntitlementRepository()
        ent = ents.get_for_employee(employee_id)
        if not ent:
            return {"error": "no entitlement found for this agent"}
        row = ents.set_status(ent["id"], status)
        return {"employee_id": employee_id, "status": (row or {}).get("status") or status}

    def remove_external_agent(self, company_id: str, employee_id: str) -> dict:
        """Remove a hired external agent: cancel the subscription, deactivate the
        employee row, and PURGE every memory row it wrote. Next hire starts blank."""
        ents = EntitlementRepository()
        ent = ents.get_for_employee(employee_id)
        if ent:
            ents.set_status(ent["id"], "cancelled")
        try:
            self._agents._db.table("department_employees").update(
                {"is_active": False}).eq("id", employee_id).execute()
        except Exception as e:
            log.warning(f"external deactivate failed: {e}")
        purged = self._memory.purge_agent(company_id, employee_id)
        return {"removed": True, "employee_id": employee_id,
                "entitlement": "cancelled" if ent else "none",
                "memories_purged": purged,
                "note": "Nothing this agent learned is retained."}

    # ── Onboard ───────────────────────────────────────────────────────────────

    def onboard_hire(self, candidate_id: str, *, ramp_plan: str = "",
                     first_task: str = "") -> dict:
        cand = self._cands.get_by_id(candidate_id)
        if not cand:
            return {"error": "candidate not found"}
        from app.services.hiring.candidates import CandidateService

        refused = CandidateService(**self._repos())._refuse(cand, "onboarded")
        if refused:
            return refused
        req = self._reqs.get_by_id(cand["requisition_id"]) or {}
        scorecard = merge_scorecard(cand, "onboard", {"ramp_plan": ramp_plan,
                                                      "first_task": first_task, "at": now_iso()})
        self._cands.patch(candidate_id, {"stage": "onboarded", "scorecard": scorecard})

        # Seed the hire's onboarding memory - SCOPED to the target department, never
        # company-wide (matches the scoped-memory rule for non-native hires too).
        if ramp_plan:
            try:
                self._memory.save(
                    company_id=cand["company_id"], memory_type="onboarding",
                    title=f"Onboarding: {cand.get('name')}",
                    content=(ramp_plan + (f"\nFirst task: {first_task}" if first_task else ""))[:600],
                    source="agent:onboarding_specialist",
                    department_id=req.get("target_department_id"),
                    agent_id=cand.get("hired_employee_id"),
                )
            except Exception as e:
                log.info(f"onboarding memory seed failed: {e}")

        # If the requisition's headcount is met by onboarded hires, mark it filled.
        try:
            onboarded = [c for c in self._cands.list_for_requisition(cand["requisition_id"])
                         if c.get("stage") == "onboarded"]
            if len(onboarded) >= int(req.get("headcount") or 1):
                self._reqs.set_status(cand["requisition_id"], "filled")
        except Exception:
            pass

        return {"onboarded": True, "candidate": cand.get("name"),
                "next": "Hire is onboarded. Requisition updated."}


def _role_runs_code(req: dict, role_slug: str) -> bool:
    """Whether a newly deployed agent needs a shell to do its job.

    This used to be a keyword scan of the job title ("engineer", "devops", "ml", …),
    which handed a shell to a Data Entry Analyst on the word "analyst" and withheld one
    from a Site Reliability role whose title happened to miss the list. Worse, it could
    only ever be right about jobs somebody had already thought of.

    Now the role describes itself and the model reads it. It fails CLOSED: any error,
    any unclear answer, and the agent is deployed without a shell. Granting a capability
    is the direction that should need a positive answer - a missing tool is a support
    request, an unasked-for shell is a security decision nobody made.
    """
    spec = req.get("role_spec") if isinstance(req.get("role_spec"), dict) else {}
    described = "\n".join(str(v) for v in (
        req.get("title"), role_slug, spec.get("mission"), spec.get("success_signal"),
        req.get("public_description"),
    ) if v).strip()
    if not described:
        return False
    try:
        from app.agents.base import GROQ_TEMPERATURE_CHAT, llm

        resp = llm(
            [{"role": "system",
              "content": ("Does this role's day-to-day work involve running code, scripts "
                          "or command-line tools itself - not merely working alongside "
                          "people who do, and not merely using software with a UI? "
                          'Answer with exactly one word: "yes" or "no".')},
             {"role": "user", "content": described[:1500]}],
            None, GROQ_TEMPERATURE_CHAT, max_tokens=5,
        )
        answer = (resp.choices[0].message.content or "").strip().lower()
        return answer.startswith("yes")
    except Exception as e:
        log.info(f"shell capability check failed for '{req.get('title')}', deploying without: {e}")
        return False
