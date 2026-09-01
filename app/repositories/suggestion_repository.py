from datetime import datetime, timedelta, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger
from app.services.workflow import playbook_text

log = get_logger(__name__)

#: How long a proposal waits for an answer before it is written off as unread. Long enough
#: to cover a weekend, short enough that the record is about this week rather than history.
STALE_AFTER_DAYS = 4

#: How far back a refusal keeps counting. A "no" from four months ago was about a company
#: that no longer exists; holding it against a suggestion forever would make Alex quieter
#: every month until he stopped proposing anything.
MEMORY_WINDOW_DAYS = 60


class SuggestionRepository(BaseRepository):
    """What Alex proposed, and what became of it.

    The point of the table is the OUTCOME. Conversation memory already keeps what was
    discussed; what was missing is the link between a specific thing Alex put forward and
    the founder's answer to it - without which "they said no to this on Monday" is not a
    fact Alex can hold on Tuesday.
    """

    def __init__(self):
        super().__init__("suggestions")

    # ── writing ──────────────────────────────────────────────────────────────

    def record(self, company_id: str, suggestion: str, *, source: str = "proactive") -> dict | None:
        text = (suggestion or "").strip()
        if not text:
            return None
        try:
            res = self._db.table(self._table).insert({
                "company_id": company_id,
                "source": source,
                "suggestion": text[:2000],
                "skeleton": playbook_text.skeleton(text)[:2000],
            }).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"suggestion not recorded: {e}")
            return None

    def resolve(self, suggestion_id: str, company_id: str, outcome: str,
                note: str | None = None) -> dict | None:
        try:
            res = (self._db.table(self._table).update({
                "outcome": outcome,
                "outcome_note": (note or "").strip()[:1000] or None,
                "resolved_at": datetime.now(timezone.utc).isoformat(),
            }).eq("id", suggestion_id).eq("company_id", company_id).execute())
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"suggestion outcome not saved: {e}")
            return None

    def age_out_unanswered(self, company_id: str) -> int:
        """Mark long-unanswered proposals `ignored`.

        Kept apart from `rejected` deliberately. Silence is not refusal - a founder who
        never saw a suggestion has not turned it down, and teaching Alex otherwise would
        train him out of raising anything that arrived on a busy day. `ignored` says
        "this did not land", which is a fact about DELIVERY, not about the idea.
        """
        cutoff = (datetime.now(timezone.utc) - timedelta(days=STALE_AFTER_DAYS)).isoformat()
        try:
            res = (self._db.table(self._table).update({
                "outcome": "ignored",
                "resolved_at": datetime.now(timezone.utc).isoformat(),
            }).eq("company_id", company_id).eq("outcome", "pending")
                .lt("suggested_at", cutoff).execute())
            return len(res.data or [])
        except Exception as e:
            log.debug(f"suggestion ageing skipped: {e}")
            return 0

    # ── reading ──────────────────────────────────────────────────────────────

    def _within_window(self, company_id: str, outcome: str, limit: int) -> list:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=MEMORY_WINDOW_DAYS)).isoformat()
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("outcome", outcome)
                    .gte("suggested_at", cutoff)
                    .order("suggested_at", desc=True)
                    .limit(limit).execute()).data or []
        except Exception as e:
            log.warning(f"suggestions unreadable: {e}")
            return []

    def rejected(self, company_id: str, limit: int = 20) -> list:
        return self._within_window(company_id, "rejected", limit)

    def accepted(self, company_id: str, limit: int = 20) -> list:
        return self._within_window(company_id, "accepted", limit)

    def pending(self, company_id: str, limit: int = 20) -> list:
        return self._within_window(company_id, "pending", limit)

    def ignored(self, company_id: str, limit: int = 20) -> list:
        return self._within_window(company_id, "ignored", limit)

    def do_not_repeat(self, company_id: str, limit: int = 20) -> list:
        """Suggestions that must not be re-raised in the same shape.

        `rejected` alone was not enough: a founder who ignored (or never answered) the
        same SEO pitch three mornings in a row was still seeing it rewritten daily,
        because silence aged into `ignored` and then fell out of the anti-repeat list.
        Pending ones are included too - they are already on the founder's plate.
        """
        seen: set[str] = set()
        out: list = []
        for row in (self.rejected(company_id, limit=limit)
                    + self.ignored(company_id, limit=limit)
                    + self.pending(company_id, limit=limit)):
            key = (row.get("skeleton") or row.get("suggestion") or "").strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(row)
            if len(out) >= limit:
                break
        return out

    def already_refused(self, company_id: str, candidate: str) -> dict | None:
        """The past refusal this proposal repeats, if there is one.

        Matched on skeleton similarity rather than on the sentence, so rewording an idea
        does not walk it past a founder who already said no to it. The same comparison the
        playbooks use, for the same reason: what is being asked is "is this the same
        THING", and only the moving parts differ between two phrasings of it.
        """
        want = playbook_text.skeleton(candidate or "")
        if not want:
            return None
        for row in self.do_not_repeat(company_id, limit=40):
            if playbook_text.is_same_shape(want, row.get("skeleton") or ""):
                return row
        return None
