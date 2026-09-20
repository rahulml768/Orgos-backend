"""Chat-platform conversations, written into the app's chat where they belong.

A founder briefs Alex from WhatsApp, work gets done, and then the app shows nothing. The
turns lived in `threads.ThreadMemory`, which is in-process and deliberately so - but that
makes the whole conversation a cache. A deploy on Tuesday erases Monday's briefing, and
"one Alex everywhere" turns out to mean one Alex per surface.

So each platform conversation gets exactly one session in `chat_sessions`, found by
`external_ref` and appended to. Opening the app shows the WhatsApp thread as an ordinary
chat, in order, alongside every other one - and replying there continues it, because Alex
reads that history the same way he reads any other.

Two rules hold this together:

Every failure here is swallowed. This runs after the reply has already been sent to the
person's phone; a mirror that could take down the answer it is recording would be strictly
worse than no mirror. What is lost on failure is a copy, never the work.

It records what was SAID, not what was done. Tasks, documents and memory are persisted by
the agent itself, on the same path the web chat uses. Writing them again here would double
every deliverable ordered from a phone.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

#: Enough to recognise the conversation in a sidebar, short enough to fit one.
_TITLE_MAX = 60


def conversation_ref(platform: str, conversation_id: str) -> str:
    """The stable id of one conversation on one platform.

    For WhatsApp the conversation is the person's number, NOT the id of a message being
    replied to - a founder who long-presses one answer is still in the same conversation,
    and keying on the reply would fork the thread every time they did it.
    """
    if not (platform and conversation_id):
        return ""
    return f"{platform}:{conversation_id}"


def latest_job_file(company_id: str, ref: str) -> dict | None:
    """The job file left by an earlier message in this same conversation, if any.

    A phone conversation is mirrored into a normal chat session, so what the team decided
    two messages ago is already written down - it just has to be found by the external ref
    instead of a session id. See agents/job_file.py.
    """
    if not (company_id and ref):
        return None
    try:
        from app.repositories.chat_repository import (
            ChatMessageRepository, ChatSessionRepository,
        )
        from app.agents.job_file import JobFile

        session = ChatSessionRepository().find_by_external_ref(company_id, ref)
        if not session:
            return None
        return JobFile.latest_persisted(
            ChatMessageRepository().get_by_session(session["id"]))
    except Exception as e:
        log.warning(f"job file lookup skipped for {ref}: {e}")
        return None


def mirror_turn(company_id: str, ref: str, user_text: str, reply_text: str,
                *, platform: str = "", user_name: str = "",
                job_file: dict | None = None) -> str | None:
    """Append one exchange to this conversation's session, creating it if needed.

    Returns the session id, or None if nothing could be written - callers log that and
    carry on, because by this point the person already has their answer.
    """
    if not (company_id and ref and (user_text or reply_text)):
        return None
    try:
        from app.repositories.chat_repository import (
            ChatMessageRepository, ChatSessionRepository,
        )

        sessions = ChatSessionRepository()
        session = sessions.find_by_external_ref(company_id, ref)
        if not session:
            session = _create(sessions, company_id, ref, user_text, platform, user_name)
            if not session:
                return None

        session_id = session["id"]
        messages = ChatMessageRepository()
        # `channel` is how the app can show these as having come from a phone rather than
        # silently attributing a WhatsApp message to someone sitting at the product.
        meta = {"channel": platform or "chat", "mirrored": True}
        if user_text:
            messages.add(session_id, "user", user_text, metadata=meta)
        if reply_text:
            assistant_meta = dict(meta)
            if job_file and job_file.get("entries"):
                assistant_meta["job_file"] = job_file
            messages.add(session_id, "assistant", reply_text, metadata=assistant_meta)
        sessions.touch(session_id)
        return session_id
    except Exception as e:
        log.warning(f"chat mirror skipped for {ref}: {e}")
        return None


def _create(sessions, company_id: str, ref: str, user_text: str,
            platform: str, user_name: str) -> dict | None:
    """Open the session for a conversation, losing a race rather than winning it twice.

    Two messages arriving close together would each find nothing and each insert. The
    unique index on (company_id, external_ref) makes the second insert fail, and the right
    response to that failure is to go and fetch what the winner created - a split
    conversation cannot be repaired later, because there is no longer one answer to which
    session this conversation is.
    """
    title = _title(user_text, platform, user_name)
    try:
        return sessions.create_session(company_id, title=title, external_ref=ref)
    except Exception as e:
        existing = sessions.find_by_external_ref(company_id, ref)
        if existing:
            return existing
        log.warning(f"chat mirror could not open a session for {ref}: {e}")
        return None


def _title(user_text: str, platform: str, user_name: str) -> str:
    """What the conversation is called in the sidebar.

    The first thing they asked, because that is what someone scanning a list is looking
    for. The platform is a prefix rather than the whole title: "WhatsApp" repeated down a
    sidebar tells you where every conversation happened and which one you want.
    """
    where = (platform or "chat").replace("_", " ").title()
    said = " ".join((user_text or "").split())
    if not said:
        said = user_name or "Conversation"
    if len(said) > _TITLE_MAX:
        said = said[:_TITLE_MAX - 1].rstrip() + "…"
    return f"{where}: {said}"
