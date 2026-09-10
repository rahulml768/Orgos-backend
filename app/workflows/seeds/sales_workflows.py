"""
Sales workflow template definitions - seeded into workflow_templates (DB).

The executor never imports this at runtime except during sync/seed.
Add or edit workflows here; call sync_sales_templates() to upsert.

Cross-department steps: a step (or the helpers below) may carry
`department="Marketing"` - the engine resolves it at run time and runs that
step with the named department's agents, so marketing→sales handoffs happen
inside ONE workflow with no CEO round-trip.
"""

from __future__ import annotations

from app.workflows.types import STEP_AGENT, STEP_APPROVAL, STEP_PARALLEL, STEP_DISCUSSION, STEP_REVIEW
from app.workflows.phases import infer_phase_for_role, PHASE_REVIEW, PHASE_STRATEGY


def _inp(key: str, label: str, *, required: bool = True, type_: str = "string") -> dict:
    return {"key": key, "label": label, "required": required, "type": type_}


def _agent(
    step_id: str, role: str, task: str, *,
    depends: list[str] | None = None,
    phase: str | None = None,
    department: str | None = None,
) -> dict:
    s = {
        "id": step_id,
        "kind": STEP_AGENT,
        "role": role,
        "task": task,
        "phase": phase or infer_phase_for_role(role, task),
    }
    if depends:
        s["depends_on"] = depends
    if department:
        s["department"] = department
    return s


def _parallel(
    step_id: str, branches: list[dict], *,
    depends: list[str] | None = None,
    phase: str | None = None,
    department: str | None = None,
) -> dict:
    first = branches[0] if branches else {}
    s = {
        "id": step_id,
        "kind": STEP_PARALLEL,
        "branches": branches,
        "phase": phase or infer_phase_for_role(first.get("role"), first.get("task") or ""),
    }
    if depends:
        s["depends_on"] = depends
    if department:
        s["department"] = department
    return s


def _approval(
    step_id: str, title: str, *,
    depends: list[str] | None = None,
    risk: str = "high",
    phase: str = PHASE_REVIEW,
) -> dict:
    s = {
        "id": step_id,
        "kind": STEP_APPROVAL,
        "title": title,
        "approval_type": "workflow_gate",
        "risk_level": risk,
        "phase": phase,
    }
    if depends:
        s["depends_on"] = depends
    return s


def _discussion(
    step_id: str, question: str, participants: list[str], lead: str, *,
    depends: list[str] | None = None,
    phase: str = PHASE_STRATEGY,
) -> dict:
    s = {
        "id": step_id,
        "kind": STEP_DISCUSSION,
        "question": question,
        "participants": participants,
        "lead": lead,
        "phase": phase,
    }
    if depends:
        s["depends_on"] = depends
    return s


def _review(
    step_id: str, role: str, reviewer: str, task: str, *,
    rounds: int = 1,
    depends: list[str] | None = None,
    phase: str | None = None,
) -> dict:
    s = {
        "id": step_id,
        "kind": STEP_REVIEW,
        "role": role,
        "reviewer": reviewer,
        "task": task,
        "rounds": rounds,
        "phase": phase or infer_phase_for_role(role, task),
    }
    if depends:
        s["depends_on"] = depends
    return s


def _wf(slug: str, name: str, description: str, inputs: list[dict], steps: list[dict]) -> dict:
    return {
        "slug": slug,
        "name": name,
        "description": description,
        "version": 1,
        "inputs": inputs,
        "steps": steps,
    }


SALES_WORKFLOW_SEEDS: list[dict] = [
    # ── Outbound ─────────────────────────────────────────────────────────────────
    _wf(
        "outbound_pipeline_sprint",
        "Outbound Pipeline Sprint",
        "ICP → researched lead list → outreach sequence + cadence → human approval.",
        [_inp("product", "What we're selling"),
         _inp("segment", "Target segment"),
         _inp("meetings_target", "Meetings target", required=False)],
        [
            _agent("icp", "sales_development_rep",
                   "Build/refresh the ICP for {{product}} focused on segment {{segment}}."),
            _agent("leads", "sales_development_rep",
                   "Build a researched lead list for {{segment}}. ICP: {{icp.output}}",
                   depends=["icp"]),
            _agent("qualify", "sales_development_rep",
                   "Qualify the researched leads against the ICP using qualify_leads. "
                   "Keep uncertain leads for more research. ICP: {{icp.output}}", depends=["leads"]),
            _agent("contacts", "sales_development_rep",
                   "Use find_contacts to attach verified buyer emails to qualified leads. "
                   "Hand contactable leads to Casey for outreach; report missing integrations plainly.",
                   depends=["qualify"]),
            _discussion(
                "discuss_angle",
                "What entry angle will get replies from {{segment}} for {{product}}? "
                "Weigh pain-led vs proof-led vs trigger-event. Leads context: {{leads.output}}",
                ["outreach_specialist", "sales_development_rep", "account_executive"],
                "outreach_specialist",
                depends=["contacts"],
            ),
            _parallel("outreach_pack", [
                {"id": "emails", "role": "outreach_specialist",
                 "task": "Cold email sequence for {{segment}}. Agreed angle: {{discuss_angle.output}}"},
                {"id": "cadence", "role": "outreach_specialist",
                 "task": "Multi-channel cadence for {{segment}} wrapping the email sequence."},
                {"id": "objections", "role": "outreach_specialist",
                 "task": "Objection playbook for {{product}} in {{segment}}."},
            ], depends=["discuss_angle"]),
            _review(
                "polish_emails", "outreach_specialist", "sales_director",
                "Tighten the cold sequence so every touch earns a reply for {{product}}. "
                "Draft: {{emails.output}}",
                depends=["outreach_pack"],
            ),
            _approval("approve_outreach",
                      "Approve outbound sequence before any sending: {{segment}}",
                      depends=["polish_emails"]),
            _agent("launch_plan", "sales_director",
                   "Synthesise the sprint into a launch plan: who sends what when, and the "
                   "weekly numbers to hit {{meetings_target}} meetings.", depends=["approve_outreach"]),
        ],
    ),
    # ── Deals ────────────────────────────────────────────────────────────────────
    _wf(
        "deal_pursuit",
        "Deal Pursuit (Discovery → Proposal)",
        "One deal end-to-end: account research, discovery, demo, proposal, close plan.",
        [_inp("prospect", "Prospect company + what we know"),
         _inp("deal_goal", "What winning looks like")],
        [
            _agent("research", "sales_development_rep",
                   "Deep account research on {{prospect}}. Goal: {{deal_goal}}."),
            _agent("discovery", "account_executive",
                   "Discovery call plan for {{prospect}}. Research: {{research.output}}",
                   depends=["research"]),
            _agent("demo", "account_executive",
                   "Demo script for {{prospect}} keyed to the pains found. "
                   "Discovery plan: {{discovery.output}}", depends=["discovery"]),
            _agent("proposal", "account_executive",
                   "Full proposal for {{prospect}}. Goal: {{deal_goal}}. "
                   "Context: {{research.output}}", depends=["demo"]),
            _review(
                "review_proposal", "account_executive", "sales_director",
                "Pressure-test the proposal: pricing framing, risk, next-step clarity. "
                "Draft: {{proposal.output}}",
                depends=["proposal"],
            ),
            _approval("approve_proposal", "Approve proposal before it goes to {{prospect}}",
                      depends=["review_proposal"]),
            _agent("close", "account_executive",
                   "Mutual close plan for {{prospect}} to signature.", depends=["approve_proposal"]),
        ],
    ),
    # ── Pipeline ops ─────────────────────────────────────────────────────────────
    _wf(
        "pipeline_review_weekly",
        "Weekly Pipeline Review",
        "Health check, forecast, and the week's actions.",
        [_inp("pipeline_data", "Pipeline data (deals, stages, values)"),
         _inp("period", "Period label", required=False)],
        [
            _agent("health", "sales_analyst",
                   "Pipeline health review for {{period}}: {{pipeline_data}}"),
            _agent("forecast", "sales_analyst",
                   "Forecast from the same pipeline with scenarios. Health: {{health.output}}",
                   depends=["health"]),
            _discussion(
                "discuss_actions",
                "Given this pipeline health and forecast, what are the 3 highest-leverage "
                "actions this week? Health: {{health.output}} Forecast: {{forecast.output}}",
                ["sales_director", "account_executive", "sales_development_rep"],
                "sales_director",
                depends=["forecast"],
            ),
            _agent("plan", "sales_director",
                   "Turn the agreed actions into owner-assigned tasks for the week. "
                   "Agreed: {{discuss_actions.output}}", depends=["discuss_actions"]),
            _approval("approve_plan", "Approve this week's pipeline actions",
                      depends=["plan"], risk="low"),
        ],
    ),
    # ── Cross-department: marketing → sales handoff (no CEO round-trip) ─────────
    _wf(
        "campaign_to_pipeline",
        "Campaign → Pipeline (with Marketing)",
        "Marketing builds the campaign angle + content, then sales AUTOMATICALLY picks "
        "it up - leads, outreach and launch plan - in the same run.",
        [_inp("offer", "Product / offer"),
         _inp("segment", "Target segment"),
         _inp("goal", "Campaign goal")],
        [
            # Marketing's part - runs with the Marketing department's agents.
            _agent("angle", "marketing_director",
                   "Campaign angle + core message for {{offer}} targeting {{segment}}. "
                   "Goal: {{goal}}.", department="Marketing"),
            _agent("content", "content_writer",
                   "Campaign content pack (landing copy + 3 social posts) for {{offer}}. "
                   "Angle: {{angle.output}}", depends=["angle"], department="Marketing"),
            _approval("approve_campaign", "Approve campaign content: {{offer}}",
                      depends=["content"], risk="medium"),
            # Sales picks up automatically once the campaign is approved.
            _agent("leads", "sales_development_rep",
                   "Build a researched lead list for {{segment}} to receive this campaign. "
                   "Campaign angle: {{angle.output}}", depends=["approve_campaign"]),
            _agent("outreach", "outreach_specialist",
                   "Cold email sequence for {{segment}} reusing the campaign angle so "
                   "marketing and sales say ONE thing. Angle: {{angle.output}} "
                   "Content: {{content.output}}", depends=["leads"]),
            _approval("approve_outreach", "Approve sales outreach for campaign: {{offer}}",
                      depends=["outreach"]),
            _agent("handoff_plan", "sales_director",
                   "Synthesise: campaign summary, lead list status, outreach plan, and "
                   "weekly targets. Leads: {{leads.output}}", depends=["approve_outreach"]),
        ],
    ),
    # ── Cross-department: sales asks marketing for deal support ─────────────────
    _wf(
        "deal_support_content",
        "Deal Support Content (with Marketing)",
        "For a strategic deal: sales frames the need, marketing produces the case "
        "study + one-pager, sales packages it for the buyer - one run, no CEO relay.",
        [_inp("prospect", "Prospect + deal context"),
         _inp("proof_hint", "Best customer story to use", required=False)],
        [
            _agent("need", "account_executive",
                   "Define exactly what proof/content this deal needs to advance: "
                   "{{prospect}}. Story hint: {{proof_hint}}."),
            _parallel("mk_content", [
                {"id": "case_study", "role": "content_writer",
                 "task": "Case study tailored to this deal's industry and pains. "
                         "Deal need: {{need.output}}"},
                {"id": "one_pager", "role": "content_writer",
                 "task": "One-page leave-behind for the buying committee. "
                         "Deal need: {{need.output}}"},
            ], depends=["need"], department="Marketing"),
            _agent("package", "account_executive",
                   "Package the content for the buyer with a send note and next step. "
                   "Case study: {{case_study.output}}", depends=["mk_content"]),
            _approval("approve_send", "Approve deal content before it goes to {{prospect}}",
                      depends=["package"]),
        ],
    ),
]
