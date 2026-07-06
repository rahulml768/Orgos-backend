"""
Intent Router — turns a raw user message into ONE structured routing decision.

Why this exists:
  Alex (the CEO agent) used to decide *what to do* with a message by string-matching
  big hardcoded keyword lists scattered across five methods. That was brittle (missed
  typos, slang, Hinglish, paraphrases), duplicated (the same lists copy-pasted around),
  and fought the LLM it was wrapping.

  This class replaces that with a single small LLM call that UNDERSTANDS intent — the
  same pattern already proven in CeoAgent._llm_task_platforms. A trimmed keyword
  heuristic remains as a fallback for when the LLM is unavailable (rate-limited / down),
  so routing degrades gracefully instead of hard-failing.

One message → one RouteDecision:
  action = "propose_workflow"   → user wants the TEAM TO EXECUTE multi-step work (plan → confirm → run)
         | "delegate"             → single specialist or quick director handoff
         | "ask_media"            → social post, media type not chosen yet
         | "chat"                 → advice, strategy, questions, brainstorming (Alex answers in text)

The decision also renders the system-prompt nudge Alex needs and exposes force_first_tool,
so the call sites in CeoAgent stay one-liners.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.agents.ceo_agent import _llm_call, _default_use_gemini, GROQ_MODEL
from app.agents.brief_checks import vague_visual_request
from app.core.logger import get_logger

log = get_logger(__name__)

# Valid routing actions.
ACTIONS = ("propose_workflow", "delegate", "ask_media", "ask_owner", "coordinate", "provision_agent", "hire", "review_approval", "chat")

# The specialists Alex can route to, with what each one owns. This is the SINGLE
# source of truth for roles (it used to be copy-pasted across several methods).
ROLE_CATALOG: dict[str, str] = {
    "content_writer": "text copy — blogs, posts, captions, ebooks, scripts, any written content",
    "seo_specialist": "SEO — keywords, meta tags, on-page optimization, search rankings",
    "email_ops": "email — sequences, newsletters, drip campaigns, email copy",
    "creative_designer": "visuals — images, graphics, carousels, video briefs (ONLY when visuals are explicitly requested)",
    "social_manager": "scheduling / publishing a post to social platforms",
    "presentation_specialist": "slide decks — Google Slides create AND update (edit title, slides, copy)",
}
# ^ Fallback only. Live routing uses DB agent nodes — see _roles_from_agents().


def _roles_from_agents(agents: list[dict]) -> dict[str, str]:
    """Build role→capability from live DB agent nodes. Directors are excluded
    (they coordinate; they're never a direct delegate target). Falls back to
    ROLE_CATALOG when the agent list is empty or yields nothing usable.

    Prefer the agent's `field` (its concrete specialty, e.g. 'Prospecting, lead
    research & qualification') — the system_prompt's first line is just an intro
    ('You are Jordan, the Sales Development Rep') and tells the router NOTHING
    about what the role actually does, which made it mis-route tasks (an ICP went
    to the 'analyst' by name association instead of the SDR who builds ICPs)."""
    roles: dict[str, str] = {}
    for node in agents:
        role = (node.get("role") or "").strip().lower()
        if not role or "director" in role:
            continue
        field = (node.get("field") or "").strip()
        if not field:
            raw = (node.get("system_prompt") or node.get("name") or "").strip()
            field = raw.split(".")[0].split("\n")[0].strip()
        roles[role] = field[:140] if field else role.replace("_", " ")
    return roles if roles else ROLE_CATALOG

# ── Keyword-fallback vocabulary (used ONLY when the LLM call fails) ──────────────
_GREETINGS = {
    "hi", "hello", "hey", "thanks", "thank you", "ok", "okay", "yes", "no", "sure",
    "got it", "cool", "nice", "good", "fine", "great", "awesome", "perfect", "hmm", "hm",
}
_SOCIAL_KW = ("linkedin", "linkdin", "linkind", "instagram", "insta", "twitter",
              "facebook", "tiktok", "tik tok", "social", "reel")
_ACTION_KW = ("create", "write", "make", "draft", "upload", "publish", "post",
              "need", "want", "generate", "add")
_MEDIA_KW = ("image", "images", "video", "carousel", "graphic", "graphics", "photo",
             "reel", "visual", "text only", "text-only", "just text", "no image",
             "no media", "with image", "with video")
_DECK_UPDATE_KW = (
    "update", "change", "edit", "fix", "rename", "modify", "replace", "tweak", "adjust",
    "swap", "revise", "correct",
)
_DECK_REF_KW = (
    "deck", "slides", "presentation", "slide", "title", "subtitle", "webinar", "ppt",
    "powerpoint", "google slides",
)
_NEW_DECK_KW = (
    "new deck", "new presentation", "from scratch", "brand new", "another deck",
    "start over", "fresh deck",
)


@dataclass
class RouteDecision:
    """One routing decision for one user message."""

    action: str = "chat"
    department: str | None = None
    role: str | None = None          # None ⇒ let the department director coordinate
    task: str | None = None          # clean restatement of the work to delegate
    reason: str = ""
    source: str = "llm"              # "llm" | "keyword" — for telemetry/logging
    options: list[str] | None = None  # ask_owner: candidate teams/specialists to offer
    departments: list[str] | None = None  # coordinate: the teams that must work together
    approval_decision: str | None = None  # review_approval: "approved" | "rejected"

    @property
    def force_first_tool(self) -> bool:
        """True ⇒ Alex MUST call a tool on iteration 0, not answer from memory."""
        return self.action in ("delegate", "propose_workflow", "provision_agent", "coordinate", "review_approval")

    def nudge(self) -> str | None:
        """The system-prompt instruction Alex should receive for this decision
        (None when no steering is needed, e.g. plain chat)."""
        if self.action == "review_approval":
            decision = self.approval_decision or "approved"
            if decision == "approved":
                return (
                    "[SYSTEM — APPROVE A PENDING GATE, THEN CONTINUE] The user is APPROVING the "
                    "pending request this conversation is about (the hire/spend escalated for "
                    "sign-off). Do BOTH steps, in order, in THIS turn:\n"
                    "1) get_approvals(status='pending') to find the matching approval, then "
                    "review_approval(approval_id, status='approved'). Do NOT create a new request or "
                    "re-escalate — that spawns a duplicate.\n"
                    "2) IMMEDIATELY AFTER it's approved, call delegate_to_department(<the team that "
                    "owns this, e.g. 'HR & People' for a hire>, '<the hire/task> is APPROVED — "
                    "proceed now: continue the pipeline (source/evaluate candidates and the next "
                    "steps)') so the work ACTUALLY CONTINUES. Do NOT just say 'approved / green "
                    "light' and stop — that leaves the user stuck asking 'what next?'. The approval "
                    "unblocks the work; you must then set it running."
                )
            return (
                "[SYSTEM — REJECT A PENDING GATE] The user is REJECTING the pending request this "
                "conversation is about. Call get_approvals(status='pending') to find the matching "
                "approval, then review_approval(approval_id, status='rejected'). Do NOT delegate or "
                "escalate again. Then confirm and ask what they'd like to change."
            )
        if self.action == "coordinate":
            teams = ", ".join(self.departments or []) or "the relevant teams"
            return (
                f"[SYSTEM — COORDINATE TEAMS] This task genuinely spans multiple teams ({teams}) "
                "working TOGETHER on one deliverable. You MUST call "
                f"coordinate_departments(task, [{', '.join(repr(d) for d in (self.departments or []))}]) "
                "immediately — it runs all these teams and lets their specialists consult each "
                "other so the parts fit. Do NOT call propose_workflow or delegate_to_department "
                "(those are single-team and would drop the other team's side)."
            )
        if self.action == "propose_workflow":
            return (
                f"[SYSTEM — PROPOSE WORKFLOW] Multi-step {self.department or 'team'} work detected. "
                "You MUST call propose_workflow(department, goal, inputs) immediately. "
                "This builds a reviewable plan — nothing runs until the user approves. "
                "Do NOT call start_workflow, delegate_to_department, or write content yourself."
            )
        if self.action == "delegate":
            if self.role:
                call = f"delegate_to_specialist('{self.department}', '{self.role}', ...)"
            else:
                call = f"delegate_to_department('{self.department}', ...)"
            return (
                f"[SYSTEM — DELEGATE NOW] This request is work for the {self.department} team. "
                f"You MUST call {call} immediately. Do NOT write the content yourself, "
                "do NOT reference or reuse past work, and do NOT reply with text first. "
                "Delegate fresh now."
            )
        if self.action == "provision_agent":
            return (
                f"[SYSTEM — ADD TEAM MEMBER] The user wants to CREATE/ADD a new agent on the "
                f"{self.department or 'right'} team — not run work. You MUST call "
                f"delegate_to_department('{self.department or ''}', <their exact request>) immediately. "
                "Do NOT write content, do NOT start a campaign, do NOT delegate work to existing "
                "specialists. The system will create (or recognise) the agent and confirm."
            )
        if self.action == "ask_media":
            return (
                "[SYSTEM — ASK FIRST] The user wants a social post but did NOT say whether they "
                "want an image, video, carousel, or text-only. Reply with ONE short friendly "
                "question offering these four options. Do NOT delegate yet, do NOT write the post "
                "yourself, and do NOT reference past drafts."
            )
        if self.action == "ask_owner":
            opts = " or ".join(o for o in (self.options or []) if o)
            who = (
                f"({opts})" if opts else
                "— pick the 2-3 most plausible candidates yourself from your Active AI teams list"
            )
            return (
                "[SYSTEM — ASK WHO] The user asked for work WITHOUT naming who should do it, and "
                f"more than one of your teams/specialists could own it {who}. Reply with ONE short "
                "friendly question asking which one they'd like to handle it, naming the options. "
                "You may fold in AT MOST one essential scoping question in the same line. "
                "Do NOT delegate yet, do NOT gather full requirements, and do NOT do the work — "
                "first confirm the owner."
            )
        # NOTE: team-not-installed is deliberately NOT forced here. Alex already has
        # the full "Active AI teams" list (with rosters) in its snapshot plus a
        # plain principle in its system prompt, and decides for itself whether a
        # named team exists. A rigid router-side string match kept mis-firing on
        # multi-team requests ("marketing and sales") and every new phrasing — the
        # LLM handles this far better from context than a deterministic gate.
        return None


class IntentRouter:
    """Routes a user message to a single RouteDecision (LLM-first, keyword-fallback).

    Stateless apart from a per-instance memo: a CeoAgent is built per request, and the
    two call sites (the nudge builder and the stall-rescue) both route the same message,
    so we cache the decision to avoid a second LLM call.
    """

    def __init__(self) -> None:
        self._memo: dict[str, RouteDecision] = {}

    # ── Public ──────────────────────────────────────────────────────────────────

    def route(
        self,
        user_message: str,
        history: list[dict] | None = None,
        *,
        departments: list[dict],
        agents: list[dict] | None = None,
        has_pending_approval: bool = False,
    ) -> RouteDecision:
        message = (user_message or "").strip()
        dept_names = [d.get("name", "") for d in (departments or []) if d.get("name")]
        roles_table = _roles_from_agents(agents or [])

        # A pending gate changes what an "approve"/"reject" message means, so it's part
        # of the memo key — the same words route differently with vs without a gate open.
        key = f"{int(bool(has_pending_approval))}|{message.lower()}"
        cached = self._memo.get(key)
        if cached is not None:
            return cached

        # After Zoom connects — confirm hosting only; slides are already done.
        if re.search(r"\[system:\s*zoom is now connected", message, re.I):
            decision = RouteDecision(action="chat", source="keyword", reason="zoom post-connect")
            self._memo[key] = decision
            return decision

        # Fast-path — a bare greeting/ack (exact match) is unambiguously chat, so skip
        # the routing LLM call entirely and shave a full round-trip off "hi"/"thanks"/"ok".
        # Guarded OFF when a gate is pending: then a bare "yes"/"no"/"ok"/"sure" means
        # approve/reject, not small talk, so the LLM router must judge it.
        if not has_pending_approval and message.strip("!.? ").lower() in _GREETINGS:
            decision = RouteDecision(action="chat", source="keyword", reason="greeting")
            self._memo[key] = decision
            return decision

        decision = self._route_llm(message, history or [], dept_names, roles_table,
                                   has_pending_approval=has_pending_approval)
        if decision is None:  # LLM unavailable → keyword heuristic
            decision = self._route_keyword(message, history or [], dept_names)

        msg_low = message.lower()
        if self._is_slides_create(msg_low) and not self._is_deck_update(msg_low, history or []):
            marketing = self._match_department("marketing", dept_names)
            if marketing:
                decision = RouteDecision(
                    action="delegate",
                    department=marketing,
                    role="presentation_specialist",
                    task=message.strip(),
                    source=decision.source,
                    reason="slides create",
                )

        log.info(
            f"IntentRouter[{decision.source}] action={decision.action} "
            f"dept={decision.department} role={decision.role} — {decision.reason}"
        )
        self._memo[key] = decision
        return decision

    # ── LLM path (primary) ──────────────────────────────────────────────────────

    def _route_llm(
        self, message: str, history: list[dict], dept_names: list[str],
        roles_table: dict[str, str] | None = None,
        has_pending_approval: bool = False,
    ) -> RouteDecision | None:
        """One small LLM call that maps intent → a structured decision. Robust to typos,
        slang, Hinglish and paraphrase. Returns None on any failure so route() falls back."""
        if not dept_names:
            # No AI teams installed → nothing to delegate to; let Alex answer in text.
            return RouteDecision(action="chat", source="llm",
                                 reason="no departments installed")

        # Only offer the review_approval action when a gate is actually open — otherwise
        # a stray "approve"/"ok do it" (which usually means 'proceed') must NOT be read as
        # reviewing a non-existent approval.
        approval_block = (
            "  • \"review_approval\" — a request is CURRENTLY PENDING the owner's sign-off (a hire "
            "or spend was escalated), and THIS message is the owner approving or rejecting it "
            "('approve', 'approve do it', 'aprive', 'yes sign off', 'go ahead approve' → approved; "
            "'reject', 'no don't', 'cancel it' → rejected). Choose this INSTEAD of delegate/hire — "
            "re-delegating just spawns a duplicate approval. Set \"approval_decision\" to 'approved' "
            "or 'rejected'.\n"
            if has_pending_approval else ""
        )

        roles = "\n".join(f"  - {r}: {d}" for r, d in (roles_table or ROLE_CATALOG).items())
        system = (
            "You are the routing brain for Alex, a company's Chief of Staff. Read the user's "
            "LATEST message (and recent context) and decide ONE action. Understand intent even "
            "with typos, abbreviations, slang, Hinglish or other languages.\n\n"
            f"Installed AI teams (departments): {', '.join(dept_names)}\n"
            f"Specialist roles you can route to:\n{roles}\n\n"
            "Choose exactly one action:\n"
            "  • \"chat\" — ADVICE / STRATEGY / QUESTIONS — user is NOT asking you to execute yet:\n"
            "    'how can I grow', 'what should I do for marketing', 'give me ideas', 'how to improve',\n"
            "    'what do you suggest', general learning. Alex answers with helpful suggestions in text.\n"
            "    Do NOT propose_workflow or delegate for pure advice questions.\n"
            "  • \"propose_workflow\" — ONE team (Marketing) does multi-step work NOW:\n"
            "    'run a campaign on meta', 'create linkedin post with image', 'launch ads for OrgOS',\n"
            "    'do whatever you think to grow marketing', 'you decide', 'go ahead', 'make it happen',\n"
            "    or user confirmed after Alex gave advice. The AI planner will pick the right playbook.\n"
            "    Do NOT ask for budget/forms if user said 'you decide' / 'whatever you want'.\n"
            "    IMPORTANT: use this ONLY for a single team. If the task involves 2+ teams, use "
            "\"coordinate\" instead.\n"
            "  • \"coordinate\" — the task genuinely needs TWO OR MORE installed teams working "
            "TOGETHER on one outcome (e.g. 'Marketing AND Sales joint launch plan', a Marketing→Sales "
            "lead-handoff, 'Legal reviews the Marketing campaign'). Signals: the message names 2+ "
            "teams, or one team's part must fit another's (handoff, alignment, shared plan). List "
            "every needed installed team in \"departments\". Do NOT downgrade a clearly multi-team "
            "task to propose_workflow or delegate — that drops the other team.\n"
            "  • \"delegate\" — ONE quick task for ONE specialist (simple blog, research snippet, "
            "slide deck create/update) without a full multi-step pipeline. For slide/presentation/"
            "deck requests (including 'just slides', 'only create slides'), set role to "
            "presentation_specialist.\n"
            "  • \"provision_agent\" — the user wants to instantly SPIN UP / ADD an AI agent they'll "
            "use directly (a tool-like teammate), with NO recruitment process. E.g. 'add a slides "
            "agent to Marketing', 'spin up a backend dev'. The thing to create IS an agent, there is "
            "no hiring/recruiting framing, and no work to run yet. Set \"department\" to the team they "
            "named or the best fit. This ONLY adds the specialist. IMPORTANT: to HIRE or RECRUIT a "
            "role or person is NOT this — use \"hire\".\n"
            "  • \"hire\" — the user wants to HIRE / RECRUIT a person or role, or asks HR / People to "
            "handle it ('hire a data analyst for Engineering', 'recruit an SDR', 'ask HR to run the "
            "hiring', 'bring someone onto <team>'). This is a real recruitment PROCESS the People/HR "
            "team owns end-to-end: scope the role, DECIDE human vs AI agent, open a requisition, then "
            "source, screen, interview and offer. Never downgrade a hire to provision_agent — that "
            "silently spawns a throwaway agent and skips the whole process. Set \"department\" to the "
            "installed HR / People / Talent team that will RUN the hiring (the team whose job is "
            "hiring), NOT the team the new hire will join — name that joining team inside \"task\". If "
            "NO HR/People team is installed, use provision_agent instead.\n"
            "  • \"ask_media\" — social post requested but image/video/carousel/text-only not specified.\n"
            "  • \"ask_owner\" — the task is clearly WORK to do, but the user did NOT name a team, "
            "AND two or more installed teams/specialists could each reasonably own it and would "
            "approach it DIFFERENTLY (e.g. an ICP / buyer personas / a report / competitive "
            "analysis — a Marketing research analyst vs the Sales SDR would each do it their own "
            "way). DECISIVE RULE: if the user did NOT name a team and 2+ roles fit, choose "
            "ask_owner — do NOT pick one yourself just because a role's description mentions the "
            "topic. Put the 2-3 realistic candidate teams/roles in \"options\" so Alex asks who "
            "should handle it. ONLY skip ask_owner (use delegate) when the user NAMED a team/role, "
            "OR genuinely just one role fits (e.g. 'write a cold email' → outreach only).\n"
            + approval_block +
            "\nWhen action is propose_workflow or delegate, write \"task\": clean restatement of work.\n"
            "Use conversation context (e.g. user asked how to grow, then said 'ok do meta campaign').\n\n"
            "\"department\": ALWAYS report the team the user is referring to, whatever its name — "
            "even when that team is NOT in the installed list above and even when action is "
            "\"chat\". This tells Alex which team to explain is missing. Set null ONLY when no "
            "specific team is implied at all (greetings, general advice with no team mentioned).\n\n"
            "\"user_named_team\": true ONLY if the user (in the latest message or by answering an "
            "earlier 'who should do this' question in the context) explicitly named a team, role or "
            "person to do the work ('sales team se', 'SDR se', 'Blake ko bolo', 'marketing walo se'). "
            "A generic word like 'team'/'someone'/'get it done' is NOT naming a team → false.\n"
            "\"options\": whenever user_named_team is false and the work could plausibly be owned by "
            "more than one installed team/role, list those 2-3 candidates here (even if you chose "
            "delegate).\n"
            "\"departments\": for action=coordinate, the list of installed teams that must work "
            "together (e.g. [\"Marketing\", \"Sales\"]).\n\n"
            "Return ONLY JSON: "
            '{"action": "...", "department": "..."|null, "role": "..."|null, '
            '"task": "..."|null, "user_named_team": true|false, '
            '"options": ["team/role", ...]|null, "departments": ["team", ...]|null, '
            '"approval_decision": "approved"|"rejected"|null, "reason": "short"}'
        )
        convo = self._recent_context(history)
        user = (f"Recent context:\n{convo}\n\n" if convo else "") + f"Latest user message:\n{message[:1500]}"

        try:
            resp = _llm_call(
                _default_use_gemini(),
                model=GROQ_MODEL,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
                temperature=0,
                max_tokens=800,
            )
            raw = (resp.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
            data = json.loads(raw)
            if not isinstance(data, dict):
                return None
            return self._decision_from(data, dept_names, roles_table)
        except Exception as e:
            log.warning(f"IntentRouter LLM failed, using keyword fallback: {e}")
            return None

    def _decision_from(
        self, data: dict, dept_names: list[str],
        roles_table: dict[str, str] | None = None,
    ) -> RouteDecision:
        """Validate/normalize the LLM JSON into a safe RouteDecision."""
        action = (data.get("action") or "chat").strip().lower()
        if action not in ACTIONS:
            action = "chat"
        reason = (data.get("reason") or "")[:160]

        named = bool(data.get("user_named_team"))
        options = [str(o).strip() for o in (data.get("options") or []) if str(o).strip()][:3]

        if action == "review_approval":
            decision = str(data.get("approval_decision") or "approved").strip().lower()
            if decision not in ("approved", "rejected"):
                decision = "approved"
            return RouteDecision(action="review_approval", approval_decision=decision,
                                 source="llm", reason=reason or f"owner {decision} pending gate")

        if action == "coordinate":
            # Keep only installed teams; need 2+ to genuinely coordinate.
            raw_depts = [str(d).strip() for d in (data.get("departments") or []) if str(d).strip()]
            matched = []
            for d in raw_depts:
                m = self._match_department(d, dept_names)
                if m and m not in matched:
                    matched.append(m)
            if len(matched) >= 2:
                task = (data.get("task") or "").strip() or None
                return RouteDecision(action="coordinate", departments=matched,
                                     task=task, source="llm", reason=reason)
            # Fewer than 2 installed teams resolved → fall through so it's handled
            # as a normal single-team request rather than a broken coordinate.
            action = "delegate" if matched else "chat"
            if matched:
                data = {**data, "department": matched[0]}

        if action == "ask_owner":
            # Even with <2 extracted options, the router judged the owner unclear —
            # Alex picks the plausible candidates itself from its Active AI teams.
            return RouteDecision(action="ask_owner", options=options,
                                 source="llm", reason=reason)

        if action == "hire":
            # A real hire is a recruitment PROCESS the HR/People team owns end-to-end —
            # never a silent temp-agent spawn. Route it to that team's director, which
            # scopes the role, decides human-vs-agent, opens a requisition and runs the
            # pipeline. We resolve HR from the LLM's pick, else the best HR-ish installed
            # team. If there's genuinely no People function, fall back to a quick provision
            # so the request still does something (with the team inferred from the task).
            task = (data.get("task") or "").strip() or None
            hr_dept = self._match_department(data.get("department"), dept_names) \
                or self._find_hr_department(dept_names)
            if hr_dept:
                # Reuse the delegate path: Alex calls delegate_to_department(HR, need),
                # which lands on the HR director (a seeded team WITH a director) and runs
                # the hiring pipeline — no ceo_agent change needed.
                return RouteDecision(action="delegate", department=hr_dept, role=None,
                                     task=task, source="llm",
                                     reason=reason or "hire → HR runs the pipeline")
            return RouteDecision(action="provision_agent", department=None,
                                 task=task, source="llm",
                                 reason=reason or "hire, no HR team → provision")

        # POLICY (user's explicit preference, applied deterministically here because
        # the raw action choice is stochastic turn-to-turn): the router's own semantic
        # judgment says the user did NOT name an owner AND 2+ teams could own the
        # work → ask who should do it instead of silently picking one. The LLM makes
        # every judgment (named? plausible owners?); code only enforces the policy.
        if action == "delegate" and not named and len(options) >= 2:
            return RouteDecision(action="ask_owner", options=options,
                                 source="llm", reason=reason or "owner ambiguous")

        if action == "propose_workflow":
            dept = self._match_department(data.get("department"), dept_names)
            if not dept:
                # Not an installed team → let Alex handle it in plain chat; it decides
                # from its snapshot whether/how the team exists.
                return RouteDecision(action="chat", source="llm",
                                     reason=reason or "no matching department")
            task = (data.get("task") or "").strip() or None
            return RouteDecision(
                action="propose_workflow", department=dept, task=task,
                source="llm", reason=reason,
            )

        if action == "provision_agent":
            # Keep the team they named even if it's not installed yet (a new team is
            # created on confirm); don't downgrade to chat on an unknown department.
            dept = self._match_department(data.get("department"), dept_names) \
                or (data.get("department") or "").strip() or None
            task = (data.get("task") or "").strip() or None
            return RouteDecision(action="provision_agent", department=dept,
                                 task=task, source="llm", reason=reason)

        if action != "delegate":
            return RouteDecision(action=action, source="llm", reason=reason)

        # Resolve the department against what's actually installed (case-insensitive).
        dept = self._match_department(data.get("department"), dept_names)
        if not dept:
            if not named:
                # Work to do, but no installed team resolved AND the user never named
                # one ("team se X bana do") → ask who should own it rather than letting
                # Alex silently pick a team (options may be empty; Alex then picks the
                # plausible candidates from its Active AI teams snapshot).
                return RouteDecision(action="ask_owner", options=options,
                                     source="llm", reason=reason or "no owner named")
            # User DID name a team but it isn't installed → let Alex handle it in
            # plain chat (its TEAM EXISTENCE CHECK principle covers not-installed).
            return RouteDecision(action="chat", source="llm",
                                 reason=reason or "department not installed")

        role = self._normalize_role(data.get("role"), roles_table)
        task = (data.get("task") or "").strip() or None
        return RouteDecision(action="delegate", department=dept, role=role,
                             task=task, source="llm", reason=reason)

    # ── Keyword path (fallback only) ────────────────────────────────────────────

    def _route_keyword(
        self, message: str, history: list[dict], dept_names: list[str],
    ) -> RouteDecision:
        """Minimal fallback when LLM is down — default to chat, never guess workflows."""
        msg = message.lower().strip()
        if msg.strip("!.? ") in _GREETINGS:
            return RouteDecision(action="chat", source="keyword", reason="greeting")

        marketing = self._match_department("marketing", dept_names)
        if not marketing:
            return RouteDecision(action="chat", source="keyword", reason="no marketing team")

        # Only obvious social-post media question when LLM unavailable
        follow_up = self._is_follow_up(history)
        has_media_choice = any(k in msg for k in _MEDIA_KW)
        is_social = any(k in msg for k in _SOCIAL_KW) or "post" in msg
        has_action = any(k in msg for k in _ACTION_KW)
        if is_social and has_action and not has_media_choice and not follow_up:
            return RouteDecision(action="ask_media", source="keyword",
                                 reason="social post, media type unspecified")

        # Fast path — clear marketing visual request (skip Alex tool loop).
        visual_hint = any(k in msg for k in (
            "image", "graphic", "visual", "thumbnail", "thumb", "picture",
            "banner", "photo", "artwork",
        )) or "thna" in msg
        marketing_ctx = any(k in msg for k in (
            "linkedin", "instagram", "social", "marketing", "markting",
            "post", "ad ", "blog", "orgos",
        ))
        if visual_hint and marketing_ctx and has_action and not vague_visual_request(message):
            return RouteDecision(
                action="delegate", department=marketing, role="creative_designer",
                task=message.strip(), source="keyword", reason="marketing visual create",
            )

        # Fast path — edit an existing deck (title, slide copy, etc.) — not a full rebuild.
        if self._is_deck_update(msg, history):
            return RouteDecision(
                action="delegate", department=marketing,
                role="presentation_specialist",
                task=self._deck_update_task(message.strip()),
                source="keyword", reason="update existing deck",
            )

        # Fast path — user only wants slides built (skip Alex tool loop).
        if self._is_slides_create(msg):
            return RouteDecision(
                action="delegate", department=marketing,
                role="presentation_specialist",
                task=message.strip(),
                source="keyword", reason="create slides only",
            )

        # Webinar / launch event — user gave enough context to start Marketing.
        if any(k in msg for k in ("webinar", "workshop", "live session", "live demo")):
            has_brief = any(k in msg for k in (
                "smb", "founder", "lead gen", "leadgen", "next week", "audience",
                "goal", "launch", "product launch", "orgos",
            ))
            if has_brief or follow_up:
                return RouteDecision(
                    action="delegate", department=marketing,
                    task=message.strip(), source="keyword", reason="webinar brief ready",
                )

        return RouteDecision(action="chat", source="keyword", reason="llm fallback — safe chat")

    @staticmethod
    def _recent_thread_has_deck(history: list[dict]) -> bool:
        blob = ""
        for h in history[-14:]:
            blob += (h.get("content") or "") + " "
            meta = h.get("metadata") or {}
            for a in meta.get("actions") or []:
                blob += (a.get("deliverable") or "") + " "
                for f in a.get("files") or []:
                    url = (f.get("url") or "").lower()
                    if f.get("format") == "slides" or "docs.google.com/presentation" in url:
                        return True
        low = blob.lower()
        return any(k in low for k in (
            "google slides", "slide deck", "docs.google.com/presentation",
            "presentation:", "open in google slides", "webinar launch",
        ))

    @staticmethod
    def _is_slides_create(msg: str) -> bool:
        """User wants a slide deck built — not advice, not a full campaign."""
        if not any(k in msg for k in (
            "slide", "slides", "deck", "presentation", "ppt", "powerpoint", "google slides",
        )):
            return False
        if any(k in msg for k in _NEW_DECK_KW):
            return True
        wants_build = any(k in msg for k in (
            "create", "make", "build", "generate", "need", "want", "just", "only", "no just",
        ))
        if not wants_build:
            return False
        if any(k in msg for k in _DECK_UPDATE_KW) and not any(
            k in msg for k in ("create", "make", "build", "generate", "just", "only")
        ):
            return False
        return True

    @staticmethod
    def _is_deck_update(msg: str, history: list[dict]) -> bool:
        if any(k in msg for k in _NEW_DECK_KW):
            return False
        if not any(k in msg for k in _DECK_UPDATE_KW):
            return False
        if any(k in msg for k in _DECK_REF_KW):
            return True
        return IntentRouter._recent_thread_has_deck(history)

    @staticmethod
    def _deck_update_task(user_message: str) -> str:
        return (
            "UPDATE the existing Google Slides deck from this conversation — "
            "do NOT create a new presentation. "
            f"User change request: {user_message}"
        )

    @staticmethod
    def _is_follow_up(history: list[dict]) -> bool:
        """The user is replying after Alex asked a clarifying (media/social) question."""
        for h in reversed(history[-8:]):
            if h.get("role") == "assistant":
                last = (h.get("content") or "").lower()
                return any(x in last for x in (
                    "image", "video", "carousel", "text-only", "text only",
                    "what kind of", "linkedin", "instagram", "social post", "graphic",
                    "google slides", "slide deck", "presentation",
                ))
        return False

    # ── Shared helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _match_department(value: str | None, dept_names: list[str]) -> str | None:
        if not value:
            return None
        v = value.strip().lower()
        for name in dept_names:
            if name.lower() == v:
                return name
        return None

    @staticmethod
    def _find_hr_department(dept_names: list[str]) -> str | None:
        """The installed team that owns hiring. The primary path is the LLM naming it
        in the routing JSON; this is a small fallback for when it doesn't. Not a domain
        map — just the handful of words a People function is ever called."""
        for name in dept_names:
            n = (name or "").strip().lower()
            if any(k in n for k in ("hr", "human resource", "people", "talent", "recruit")):
                return name
        return None

    @staticmethod
    def _normalize_role(value: str | None, roles_table: dict[str, str] | None = None) -> str | None:
        if not value:
            return None
        r = value.strip().lower().replace("-", "_").replace(" ", "_")
        catalog = roles_table if roles_table is not None else ROLE_CATALOG
        return r if r in catalog else None

    @staticmethod
    def _recent_context(history: list[dict], turns: int = 4) -> str:
        lines: list[str] = []
        for h in history[-turns:]:
            role = h.get("role")
            content = (h.get("content") or "").strip().replace("\n", " ")
            if not content or role not in ("user", "assistant"):
                continue
            who = "User" if role == "user" else "Alex"
            lines.append(f"{who}: {content[:200]}")
        return "\n".join(lines)
