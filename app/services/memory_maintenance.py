"""
Memory Maintenance — keeps the memories table from bloating over time so search
stays sharp and per-prompt token cost stays low.

Three tiers (cheap → expensive), high-value memories always protected:
  • Tier 1 PRUNE  (rule-based, daily)  — delete low-value memory types older than N days.
  • Tier 2 DEDUPE (rapidfuzz, daily)   — collapse near-identical content, keep newest.
  • Tier 3 COMPRESS (LLM, weekly/bounded) — summarise a batch of old verbose memories
                                            into one digest, then delete the originals.

Protected forever (never pruned/compressed): contacts, preferences, company/competitor
profiles, commitments, KPIs, plans, OKRs, digests — only the verbose, high-volume,
low-half-life types below are touched.
"""

from app.repositories.memory_repository import MemoryRepository
from app.repositories.company_repository import CompanyRepository
from app.core.logger import get_logger

log = get_logger(__name__)

# Low-value, high-volume types whose usefulness fades with age.
# workflow_learning / workflow_outcome are durable — never listed here.
PRUNE_TYPES = ["ceo_conversation", "agent_work", "research", "agent_learning"]

PRUNE_DAYS = 90            # delete prune-types older than this
DEDUPE_SIM = 92           # rapidfuzz score above which content is "the same"
DEDUPE_SCAN = 300         # how many recent rows to scan for duplicates
COMPRESS_THRESHOLD = 300  # only compress when a company exceeds this many memories
COMPRESS_BATCH = 25       # memories folded into one digest per run (bounded cost)


class MemoryMaintenance:

    def __init__(self):
        self._mem = MemoryRepository()
        self._companies = CompanyRepository()

    # ── Tier 1: prune ─────────────────────────────────────────────────────────

    def prune(self, company_id: str) -> int:
        return self._mem.prune_old(company_id, PRUNE_TYPES, days=PRUNE_DAYS)

    # ── Tier 2: dedupe ────────────────────────────────────────────────────────

    @staticmethod
    def _dupe_ids(rows: list[dict]) -> list[str]:
        """Given rows ordered newest-first, return ids of near-duplicate OLDER rows."""
        from rapidfuzz import fuzz, utils
        kept: list[str] = []
        drop: list[str] = []
        for r in rows:
            content = r.get("content", "") or ""
            if any(fuzz.token_sort_ratio(content, k, processor=utils.default_process) >= DEDUPE_SIM
                   for k in kept):
                drop.append(r["id"])           # older duplicate (we scan newest-first)
            else:
                kept.append(content)
        return drop

    def dedupe(self, company_id: str) -> int:
        rows = self._mem.fetch_for_maintenance(company_id, PRUNE_TYPES, limit=DEDUPE_SCAN)
        return self._mem.delete_ids(self._dupe_ids(rows))

    # ── Tier 3: compress ──────────────────────────────────────────────────────

    def compress(self, company_id: str) -> dict:
        if self._mem.count(company_id) < COMPRESS_THRESHOLD:
            return {"compressed": 0, "reason": "under threshold"}
        # Old-but-not-ancient verbose memories (30–90 days) are the sweet spot.
        rows = self._mem.fetch_for_maintenance(
            company_id, PRUNE_TYPES, limit=COMPRESS_BATCH,
            min_age_days=90, max_age_days=30)
        if len(rows) < 5:
            return {"compressed": 0, "reason": "not enough old memories"}

        digest = self._summarise([r.get("content", "") for r in rows])
        if not digest:
            return {"compressed": 0, "reason": "summary failed"}

        self._mem.save(company_id, "digest",
                       title="Memory digest (compressed history)",
                       content=digest, source="maintenance")
        deleted = self._mem.delete_ids([r["id"] for r in rows])
        log.info(f"Compressed {deleted} memories -> 1 digest (company={company_id})")
        return {"compressed": deleted, "digest_chars": len(digest)}

    @staticmethod
    def _summarise(contents: list[str]) -> str:
        joined = "\n---\n".join(c[:400] for c in contents if c)[:6000]
        if len(joined) < 200:
            return ""
        try:
            from app.core.groq_client import get_groq
            resp = get_groq().chat.completions.create(
                model="llama-3.1-8b-instant",
                messages=[
                    {"role": "system", "content":
                        "Compress these older memory snippets into a compact digest of durable "
                        "facts, decisions, names, numbers and outcomes. Drop chit-chat. "
                        "Tight bullet points only."},
                    {"role": "user", "content": joined},
                ],
                temperature=0.2, max_tokens=400,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"memory summarise failed: {e}")
            return ""

    # ── Heartbeat entry points ────────────────────────────────────────────────

    def run_daily_all(self) -> dict:
        pruned = deduped = 0
        for c in self._companies_safe():
            cid = c.get("id")
            if not cid:
                continue
            try:
                pruned += self.prune(cid)
                deduped += self.dedupe(cid)
            except Exception as e:
                log.warning(f"daily memory maintenance failed for {cid}: {str(e)[:60]}")
        if pruned or deduped:
            log.info(f"Memory maintenance (daily): pruned {pruned}, deduped {deduped}")
        return {"pruned": pruned, "deduped": deduped}

    def run_weekly_all(self) -> dict:
        compressed = 0
        for c in self._companies_safe():
            cid = c.get("id")
            if not cid:
                continue
            try:
                compressed += self.compress(cid).get("compressed", 0)
            except Exception as e:
                log.warning(f"weekly compress failed for {cid}: {str(e)[:60]}")
        if compressed:
            log.info(f"Memory maintenance (weekly): compressed {compressed} memories")
        return {"compressed": compressed}

    def _companies_safe(self) -> list:
        try:
            return self._companies.get_all()
        except Exception as e:
            log.warning(f"memory maintenance: list companies failed: {e}")
            return []
