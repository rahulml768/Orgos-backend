from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

#: How many times the same wording must be approved before Alex offers to automate it.
#: Three, not two: two is a coincidence, and the cost of asking too early is that the
#: founder learns to dismiss the offer.
TRUST_THRESHOLD = 3

#: How far back the evidence counts. A wording approved three times last quarter and never
#: since is not a habit, it is history.
EVIDENCE_WINDOW_DAYS = 90


class PlaybookRepository(BaseRepository):
    """Approved wording Alex can reuse."""

    def __init__(self):
        super().__init__("playbooks")

    def create(self, company_id: str, *, name: str, provider: str, action_name: str,
               template: dict, variables: list[str], auto_send: bool = False) -> dict | None:
        try:
            res = self._db.table(self._table).insert({
                "company_id": company_id,
                "name": name.strip()[:120],
                "provider": provider,
                "action_name": action_name,
                "template": template,
                "variables": variables,
                "auto_send": bool(auto_send),
            }).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            if "duplicate" in str(e).lower() or "unique" in str(e).lower():
                log.info(f"playbook '{name}' already exists for this company")
                return None
            log.warning(f"playbook create failed: {e}")
            return None

    def list_for_company(self, company_id: str, limit: int = 40) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .order("last_used_at", desc=True)
                    .limit(limit).execute()).data or []
        except Exception as e:
            log.warning(f"playbooks unreadable: {e}")
            return []

    def find_by_name(self, company_id: str, name: str) -> dict | None:
        target = (name or "").strip().lower()
        if not target:
            return None
        for row in self.list_for_company(company_id):
            if (row.get("name") or "").strip().lower() == target:
                return row
        return None

    def get(self, playbook_id: str, company_id: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("id", playbook_id).eq("company_id", company_id)
                    .limit(1).execute()).data or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"playbook lookup failed: {e}")
            return None

    def set_auto_send(self, playbook_id: str, company_id: str, on: bool) -> dict | None:
        try:
            res = (self._db.table(self._table).update({"auto_send": bool(on)})
                   .eq("id", playbook_id).eq("company_id", company_id).execute())
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"playbook auto_send update failed: {e}")
            return None

    def delete(self, playbook_id: str, company_id: str) -> bool:
        try:
            self._db.table(self._table).delete().eq("id", playbook_id) \
                .eq("company_id", company_id).execute()
            return True
        except Exception as e:
            log.warning(f"playbook delete failed: {e}")
            return False

    def mark_used(self, playbook_id: str) -> None:
        try:
            row = (self._db.table(self._table).select("times_used")
                   .eq("id", playbook_id).limit(1).execute()).data or []
            used = (row[0].get("times_used") or 0) if row else 0
            self._db.table(self._table).update({
                "times_used": used + 1,
                "last_used_at": datetime.now(timezone.utc).isoformat(),
            }).eq("id", playbook_id).execute()
        except Exception as e:
            log.debug(f"playbook use not recorded: {e}")


class ApprovedSendRepository(BaseRepository):
    """What the founder has actually approved - the evidence behind any offer to automate.

    Kept separate from `approvals` on purpose: that table is a workflow gate with a
    lifecycle, this is an append-only record of "these exact words went out with a human's
    say-so". Only the second one can answer "have they approved this wording before".
    """

    def __init__(self):
        super().__init__("approved_sends")

    def record(self, company_id: str, *, provider: str, action_name: str,
               skeleton: str, props: dict, playbook_id: str | None = None) -> dict | None:
        try:
            res = self._db.table(self._table).insert({
                "company_id": company_id,
                "provider": provider,
                "action_name": action_name,
                "skeleton": skeleton[:8000],
                "props": props,
                "playbook_id": playbook_id,
            }).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"approved send not recorded: {e}")
            return None

    def recent(self, company_id: str, provider: str, action_name: str,
               limit: int = 40) -> list:
        """Past approvals of this action, newest first, within the evidence window."""
        from datetime import timedelta
        cutoff = (datetime.now(timezone.utc)
                  - timedelta(days=EVIDENCE_WINDOW_DAYS)).isoformat()
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .eq("provider", provider)
                    .eq("action_name", action_name)
                    .gte("approved_at", cutoff)
                    .order("approved_at", desc=True)
                    .limit(limit).execute()).data or []
        except Exception as e:
            log.warning(f"approved sends unreadable: {e}")
            return []
