"""AI visibility storage: tracking config and weekly scans, and nothing else."""
from __future__ import annotations

from datetime import date, datetime, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

_SCAN_LIST = ("id,company_id,week_start,status,attempts,score,engines,share_of_voice,gaps,"
              "top_cited_sites,questions,answers,error,started_at,finished_at")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class VisibilityRepository:
    def __init__(self, db=None):
        if db is None:
            from app.db.client import supabase as db
        self._db = db

    # ── tracking ─────────────────────────────────────────────────────────────

    def tracking(self, company_id: str) -> dict | None:
        rows = (self._db.table("ai_visibility_tracking").select("*")
                .eq("company_id", company_id).limit(1).execute().data or [])
        return rows[0] if rows else None

    def save_tracking(self, company_id: str, *, questions: list[str], competitors: list[str],
                      enabled: bool = True) -> dict:
        rows = (self._db.table("ai_visibility_tracking").upsert({
            "company_id": company_id, "questions": questions, "competitors": competitors,
            "enabled": enabled, "updated_at": _now()}, on_conflict="company_id").execute().data or [])
        return rows[0] if rows else {}

    def update_tracking(self, company_id: str, fields: dict) -> dict | None:
        rows = (self._db.table("ai_visibility_tracking").update({**fields, "updated_at": _now()})
                .eq("company_id", company_id).execute().data or [])
        return rows[0] if rows else None

    def enabled_trackings(self) -> list[dict]:
        return (self._db.table("ai_visibility_tracking").select("*")
                .eq("enabled", True).order("created_at").execute().data or [])

    # ── this week's scans: who ran, who may take over ────────────────────────

    def scans_for_week(self, company_ids: list[str], week_start: date) -> dict[str, dict]:
        """company_id -> its scan row for this week, for the companies asked about."""
        if not company_ids:
            return {}
        rows = (self._db.table("ai_visibility_scans")
                .select("id,company_id,status,attempts,started_at,finished_at")
                .in_("company_id", company_ids).eq("week_start", week_start.isoformat())
                .execute().data or [])
        return {str(r["company_id"]): r for r in rows}

    def claim(self, company_id: str, week_start: date, worker: str, questions: list[str]) -> dict | None:
        """This week's scan, started by this worker; None when another worker inserted it first."""
        try:
            rows = self._db.table("ai_visibility_scans").insert({
                "company_id": company_id, "week_start": week_start.isoformat(),
                "worker": worker, "questions": questions}).execute().data or []
        except Exception as e:
            if "duplicate" in str(e).lower() or "23505" in str(e):
                return None
            raise
        return rows[0] if rows else None

    def retake(self, scan: dict, worker: str, *, stale_before: datetime, retry_before: datetime,
               max_attempts: int) -> dict | None:
        """Take over a stuck running scan or retry a failed one; attempts is the version both must match."""
        query = (self._db.table("ai_visibility_scans")
                 .update({"status": "running", "worker": worker, "started_at": _now(),
                          "attempts": int(scan.get("attempts") or 1) + 1, "error": None})
                 .eq("id", scan["id"]).eq("attempts", int(scan.get("attempts") or 1)))
        if scan.get("status") == "running":
            query = query.eq("status", "running").lt("started_at", stale_before.isoformat())
        elif scan.get("status") == "failed" and int(scan.get("attempts") or 1) < max_attempts:
            query = query.eq("status", "failed").lt("finished_at", retry_before.isoformat())
        else:
            return None
        rows = query.execute().data or []
        return rows[0] if rows else None

    def finish(self, scan_id: str, fields: dict) -> None:
        """Save the scan; before migration 157 the insights column is missing and is left out."""
        row = {**fields, "status": "done", "error": None, "finished_at": _now()}
        try:
            self._db.table("ai_visibility_scans").update(row).eq("id", scan_id).execute()
        except Exception as e:
            if "insights" not in str(e):
                raise
            row.pop("insights", None)
            self._db.table("ai_visibility_scans").update(row).eq("id", scan_id).execute()

    def fail(self, scan_id: str, error: str) -> None:
        self._db.table("ai_visibility_scans").update(
            {"status": "failed", "error": (error or "")[:300], "finished_at": _now()}).eq("id", scan_id).execute()

    # ── history ──────────────────────────────────────────────────────────────

    def history(self, company_id: str, limit: int, *, with_answers: bool = False) -> list[dict]:
        """Finished scans, newest first."""
        fields = _SCAN_LIST if with_answers else _SCAN_LIST.replace(",answers", "")
        try:
            return self._read_done(company_id, fields + ",insights", limit)
        except Exception as e:
            if "insights" not in str(e):                 # before migration 157 the column is missing
                raise
            return self._read_done(company_id, fields, limit)

    def _read_done(self, company_id: str, fields: str, limit: int) -> list[dict]:
        return (self._db.table("ai_visibility_scans").select(fields).eq("company_id", company_id)
                .eq("status", "done").order("week_start", desc=True).limit(limit).execute().data or [])

    def latest_any(self, company_id: str) -> dict | None:
        """The newest scan in any state, so the page can say a scan is running or failed."""
        rows = (self._db.table("ai_visibility_scans").select("id,week_start,status,error,started_at,finished_at")
                .eq("company_id", company_id).order("week_start", desc=True).limit(1).execute().data or [])
        return rows[0] if rows else None
