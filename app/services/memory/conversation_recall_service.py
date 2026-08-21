"""
Conversation recall - what was said in a chat that ended weeks ago.

Every turn already feeds the fact-level stores (graph, decisions, temporal). Those
answer "what is true": who a client is, what was decided, when something happens.
None of them answer "what were we DOING in that thread" - the framing, the options
weighed, what got produced, what was left hanging. That context lives only in the
messages, and the messages of an old session are never loaded again, so in practice
it is gone the moment the chat scrolls out of the sidebar.

This closes that gap in two halves:

  WRITE - once a session goes quiet, one pass over its messages writes a short
  summary of what the thread was actually about, embedded so it is findable by
  meaning. Idle rather than per-turn: a summary of a conversation still in progress
  is wrong by the next message, and rewriting it every turn burns a model call to
  replace something that was never read.

  READ - a scoped semantic lookup, so "have we talked about pricing before" reaches
  the two threads that were about pricing instead of the thousand facts that mention
  it in passing.

Summaries are strictly descriptive. Nothing here judges whether a thread mattered -
that is the reading agent's job, with the rest of its context.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

MEMORY_TYPE = "conversation_summary"

# A session is summarised once it has been quiet this long - long enough that the
# user has moved on, short enough that it is still summarised the same day.
IDLE_MINUTES = 45
# Don't reach back indefinitely on the first run of a busy workspace.
MAX_AGE_DAYS = 30
# Enough turns that there was a real thread; below this there's nothing to recall.
MIN_MESSAGES = 4

_SYS = (
    "Summarise this conversation between a founder and their AI chief of staff, for a "
    "colleague who needs to pick the thread back up months later and has no other "
    "context. Write 3-6 plain sentences covering, where they exist: what the founder "
    "was trying to do, the specifics that would be tedious to reconstruct (names, "
    "numbers, dates, tools, constraints), what was decided or ruled out, anything "
    "produced, and anything left open or promised.\n\n"
    "Describe only what the conversation actually contains. Do not evaluate it, do not "
    "add advice, and do not carry over anything that was corrected or abandoned later "
    "in the same thread - the last word on a point is the one that counts. If the "
    "conversation never got anywhere (a greeting, an aborted request, pure "
    "small talk), reply with exactly: NOT_SUBSTANTIVE"
)


class ConversationRecallService:

    def __init__(self):
        from app.repositories.chat_repository import (
            ChatSessionRepository, ChatMessageRepository)
        from app.repositories.memory_repository import MemoryRepository
        self._sessions = ChatSessionRepository()
        self._messages = ChatMessageRepository()
        self._memory = MemoryRepository()

    # ── Read ──────────────────────────────────────────────────────────────────

    def recall(self, company_id: str, query: str, limit: int = 4) -> list[dict]:
        """Past conversations that were about `query`, most similar first."""
        rows = self._memory.search_by_type(company_id, query, MEMORY_TYPE, limit=limit)
        return [{"summary": r.get("content") or "",
                 "when": str(r.get("created_at") or "")[:10],
                 "similarity": round(float(r.get("similarity") or 0), 3)}
                for r in rows]

    # ── Write ─────────────────────────────────────────────────────────────────

    def summarize_idle_for_all_companies(self) -> dict:
        totals = {"companies": 0, "written": 0}
        try:
            from app.repositories.company_repository import CompanyRepository
            companies = CompanyRepository().get_all()
        except Exception as e:
            log.warning(f"recall: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            try:
                totals["written"] += self.summarize_idle(cid)
                totals["companies"] += 1
            except Exception as e:
                log.warning(f"recall summarise failed for {cid}: {e}")
        return totals

    def summarize_idle(self, company_id: str, *, limit: int = 25) -> int:
        """Summarise every session that has gone quiet since the last pass."""
        now = datetime.now(timezone.utc)
        idle_before = now - timedelta(minutes=IDLE_MINUTES)
        oldest = now - timedelta(days=MAX_AGE_DAYS)

        try:
            sessions, _ = self._sessions.get_by_company(company_id, limit=limit)
        except Exception as e:
            log.warning(f"recall: list sessions failed: {e}")
            return 0

        written = 0
        for s in sessions:
            updated = self._parse(s.get("updated_at"))
            # Ordered newest-first, so the first still-active session means every
            # session after it is older - but not necessarily unsummarised, so keep
            # walking rather than breaking out.
            if not updated or updated > idle_before or updated < oldest:
                continue
            try:
                if self._summarize_session(company_id, s):
                    written += 1
            except Exception as e:
                log.debug(f"recall: session {str(s.get('id'))[:8]} skipped: {e}")
        if written:
            log.info(f"conversation recall: wrote {written} summary/summaries")
        return written

    def _summarize_session(self, company_id: str, session: dict) -> bool:
        session_id = session.get("id")
        if not session_id:
            return False
        messages = self._messages.get_by_session(session_id) or []
        turns = [m for m in messages if m.get("role") in ("user", "assistant")]
        if len(turns) < MIN_MESSAGES:
            return False
        # The marker rides on the newest message: if the conversation continues after
        # a summary was written, the marker is left behind on an older message and the
        # thread is summarised again - which is what should happen, since the summary
        # no longer describes the whole thread.
        last = turns[-1]
        if (last.get("metadata") or {}).get(MEMORY_TYPE):
            return False

        summary = self._write_summary(session, turns)
        # Mark either way. A conversation judged not substantive stays that way unless
        # it grows, and re-deciding that on every pass would pay for the same model
        # call daily for as long as the session exists.
        try:
            self._messages.update_metadata(last["id"], {MEMORY_TYPE: True})
        except Exception as e:
            log.debug(f"recall: marker write failed: {e}")

        if not summary:
            return False
        title = (session.get("title") or "").strip()
        self._memory.save(
            company_id, MEMORY_TYPE,
            title=f"Conversation - {title}" if title and title.lower() != "new chat" else "Conversation",
            content=summary,
            source="conversation_recall",
        )
        return True

    def _write_summary(self, session: dict, turns: list[dict]) -> str | None:
        # Oldest turns carry the framing, newest carry the conclusions; the middle of a
        # long thread is the most compressible part, so drop from there when trimming.
        head = turns[:10]
        tail = turns[-20:] if len(turns) > 30 else turns[10:]
        picked = head + [t for t in tail if t not in head]
        body = "\n\n".join(
            f"{'Founder' if t.get('role') == 'user' else 'Alex'}: {(t.get('content') or '')[:1500]}"
            for t in picked
        )[:14000]
        when = str(session.get("created_at") or "")[:10]

        try:
            from app.agents.ceo.agent import _llm_call, GROQ_MODEL
            resp = _llm_call(False, model=GROQ_MODEL, temperature=0.2, max_tokens=400,
                             messages=[{"role": "system", "content": _SYS},
                                       {"role": "user", "content": body}])
            text = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.debug(f"recall summary generation failed: {e}")
            return None

        if not text or "NOT_SUBSTANTIVE" in text.upper():
            return None
        # The date is part of the stored text, not just a column: recall reads the
        # summary back as prose, and "we discussed this in March" is often the detail
        # that makes an old thread worth reopening.
        return f"[{when}] {text}" if when else text

    @staticmethod
    def _parse(value) -> datetime | None:
        if not value:
            return None
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return None
