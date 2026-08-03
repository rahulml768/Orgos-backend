from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class InterviewFeedbackRepository(BaseRepository):
    """One row per interviewer, per round - a panel's independent assessments."""

    def __init__(self):
        super().__init__("interview_feedback")

    def upsert(self, data: dict) -> dict | None:
        """A second submission from the same interviewer for the same round is an edit of
        their own feedback, never an extra vote."""
        existing = self.find_for_interviewer(
            data["candidate_id"], data["interviewer"], data.get("round"))
        try:
            if existing:
                data = {**data, "submitted_at": datetime.now(timezone.utc).isoformat()}
                res = self._db.table(self._table).update(data).eq("id", existing["id"]).execute()
            else:
                res = self._db.table(self._table).insert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Interview feedback save failed: {e}")
            return None

    def find_for_interviewer(self, candidate_id: str, interviewer: str,
                             round_name: str | None = None) -> dict | None:
        try:
            q = (self._db.table(self._table).select("*")
                 .eq("candidate_id", candidate_id)
                 .ilike("interviewer", (interviewer or "").strip()))
            q = q.eq("round", round_name) if round_name else q.is_("round", "null")
            rows = q.limit(1).execute().data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"Interview feedback lookup failed: {e}")
            return None

    def list_for_candidate(self, candidate_id: str) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("candidate_id", candidate_id)
                    .order("submitted_at", desc=False).execute().data) or []
        except Exception as e:
            log.warning(f"Interview feedback list failed: {e}")
            return []
