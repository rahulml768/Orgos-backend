from app.agents.ceo.agent import CeoAgent
from app.agents.reply_fallback import fallback_reply_from_actions
import json
import re
from app.repositories.chat_repository import ChatSessionRepository, ChatMessageRepository
from app.repositories.integration_repository import IntegrationRepository
from app.services.workflow.workflow_service import WorkflowService
from app.utils.provider_utils import is_provider_connected, normalize_provider
from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger(__name__)

DRAFT_TYPES = {"tool_action_draft"}
SUGGEST_TYPES = {"connect_tool_suggestion"}
WORKFLOW_INTAKE_TYPES = {"workflow_intake"}
HIRE_TERMS_INTAKE_TYPES = {"hire_terms_intake"}
HIRING_PROCESS_INTAKE_TYPES = {"hiring_process_intake"}
WORKFLOW_PLAN_TYPES = {"workflow_plan"}
WORKFLOW_STARTED_TYPES = {"workflow_started"}

_CONNECT_CMD_RE = re.compile(
    r"^(?:please\s+)?connect\s+([a-z0-9][a-z0-9_]*)",
    re.IGNORECASE,
)

# Frontend embeds attached images as "📷 Attached image: NAME\n⟦IMGDATA:<data-url>⟧".
# We turn each into a text description up front so the (text-only) agent loop and
# any delegated specialist can actually act on the image.
_IMG_MARKER_RE = re.compile(r"📷 Attached image: (.+?)\n⟦IMGDATA:(.+?)⟧", re.S)


def _process_image_attachments(user_message: str) -> str:
    """Replace embedded image markers with a text description (via Gemini vision).
    Blocking - call via asyncio.to_thread. No-op when no image is attached."""
    if "⟦IMGDATA:" not in (user_message or ""):
        return user_message
    from app.core.vision import describe_image

    def _repl(m: "re.Match") -> str:
        name = (m.group(1) or "image").strip()
        data = (m.group(2) or "").strip()
        desc = describe_image(data)
        return f'[Attached image "{name}" - what it shows: {desc}]'

    try:
        return _IMG_MARKER_RE.sub(_repl, user_message)
    except Exception as e:
        log.warning(f"image attachment processing failed: {e}")
        # Strip the huge data URL so it never reaches the model / DB.
        return _IMG_MARKER_RE.sub(lambda m: f'[Attached image "{m.group(1).strip()}"]', user_message)


# Frontend embeds a spreadsheet as "📊 Attached spreadsheet: NAME\n⟦SHEETDATA:<base64>⟧".
# Same idea as images: the raw bytes must never reach the model or the DB - we parse them
# server-side into a pandas-computed profile and leave only that in the message.
_SHEET_MARKER_RE = re.compile(r"📊 Attached spreadsheet: (.+?)\n⟦SHEETDATA:(.+?)⟧", re.S)


def _process_spreadsheet_attachments(user_message: str) -> str:
    """Replace an embedded spreadsheet with a real profile (columns, exact stats, sample
    rows) + a file_id the analyze_spreadsheet tool can query. Blocking - run in a thread."""
    if "⟦SHEETDATA:" not in (user_message or ""):
        return user_message
    import base64
    from app.services.analytics.spreadsheet_service import profile_bytes

    def _repl(m: "re.Match") -> str:
        name = (m.group(1) or "spreadsheet").strip()
        b64 = (m.group(2) or "").strip()
        try:
            raw = base64.b64decode(b64)
        except Exception:
            return f'[Attached spreadsheet "{name}" - could not be decoded]'
        res = profile_bytes(name, raw)
        if not res.get("success"):
            return f'[Attached spreadsheet "{name}" - {res.get("error")}]'
        return f"[Attached spreadsheet - real data profile below]\n{res['profile']}"

    try:
        return _SHEET_MARKER_RE.sub(_repl, user_message)
    except Exception as e:
        log.warning(f"spreadsheet attachment processing failed: {e}")
        return _SHEET_MARKER_RE.sub(
            lambda m: f'[Attached spreadsheet "{m.group(1).strip()}"]', user_message)


def _connect_command_fast_path(
    user_message: str,
    integrations,
    company_id: str,
) -> tuple[str, list[dict]] | None:
    """Instant reply when user explicitly asks to connect a provider."""
    m = _CONNECT_CMD_RE.match((user_message or "").strip())
    if not m:
        return None
    provider = normalize_provider(m.group(1))
    if not provider:
        return None
    label = provider.replace("_", " ").title()
    if is_provider_connected(integrations, company_id, provider):
        return (
            f"{label} is already connected. What should I do with it?",
            [],
        )
    return (
        f"Tap **Connect {label}** below - once it's linked I'll pick up where we left off.",
        [{
            "type": "connect_tool_suggestion",
            "provider": provider,
            "reason": "You asked to connect this integration",
        }],
    )


# Bare greetings/acks shouldn't become the literal chat title (used to produce
# sidebar entries literally named "hi", "hy", "ok" - indistinguishable from
# each other). Only used when the LLM title call itself is unavailable.
_GREETING_TITLES = {
    "hi", "hey", "hii", "hiii", "hy", "hyy", "hello", "yo", "sup",
    "ok", "okay", "thanks", "thank you", "test",
}


def _fallback_title(user_message: str) -> str:
    t = (user_message or "").strip().replace("\n", " ")
    if not t or t.strip("!.? ").lower() in _GREETING_TITLES:
        return "New Chat"
    return (t[:50] + "…") if len(t) > 50 else t


def _generate_session_title(user_message: str, reply: str) -> str:
    msg = (user_message or "").strip()
    if not msg:
        return "New chat"
    try:
        from app.agents.ceo.agent import GROQ_MODEL, _llm_call, _use_primary_provider
        resp = _llm_call(
            _use_primary_provider(),
            model=GROQ_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Generate a short, specific chat title (3-6 words) for this conversation. "
                        "Capture the topic/intent, not a greeting. Title Case. No quotes, no emoji, "
                        "no trailing punctuation. If there is no real topic yet (just a greeting), "
                        "return 'New chat'."
                    ),
                },
                {
                    "role": "user",
                    "content": f"User: {msg[:600]}\nAssistant: {(reply or '')[:600]}",
                },
            ],
            temperature=0.2,
            max_tokens=20,
        )
        title = (resp.choices[0].message.content or "").strip().strip('"').strip("'")
        if title:
            # The LLM explicitly flags "just a greeting, no real topic yet" by
            # returning this literal string - respect that signal instead of
            # falling through to the raw message text below (which produced
            # sidebar entries literally titled "hi", "hy", etc.).
            if title.lower() == "new chat":
                return "New Chat"
            return title[:60]
    except Exception:
        pass
    return _fallback_title(msg)


def _capture_turn(company_id: str, user_message: str, reply: str) -> None:
    """Feed the finished turn to memory capture, off the response path.

    Without this the extraction in MemoryIngestService never runs, and everything
    downstream of it goes quiet: the knowledge graph stops learning who's who, no
    decision is recorded unless someone says the word, and a date mentioned in
    passing ("demo day is the 27th") is never stored as a dated event - so nothing
    can notice it approaching later. Fire-and-forget in a daemon thread: capture is
    a side benefit of the turn and must never slow it down or fail it.
    """
    text = f"User: {(user_message or '').strip()}\nAssistant: {(reply or '').strip()}"
    if len(text.strip()) < 60:
        return

    def _work():
        try:
            from app.services.memory.memory_ingest_service import MemoryIngestService
            counts = MemoryIngestService().ingest(company_id, text, source="conversation")
            if counts and any(counts.values()):
                log.info(f"memory capture: {counts}")
        except Exception as e:
            log.debug(f"memory capture skipped: {e}")

    import threading
    threading.Thread(target=_work, daemon=True).start()


def _collect_connect_suggestions(actions: list, integrations, company_id: str) -> list[dict]:
    """Deduplicate connect suggestions, drop already-connected providers."""
    seen: set[str] = set()
    out: list[dict] = []
    for a in actions:
        if a.get("type") not in SUGGEST_TYPES:
            continue
        provider = normalize_provider(a.get("provider") or "")
        if not provider or provider in seen:
            continue
        if is_provider_connected(integrations, company_id, provider):
            continue
        seen.add(provider)
        out.append({
            "type": "connect_tool_suggestion",
            "provider": provider,
            "reason": a.get("reason") or f"To use {provider.replace('_', ' ')}",
        })
    return out


def _find_pending_workflow_plan(messages: list) -> tuple[dict | None, str | None]:
    for m in reversed(messages):
        if m.get("role") != "assistant":
            continue
        pr = (m.get("metadata") or {}).get("pending_workflow_plan")
        if pr and pr.get("plan_id"):
            return pr, m.get("id")
    return None, None


def _find_pending_workflow_intake(messages: list) -> tuple[dict | None, str | None]:
    for m in reversed(messages):
        if m.get("role") != "assistant":
            continue
        pr = (m.get("metadata") or {}).get("pending_workflow_intake")
        if pr and pr.get("slug"):
            return pr, m.get("id")
    return None, None


def _augment_user_message(user_message: str, history: list) -> str:
    pending, _ = _find_pending_workflow_intake(history)
    if not pending:
        return user_message
    missing = pending.get("missing_fields") or []
    need = ", ".join(f.get("label") or f.get("key", "") for f in missing)
    partial = pending.get("inputs_partial") or {}
    return (
        f"[WORKFLOW INTAKE - '{pending.get('name')}' ({pending.get('slug')}). "
        f"Still need: {need}. Collected: {json.dumps(partial)}]\n\n"
        f"{user_message}"
    )


def _slide_deck_delivered(actions: list) -> bool:
    """True when this turn already produced slide image assets."""
    import re
    slide_re = re.compile(r"slide[_-]?\d", re.I)

    def has_slide_asset(assets: list | None) -> bool:
        for asset in assets or []:
            if slide_re.search((asset.get("platform") or "")):
                return True
        return False

    for a in actions:
        if a.get("type") != "department_delegated":
            continue
        if has_slide_asset(a.get("assets")):
            return True
        for d in a.get("delegations") or []:
            if has_slide_asset(d.get("assets")):
                return True
    return False


def _typed_actions(actions: list) -> list:
    """Drop empty/malformed tool actions so a missing `type` cannot kill the stream."""
    return [a for a in (actions or []) if isinstance(a, dict) and a.get("type")]


def _attach_job_file(meta: dict, agent) -> dict:
    """Keep this turn's job file on the assistant message.

    It is what a follow-up needs and cannot otherwise get: the founder's next message is
    often a correction ("shorter", "not that angle") that means nothing without the
    decisions it is correcting, and the specialists who made those decisions never see the
    chat. The auto brief is also retained when no specialist added a job-file note.
    """
    job = getattr(agent, "_job", None)
    if job is None:
        return meta
    try:
        data = job.to_persist()
        if data.get("entries") or data.get("auto_brief"):
            meta["job_file"] = data
    except Exception as e:
        log.warning(f"job file persist failed: {e}")
    return meta


def _with_employees(rows: list[dict]) -> None:
    """Name, role, team and portrait on every employee thread in a session list - one read.

    The list carried only `employee_id`, so a chat with Reese opened from a reload, a link or
    the history panel had nothing to say who it was with: "Chat with Team member", a "T" for a
    face, "Message team member…". The name existed only in the response that created the
    session, and the first list refresh replaced it.
    """
    ids = sorted({str(r["employee_id"]) for r in rows if r.get("employee_id")})
    if not ids:
        return
    try:
        from app.data.agent_avatars import avatar_slug
        from app.db.client import supabase
        people = {str(e["id"]): e for e in (
            supabase.table("department_employees").select("id, name, role, departments(name)")
            .in_("id", ids).execute().data or [])}
    except Exception as e:
        log.warning(f"chat sessions: employee details unavailable: {e}")
        return
    for row in rows:
        emp = people.get(str(row.get("employee_id") or ""))
        if emp:
            row["employee_name"] = emp.get("name")
            row["employee_role"] = emp.get("role")
            row["department_name"] = (emp.get("departments") or {}).get("name")
            row["employee_avatar"] = avatar_slug(emp.get("role"), emp.get("name"))


def _build_assistant_metadata(
    actions: list,
    integrations,
    company_id: str,
    user_message: str,
) -> dict:
    actions = _typed_actions(actions)
    pending_action = next((a for a in actions if a["type"] in DRAFT_TYPES), None)
    connect_suggestions = _collect_connect_suggestions(actions, integrations, company_id)
    connect_suggestion = connect_suggestions[0] if connect_suggestions else None
    workflow_intake = next((a for a in actions if a["type"] in WORKFLOW_INTAKE_TYPES), None)
    hire_terms_intake = next((a for a in actions if a["type"] in HIRE_TERMS_INTAKE_TYPES), None)
    hiring_process_intake = next(
        (a for a in actions if a["type"] in HIRING_PROCESS_INTAKE_TYPES), None)
    workflow_plan = next((a for a in actions if a["type"] in WORKFLOW_PLAN_TYPES), None)
    workflow_started = next((a for a in actions if a["type"] in WORKFLOW_STARTED_TYPES), None)
    completed_actions = [
        a for a in actions
        if a["type"] not in DRAFT_TYPES | SUGGEST_TYPES | WORKFLOW_INTAKE_TYPES
        | HIRE_TERMS_INTAKE_TYPES | HIRING_PROCESS_INTAKE_TYPES
        | WORKFLOW_PLAN_TYPES | WORKFLOW_STARTED_TYPES
    ]

    meta: dict = {}
    if completed_actions:
        meta["actions"] = completed_actions
    if pending_action:
        meta["pending_action"] = pending_action
    if connect_suggestion:
        meta["connect_suggestion"] = connect_suggestion
    if len(connect_suggestions) > 1:
        meta["connect_suggestions"] = connect_suggestions
    if workflow_intake:
        meta["workflow_intake"] = workflow_intake
        meta["pending_workflow_intake"] = {
            "slug": workflow_intake.get("slug"),
            "name": workflow_intake.get("name"),
            "description": workflow_intake.get("description"),
            "department_id": workflow_intake.get("department_id"),
            "department": workflow_intake.get("department"),
            "missing_fields": workflow_intake.get("missing_fields") or [],
            "input_specs": workflow_intake.get("input_specs") or [],
            "inputs_partial": workflow_intake.get("inputs_partial") or {},
            "original_message": user_message,
        }
    if hire_terms_intake:
        meta["hire_terms_intake"] = hire_terms_intake
        meta["pending_hire_terms_intake"] = {
            "requisition_id": hire_terms_intake.get("requisition_id"),
            "title": hire_terms_intake.get("title"),
            "name": hire_terms_intake.get("name"),
            "description": hire_terms_intake.get("description"),
            "missing_fields": hire_terms_intake.get("missing_fields") or [],
            "input_specs": hire_terms_intake.get("input_specs") or [],
            "original_message": user_message,
        }
    if hiring_process_intake:
        meta["hiring_process_intake"] = hiring_process_intake
        meta["pending_hiring_process_intake"] = {
            "requisition_id": hiring_process_intake.get("requisition_id"),
            "title": hiring_process_intake.get("title"),
            "name": hiring_process_intake.get("name"),
            "description": hiring_process_intake.get("description"),
            "steps": hiring_process_intake.get("steps") or [],
            "original_message": user_message,
        }
    if workflow_plan:
        meta["workflow_plan"] = workflow_plan
        meta["pending_workflow_plan"] = {
            "plan_id": workflow_plan.get("plan_id"),
            "department_id": workflow_plan.get("department_id"),
            "department": workflow_plan.get("department"),
            "name": workflow_plan.get("name"),
            "description": workflow_plan.get("description"),
            "source": workflow_plan.get("source"),
            "slug": workflow_plan.get("slug"),
            "inputs": workflow_plan.get("inputs") or {},
            "input_specs": workflow_plan.get("input_specs") or [],
            "missing_fields": workflow_plan.get("missing_fields") or [],
            "definition": workflow_plan.get("definition") or {},
            "steps": workflow_plan.get("steps") or [],
            "phases": workflow_plan.get("phases") or [],
            "integrations": workflow_plan.get("integrations") or [],
            "original_message": user_message,
        }
    elif connect_suggestions:
        meta["pending_resume"] = {
            "original_message": user_message,
            "providers_needed": [c["provider"] for c in connect_suggestions],
            "providers_connected": [],
            "slide_deck_complete": _slide_deck_delivered(completed_actions),
            "deliverable_complete": any(
                a.get("type") == "department_delegated"
                and a.get("outcome") in ("delivered", "completed", None)
                and (a.get("deliverable") or a.get("assets"))
                for a in completed_actions
            ),
        }
    if workflow_started:
        meta["workflow_started"] = workflow_started
    return meta


def _find_pending_resume(messages: list) -> tuple[dict | None, str | None]:
    """Walk backwards - return (pending_resume dict, message_id) from latest assistant turn."""
    for m in reversed(messages):
        if m.get("role") != "assistant":
            continue
        pr = (m.get("metadata") or {}).get("pending_resume")
        if pr and pr.get("original_message"):
            return pr, m.get("id")
    return None, None


def _build_resume_prompt(
    provider: str,
    pending_resume: dict | None,
    integrations,
    company_id: str,
) -> str:
    original = (pending_resume or {}).get("original_message") or ""
    label = provider.replace("_", " ")
    slides_done = bool((pending_resume or {}).get("slide_deck_complete"))
    deliverable_done = bool((pending_resume or {}).get("deliverable_complete"))

    if provider == "zoom":
        return (
            f"[System: {label} is now connected.]\n"
            "SCOPE - Zoom setup ONLY. The slide deck for this webinar is ALREADY built in this "
            "chat (see earlier messages). Do NOT rebuild slides, do NOT delegate to "
            "presentation_specialist, do NOT generate new slide images or a new deck outline.\n"
            "Your only job: confirm Zoom is connected and briefly explain the user can schedule "
            "or host the webinar on Zoom using the deck already created. One short reply.\n"
            f"Original context (for event title/topic only):\n{original}"
        )

    if provider == "google_slides" and slides_done:
        return (
            f"[System: {label} is now connected.]\n"
            "The slide visuals already exist in this thread. UPDATE the existing deck in Google "
            "Slides - do NOT create a brand-new outline or regenerate all slide images.\n"
            f"Original request:\n{original}"
        )

    if not original:
        return (
            f"[System: {label} is now connected.] "
            "Continue whatever we were working on. Do NOT suggest connecting this tool again."
        )

    still_needed = [
        p for p in (pending_resume or {}).get("providers_needed") or []
        if not is_provider_connected(integrations, company_id, p)
    ]
    if still_needed:
        need_str = ", ".join(p.replace("_", " ") for p in still_needed)
        return (
            f"[System: {label} is now connected. Still need: {need_str}.]\n\n"
            f"Continue my original request (do NOT ask me to connect {label} again):\n{original}"
        )

    if deliverable_done:
        return (
            f"[System: {label} is now connected. Primary deliverable is already done.]\n"
            f"Finish any remaining {label} integration step only - do NOT redo completed work.\n"
            f"Original request:\n{original}"
        )

    return (
        f"[System: All required tools are now connected (including {label}).]\n\n"
        f"Continue and complete my original request:\n{original}"
    )


class ChatService:

    def __init__(self):
        self._sessions = ChatSessionRepository()
        self._messages = ChatMessageRepository()
        self._integrations = IntegrationRepository()
        self._workflows = WorkflowService()

    # ── Sessions ──────────────────────────────────────────────────────────────

    def get_sessions(self, company_id: str, *, limit: int = 20, offset: int = 0,
                     department_ids: list[str] | None = None) -> dict:
        """`department_ids` set means the caller is scoped: only their departments'
        employee threads come back."""
        rows, total = self._sessions.get_by_company(
            company_id, limit=limit, offset=offset, department_ids=department_ids,
        )
        # Which of them is waiting on the founder - see `awaiting_reply`. Sent with the
        # list rather than fetched per row, so the sidebar can mark them on first paint.
        waiting = self._sessions.awaiting_reply([r.get("id") for r in rows])
        for row in rows:
            row["awaiting_you"] = str(row.get("id")) in waiting
        _with_employees(rows)
        return {"sessions": rows, "total": total, "has_more": offset + len(rows) < total}

    def create_session(self, company_id: str) -> dict:
        return self._sessions.create_session(company_id)

    def set_pinned(self, session_id: str, company_id: str, pinned: bool) -> dict | None:
        return self._sessions.set_pinned(session_id, company_id, pinned)

    def session_row(self, session_id: str, company_id: str) -> dict | None:
        """The thread itself - who it is with decides who may use it."""
        try:
            return self._sessions.get_session(session_id, company_id)
        except Exception:
            return None

    def get_session_messages(self, session_id: str, company_id: str) -> list:
        if not self._sessions.belongs_to_company(session_id, company_id):
            return []
        return self._messages.get_by_session(session_id)

    def _link_run_to_session(self, company_id: str, run_id: str, session_id: str) -> None:
        self._workflows.link_chat_session(company_id, run_id, session_id)

    def _persist_workflow_started_message(
        self,
        session_id: str,
        company_id: str,
        started: dict,
        content: str,
    ) -> None:
        if not self._sessions.belongs_to_company(session_id, company_id):
            return
        self._messages.add(
            session_id,
            "assistant",
            content,
            metadata={"workflow_started": started},
        )
        self._sessions.touch(session_id)

    def _maybe_link_workflow_session(self, company_id: str, session_id: str, meta: dict) -> None:
        ws = meta.get("workflow_started") or {}
        run_id = ws.get("run_id")
        if run_id:
            self._link_run_to_session(company_id, run_id, session_id)

    # ── Main send message ─────────────────────────────────────────────────────

    def send_message(
        self,
        company_id: str,
        company: dict,
        user_message: str,
        session_id: str | None = None,
        *,
        requester: dict | None = None,
    ) -> dict:
        # 1. Session
        if session_id:
            if not self._sessions.belongs_to_company(session_id, company_id):
                session_id = None
        if not session_id:
            session = self._sessions.create_session(company_id)
            session_id = session["id"]
            is_new_session = True
        else:
            is_new_session = False

        session_row = self._sessions.get_session(session_id, company_id) if session_id else None
        if session_row and session_row.get("employee_id"):
            from app.core.container import container
            return container.employee_chat.send_message(
                company_id,
                session_row["employee_id"],
                user_message,
                session_id=session_id,
                requester=requester,
            )

        # Convert any attached images to text descriptions (keeps base64 out of the
        # DB/agent - same as the streaming path).
        if "⟦IMGDATA:" in (user_message or ""):
            user_message = _process_image_attachments(user_message)
        if "⟦SHEETDATA:" in (user_message or ""):
            user_message = _process_spreadsheet_attachments(user_message)

        # 2. Let the agent compact history; cutting it here loses the original ask.
        history = self._messages.get_by_session(session_id)
        groq_history = [
            {"role": m["role"], "content": m["content"]}
            for m in history
            if m["role"] in ("user", "assistant")
        ]
        agent_message = _augment_user_message(user_message, history)

        # 3. Run agent - builds its own system prompt with live company data
        agent = CeoAgent(company_id)
        agent._thread_id = session_id
        # What an earlier turn of this conversation already settled (agents/job_file.py).
        from app.agents.job_file import JobFile
        agent._prior_job = JobFile.latest_persisted(history)
        reply, actions = agent.run(company, groq_history, agent_message)

        actions = _typed_actions(actions)

        # 4. Categorise actions
        connect_suggestions = _collect_connect_suggestions(actions, self._integrations, company_id)
        pending_action = next((a for a in actions if a["type"] in DRAFT_TYPES), None)
        connect_suggestion = connect_suggestions[0] if connect_suggestions else None
        workflow_intake = next((a for a in actions if a["type"] in WORKFLOW_INTAKE_TYPES), None)
        hire_terms_intake = next((a for a in actions if a["type"] in HIRE_TERMS_INTAKE_TYPES), None)
        hiring_process_intake = next(
            (a for a in actions if a["type"] in HIRING_PROCESS_INTAKE_TYPES), None)
        workflow_started = next((a for a in actions if a["type"] in WORKFLOW_STARTED_TYPES), None)
        completed_actions = [
            a for a in actions
            if a["type"] not in DRAFT_TYPES | SUGGEST_TYPES | WORKFLOW_INTAKE_TYPES
            | HIRE_TERMS_INTAKE_TYPES | HIRING_PROCESS_INTAKE_TYPES
            | WORKFLOW_PLAN_TYPES | WORKFLOW_STARTED_TYPES
        ]

        # 5. Persist messages
        self._messages.add(session_id, "user", user_message)
        assistant_meta = _attach_job_file(_build_assistant_metadata(
            actions, self._integrations, company_id, user_message,
        ), agent)
        self._messages.add(session_id, "assistant", reply, metadata=assistant_meta)
        self._maybe_link_workflow_session(company_id, session_id, assistant_meta)

        if is_new_session or len(history) == 0:
            title = _generate_session_title(user_message, reply)
            self._sessions.update_title(session_id, title)
        else:
            self._sessions.touch(session_id)

        _capture_turn(company_id, user_message, reply)

        log.info(f"Chat: session={session_id} company={company_id} reply={len(reply)}chars")

        return {
            "session_id":       session_id,
            "message":          reply,
            "role":             "assistant",
            "actions":          completed_actions,
            "pending_action":   pending_action,
            "connect_suggestion": connect_suggestion,
            "connect_suggestions": connect_suggestions or None,
            "workflow_intake": workflow_intake,
            "hire_terms_intake": hire_terms_intake,
            "hiring_process_intake": hiring_process_intake,
            "workflow_started": workflow_started,
        }

    # ── Streaming send message ────────────────────────────────────────────────

    async def send_message_stream(
        self,
        company_id: str,
        company: dict,
        user_message: str,
        session_id: str | None = None,
        documents_enabled: bool = True,
        auto_mode: bool = True,
        local_time: str | None = None,
        confirm_agent_creation: bool = False,
        *,
        persist_user_message: bool = True,
        resume_source_message: str | None = None,
        requester: dict | None = None,
    ):
        """
        Async generator for SSE streaming.
        Yields dicts: {type: session|action|token|done|error}
        Persists messages to DB after stream completes.

        resume_source_message: when auto-resuming after connect, the original user
        request (stored in pending_resume) - used for metadata only.
        """
        # Session setup
        if session_id:
            if not self._sessions.belongs_to_company(session_id, company_id):
                session_id = None
        is_new_session = False
        if not session_id:
            session = self._sessions.create_session(company_id)
            session_id = session["id"]
            is_new_session = True

        session_row = self._sessions.get_session(session_id, company_id)
        if session_row and session_row.get("employee_id"):
            from app.core.container import container
            async for event in container.employee_chat.send_message_stream(
                company_id,
                session_row["employee_id"],
                user_message,
                session_id=session_id,
                requester=requester,
            ):
                yield event
            return

        yield {"type": "session", "session_id": session_id}

        # Turn any attached images into text descriptions BEFORE the agent runs or
        # we store the turn - keeps base64 out of the DB and lets the text-only
        # agent (and delegates) act on the image content.
        if "⟦IMGDATA:" in (user_message or ""):
            import asyncio
            yield {"type": "status", "message": "Looking at your image…"}
            user_message = await asyncio.to_thread(_process_image_attachments, user_message)
        if "⟦SHEETDATA:" in (user_message or ""):
            import asyncio
            yield {"type": "status", "message": "Reading your spreadsheet…"}
            user_message = await asyncio.to_thread(_process_spreadsheet_attachments, user_message)

        if persist_user_message and not resume_source_message:
            fast = _connect_command_fast_path(
                user_message, self._integrations, company_id,
            )
            if fast:
                reply, actions = fast
                if user_message:
                    self._messages.add(session_id, "user", user_message)
                for action in actions:
                    yield {"type": "action", "action": action}
                yield {"type": "token", "content": reply}
                meta = _build_assistant_metadata(
                    actions, self._integrations, company_id, user_message,
                )
                self._messages.add(session_id, "assistant", reply, metadata=meta)
                history = self._messages.get_by_session(session_id)
                self._sessions.touch(session_id)
                if is_new_session or len(history) <= 2:
                    import threading
                    _sid, _msg, _reply, _sessions = session_id, user_message, reply, self._sessions
                    threading.Thread(
                        target=lambda: _sessions.update_title(_sid, _generate_session_title(_msg, _reply)),
                        daemon=True,
                    ).start()
                return

        # Let the agent compact history; cutting it here loses the original ask.
        history = self._messages.get_by_session(session_id)
        groq_history = [
            {"role": m["role"], "content": m["content"]}
            for m in history
            if m["role"] in ("user", "assistant")
        ]

        # Stream from agent (or lean hire-listing draft — see below)
        full_reply = ""
        actions: list[dict] = []

        metadata_source = resume_source_message or user_message

        agent_message = _augment_user_message(user_message, history) if persist_user_message else user_message

        # Human track chip → open hire-details form (skip Alex→Harper LLM dump).
        from app.services.hiring.hire_human_bootstrap import (
            bootstrap_human_hire,
            is_human_track_chip,
            reconstruct_human_hire_task,
        )
        from app.services.hiring.hire_listing_draft import (
            apply_listing_edit,
            draft_job_listing,
            hire_listing_next_steps_action,
            is_hire_listing_edit_instruction,
            is_hire_pipeline_continue,
            is_hire_terms_continue,
            start_sourcing_grounded,
        )
        if persist_user_message and is_human_track_chip(user_message, history):
            import asyncio

            task = reconstruct_human_hire_task(user_message, history)
            full_reply = ""
            actions = []
            yield {"type": "status", "message": "Harper is opening the hiring-details form…"}
            yield {
                "type": "orchestration",
                "event": "node_start",
                "id": "harper-hire-form",
                "agent": "Harper",
                "role": "hr director",
                "department": "HR & People",
                "task": task[:160],
                "status": "active",
            }
            try:
                boot = await asyncio.to_thread(
                    bootstrap_human_hire, company_id, task, created_by="Harper",
                )
                full_reply = (boot.get("reply") or "").strip() or (
                    "Human track locked. Fill the hiring-details form below."
                )
                intake = boot.get("hire_terms_intake")
                if isinstance(intake, dict):
                    actions.append({**intake, "agent": "hr_director"})
                    yield {"type": "action", "action": actions[-1]}
                step = 48
                for i in range(0, len(full_reply), step):
                    yield {"type": "token", "content": full_reply[i : i + step]}
                    await asyncio.sleep(0)
                yield {
                    "type": "orchestration",
                    "event": "node_done",
                    "id": "harper-hire-form",
                }
                yield {"type": "done"}
            finally:
                if user_message and persist_user_message:
                    self._messages.add(session_id, "user", user_message)
                if full_reply:
                    meta = _build_assistant_metadata(
                        actions, self._integrations, company_id, metadata_source,
                    )
                    self._messages.add(
                        session_id, "assistant", full_reply, metadata=meta,
                    )
                    self._sessions.touch(session_id)
            return

        # Listing edit free-text (e.g. "ADD MORE IN WHAT YOU WILL OWN") after Edit chip.
        if persist_user_message and is_hire_listing_edit_instruction(user_message, history):
            import asyncio

            full_reply = ""
            actions = []
            yield {"type": "status", "message": "Quinn is updating the listing…"}
            yield {
                "type": "orchestration",
                "event": "node_start",
                "id": "quinn-hire-edit",
                "agent": "Quinn",
                "role": "talent acquisition",
                "department": "HR & People",
                "task": (user_message or "")[:160],
                "status": "active",
            }
            try:
                reply, actions = await asyncio.to_thread(
                    apply_listing_edit, company_id, user_message,
                )
                if not isinstance(actions, list):
                    actions = []
                full_reply = (reply or "").strip() or "Listing updated."
                for a in actions:
                    if isinstance(a, dict):
                        yield {"type": "action", "action": a}
                step = 48
                for i in range(0, len(full_reply), step):
                    yield {"type": "token", "content": full_reply[i : i + step]}
                    await asyncio.sleep(0)
                yield {
                    "type": "orchestration",
                    "event": "node_done",
                    "id": "quinn-hire-edit",
                }
                yield {"type": "done"}
            finally:
                if user_message and persist_user_message:
                    self._messages.add(session_id, "user", user_message)
                if full_reply:
                    meta = _build_assistant_metadata(
                        actions, self._integrations, company_id, metadata_source,
                    )
                    self._messages.add(
                        session_id, "assistant", full_reply, metadata=meta,
                    )
                    self._sessions.touch(session_id)
            return

        # Hire form-continue / next-step buttons: skip Alex → Harper → Quinn.
        # That multi-hop SSE is what Render idle-drops ("connection dropped — nothing
        # ran"). Quinn's deterministic draft/sourcing is the same work, attributed to her.
        if persist_user_message and (
            is_hire_terms_continue(user_message) or is_hire_pipeline_continue(user_message)
        ):
            import asyncio

            is_terms = is_hire_terms_continue(user_message)
            yield {
                "type": "status",
                "message": (
                    "Quinn is drafting the job listing…"
                    if is_terms
                    else "Quinn is continuing with your confirmed terms…"
                ),
            }
            yield {
                "type": "orchestration",
                "event": "node_start",
                "id": "quinn-hire-lean",
                "agent": "Quinn",
                "role": "talent acquisition",
                "department": "HR & People",
                "task": (user_message or "")[:160],
                "status": "active",
            }
            try:
                if is_terms:
                    reply, action = await asyncio.to_thread(
                        draft_job_listing, company_id, user_message,
                    )
                    actions = [action] if isinstance(action, dict) else []
                    if isinstance(action, dict) and action.get("type") == "job_post_drafted":
                        actions.append(
                            hire_listing_next_steps_action(action.get("requisition")),
                        )
                else:
                    reply, actions = await asyncio.to_thread(
                        start_sourcing_grounded, company_id, user_message,
                    )
                    if not isinstance(actions, list):
                        actions = []
                full_reply = (reply or "").strip() or (
                    "Done — see the hire steps below."
                )
                for a in actions:
                    if isinstance(a, dict):
                        yield {"type": "action", "action": a}
                # Chunk so the UI streams instead of one wall of text.
                step = 48
                for i in range(0, len(full_reply), step):
                    yield {"type": "token", "content": full_reply[i : i + step]}
                    await asyncio.sleep(0)
                yield {
                    "type": "orchestration",
                    "event": "node_done",
                    "id": "quinn-hire-lean",
                }
                yield {"type": "done"}
            finally:
                if user_message and persist_user_message:
                    self._messages.add(session_id, "user", user_message)
                if full_reply:
                    meta = _build_assistant_metadata(
                        actions, self._integrations, company_id, metadata_source,
                    )
                    self._messages.add(
                        session_id, "assistant", full_reply, metadata=meta,
                    )
                    self._sessions.touch(session_id)
            return

        try:
            agent = CeoAgent(
                company_id,
                documents_enabled=documents_enabled,
                auto_mode=auto_mode,
                local_time=local_time,
                confirm_agent_creation=confirm_agent_creation,
            )
            agent._thread_id = session_id
            # What an earlier turn of this conversation already settled (agents/job_file.py).
            from app.agents.job_file import JobFile
            agent._prior_job = JobFile.latest_persisted(history)
            async for event in agent.run_stream(company, groq_history, agent_message):
                kind = event.get("type")
                if kind == "action":
                    action = event.get("action") or {}
                    if action.get("type") == "connect_tool_suggestion" and is_provider_connected(
                        self._integrations, company_id, action.get("provider", "")
                    ):
                        continue
                if kind == "token":
                    full_reply += event.get("content") or ""
                elif kind == "action":
                    actions.append(event["action"])
                yield event
        finally:
            # Persist messages regardless of stream completion
            if user_message and persist_user_message:
                user_meta = {"system_resume": True} if resume_source_message else {}
                self._messages.add(
                    session_id, "user", user_message,
                    metadata=user_meta if user_meta else None,
                )
            if full_reply:
                meta = _attach_job_file(_build_assistant_metadata(
                    actions, self._integrations, company_id, metadata_source,
                ), agent)
                self._messages.add(session_id, "assistant", full_reply, metadata=meta)
                self._maybe_link_workflow_session(company_id, session_id, meta)
            elif actions:
                fallback = fallback_reply_from_actions(actions)
                if not fallback.strip():
                    fallback = "Done - see the details below."
                meta = _attach_job_file(_build_assistant_metadata(
                    actions, self._integrations, company_id, metadata_source,
                ), agent)
                self._messages.add(session_id, "assistant", fallback, metadata=meta)
                self._maybe_link_workflow_session(company_id, session_id, meta)
                full_reply = fallback

            self._sessions.touch(session_id)
            if is_new_session or len(history) == 0:
                import threading
                _sid = session_id
                _msg = metadata_source or user_message
                _reply = full_reply
                _sessions = self._sessions
                threading.Thread(
                    target=lambda: _sessions.update_title(_sid, _generate_session_title(_msg, _reply)),
                    daemon=True,
                ).start()

            _capture_turn(company_id, metadata_source or user_message, full_reply)

            log.info(f"Stream done: session={session_id} company={company_id} reply={len(full_reply)}chars")

    # ── Resume after integration connect ──────────────────────────────────────

    async def resume_after_connect_stream(
        self,
        company_id: str,
        company: dict,
        session_id: str,
        provider: str,
        documents_enabled: bool = True,
        auto_mode: bool = True,
        requester: dict | None = None,
    ):
        """Auto-continue a blocked task after the user connects a tool in chat."""
        provider = normalize_provider(provider)
        if not self._sessions.belongs_to_company(session_id, company_id):
            yield {"type": "error", "message": "Session not found"}
            return

        yield {"type": "session", "session_id": session_id}
        yield {"type": "status", "message": f"Resuming - {provider.replace('_', ' ')} connected"}

        history = self._messages.get_by_session(session_id)
        pending_resume, msg_id = _find_pending_resume(history)
        if pending_resume and msg_id:
            connected = list(pending_resume.get("providers_connected") or [])
            if provider not in connected:
                connected.append(provider)
            self._messages.update_metadata(msg_id, {
                "pending_resume": {**pending_resume, "providers_connected": connected},
            })

        resume_prompt = _build_resume_prompt(
            provider, pending_resume, self._integrations, company_id,
        )
        source_message = (pending_resume or {}).get("original_message") or ""

        async for event in self.send_message_stream(
            company_id=company_id,
            company=company,
            user_message=resume_prompt,
            session_id=session_id,
            documents_enabled=documents_enabled,
            auto_mode=auto_mode,
            persist_user_message=False,
            resume_source_message=source_message,
            requester=requester,
        ):
            if event.get("type") == "session":
                continue
            yield event

    def submit_hire_terms_intake(
        self,
        company_id: str,
        requisition_id: str,
        inputs: dict,
        *,
        session_id: str | None = None,
    ) -> dict:
        """Save owner hire terms from the chat form, then continue the hire."""
        from app.services.hiring.hiring_service import HiringService

        rid = (requisition_id or "").strip()
        if not rid:
            raise ValueError("requisition_id is required")
        req = HiringService().get_requisition(rid)
        if not req or req.get("company_id") != company_id:
            raise ValueError("requisition not found")

        location = (inputs.get("location") or "").strip()
        comp_band = (inputs.get("comp_band") or "").strip()
        if not location or not comp_band:
            raise ValueError("location and compensation / budget are required")

        parts = [f"{k}: {v.strip()}" for k, v in (inputs or {}).items() if str(v or "").strip()]
        owner_said = "; ".join(parts)
        headcount = None
        raw_hc = (inputs.get("headcount") or "").strip()
        if raw_hc:
            try:
                headcount = int(float(raw_hc))
            except (TypeError, ValueError):
                headcount = None

        updated = HiringService().record_owner_terms(
            rid,
            location=location,
            comp_band=comp_band,
            work_arrangement=(inputs.get("work_arrangement") or "").strip() or None,
            headcount=headcount,
            start_date=(inputs.get("start_date") or "").strip() or None,
            owner_said=owner_said,
            by="owner",
        )
        if not updated:
            raise ValueError("could not save hire terms")

        # Extra fields ride in role_spec.owner_terms for the job post.
        terms = HiringService.owner_terms(updated)
        for key in ("employment_type", "seniority", "timezone", "notes"):
            val = (inputs.get(key) or "").strip()
            if val:
                terms[key] = val[:300]
        if any(k in terms for k in ("employment_type", "seniority", "timezone", "notes")):
            spec = dict(updated.get("role_spec") or {})
            spec["owner_terms"] = terms
            HiringService()._reqs.set_public(rid, {"role_spec": spec})
            updated = HiringService().get_requisition(rid) or updated

        missing = HiringService.missing_human_terms(updated)
        if missing:
            raise ValueError("Still missing: " + ", ".join(missing))

        # Same role + location + seniority already open → bump that listing's headcount
        # instead of publishing seo-analyst-marketing-2.
        hs = HiringService()
        updated, merged = hs.merge_duplicate_human_hire(company_id, updated)
        rid = updated.get("id") or rid

        if session_id and self._sessions.belongs_to_company(session_id, company_id):
            history = self._messages.get_by_session(session_id)
            for m in reversed(history or []):
                if m.get("role") != "assistant":
                    continue
                pending = (m.get("metadata") or {}).get("pending_hire_terms_intake")
                if pending and pending.get("requisition_id") in {requisition_id, rid}:
                    self._messages.update_metadata(
                        m["id"],
                        {"pending_hire_terms_intake": None, "hire_terms_intake": None},
                    )
                    break

        title = updated.get("title") or "the role"
        terms_now = HiringService.owner_terms(updated)
        hc = updated.get("headcount") or terms_now.get("headcount") or 1

        # The hiring steps are asked for HERE, between the terms and the job post, because
        # this is the last moment the question is cheap. One card later the role is live,
        # applications are arriving, and any process agreed after that is a process
        # designed around the people already standing in it.
        process_card = self._hiring_process_card(company_id, updated, terms_now)
        if process_card:
            return {
                "requisition_id": rid,
                "terms": terms_now,
                "hiring_process_intake": process_card,
                "merged": merged,
                "message": (
                    f"Terms saved for {title}. Last thing before it goes live — "
                    "confirm the steps you run candidates through."
                ),
            }

        if merged:
            continue_msg = (
                f"Hiring terms confirmed for {title} (requisition_id={rid}): {owner_said}. "
                f"Matched an existing opening — headcount is now {hc} on the same careers "
                "listing (no new job URL). Continue the human hire — have HR draft the "
                "recruiting job listing using ONLY these terms (no invented salary, "
                "location, or benefits)."
            )
        else:
            continue_msg = (
                f"Hiring terms confirmed for {title} (requisition_id={rid}): {owner_said}. "
                "Continue the human hire — have HR draft the recruiting job listing "
                "using ONLY these terms (no invented salary, location, or benefits)."
            )
        return {
            "requisition_id": rid,
            "terms": HiringService.owner_terms(updated),
            "continue_message": continue_msg,
        }

    # ── Hiring process: the steps this company runs ───────────────────────────

    @staticmethod
    def _hiring_process_card(company_id: str, req: dict, terms: dict) -> dict | None:
        """The step editor to show next, or None when this hire does not need one.

        Returns None for a requisition that already carries a process (a re-submitted
        terms form must not re-open a question the owner answered) and for tracks where
        the question is meaningless - a native agent has nobody to interview.
        """
        from app.agents.hr.hiring_process_form import hiring_process_intake_action
        from app.services.hiring.process import HiringProcessService

        if not HiringProcessService.missing_process(req):
            return None

        svc = HiringProcessService()
        title = req.get("title") or "the role"
        saved = svc.default_process(company_id, hire_type=req.get("hire_type"),
                                    department_id=req.get("target_department_id"))
        if saved and saved.get("steps"):
            return hiring_process_intake_action(
                req.get("id"), title, steps=saved["steps"], source="saved",
                process_name=saved.get("name") or "", saved_process_id=saved.get("id"))

        from app.services.hiring.process_suggest import suggest_steps

        steps, source = suggest_steps(req, terms=terms)
        return hiring_process_intake_action(req.get("id"), title, steps=steps, source=source)

    def submit_hiring_process_intake(
        self,
        company_id: str,
        requisition_id: str,
        steps: list,
        *,
        name: str = "",
        save_as_default: bool = False,
        session_id: str | None = None,
    ) -> dict:
        """Attach the owner's steps to this role, then let the job post proceed."""
        from app.services.hiring.process import HiringProcessService
        from app.services.hiring.hiring_service import HiringService

        rid = (requisition_id or "").strip()
        if not rid:
            raise ValueError("requisition_id is required")
        req = HiringService().get_requisition(rid)
        if not req or req.get("company_id") != company_id:
            raise ValueError("requisition not found")

        svc = HiringProcessService()
        process_id = None
        if save_as_default:
            # Saved before it is attached, so the reusable copy exists even if the
            # attachment fails - the owner designed it once and should not do it twice.
            saved = svc.save_process(
                company_id, name=name, steps=steps, hire_type=req.get("hire_type"),
                department_id=req.get("target_department_id"), created_by="owner")
            if saved.get("error"):
                raise ValueError(saved["error"])
            process_id = (saved.get("process") or {}).get("id")

        attached = svc.attach_to_requisition(rid, steps=steps, name=name,
                                             process_id=process_id, by="owner")
        if attached.get("error"):
            raise ValueError(attached["error"])

        if session_id and self._sessions.belongs_to_company(session_id, company_id):
            history = self._messages.get_by_session(session_id)
            for m in reversed(history or []):
                if m.get("role") != "assistant":
                    continue
                pending = (m.get("metadata") or {}).get("pending_hiring_process_intake")
                if pending and pending.get("requisition_id") == rid:
                    self._messages.update_metadata(
                        m["id"],
                        {"pending_hiring_process_intake": None, "hiring_process_intake": None},
                    )
                    break

        process = attached["process"]
        updated = attached.get("requisition") or req
        title = updated.get("title") or "the role"
        terms = HiringService.owner_terms(updated)
        owner_said = "; ".join(f"{k}: {v}" for k, v in terms.items()
                               if k not in ("by", "at", "owner_said") and str(v or "").strip())
        step_list = " → ".join(s.get("name") or "" for s in process.get("steps") or [])
        # Phrased to re-enter the same fast path the terms form used, so the listing is
        # drafted by HR rather than re-planned from scratch by the orchestrator.
        continue_msg = (
            f"Hiring terms confirmed for {title} (requisition_id={rid}): {owner_said}. "
            f"Hiring steps confirmed: {step_list}. "
            "Continue the human hire — have HR draft the recruiting job listing using "
            "ONLY these terms (no invented salary, location, or benefits), and describe "
            "the process to candidates using ONLY these steps."
        )
        return {
            "requisition_id": rid,
            "process": process,
            "saved_as_default": bool(process_id),
            "continue_message": continue_msg,
        }

    def submit_workflow_intake(
        self,
        company_id: str,
        department_id: str,
        slug: str,
        inputs: dict,
        *,
        session_id: str | None = None,
    ) -> dict:
        """Start workflow from chat intake form - bypasses Alex for the final start."""
        prepared = self._workflows.prepare_start(company_id, department_id, slug, inputs)
        if prepared.get("status") == "intake_needed":
            raise ValueError(
                "Still missing: "
                + ", ".join(f.get("key", "") for f in prepared.get("missing_fields") or [])
            )
        if prepared.get("status") != "ready":
            raise ValueError(prepared.get("message") or "Workflow not found")

        run = self._workflows.start_run(
            company_id, department_id, prepared["slug"], prepared["inputs"], started_by="user",
        )
        run_id = run.get("id")
        full = self._workflows.get_run(company_id, run_id) if run_id else run

        if session_id and self._sessions.belongs_to_company(session_id, company_id):
            history = self._messages.get_by_session(session_id)
            _, msg_id = _find_pending_workflow_intake(history)
            if msg_id:
                self._messages.update_metadata(msg_id, {"pending_workflow_intake": None})
            if run_id:
                self._link_run_to_session(company_id, run_id, session_id)
            payload = full or run
            started = self._workflows.workflow_started_payload(
                payload, department=prepared.get("department"),
            )
            note = (
                "Approve in Approvals to continue."
                if payload.get("status") == "waiting_approval"
                else "The team is working on it now."
            )
            self._persist_workflow_started_message(
                session_id,
                company_id,
                started,
                f"Got it - the team is on it.\n\n{note}",
            )

        payload = full or run
        return {
            "run_id": payload.get("id"),
            "workflow_name": payload.get("template_name") or prepared.get("name"),
            "slug": prepared["slug"],
            "status": payload.get("status"),
            "department_id": department_id,
            "department": prepared.get("department"),
            "progress": payload.get("progress"),
            "phases": payload.get("phases"),
            "waiting_approval": payload.get("status") == "waiting_approval",
            "type": "workflow_started",
            "chat_session_id": session_id,
        }

    def approve_workflow_plan(
        self,
        company_id: str,
        department_id: str,
        plan: dict,
        *,
        session_id: str | None = None,
    ) -> dict:
        """User approved a workflow_plan card - save generated template if needed, then run."""
        if not plan.get("plan_id") or not plan.get("slug"):
            raise ValueError("Invalid workflow plan")

        run = self._workflows.start_from_plan(company_id, department_id, plan)
        run_id = run.get("id")
        full = self._workflows.get_run(company_id, run_id) if run_id else run

        if session_id and self._sessions.belongs_to_company(session_id, company_id):
            history = self._messages.get_by_session(session_id)
            _, msg_id = _find_pending_workflow_plan(history)
            if msg_id:
                self._messages.update_metadata(msg_id, {"pending_workflow_plan": None})
            if run_id:
                self._link_run_to_session(company_id, run_id, session_id)
            payload = full or run
            started = self._workflows.workflow_started_payload(
                payload, department=plan.get("department"),
            )
            note = (
                "You'll need to approve before we publish."
                if payload.get("status") == "waiting_approval"
                else "The team is working on it now."
            )
            self._persist_workflow_started_message(
                session_id,
                company_id,
                started,
                f"Perfect - I've kicked this off.\n\n{note}",
            )

        payload = full or run
        return {
            "type": "workflow_started",
            "run_id": payload.get("id"),
            "workflow_name": payload.get("template_name") or plan.get("name"),
            "slug": plan.get("slug"),
            "status": payload.get("status"),
            "department_id": department_id,
            "department": plan.get("department"),
            "progress": payload.get("progress"),
            "phases": payload.get("phases") or plan.get("phases"),
            "waiting_approval": payload.get("status") == "waiting_approval",
            "chat_session_id": session_id,
        }

    # ── Memory save ───────────────────────────────────────────────────────────

    def save_to_memory(self, company_id: str, content: str, session_id: str | None = None) -> dict:
        record = {
            "company_id": company_id,
            "content": content,
            "memory_type": "user_saved",
            "created_by": "chat",
        }
        result = supabase.table("memories").insert(record).execute()
        return result.data[0] if result.data else record

    def record_feedback(
        self,
        company_id: str,
        verdict: str,
        content: str,
        session_id: str | None = None,  # noqa: ARG002 - accepted for symmetry with save_to_memory
    ) -> dict:
        """Turn a thumbs up/down into something Alex can actually use next time.

        Stored as a preference row - the same table remember_preference writes and the
        agent loads into its prompt every turn - so the signal changes future answers
        instead of sitting in an analytics table nobody reads.
        """
        from app.repositories.preference_repository import PreferenceRepository

        thumbs_down = (verdict or "").strip().lower() == "down"
        # "User disliked a message" is useless to a future turn. What's worth keeping is
        # WHAT was wrong with it, so ask - one cheap call, and only on a thumbs-down.
        lesson = self._feedback_lesson(content) if thumbs_down else None
        if thumbs_down and not lesson:
            return {"recorded": False}

        text = lesson or (
            "The user liked this answer - its depth, structure and tone landed. "
            f"Keep answering like this:\n{content[:400]}"
        )
        saved = PreferenceRepository().add(
            company_id=company_id,
            kind="learning" if thumbs_down else "preference",
            content=text,
            source="message_feedback",
        )
        log.info(f"Feedback [{verdict}] recorded for company={company_id}: {text[:90]}")
        return saved or {"recorded": True}

    def _feedback_lesson(self, content: str) -> str | None:
        """Name the specific defect in a reply the user just rejected."""
        try:
            from app.agents.ceo.agent import _llm_call, _use_primary_provider
            resp = _llm_call(
                _use_primary_provider(),
                grok_fast=True,
                messages=[
                    {"role": "system", "content": (
                        "A founder just marked the assistant reply below as unhelpful. Say, "
                        "in ONE sentence written as an instruction to the assistant, what to "
                        "do differently next time - name the concrete defect you can see in "
                        "the reply itself (too shallow, too long, hedged, no structure, "
                        "unsupported numbers, ignored the actual question, wrong format). "
                        "Be specific enough to change a future answer; if the reply looks "
                        "reasonable and you cannot identify a real defect, reply exactly "
                        "NONE rather than inventing one."
                    )},
                    {"role": "user", "content": f"The rejected reply:\n{content[:2000]}"},
                ],
                temperature=0.2,
                max_tokens=90,
            )
            text = (resp.choices[0].message.content or "").strip()
            if not text or text.upper().startswith("NONE"):
                return None
            return text
        except Exception as e:
            log.warning(f"Feedback lesson generation failed: {e}")
            return None
