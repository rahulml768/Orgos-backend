"""
Intent Router — turns a raw user message into ONE structured routing decision.

Why this exists:
  Alex (the CEO agent) used to decide *what to do* with a message by string-matching
  big hardcoded keyword lists scattered across five methods. That was brittle (missed
  typos, slang, Hinglish, paraphrases), duplicated (the same lists copy-pasted around),
  and fought the LLM it was wrapping.

  This class replaces that with a single small LLM call that UNDERSTANDS intent — the
  same pattern already proven in CeoAgent._llm_required_platforms. A trimmed keyword
  heuristic remains as a fallback for when the LLM is unavailable (rate-limited / down),
  so routing degrades gracefully instead of hard-failing.

One message → one RouteDecision:
  action = "propose_workflow"   → multi-step pipeline; show plan for approval BEFORE run
         | "delegate"             → hand to a specialist (role set) or a department (role None)
         | "ask_media"            → social post with no image/video/text choice → ask first
         | "ask_campaign_intake"  → paid campaign with no goal+budget → ask first
         | "chat"                 → greeting / general question → Alex answers normally

The decision also renders the system-prompt nudge Alex needs and exposes force_first_tool,
so the call sites in CeoAgent stay one-liners.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.agents.ceo_agent import _llm_call, _default_use_gemini, GROQ_MODEL
from app.core.logger import get_logger

log = get_logger(__name__)

# Valid routing actions.
ACTIONS = ("propose_workflow", "delegate", "ask_media", "ask_campaign_intake", "chat")

# The specialists Alex can route to, with what each one owns. This is the SINGLE
# source of truth for roles (it used to be copy-pasted across several methods).
ROLE_CATALOG: dict[str, str] = {
    "content_writer": "text copy — blogs, posts, captions, ebooks, scripts, any written content",
    "seo_specialist": "SEO — keywords, meta tags, on-page optimization, search rankings",
    "email_ops": "email — sequences, newsletters, drip campaigns, email copy",
    "creative_designer": "visuals — images, graphics, carousels, video briefs (ONLY when visuals are explicitly requested)",
    "social_manager": "scheduling / publishing a post to social platforms",
}

# ── Keyword-fallback vocabulary (used ONLY when the LLM call fails) ──────────────
_GREETINGS = {
    "hi", "hello", "hey", "thanks", "thank you", "ok", "okay", "yes", "no", "sure",
    "got it", "cool", "nice", "good", "fine", "great", "awesome", "perfect", "hmm", "hm",
}
_SOCIAL_KW = ("linkedin", "linkdin", "linkind", "instagram", "insta", "twitter",
              "facebook", "tiktok", "tik tok", "social", "reel")
_ACTION_KW = ("create", "write", "make", "draft", "upload", "publish", "post",
              "need", "want", "generate", "add")
_VISUAL_KW = ("image", "graphic", "visual", "photo", "picture", "video", "carousel", "reel")
_MEDIA_KW = ("image", "images", "video", "carousel", "graphic", "graphics", "photo",
             "reel", "visual", "text only", "text-only", "just text", "no image",
             "no media", "with image", "with video")


@dataclass
class RouteDecision:
    """One routing decision for one user message."""

    action: str = "chat"
    department: str | None = None
    role: str | None = None          # None ⇒ let the department director coordinate
    task: str | None = None          # clean restatement of the work to delegate
    reason: str = ""
    source: str = "llm"              # "llm" | "keyword" — for telemetry/logging

    @property
    def force_first_tool(self) -> bool:
        """True ⇒ Alex MUST call a tool on iteration 0, not answer from memory."""
        return self.action in ("delegate", "propose_workflow")

    def nudge(self) -> str | None:
        """The system-prompt instruction Alex should receive for this decision
        (None when no steering is needed, e.g. plain chat)."""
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
        if self.action == "ask_media":
            return (
                "[SYSTEM — ASK FIRST] The user wants a social post but did NOT say whether they "
                "want an image, video, carousel, or text-only. Reply with ONE short friendly "
                "question offering these four options. Do NOT delegate yet, do NOT write the post "
                "yourself, and do NOT reference past drafts."
            )
        if self.action == "ask_campaign_intake":
            return (
                "[SYSTEM — ASK FIRST] The user wants to run a paid campaign but didn't give the "
                "objective and budget. Ask 2-3 short intake questions in ONE message: campaign "
                "goal (awareness / leads / sales), budget, and target audience. Do NOT delegate "
                "yet and do NOT invent numbers. Keep it brief and friendly."
            )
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
    ) -> RouteDecision:
        message = (user_message or "").strip()
        dept_names = [d.get("name", "") for d in (departments or []) if d.get("name")]

        key = message.lower()
        cached = self._memo.get(key)
        if cached is not None:
            return cached

        decision = self._route_llm(message, history or [], dept_names)
        if decision is None:  # LLM unavailable → keyword heuristic
            decision = self._route_keyword(message, history or [], dept_names)
        log.info(
            f"IntentRouter[{decision.source}] action={decision.action} "
            f"dept={decision.department} role={decision.role} — {decision.reason}"
        )
        self._memo[key] = decision
        return decision

    # ── LLM path (primary) ──────────────────────────────────────────────────────

    def _route_llm(
        self, message: str, history: list[dict], dept_names: list[str],
    ) -> RouteDecision | None:
        """One small LLM call that maps intent → a structured decision. Robust to typos,
        slang, Hinglish and paraphrase. Returns None on any failure so route() falls back."""
        if not dept_names:
            # No AI teams installed → nothing to delegate to; let Alex answer in text.
            return RouteDecision(action="chat", source="llm",
                                 reason="no departments installed")

        roles = "\n".join(f"  - {r}: {d}" for r, d in ROLE_CATALOG.items())
        system = (
            "You are the routing brain for Alex, a company's Chief of Staff. Read the user's "
            "LATEST message (and recent context) and decide ONE action. Understand intent even "
            "with typos, abbreviations, slang, Hinglish or other languages.\n\n"
            f"Installed AI teams (departments): {', '.join(dept_names)}\n"
            f"Specialist roles you can route to:\n{roles}\n\n"
            "Choose exactly one action:\n"
            "  • \"propose_workflow\" — multi-step pipeline that needs several specialists "
            "in sequence (e.g. social post WITH image/video + publish, campaign launch, "
            "copy + visuals + approval). Use when role should be null AND the work spans "
            "writing + design + scheduling/publishing. Builds a plan for user approval first.\n"
            "  • \"delegate\" — single specialist OR director coordinates ad-hoc work WITHOUT "
            "a formal multi-step pipeline. Pick role=content_writer for a simple blog/post "
            "with NO visuals. Pick role=null only for quick director handoffs that are NOT "
            "full pipelines (research, strategy). Do NOT use delegate for social+media pipelines.\n"
            "  • \"ask_media\" — the user wants a SOCIAL post but has NOT said whether they want "
            "image, video, carousel, or text-only. (Skip this if they already said which, or it's a blog.)\n"
            "  • \"ask_campaign_intake\" — the user wants to RUN/LAUNCH a PAID ad campaign but hasn't "
            "given BOTH an objective (awareness/leads/sales…) and a budget.\n"
            "  • \"chat\" — greetings, smalltalk, questions, or anything not matching the above. "
            "Also use chat if no installed department fits the request.\n\n"
            "When action is \"delegate\", also write \"task\": a clean one-paragraph restatement of "
            "the work for the specialist/department, including the platform and media type if known. "
            "Use recent context to complete follow-ups (e.g. the user is now answering a question "
            "Alex asked).\n\n"
            "Return ONLY JSON: "
            '{"action": "...", "department": "..."|null, "role": "..."|null, '
            '"task": "..."|null, "reason": "short"}'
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
                max_tokens=220,
            )
            raw = (resp.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
            data = json.loads(raw)
            if not isinstance(data, dict):
                return None
            return self._decision_from(data, dept_names)
        except Exception as e:
            log.warning(f"IntentRouter LLM failed, using keyword fallback: {e}")
            return None

    def _decision_from(self, data: dict, dept_names: list[str]) -> RouteDecision:
        """Validate/normalize the LLM JSON into a safe RouteDecision."""
        action = (data.get("action") or "chat").strip().lower()
        if action not in ACTIONS:
            action = "chat"
        reason = (data.get("reason") or "")[:160]

        if action == "propose_workflow":
            dept = self._match_department(data.get("department"), dept_names)
            if not dept:
                return RouteDecision(action="chat", source="llm",
                                     reason=reason or "no matching department")
            task = (data.get("task") or "").strip() or None
            return RouteDecision(
                action="propose_workflow", department=dept, task=task,
                source="llm", reason=reason,
            )

        if action != "delegate":
            return RouteDecision(action=action, source="llm", reason=reason)

        # Resolve the department against what's actually installed (case-insensitive).
        dept = self._match_department(data.get("department"), dept_names)
        if not dept:
            # Hallucinated / missing department → let Alex handle it in text.
            return RouteDecision(action="chat", source="llm",
                                 reason=reason or "no matching department")

        role = self._normalize_role(data.get("role"))
        task = (data.get("task") or "").strip() or None
        return RouteDecision(action="delegate", department=dept, role=role,
                             task=task, source="llm", reason=reason)

    # ── Keyword path (fallback only) ────────────────────────────────────────────

    def _route_keyword(
        self, message: str, history: list[dict], dept_names: list[str],
    ) -> RouteDecision:
        """Lean keyword heuristic — only runs when the LLM call fails. Conservative:
        delegates marketing/social work, otherwise defers to chat."""
        msg = message.lower().strip()
        if msg.strip("!.? ") in _GREETINGS:
            return RouteDecision(action="chat", source="keyword", reason="greeting")

        marketing = self._match_department("marketing", dept_names)
        if not marketing:
            return RouteDecision(action="chat", source="keyword",
                                 reason="no marketing team")

        follow_up = self._is_follow_up(history)
        has_media_choice = any(k in msg for k in _MEDIA_KW)
        is_social = any(k in msg for k in _SOCIAL_KW) or "post" in msg
        has_action = any(k in msg for k in _ACTION_KW)
        is_blog = "blog" in msg

        # Social post with no media type chosen → ask first.
        if is_social and has_action and not has_media_choice and not is_blog and not follow_up:
            return RouteDecision(action="ask_media", source="keyword",
                                 reason="social post, media type unspecified")

        # Paid campaign launch without objective + budget → ask first.
        if self._needs_campaign_intake(msg):
            return RouteDecision(action="ask_campaign_intake", source="keyword",
                                 reason="campaign without goal+budget")

        # Multi-step social with media → propose workflow (plan before run).
        if (is_social and has_action and has_media_choice) or (
            follow_up and has_media_choice and is_social
        ):
            return RouteDecision(
                action="propose_workflow", department=marketing,
                task=message, source="keyword",
                reason="social pipeline with media",
            )

        # Actionable content/social work → delegate (simple) or propose (visual).
        if (is_social and has_action) or follow_up:
            wants_visual = any(w in msg for w in _VISUAL_KW)
            if wants_visual:
                return RouteDecision(
                    action="propose_workflow", department=marketing,
                    task=message, source="keyword", reason="social with visuals",
                )
            role = "content_writer"
            return RouteDecision(action="delegate", department=marketing, role=role,
                                 task=message, source="keyword",
                                 reason="content/social work")

        return RouteDecision(action="chat", source="keyword", reason="no clear work intent")

    @staticmethod
    def _needs_campaign_intake(msg: str) -> bool:
        if any(w in msg for w in ("blog", "article", "write about", "content about", "ebook")):
            return False
        launching = bool(re.search(r"\b(run|launch|start|set ?up|boost|promote)\b", msg))
        campaign_noun = (
            any(w in msg for w in ("campaign", "ad ", "ads", "advertis", "paid", "boost"))
            or bool(re.search(r"\bmeta\b", msg))
        )
        if not (launching and campaign_noun):
            return False
        has_budget = bool(re.search(
            r"(budget|₹|\$|rs\.?\s*\d|\d+\s*(k|lakh|cr|usd|inr)\b|\d{4,})", msg))
        has_objective = any(o in msg for o in (
            "awareness", "lead", "sales", "conversion", "traffic", "signup",
            "download", "reach", "engagement", "install"))
        return not (has_budget and has_objective)

    @staticmethod
    def _is_follow_up(history: list[dict]) -> bool:
        """The user is replying after Alex asked a clarifying (media/social) question."""
        for h in reversed(history[-8:]):
            if h.get("role") == "assistant":
                last = (h.get("content") or "").lower()
                return any(x in last for x in (
                    "image", "video", "carousel", "text-only", "text only",
                    "what kind of", "linkedin", "instagram", "social post", "graphic",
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
    def _normalize_role(value: str | None) -> str | None:
        if not value:
            return None
        r = value.strip().lower().replace("-", "_").replace(" ", "_")
        return r if r in ROLE_CATALOG else None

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
