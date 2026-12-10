import re
from app.db.base_repository import BaseRepository
from app.core.embedding_client import embed_text
from app.core.logger import get_logger

log = get_logger(__name__)

# Words ignored during keyword search - they add no recall, only noise.
_STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "of", "to",
    "in", "on", "at", "for", "and", "or", "our", "we", "us", "my", "me",
    "what", "whats", "kya", "hai", "ka", "ki", "ke", "kaun", "kitna", "kitne",
    "do", "does", "did", "how", "show", "tell", "give", "list", "about",
}

# Common synonym groups - query term expands to all members so e.g.
# "monthly recurring revenue" can match a stored "MRR" entry.
_SYNONYMS = [
    {"mrr", "monthly recurring revenue"},
    {"arr", "annual recurring revenue"},
    {"revenue", "income", "sales", "turnover"},
    {"customer", "client", "user", "account"},
    {"lead", "prospect"},
    {"churn", "attrition"},
    {"hire", "recruit", "hiring", "recruitment"},
    {"target", "goal", "objective", "okr"},
]


def _expand_terms(query: str) -> list[str]:
    """Split query into keywords + add known synonyms. Returns unique terms."""
    raw = re.findall(r"[a-zA-Z0-9]+", query.lower())
    terms = {w for w in raw if w not in _STOPWORDS and len(w) > 1}

    # Synonym expansion (match against the whole lowercased query too,
    # so multi-word synonyms like "monthly recurring revenue" are caught)
    q_lower = query.lower()
    for group in _SYNONYMS:
        if terms & group or any(s in q_lower for s in group):
            terms |= group

    return list(terms)


class MemoryRepository(BaseRepository):

    def __init__(self):
        super().__init__("memories")

    def search(self, company_id: str, query: str, limit: int = 5) -> list:
        """
        Dynamic semantic search:
          1. Embed the query → cosine-similarity match via match_memories RPC.
             This understands meaning ("MRR" ≈ "monthly recurring revenue")
             with NO hardcoded synonym list.
          2. If embeddings unavailable (no key / API down), fall back to the
             keyword + synonym search below.
        """
        vec = embed_text(query)
        if vec is not None:
            try:
                resp = self._db.rpc(
                    "match_memories",
                    {
                        "p_company_id": company_id,
                        "p_query_embedding": vec,
                        "p_match_count": limit,
                    },
                ).execute()
                rows = resp.data or []
                if rows:
                    log.info(f"Memory semantic search: '{query[:40]}' -> {len(rows)} hits")
                    return rows
                # No semantic hits - drop through to keyword search as backup
            except Exception as e:
                log.warning(f"Semantic search failed, using keyword fallback: {e}")

        return self._keyword_search(company_id, query, limit)

    def search_by_type(self, company_id: str, query: str, memory_type: str,
                       limit: int = 5) -> list:
        """Semantic search scoped to one memory_type.

        A company accumulates thousands of facts and a few dozen conversation
        summaries. Ranking them together buries the summaries, so "which past
        conversation covered this" needs its own ranking pool, not a filter applied
        after the fact.

        Prefers the scoped RPC (migration 064). Without it, over-fetches from the
        unscoped one and filters here - weaker, but never broken by a migration
        that hasn't been applied yet.
        """
        vec = embed_text(query)
        if vec is None:
            return [r for r in self._keyword_search(company_id, query, limit * 4)
                    if r.get("memory_type") == memory_type][:limit]
        try:
            resp = self._db.rpc("match_memories_by_type", {
                "p_company_id": company_id,
                "p_query_embedding": vec,
                "p_memory_type": memory_type,
                "p_match_count": limit,
            }).execute()
            return resp.data or []
        except Exception as e:
            log.debug(f"scoped match unavailable ({e}); over-fetching instead")
        try:
            resp = self._db.rpc("match_memories", {
                "p_company_id": company_id,
                "p_query_embedding": vec,
                "p_match_count": limit * 10,
            }).execute()
            rows = [r for r in (resp.data or []) if r.get("memory_type") == memory_type]
            return rows[:limit]
        except Exception as e:
            log.warning(f"search_by_type failed: {e}")
            return []

    def _keyword_search(self, company_id: str, query: str, limit: int = 5) -> list:
        """Keyword + synonym fallback when semantic search is unavailable."""
        terms = _expand_terms(query)

        # Fallback: if query is all stopwords/empty, do the old substring match.
        if not terms:
            terms = [query.strip()] if query.strip() else []
        if not terms:
            return []

        try:
            base = (
                self._db.table(self._table)
                .select("id, content, memory_type, created_by, created_at")
                .eq("company_id", company_id)
            )
            # Supabase OR filter: content ilike any term
            or_filter = ",".join(f"content.ilike.%{t}%" for t in terms)
            result = (
                base.or_(or_filter)
                .order("created_at", desc=True)
                .limit(limit * 4)  # over-fetch, then re-rank in Python
                .execute()
            )
            rows = result.data or []

            # Rank by number of distinct terms found in the content
            def score(row: dict) -> int:
                c = (row.get("content") or "").lower()
                return sum(1 for t in terms if t in c)

            rows.sort(key=score, reverse=True)
            return rows[:limit]
        except Exception as e:
            log.warning(f"Memory search failed: {e}")
            # Hard fallback to simple substring search
            try:
                result = (
                    self._db.table(self._table)
                    .select("id, content, memory_type, created_by, created_at")
                    .eq("company_id", company_id)
                    .ilike("content", f"%{query}%")
                    .order("created_at", desc=True)
                    .limit(limit)
                    .execute()
                )
                return result.data or []
            except Exception:
                return []

    def save(
        self,
        company_id: str,
        memory_type: str,
        title: str = None,
        content: str = "",
        source: str = "automatic",
        department_id: str | None = None,
        agent_id: str | None = None,
        *,
        permanent: bool = False,
    ) -> dict | None:
        full_content = f"{title}: {content}" if title else content
        record = {
            "company_id": company_id,
            "content": full_content,
            "memory_type": memory_type,
            "created_by": source,
        }
        # Scope to a department/agent for layered (company > dept > agent) recall.
        if department_id:
            record["department_id"] = department_id
        if agent_id:
            record["agent_id"] = agent_id
        if permanent:
            record["permanent"] = True

        # Generate embedding so this memory is findable by meaning, not just text.
        vec = embed_text(full_content)
        if vec is not None:
            record["embedding"] = vec
            # Ensure it passes the match_memories status gate.
            record["status"] = "active"

        try:
            result = self._db.table(self._table).insert(record).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            # If the embedding column insert fails (e.g. dim mismatch), retry plain.
            if "embedding" in record:
                log.warning(f"Memory save with embedding failed ({e}); retrying without")
                record.pop("embedding", None)
                try:
                    result = self._db.table(self._table).insert(record).execute()
                    return result.data[0] if result.data else None
                except Exception as e2:
                    log.warning(f"Memory save failed: {e2}")
                    return None
            log.warning(f"Memory save failed: {e}")
            return None

    def get_durable_learnings(
        self, company_id: str, department_id: str | None = None, limit: int = 12,
    ) -> list:
        """Workflow lessons and outcomes - never pruned; compound over time."""
        durable_types = ("workflow_learning", "workflow_outcome")
        try:
            result = (
                self._db.table(self._table)
                .select("id, content, memory_type, department_id, created_at")
                .eq("company_id", company_id)
                .in_("memory_type", list(durable_types))
                .order("created_at", desc=True)
                .limit(limit * 3)
                .execute()
            )
            rows = result.data or []
            if department_id:
                rows = [
                    r for r in rows
                    if not r.get("department_id") or r.get("department_id") == department_id
                ]
            return rows[:limit]
        except Exception as e:
            log.warning(f"get_durable_learnings failed: {e}")
            return []

    def get_by_type(self, company_id: str, memory_type: str, limit: int = 20) -> list:
        try:
            result = (
                self._db.table(self._table)
                .select("id, content, memory_type, created_by, created_at")
                .eq("company_id", company_id)
                .eq("memory_type", memory_type)
                .eq("status", "active")                  # a retired memory is not read back, as in recall
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return result.data or []
        except Exception as e:
            log.warning(f"Memory get_by_type failed: {e}")
            return []

    # ── Maintenance (prune / dedupe / compress support) ──────────────────────

    def count(self, company_id: str) -> int:
        try:
            r = (self._db.table(self._table).select("id", count="exact")
                 .eq("company_id", company_id).execute())
            return r.count or 0
        except Exception:
            return 0

    def prune_old(self, company_id: str, prune_types: list[str], days: int = 90) -> int:
        """Delete low-value memory types older than `days`. High-value types are
        never passed in, so they're safe. Returns rows deleted."""
        from datetime import datetime, timezone, timedelta
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        try:
            r = (self._db.table(self._table).delete()
                 .eq("company_id", company_id)
                 .in_("memory_type", prune_types)
                 .lt("created_at", cutoff)
                 .execute())
            return len(r.data or [])
        except Exception as e:
            log.warning(f"prune_old failed: {e}")
            return 0

    def fetch_for_maintenance(self, company_id: str, memory_types: list[str],
                              limit: int = 300, min_age_days: int | None = None,
                              max_age_days: int | None = None) -> list:
        from datetime import datetime, timezone, timedelta
        try:
            q = (self._db.table(self._table)
                 .select("id, content, memory_type, created_at")
                 .eq("company_id", company_id)
                 .in_("memory_type", memory_types)
                 .order("created_at", desc=True)
                 .limit(limit))
            now = datetime.now(timezone.utc)
            if max_age_days is not None:  # older than this many days
                q = q.lt("created_at", (now - timedelta(days=max_age_days)).isoformat())
            if min_age_days is not None:  # newer than this many days
                q = q.gte("created_at", (now - timedelta(days=min_age_days)).isoformat())
            return q.execute().data or []
        except Exception as e:
            log.warning(f"fetch_for_maintenance failed: {e}")
            return []

    def delete_ids(self, ids: list[str]) -> int:
        if not ids:
            return 0
        try:
            self._db.table(self._table).delete().in_("id", ids).execute()
            return len(ids)
        except Exception as e:
            log.warning(f"delete_ids failed: {e}")
            return 0

    def purge_agent(self, company_id: str, agent_id: str) -> int:
        """Delete EVERY memory row belonging to one agent - used when an external
        (paid third-party) agent is removed: nothing it learned is retained."""
        if not agent_id:
            return 0
        try:
            res = (
                self._db.table(self._table)
                .delete()
                .eq("company_id", company_id)
                .eq("agent_id", agent_id)
                .execute()
            )
            return len(res.data or [])
        except Exception as e:
            log.warning(f"purge_agent failed: {e}")
            return 0

    def get_recent(self, company_id: str, limit: int = 5) -> list:
        result = (
            self._db.table(self._table)
            .select("content, memory_type, created_at")
            .eq("company_id", company_id)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        return result.data or []

    def get_department_memory(self, company_id: str, department_id: str, limit: int = 4) -> list:
        """Team-level memory shared across a department's agents (recent first)."""
        if not department_id:
            return []
        try:
            return (
                self._db.table(self._table)
                .select("content, memory_type, created_at")
                .eq("company_id", company_id)
                .eq("department_id", department_id)
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
                .data or []
            )
        except Exception as e:
            log.warning(f"get_department_memory failed: {e}")
            return []

    def of_type(self, company_id: str, memory_type: str, limit: int = 10) -> list:
        """The newest memories of one kind for a company, content only."""
        try:
            return (self._db.table(self._table).select("content, created_at")
                    .eq("company_id", company_id).eq("memory_type", memory_type)
                    .order("created_at", desc=True).limit(limit).execute().data or [])
        except Exception as e:
            log.warning(f"memories of type {memory_type} unavailable: {e}")
            return []

    def get_agent_memory(self, company_id: str, agent_id: str, limit: int = 4) -> list:
        """Individual agent's own past work/learnings (recent first).

        Not the founder's directions to the agent or a confirmation of its onboarding: those
        are read whole through their own path (agent_onboarding), and here they would take
        a "past work" slot and be dropped again by recency."""
        if not agent_id:
            return []
        from app.services.company.agent_onboarding import NOT_PAST_WORK
        try:
            return (
                self._db.table(self._table)
                .select("content, memory_type, created_at")
                .eq("company_id", company_id)
                .eq("agent_id", agent_id)
                .not_.in_("memory_type", list(NOT_PAST_WORK))
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
                .data or []
            )
        except Exception as e:
            log.warning(f"get_agent_memory failed: {e}")
            return []
