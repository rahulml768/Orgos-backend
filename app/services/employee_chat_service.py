"""
Direct 1:1 chat with department employees + status, reports, team standup.

Phase 1: employee chat sessions
Phase 2: status & on-demand reports from real workflow/audit/task data
Phase 3: department standup (all specialists report → synthesized summary)
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone, timedelta

from app.agents.registry import agent_for
from app.repositories.agent_repository import AgentRepository
from app.repositories.chat_repository import ChatSessionRepository, ChatMessageRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.repositories.task_repository import TaskRepository
from app.repositories.memory_repository import MemoryRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.integration_repository import IntegrationRepository
from app.services.integrations import integration_gate as ig
from app.core.groq_client import get_groq
from app.core.logger import get_logger

log = get_logger(__name__)

#: One name, one place - see the note in ceo_agent. Both models this file used to name were
#: retired by Groq, and every employee chat reply was 404-ing on a string nobody knew was here.
from app.agents.ceo.agent import (
    GROQ_MODEL as _GROQ_MODEL,
    GROQ_FALLBACK_MODEL as _FAST_MODEL,
)

_STATUS_CACHE_TTL_SEC = 8
_ACTIVE_RUN_STATUSES = frozenset({"running", "waiting_approval", "pending"})

_CASUAL_GREETINGS = frozenset({
    "hi", "hey", "heya", "hello", "yo", "sup", "hiya", "howdy",
    "good morning", "good afternoon", "good evening", "good night",
    "namaste", "hola", "thanks", "thank you", "ok", "okay", "cool",
})
_STATUS_HINTS = (
    "status", "report", "working on", "what are you doing", "what are you dong",
    "what's on your plate", "whats on your plate", "your tasks", "any tasks",
    "blocker", "progress", "update me", "kya kar", "kya ho raha", "kaam kya",
    "last work", "last thing", "recent work", "what did you", "currently",
    "memory", "remember", "what you know", "catch me up", "brief me",
)
_WORK_HINTS = (
    "create", "build", "write", "plan", "campaign", "research", "audit",
    "setup", "set up", "prepare", "draft", "analyze", "run a", "run ", "start a",
    "make me", "do a", "do the", "help me", "can you", "need you to",
    "please", "bana", "banao", "kar do", "karo", "likh", "likho", "likh de",
    "google ads", "meta ads", "facebook ads", "ppc", "adwords", "run ads",
    "set up ads", "launch campaign",
)

# What kind of specialist does this message need? (first match wins - most specific first)
_REQUEST_ROLE_SIGNALS: list[tuple[str, tuple[str, ...]]] = [
    ("google_ads_manager", (
        "google ads", "google ad", "search campaign", "performance max",
        "ad group", "google ppc", "rsa headline", "search ad",
    )),
    ("meta_ads_manager", (
        "meta ads", "facebook ads", "fb ads", "instagram ads", "meta campaign",
    )),
    ("linkedin_ads_manager", (
        "linkedin ads", "linkedin sponsored", "sponsored content ads",
    )),
    ("creative_designer", (
        "image", "graphic", "carousel", "design a", "banner", "visual",
        "logo", "thumbnail", "illustration", "creative asset",
    )),
    ("seo_specialist", (
        "seo", "keyword research", "meta description", "on-page",
        "search ranking", "backlink", "serp",
    )),
    ("email_ops", (
        "email sequence", "drip campaign", "newsletter", "email copy", "mailchimp",
    )),
    ("social_manager", (
        "schedule post", "publish on", "post on linkedin", "post on instagram",
        "queue post", "schedule to",
    )),
    ("content_writer", (
        "blog", "article", "write content", "content likh", "likh de", "likho",
        "caption", "linkedin post", "twitter post", "social copy", "ebook",
        "script", "write a post", "write copy", "copy for", "content bana",
        "post draft", "written content",
    )),
    ("research_analyst", (
        "competitor research", "market research", "research report",
        "competitor analysis", "deep dive",
    )),
    ("brand_voice_specialist", (
        "brand voice", "tone of voice", "messaging guidelines", "brand guidelines",
    )),
    ("campaign_manager", (
        "campaign plan", "launch checklist", "campaign timeline",
    )),
]

_PAID_ADS_ROLES = frozenset({
    "google_ads_manager", "meta_ads_manager", "linkedin_ads_manager", "tiktok_ads_manager",
})
_GENERIC_CONTENT_HINTS = (
    "content", "blog", "article", "linkedin post", "caption", "likh de", "likho",
    "likh do", "post draft", "social post", "copy for",
)
_ADS_CONTEXT_HINTS = (
    "ad copy", "ad headline", "headline", "rsa", "google", "meta ", "facebook ad",
    "search ad", "campaign structure", "ad group",
)

_HINGLISH_WORDS = frozenset({
    "kya", "kar", "karo", "karna", "hai", "ho", "hoon", "mujhe", "chahiye", "nahi",
    "acha", "theek", "batao", "likh", "likho", "likhna", "bana", "banao", "de", "do",
    "ka", "ki", "ke", "se", "mera", "meri", "tum", "aap", "bhai", "yaar", "pls",
    "matlab", "bas", "abhi", "kal", "aaj", "thoda", "bahut", "sab", "kuch",
})

_status_cache: dict[tuple[str, str], tuple[float, dict]] = {}


def _handed_back(task: dict) -> bool:
    """The Work page's rule (WorkBoard.workLane): a task still in_progress that already carries
    its deliverable was handed back and is waiting on the founder - it is not open work."""
    out = task.get("output") if isinstance(task.get("output"), dict) else {}
    return ((task.get("status") or "") == "in_progress"
            and bool(str(out.get("deliverable") or "").strip() or out.get("files")))


class EmployeeChatService:

    def __init__(self) -> None:
        self._agents = AgentRepository()
        self._sessions = ChatSessionRepository()
        self._messages = ChatMessageRepository()
        self._workflows = WorkflowRepository()
        self._tasks = TaskRepository()
        self._memory = MemoryRepository()
        self._audit = AuditRepository()
        self._integrations = IntegrationRepository()

    # ── Access ────────────────────────────────────────────────────────────────

    def _assert_employee(self, company_id: str, employee_id: str) -> dict:
        node = self._agents.get_node(employee_id)
        if not node or not node.get("is_active", True):
            raise ValueError("Employee not found")
        dept = self._agents.get_department(node.get("department_id") or "")
        if not dept or dept.get("company_id") != company_id:
            raise ValueError("Employee not found")
        return {**node, "department": dept}

    def assert_access(
        self, company_id: str, employee_id: str, rbac: dict | None = None,
    ) -> dict:
        emp = self._assert_employee(company_id, employee_id)
        if rbac and not rbac.get("is_full_access"):
            dept_id = emp.get("department_id") or (emp.get("department") or {}).get("id")
            if dept_id not in (rbac.get("department_ids") or []):
                raise ValueError("You can only access your department team")
        return emp

    # ── Sessions (Phase 1) ────────────────────────────────────────────────────

    def find_or_create_session(self, company_id: str, employee_id: str) -> dict:
        emp = self._assert_employee(company_id, employee_id)
        existing = self._sessions.find_employee_session(company_id, employee_id)
        if existing:
            return self._session_payload(existing, emp)
        title = f"{emp.get('name')} · {(emp.get('role') or 'specialist').replace('_', ' ').title()}"
        row = self._sessions.create_session(
            company_id,
            title=title,
            employee_id=employee_id,
            department_id=emp.get("department_id"),
            session_kind="employee",
        )
        return self._session_payload(row, emp)

    def _session_payload(self, row: dict, emp: dict) -> dict:
        dept = emp.get("department") or {}
        from app.data.agent_avatars import avatar_slug
        return {
            **row,
            "employee_name": emp.get("name"),
            "employee_role": emp.get("role"),
            "employee_avatar": avatar_slug(emp.get("role"), emp.get("name")),
            "department_name": dept.get("name"),
            "session_kind": row.get("session_kind") or "employee",
        }

    # ── Chat ─────────────────────────────────────────────────────────────────

    def send_message(
        self,
        company_id: str,
        employee_id: str,
        user_message: str,
        *,
        session_id: str | None = None,
        requester: dict | None = None,
    ) -> dict:
        """`requester` is the teammate talking, when it is not the founder - see
        chat_controller._requester. It decides how the employee addresses them and which
        departments the work may reach."""
        emp = self._assert_employee(company_id, employee_id)
        if session_id:
            row = self._sessions.get_session(session_id, company_id)
            if not row or row.get("employee_id") != employee_id:
                session_id = None
        if not session_id:
            session_id = self.find_or_create_session(company_id, employee_id)["id"]

        history = self._messages.get_by_session(session_id)
        convo = self._conversation_blob(history, user_message)
        role = emp.get("role")
        # One LLM judgment decides mode/routing/friction; keywords only if it fails.
        cls = self._classify_turn(emp, history, user_message, convo)
        mode = cls["mode"] if cls else self._resolve_mode(history, user_message, convo)
        needs_status = (
            mode in ("status", "work")
            or ig.is_launch_confirmation(user_message, convo)
        )
        status = self.get_status(company_id, employee_id) if needs_status else None
        context = self._build_chat_context(history, status, emp, mode, company_id, user_message,
                                           requester=requester)
        if cls and cls.get("friction"):
            context += (
                f"\nFRICTION NOTE (you noticed this yourself): {cls['friction']} - "
                "address this FIRST: briefly own what missed, then fix it. "
                "Do not repeat the approach that caused it."
            )

        referral = self._check_referral(emp, user_message, mode, cls=cls)
        m_low = (user_message or "").lower()
        job = None  # set only when this turn actually put an agent to work
        if ig.is_launch_confirmation(user_message, convo):
            missing = ig.missing_for_task(self._integrations, company_id, convo, role)
            reply = ig.confirmation_block_message(
                missing, emp.get("name"), has_proof=self._has_execution_proof(status),
            )
        elif referral:
            reply = referral
        elif mode == "status":
            if "report" in m_low:
                reply = self._llm_report(emp, status or {}, fast=True)
            else:
                reply = self._format_status_reply(emp, status)
        elif mode == "work":
            missing = ig.missing_for_task(self._integrations, company_id, convo, role)
            if missing and ig.implies_live_launch(convo):
                reply = ig.block_message(missing, emp.get("name"))
            else:
                task = self._synthesize_work_task(history, user_message)
                reply, job = self._run_agent(company_id, emp, task, context,
                                             said=user_message, history=history,
                                             requester=requester)
        else:
            reply = self._run_conversational(emp, user_message, context)

        reply = ig.sanitize_execution_claim(
            reply, self._integrations, company_id, convo, role,
            has_proof=self._has_execution_proof(status),
        )

        # A thread with an employee is shared by everyone who can see the department, so
        # each message says who sent it - for the people reading and for the employee.
        self._messages.add(session_id, "user", user_message,
                           metadata={"sent_by": requester["name"]} if requester else None)
        assistant_meta = {"employee_id": employee_id, "employee_name": emp.get("name")}
        if job is not None:
            try:
                stored = job.to_persist()
                if stored.get("entries"):
                    assistant_meta["job_file"] = stored
            except Exception as e:
                log.warning(f"employee chat job file save failed: {e}")
        self._messages.add(session_id, "assistant", reply, metadata=assistant_meta)
        self._sessions.touch(session_id)

        return {
            "session_id": session_id,
            "message": reply,
            "role": "assistant",
            "employee_id": employee_id,
            "employee_name": emp.get("name"),
            "employee_role": emp.get("role"),
            "status_snapshot": status,
        }

    async def send_message_stream(
        self,
        company_id: str,
        employee_id: str,
        user_message: str,
        *,
        session_id: str | None = None,
        requester: dict | None = None,
    ):
        """SSE-compatible generator - employee replies are single-shot (no token stream from agent)."""
        from app.agents.ceo.agent import _stream_chunks

        if session_id:
            row = self._sessions.get_session(session_id, company_id)
            if not row or row.get("employee_id") != employee_id:
                session_id = None
        if not session_id:
            session_id = self.find_or_create_session(company_id, employee_id)["id"]

        emp = self._assert_employee(company_id, employee_id)
        name = emp.get("name") or "Agent"
        history = self._messages.get_by_session(session_id) if session_id else []
        convo = self._conversation_blob(history, user_message)
        # Keyword guess here is COSMETIC ONLY (picks the "is typing…" line without an
        # extra LLM call) - the real decision happens in send_message via _classify_turn.
        mode = self._resolve_mode(history, user_message, convo)

        yield {"type": "session", "session_id": session_id}
        if mode == "status" and "report" in (user_message or "").lower():
            yield {"type": "status", "message": f"{name} is writing your report…"}
        elif mode == "status":
            yield {"type": "status", "message": f"{name} is checking live workflow data…"}
        elif mode == "work":
            yield {"type": "status", "message": f"{name} is working on it…"}
        else:
            yield {"type": "status", "message": f"{name} is typing…"}

        result = self.send_message(
            company_id, employee_id, user_message, session_id=session_id,
            requester=requester,
        )
        reply = result.get("message") or ""
        for chunk in _stream_chunks(reply, max_len=48):
            yield {"type": "token", "content": chunk}
        yield {
            "type": "done",
            "session_id": session_id,
            "message": reply,
            "employee_id": employee_id,
            "employee_name": result.get("employee_name"),
        }

    def _classify_turn(self, emp: dict, history: list, user_message: str, convo: str) -> dict | None:
        """ONE LLM judgment replaces the keyword gates: mode, colleague routing,
        'just do it' urgency, and live friction - decided by principle, not by
        string matching. Returns None on any failure; callers then fall back to
        the legacy keyword heuristics (graceful degradation, never an override).
        """
        my_role = (emp.get("role") or "specialist").lower()
        roster = []
        try:
            for n in self._agents.get_by_department(emp.get("department_id") or ""):
                r = (n.get("role") or "").lower()
                if r and r != my_role:
                    sp = (n.get("system_prompt") or "").split(".")[0][:80]
                    roster.append(f"{r}: {sp}")
        except Exception:
            pass
        roster_text = "\n".join(f"  - {r}" for r in roster) or "  - (no colleagues)"

        recent = "\n".join(
            f"{'Founder' if m.get('role') == 'user' else 'Agent'}: {(m.get('content') or '')[:300]}"
            for m in (history or [])[-8:]
        )
        prompt = (
            f"You classify one turn of a 1:1 chat between a founder and their AI teammate "
            f"(role: {my_role}).\n\n"
            f"RECENT CONVERSATION:\n{recent or '(none)'}\n\n"
            f"FOUNDER'S NEW MESSAGE: {user_message}\n\n"
            f"TEAMMATE'S COLLEAGUES (same department):\n{roster_text}\n\n"
            "Decide by judgment, not surface keywords:\n"
            "- mode: 'casual' (greeting/thanks/small talk, no ask) | 'status' (asking what the "
            "agent is doing / progress / a report on its work) | 'work' (wants a real deliverable "
            "produced NOW - either enough context exists in the thread, or they're telling the "
            "agent to use its own judgment and proceed) | 'chat' (everything else: scoping, "
            "questions, discussion, answering the agent's intake questions when key info is "
            "still missing).\n"
            "- belongs_to_role: if the requested WORK clearly falls in a listed colleague's remit "
            "and clearly outside the teammate's own, give that colleague's role slug; when in "
            "doubt, null - the teammate keeps it. null unless mode is work.\n"
            "- just_do_it: true only if the founder is telling the agent to stop asking questions "
            "and proceed with its own judgment (any wording, any language).\n"
            "- friction: if the founder seems frustrated, is repeating an earlier ask, or is "
            "correcting something the agent got wrong - ONE short sentence naming the cause; "
            "else null.\n\n"
            'Return ONLY JSON: {"mode": str, "belongs_to_role": str|null, '
            '"just_do_it": bool, "friction": str|null}'
        )
        try:
            resp = get_groq().chat.completions.create(
                model=_GROQ_MODEL,
                messages=[
                    {"role": "system", "content": "You are a precise conversation-turn classifier. Return only the JSON."},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=220,
                response_format={"type": "json_object"},
            )
            raw = (resp.choices[0].message.content or "").strip()
            data = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
            mode = str(data.get("mode") or "").lower()
            if mode not in ("casual", "chat", "status", "work"):
                return None
            if data.get("just_do_it") and mode == "chat":
                mode = "work"
            needed = data.get("belongs_to_role")
            return {
                "mode": mode,
                "belongs_to_role": (str(needed).lower().strip() or None) if needed else None,
                "just_do_it": bool(data.get("just_do_it")),
                "friction": (str(data.get("friction")).strip() or None) if data.get("friction") else None,
            }
        except Exception as e:
            log.info(f"turn classification failed (falling back to keywords): {e}")
            return None

    def _message_mode(self, user_message: str) -> str:
        """LEGACY keyword fallback - only used when _classify_turn fails."""
        m = (user_message or "").lower().strip()
        bare = m.rstrip("!?.…")
        if bare in _CASUAL_GREETINGS or (len(bare) <= 12 and bare.split()[0] in {"hi", "hey", "heya", "hello", "yo"}):
            return "casual"
        if any(h in m for h in _STATUS_HINTS):
            return "status"
        if any(h in m for h in _WORK_HINTS) or len(m) > 120:
            return "work"
        return "chat"

    _ADS_THREAD_SIGNALS = (
        "google ads", "meta ads", "facebook ads", "instagram ads", "linkedin ads",
        "ppc", "adwords", "ad group", "keywords", "campaign", "run ads",
    )
    _STOP_ASKING_SIGNALS = (
        "don't ask", "dont ask", "so many question", "too many question",
        "just do", "do it", "according to your expertise", "your expertise",
        "recommend me", "no more question", "stop asking", "handle it",
    )

    def _resolve_mode(self, history: list, user_message: str, convo: str) -> str:
        base = self._message_mode(user_message)
        if base in ("casual", "status"):
            return base
        if base == "work":
            return "work"
        if self._thread_ready_for_work(convo, user_message):
            return "work"
        return base

    def _thread_ready_for_work(self, convo: str, user_message: str) -> bool:
        b = (convo or "").lower()
        msg = (user_message or "").strip().lower()
        if not any(s in b for s in self._ADS_THREAD_SIGNALS):
            return False
        if any(s in b for s in self._STOP_ASKING_SIGNALS):
            return True
        if re.search(r"\b(usa|india|uk|sales|leads|traffic|500|\$|₹|budget)\b", b):
            if any(s in b for s in ("sales", "leads", "traffic", "objective", "drive")):
                return True
        if re.match(r"^(yes|yep|yeah|yup|ok|okay|sure|go ahead|do it|approved|yup|yep)\b", msg):
            if any(s in b for s in (
                "proposal", "structure", "keyword", "set up", "get started",
                "budget", "campaign", "google ads", "meta ads", "sound good",
            )):
                return True
        if msg in ("recommend me", "recommend", "your call", "you decide"):
            return True
        return False

    def _synthesize_work_task(self, history: list, user_message: str) -> str:
        user_lines: list[str] = []
        for m in (history or [])[-12:]:
            if m.get("role") == "user":
                text = (m.get("content") or "").strip()
                if text and text not in user_lines:
                    user_lines.append(text)
        if (user_message or "").strip() and user_message.strip() not in user_lines:
            user_lines.append(user_message.strip())
        bullets = "\n".join(f"- {line}" for line in user_lines)
        return (
            "FOUNDER REQUEST (full thread - execute now with your tools):\n"
            f"{bullets}\n\n"
            "RULES: Do NOT ask a numbered intake questionnaire. At most ONE question only if "
            "a critical field is truly missing. Otherwise call your tools now: build campaign "
            "structure, keyword plan, and ad copy as appropriate. Deliver concrete output in "
            "this reply - do not promise to 'send later' or ask for approval before drafting."
        )

    def _infer_work_role(self, message: str) -> str | None:
        m = (message or "").lower()
        for role, signals in _REQUEST_ROLE_SIGNALS:
            if any(s in m for s in signals):
                return role
        return None

    def _find_colleague(self, department_id: str | None, role: str) -> dict | None:
        if not department_id:
            return None
        for node in self._agents.get_by_department(department_id):
            if (node.get("role") or "").lower() == role.lower():
                return node
        return None

    def _check_referral(self, emp: dict, user_message: str, mode: str,
                        cls: dict | None = None) -> str | None:
        """If the work request belongs to another specialist, decline politely."""
        if mode != "work":
            return None

        my_role = (emp.get("role") or "").lower()

        if cls is not None:
            # The LLM already judged ownership against the live roster - trust it.
            # null means "keep it"; keyword maps don't get to override that.
            needed = cls.get("belongs_to_role")
        else:
            # Legacy keyword fallback (classification unavailable this turn).
            needed = self._infer_work_role(user_message)
            m = (user_message or "").lower()
            # Paid-ads specialists: generic "write content" without ad context → content writer
            if not needed and my_role in _PAID_ADS_ROLES:
                wants_content = any(h in m for h in _GENERIC_CONTENT_HINTS)
                ads_context = any(h in m for h in _ADS_CONTEXT_HINTS)
                if wants_content and not ads_context:
                    needed = "content_writer"

        if not needed or needed == my_role:
            return None

        colleague = self._find_colleague(emp.get("department_id"), needed)
        return self._generate_referral_reply(emp, colleague, needed, user_message)

    def _reply_language_instruction(self, user_message: str) -> str:
        """Tell the LLM to mirror how the founder wrote - language AND script.

        No sniffing: the reply model reads the message anyway and mirrors it by
        principle better than a script check could. The earlier version forced Roman
        letters even when the founder wrote Devanagari, overriding a choice that was
        theirs to make.
        """
        return (
            "LANGUAGE: Mirror the founder's language AND the script they wrote in. "
            "Hinglish - Hindi in Roman letters - is its own register: answer it in Roman "
            "letters and never convert them into Devanagari. If they wrote Devanagari, "
            "reply in Devanagari. If English, natural English. Match their casual/formal tone."
        )

    def _llm_in_character(
        self,
        emp: dict,
        user_message: str,
        extra_instruction: str,
        *,
        max_tokens: int = 450,
        model: str | None = None,
    ) -> str:
        persona = (emp.get("system_prompt") or "").strip()
        name = emp.get("name") or "Agent"
        role = (emp.get("role") or "specialist").replace("_", " ")
        lang = self._reply_language_instruction(user_message)
        system = (
            f"{persona}\n\nYou are {name}, the {role}, talking 1:1 with your founder.\n"
            f"{extra_instruction}\n{lang}\n"
            "Sound human - your own personality, not a policy bot. "
            "No markdown, no **bold**, no bullet lists. Never say 'I am an AI.'\n"
            "Read the room: if the founder is repeating an ask, correcting you, or sounding "
            "frustrated, that means your last answer missed - stop, name what you got wrong, "
            "and fix THAT (one clarifying question or a changed approach). Never plough on "
            "with more of the same."
        )
        # 1:1 replies carry the read-the-room burden - default to the strong model;
        # callers may still pass the fast model for cosmetic/report paths.
        llm_model = model or _GROQ_MODEL
        try:
            resp = get_groq().chat.completions.create(
                model=llm_model,
                messages=[
                    {"role": "system", "content": system[:8000]},
                    {"role": "user", "content": user_message},
                ],
                temperature=0.55,
                max_tokens=max_tokens,
            )
            text = (resp.choices[0].message.content or "").strip()
            if text:
                return text
        except Exception as e:
            log.warning(f"employee in-character reply failed [{name}]: {e}")
        return ""

    def _generate_referral_reply(
        self,
        emp: dict,
        colleague: dict | None,
        needed_role: str,
        user_message: str,
    ) -> str:
        my_role = (emp.get("role") or "specialist").replace("_", " ")
        their_role = needed_role.replace("_", " ")
        their_name = (colleague or {}).get("name")

        if their_name:
            who = f"{their_name} ({their_role})"
            route = f"Suggest they message {their_name} from Departments, or ask Alex to loop them in."
        else:
            who = f"someone on the team who handles {their_role}"
            route = "Suggest they ask Alex to connect them with the right person."

        instruction = (
            f"They asked you to do work that is NOT what you do - you focus on {my_role}, "
            f"but this needs {their_role}.\n"
            f"Decline naturally in your own words. Make it clear you noticed this isn't your expertise. "
            f"Point them to {who}. {route}\n"
            "Do NOT use stiff phrases like 'outside my lane', 'that is not my area', or template formatting. "
            "2-4 short sentences, like a real colleague talking."
        )
        reply = self._llm_in_character(emp, user_message, instruction)
        if reply:
            return reply

        # Minimal fallback - still mirrors language, no corporate template
        lang_inst = self._reply_language_instruction(user_message)
        if "Hinglish" in lang_inst or "Roman" in lang_inst:
            if their_name:
                return (
                    f"Arre ye mera kaam nahi hai - main {my_role} hoon. "
                    f"Content ke liye {their_name} se baat karo, ya Alex se bolo connect kar de."
                )
            return f"Ye mera area nahi hai - {their_role} wale ko dhundho, ya Alex se poochho."
        if their_name:
            return (
                f"Honestly that's not really what I do - I'm on {my_role}. "
                f"{their_name} is your person for this. Message them from Departments or ping Alex."
            )
        return f"That's more of a {their_role} thing - I'm {my_role}. Ask Alex to hook you up with the right teammate."

    # ── Anti-hallucination / integration grounding (direct chat only) ─────────

    @staticmethod
    def _conversation_blob(history: list, user_message: str) -> str:
        parts = [(m.get("content") or "") for m in (history or [])[-8:]]
        parts.append(user_message or "")
        return "\n".join(p for p in parts if p)

    def _has_execution_proof(self, status: dict | None) -> bool:
        if not status:
            return False
        for wf in status.get("active_workflows") or []:
            for step in wf.get("steps") or []:
                step_l = str(step).lower()
                if ("publish" in step_l or "launch" in step_l or "sent" in step_l) and "done" in step_l:
                    return True
        for a in status.get("recent_actions") or []:
            at = (a.get("action_type") or "").lower()
            summary = (a.get("summary") or "").lower()
            if any(k in at or k in summary for k in ("published", "launched", "posted", "sent_live", "campaign_live")):
                return True
        return False

    def _build_chat_context(
        self,
        history: list,
        status: dict | None,
        emp: dict,
        mode: str,
        company_id: str | None = None,
        user_message: str = "",
        *,
        requester: dict | None = None,
    ) -> str:
        if requester:
            scope = ", ".join(requester.get("departments") or []) or "their own department"
            kind = ("manages and approves the work of" if requester.get("approver")
                    else "works in")
            lines = [
                f"DIRECT CHAT MODE: {requester['name']}, a teammate who {kind} {scope}, is "
                "speaking with you 1:1 (not via Alex). They are not the founder.",
                f"They direct {scope} and nothing else. Do what they ask with your own team. "
                "When something needs another department, say so plainly and tell them it "
                "goes through the workspace owner - do not bring that department in yourself.",
                f"You are {emp.get('name')}, role: {emp.get('role')}.",
            ]
        else:
            lines = [
                "DIRECT CHAT MODE: The founder is speaking with you 1:1 (not via Alex).",
                f"You are {emp.get('name')}, role: {emp.get('role')}.",
            ]
        if company_id:
            convo = self._conversation_blob(history, user_message)
            block = ig.format_integration_block(
                self._integrations, company_id, convo, emp.get("role"),
            )
            lines.extend(["", block])
        if mode == "casual":
            lines.append(
                "The founder sent a greeting or small talk. Reply warmly and briefly (1-3 sentences). "
                "Do NOT mention tasks, workflows, past campaigns, or status unless they asked."
            )
        elif mode == "chat":
            lines.append(
                "Have a natural conversation. If they want campaign/ad work and already gave "
                "goal, geo, or budget in the thread - stop interviewing them; say you'll build "
                "it now (next message should trigger your tools). Never use numbered question lists. "
                "At most ONE short question if something critical is missing."
            )
        elif mode == "status":
            lines.extend([
                "They asked about your status. Answer from STATUS DATA only - do not invent.",
                "",
                "STATUS DATA:",
                json.dumps(status or {}, default=str)[:4000],
            ])
        else:  # work
            lines.extend([
                "They gave you work to do - but ONLY if it matches YOUR role.",
                "If it's outside your expertise, decline and name the right teammate (do not do their job).",
                "Use your tools and produce a real deliverable NOW (structure, keywords, copy, files).",
                "Do NOT ask a long list of intake questions - thread already has goals/budget/geo.",
                "Do NOT say you'll send a proposal later; deliver in this turn.",
                "Ground yourself in STATUS DATA if helpful - do not invent metrics.",
                "",
                "STATUS DATA:",
                json.dumps(status or {}, default=str)[:4000],
            ])
        if history:
            lines.append("\nRECENT CONVERSATION:")
            for msg in history[-12:]:
                sent_by = (msg.get("metadata") or {}).get("sent_by")
                who = (sent_by or "Founder") if msg.get("role") == "user" else "You"
                lines.append(f"{who}: {(msg.get('content') or '')[:400]}")
        return "\n".join(lines)

    def _run_conversational(self, emp: dict, user_message: str, context: str) -> str:
        """Lightweight chat - no tool-forcing, no 'TASK: do the work' framing."""
        lang = self._reply_language_instruction(user_message)
        instruction = (
            f"{context}\n{lang}\n"
            "Reply naturally in your own voice - not a template."
        )
        reply = self._llm_in_character(emp, user_message, instruction)
        if reply:
            return reply
        low = (user_message or "").lower()
        if any("\u0900" <= c <= "\u097f" for c in user_message or "") or len(
            set(low.split()) & _HINGLISH_WORDS
        ) >= 2:
            return "Hey! Batao kya help chahiye?"
        return "Hey! What can I help you with?"

    def _format_status_reply(self, emp: dict, status: dict | None) -> str:
        """Instant status from real DB data - no LLM wait."""
        status = status or {}
        name = emp.get("name") or "I"
        role = (emp.get("role") or "specialist").replace("_", " ")
        avail = status.get("availability", "idle")

        if avail == "active":
            opener = f"Hey - {name} ({role}). I'm actively on something right now."
        elif avail == "has_tasks":
            opener = f"Hi, it's {name}. I've got open tasks but no live workflow at the moment."
        else:
            opener = f"Hey - {name} here. I'm free right now, nothing blocking me."

        parts = [opener]
        wfs = status.get("active_workflows") or []
        if wfs:
            parts.append("\nCurrently working on:")
            for wf in wfs[:3]:
                parts.append(f"- {wf.get('workflow') or 'workflow'} ({wf.get('status')})")
                for step in (wf.get("steps") or [])[:2]:
                    parts.append(f"  · {step}")

        unfinished = [
            t for t in (status.get("tasks") or [])
            if (t.get("status") or "").lower() not in ("done", "completed", "cancelled")
        ]
        # Work handed back is not open work: it is waiting on the founder, and calling it
        # "open" had Reese listing a keyword map she finished days ago as still on her plate.
        open_tasks = [t for t in unfinished if not t.get("handed_back")]
        handed_back = [t for t in unfinished if t.get("handed_back")]
        if open_tasks:
            parts.append("\nOpen tasks:")
            for t in open_tasks[:5]:
                parts.append(f"- {t.get('title')} [{t.get('status')}]")
        if handed_back:
            parts.append("\nHanded back - waiting for your review:")
            for t in handed_back[:5]:
                parts.append(f"- {t.get('title')}")

        actions = status.get("recent_actions") or []
        if actions:
            parts.append("\nLast work:")
            for a in actions[:4]:
                summary = a.get("summary") or a.get("action_type") or "activity"
                parts.append(f"- {summary}")

        # What they LEARNED, not the record of each task they were given: those echo the
        # task's own instructions ("Execute ONLY the assigned mission step…") back at the
        # founder, under a heading that promised memories.
        import re as _re
        mems = [m for m in (status.get("recent_memory") or [])
                if (m.get("memory_type") or "") != "agent_work"]
        lines = []
        for m in mems:
            content = _re.sub(r"^[a-z_ ]+ learning:\s*", "", (m.get("content") or "").strip())
            if content:
                lines.append(f"- {content[:180]}")
        if lines:
            parts.append("\nWhat I remember:")
            parts.extend(lines[:4])

        if not wfs and not open_tasks and not actions and avail == "idle":
            parts.append(
                "\nNo recent workflow activity on my side - ask me to start something, "
                "or ping Alex for a team-wide update."
            )
        return "\n".join(parts)

    def _run_agent(self, company_id: str, emp: dict, user_message: str, context: str,
                   *, said: str = "", history: list | None = None,
                   requester: dict | None = None) -> tuple[str, object | None]:
        """Run the employee on this task. Returns the reply and the job file it worked from.

        `said` is what the founder actually typed. The task above it is a synthesis of the
        conversation, which is useful to work from and is NOT what was asked - so the
        original goes into the job file and travels to anyone this employee delegates to
        or consults (agents/job_file.py).
        """
        node = {k: emp[k] for k in emp if k != "department"}
        agent = agent_for(company_id, node)
        from app.agents.job_file import JobFile
        # The departments this person may direct travel with the work (agents/base.py
        # carries them to every teammate it reaches). None is the founder: no limit.
        agent._human_departments = (
            list(requester.get("department_ids") or []) if requester else None
        )
        who = requester["name"] if requester else "the founder"
        agent._job = JobFile.open(
            said or user_message,
            requested_by=f"{who}, talking directly to {emp.get('name') or 'them'}",
            history=history or [],
            prior=JobFile.latest_persisted(history or []),
        )
        try:
            result = agent.run(user_message, context=context)
            out = (result.get("output") or "").strip() or "I couldn't respond right now - try again."
            return out, agent._job
        except Exception as e:
            log.error(f"employee chat failed [{emp.get('name')}]: {e}")
            return "Something went wrong on my side. Please try again in a moment.", None

    # ── Status (Phase 2) ──────────────────────────────────────────────────────

    def get_status(self, company_id: str, employee_id: str) -> dict:
        key = (company_id, employee_id)
        now = datetime.now(timezone.utc).timestamp()
        cached = _status_cache.get(key)
        if cached and (now - cached[0]) < _STATUS_CACHE_TTL_SEC:
            return cached[1]

        data = self._build_status(company_id, employee_id)
        _status_cache[key] = (now, data)
        return data

    def _build_status(self, company_id: str, employee_id: str) -> dict:
        emp = self._assert_employee(company_id, employee_id)
        role = (emp.get("role") or "").lower()
        name = emp.get("name") or ""
        dept = emp.get("department") or {}

        active_workflows = self._active_workflows(company_id, role, name)
        recent_audit = self._recent_audit(company_id, role, name, limit=12)
        tasks = self._related_tasks(company_id, name, role)
        # More than are shown: the reply keeps only learnings, and a run of work records
        # (each one an echo of the task it was given) would otherwise crowd them all out.
        memories = self._memory.get_agent_memory(company_id, employee_id, limit=12)
        is_director = "director" in role or emp.get("node_type") == "director"
        this_week = self._mission_steps(company_id, name, dept.get("name") or "", is_director)
        recent_activity = self._recent_activity(company_id, name)

        summary = "idle"
        if active_workflows:
            summary = "active"
        elif (any(t.get("status") in ("pending", "in_progress") and not t.get("handed_back")
                  for t in tasks)
              or any(s.get("status") in ("pending", "in_progress") for s in this_week)):
            summary = "has_tasks"
        elif any(s.get("status") == "done" for s in this_week) or recent_activity:
            summary = "delivered"

        return {
            "employee_id": employee_id,
            "name": name,
            "role": role,
            "department": dept.get("name"),
            "availability": summary,
            "active_workflows": active_workflows,
            "tasks": tasks[:8],
            # This week's plan: a director answers for the whole team's week, anyone else for
            # the parts of it named as theirs. Without this a director whose team had finished
            # three steps that morning reported "idle - no work queued".
            "this_week": this_week,
            "recent_activity": recent_activity,
            "recent_actions": recent_audit,
            "recent_memory": [
                {"content": (m.get("content") or "")[:200], "at": m.get("created_at"),
                 "memory_type": m.get("memory_type")}
                for m in memories
            ],
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    def _active_workflows(self, company_id: str, role: str, name: str) -> list[dict]:
        out: list[dict] = []
        try:
            runs = self._workflows.list_runs(company_id, limit=25)
        except Exception:
            return out
        for run in runs:
            if (run.get("status") or "") not in _ACTIVE_RUN_STATUSES:
                continue
            state = run.get("state") or {}
            steps = state.get("steps") or {}
            hits: list[str] = []
            for sid, info in steps.items():
                step_role = (info.get("role") or "").lower()
                step_agent = (info.get("agent") or "").lower()
                if step_role == role or (name and name.lower() in step_agent):
                    st = info.get("status") or "pending"
                    if st in ("running", "waiting", "done"):
                        label = info.get("summary") or info.get("output") or sid
                        hits.append(f"{sid} ({st}): {str(label)[:120]}")
            if hits:
                out.append({
                    "run_id": run.get("id"),
                    "workflow": run.get("template_slug") or run.get("template_name"),
                    "status": run.get("status"),
                    "steps": hits[:5],
                })
        return out[:5]

    @staticmethod
    def _mission_steps(company_id: str, name: str, department: str, is_director: bool) -> list[dict]:
        """This week's plan steps for this employee - or, for a director, for their team."""
        try:
            from app.repositories.initiative_repository import InitiativeRepository
            repo = InitiativeRepository()
            initiatives = repo.active(company_id, limit=20) or []
            steps_by = repo.steps_for([str(i["id"]) for i in initiatives]) if initiatives else {}
        except Exception as e:
            log.debug(f"plan steps unavailable for the report: {e}")
            return []
        names = {str(i["id"]): i.get("name") for i in initiatives}
        owner_line = re.compile(r"^This part of the week is (?P<who>[^\n()]+?)['’]s ", re.IGNORECASE)
        out: list[dict] = []
        for initiative_id, steps in (steps_by or {}).items():
            for s in steps or []:
                if department and str(s.get("owner") or "").casefold() != department.casefold():
                    continue
                m = owner_line.match(str(s.get("brief") or "").strip())
                who = m.group("who").strip() if m else None
                if not is_director and (not who or who.casefold() != (name or "").casefold()):
                    continue
                out.append({"plan": names.get(str(initiative_id)), "step": s.get("title"),
                            "status": s.get("status"), "due_date": s.get("due_date"), "done_by": who})
        out.sort(key=lambda s: str(s.get("due_date") or ""))
        return out[:12]

    @staticmethod
    def _recent_activity(company_id: str, name: str, limit: int = 10) -> list[dict]:
        """What the Activity page records this employee doing."""
        if not name:
            return []
        try:
            from app.db.client import supabase
            from app.services.company.activity_log import ACTIONS
            rows = (supabase.table("activity_log").select("action,entity_title,created_at")
                    .eq("company_id", company_id).eq("actor_name", name)
                    .order("created_at", desc=True).limit(limit).execute().data or [])
        except Exception as e:      # before migration 137 there is no table
            log.debug(f"activity for the report unavailable: {e}")
            return []
        return [{"did": ACTIONS.get(r.get("action"), (r.get("action"), ""))[0],
                 "what": r.get("entity_title"), "at": r.get("created_at")} for r in rows]

    def _recent_audit(self, company_id: str, role: str, name: str, *, limit: int) -> list[dict]:
        rows = self._audit.list_for_company(company_id, limit=40)
        out: list[dict] = []
        role_l = role.lower()
        name_l = (name or "").lower()
        for r in rows:
            actor = (r.get("actor_name") or "").lower()
            summary = (r.get("summary") or "").lower()
            payload = json.dumps(r.get("payload") or {}).lower()
            if name_l and name_l in actor:
                match = True
            elif role_l and (role_l in summary or role_l in payload):
                match = True
            else:
                match = False
            if not match:
                continue
            out.append({
                "action_type": r.get("action_type"),
                "summary": r.get("summary"),
                "at": r.get("created_at"),
            })
            if len(out) >= limit:
                break
        return out

    def _related_tasks(self, company_id: str, name: str, role: str) -> list[dict]:
        try:
            rows = self._tasks.get_by_company(company_id)
        except Exception:
            return []
        out: list[dict] = []
        name_l = (name or "").lower()
        role_l = role.replace("_", " ")
        for t in rows:
            assignee = (t.get("assigned_to") or "").lower()
            title = (t.get("title") or "").lower()
            if (name_l and (name_l in assignee or name_l in title)) or (role_l and role_l in title):
                out.append({
                    "id": t.get("id"),
                    "title": t.get("title"),
                    "status": t.get("status"),
                    "due_date": t.get("due_date"),
                    "handed_back": _handed_back(t),
                })
        return out[:10]

    # ── Report (Phase 2) ────────────────────────────────────────────────────

    def get_report(self, company_id: str, employee_id: str) -> dict:
        emp = self._assert_employee(company_id, employee_id)
        status = self.get_status(company_id, employee_id)
        report = self._llm_report(emp, status)
        return {
            "employee_id": employee_id,
            "name": emp.get("name"),
            "role": emp.get("role"),
            "report": report,
            "status": status,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    def _llm_report(self, emp: dict, status: dict, *, fast: bool = False) -> str:
        prompt = (
            f"Write a concise status report AS {emp.get('name')} ({emp.get('role')}) "
            "speaking directly to the founder. Sections: What I'm working on, "
            "What's done, Blockers, What's next. Only use facts from STATUS JSON. "
            "If idle, say so honestly. Plain text, short paragraphs, under 180 words."
        )
        model = _FAST_MODEL if fast else _GROQ_MODEL
        max_tok = 350 if fast else 500
        try:
            resp = get_groq().chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": json.dumps(status, default=str)[:5000]},
                ],
                temperature=0.25,
                max_tokens=max_tok,
            )
            text = (resp.choices[0].message.content or "").strip()
            if text:
                return text
        except Exception as e:
            log.warning(f"employee report LLM failed: {e}")
        avail = status.get("availability", "idle")
        return (
            f"I'm {emp.get('name')} ({emp.get('role')}). Current status: {avail}. "
            f"Active workflows: {len(status.get('active_workflows') or [])}. "
            f"Open tasks: {len([t for t in (status.get('tasks') or []) if t.get('status') != 'done' and not t.get('handed_back')])}."
        )

    # ── Team standup (Phase 3) ────────────────────────────────────────────────

    def team_standup(self, company_id: str, department_id: str | None = None) -> dict:
        if department_id:
            dept = self._agents.get_department(department_id)
            if not dept or dept.get("company_id") != company_id:
                raise ValueError("Department not found")
            departments = [dept]
        else:
            departments = self._list_company_departments(company_id)

        members: list[dict] = []
        for dept in departments:
            for emp in self._agents.get_by_department(dept["id"]):
                eid = emp.get("id")
                if not eid:
                    continue
                status = self.get_status(company_id, eid)
                snippet = self._llm_report(emp, status, fast=True)[:600]
                members.append({
                    "employee_id": eid,
                    "name": emp.get("name"),
                    "role": emp.get("role"),
                    "department": dept.get("name"),
                    "availability": status.get("availability"),
                    "report": snippet,
                })

        summary = self._synthesize_standup(members)
        return {
            "department_id": department_id,
            "member_count": len(members),
            "members": members,
            "summary": summary,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    def _list_company_departments(self, company_id: str) -> list[dict]:
        try:
            res = (
                self._agents._db.table("departments")
                .select("id, name, company_id")
                .eq("company_id", company_id)
                .execute()
            )
            return res.data or []
        except Exception:
            return []

    def _synthesize_standup(self, members: list[dict]) -> str:
        if not members:
            return "No team members found."
        lines = []
        for m in members:
            lines.append(
                f"**{m.get('name')}** ({m.get('role')}, {m.get('availability')}):\n"
                f"{m.get('report', '')[:500]}"
            )
        body = "\n\n".join(lines)
        try:
            resp = get_groq().chat.completions.create(
                model=_GROQ_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are Alex, Chief of Staff. Synthesize this team standup for the founder. "
                            "Highlight: who is active, who is blocked, what needs founder approval, "
                            "top 3 priorities. Concise, actionable, under 250 words."
                        ),
                    },
                    {"role": "user", "content": body[:8000]},
                ],
                temperature=0.3,
                max_tokens=600,
            )
            text = (resp.choices[0].message.content or "").strip()
            if text:
                return text
        except Exception as e:
            log.warning(f"standup synthesis failed: {e}")
        return body[:2000]
