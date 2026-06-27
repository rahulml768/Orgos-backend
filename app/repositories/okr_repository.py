from datetime import datetime, timezone
from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _progress(kr: dict) -> int:
    """Percent toward target (0-100), clamped. Returns 0 if no target set."""
    target = kr.get("target_value")
    current = kr.get("current_value") or 0
    try:
        target = float(target)
        if target == 0:
            return 0
        pct = round(float(current) / target * 100)
        return max(0, min(100, pct))
    except (TypeError, ValueError):
        return 0


class OkrRepository(BaseRepository):
    """Objectives & Key Results — the strategic layer above tasks."""

    def __init__(self):
        super().__init__("objectives")
        self._kr_table = "key_results"

    # ── Objectives ────────────────────────────────────────────────────────────

    def create_objective(
        self,
        company_id: str,
        title: str,
        timeframe: str | None = None,
        key_results: list[dict] | None = None,
    ) -> dict | None:
        record = {"company_id": company_id, "title": title, "status": "active"}
        if timeframe:
            record["timeframe"] = timeframe
        try:
            res = self._db.table(self._table).insert(record).execute()
            obj = res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Objective create failed: {e}")
            return None
        if not obj:
            return None

        krs_out = []
        for kr in (key_results or []):
            saved = self.add_key_result(
                company_id=company_id,
                objective_id=obj["id"],
                description=kr.get("description", ""),
                target_value=kr.get("target_value"),
                current_value=kr.get("current_value", 0),
                unit=kr.get("unit"),
            )
            if saved:
                krs_out.append(saved)
        obj["key_results"] = krs_out
        return obj

    def add_key_result(
        self,
        company_id: str,
        objective_id: str,
        description: str,
        target_value=None,
        current_value=0,
        unit: str | None = None,
    ) -> dict | None:
        record = {
            "company_id": company_id,
            "objective_id": objective_id,
            "description": description,
            "current_value": current_value or 0,
        }
        if target_value is not None:
            record["target_value"] = target_value
        if unit:
            record["unit"] = unit
        try:
            res = self._db.table(self._kr_table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Key result add failed: {e}")
            return None

    def update_key_result(self, kr_id: str, company_id: str, current_value) -> dict | None:
        try:
            res = (
                self._db.table(self._kr_table)
                .update({"current_value": current_value, "updated_at": _now()})
                .eq("id", kr_id)
                .eq("company_id", company_id)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Key result update failed: {e}")
            return None

    def set_objective_status(self, objective_id: str, company_id: str, status: str) -> dict | None:
        try:
            res = (
                self._db.table(self._table)
                .update({"status": status, "updated_at": _now()})
                .eq("id", objective_id)
                .eq("company_id", company_id)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"Objective status update failed: {e}")
            return None

    # ── Reads ─────────────────────────────────────────────────────────────────

    def get_objective(self, objective_id: str, company_id: str) -> dict | None:
        try:
            res = (
                self._db.table(self._table)
                .select("*")
                .eq("id", objective_id)
                .eq("company_id", company_id)
                .limit(1)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception:
            return None

    def get_key_result(self, kr_id: str, company_id: str) -> dict | None:
        try:
            res = (
                self._db.table(self._kr_table)
                .select("*")
                .eq("id", kr_id)
                .eq("company_id", company_id)
                .limit(1)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception:
            return None

    def get_okrs(self, company_id: str, status: str = "active") -> list:
        """Objectives with their key results + computed progress."""
        try:
            q = self._db.table(self._table).select("*").eq("company_id", company_id)
            if status:
                q = q.eq("status", status)
            objs = q.order("created_at", desc=True).execute().data or []
        except Exception as e:
            log.warning(f"get_okrs failed: {e}")
            return []
        if not objs:
            return []

        obj_ids = [o["id"] for o in objs]
        try:
            krs = (
                self._db.table(self._kr_table)
                .select("*")
                .in_("objective_id", obj_ids)
                .execute()
                .data or []
            )
        except Exception:
            krs = []

        by_obj: dict[str, list] = {}
        for kr in krs:
            kr["progress"] = _progress(kr)
            by_obj.setdefault(kr["objective_id"], []).append(kr)

        for o in objs:
            o_krs = by_obj.get(o["id"], [])
            o["key_results"] = o_krs
            o["progress"] = round(sum(k["progress"] for k in o_krs) / len(o_krs)) if o_krs else 0
        return objs
