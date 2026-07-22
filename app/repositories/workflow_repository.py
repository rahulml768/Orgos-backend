from __future__ import annotations

import time
from datetime import datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)


class WorkflowRepository(BaseRepository):

    def __init__(self):
        super().__init__("workflow_runs")

    # ── Templates ─────────────────────────────────────────────────────────────

    def list_templates(self, department_template_id: str, *, active_only: bool = True) -> list:
        try:
            q = (
                self._db.table("workflow_templates")
                .select("id, slug, name, description, version, definition, is_active")
                .eq("department_template_id", department_template_id)
            )
            if active_only:
                q = q.eq("is_active", True)
            return q.order("name").execute().data or []
        except Exception as e:
            log.warning(f"list_templates failed: {e}")
            return []

    def get_template_by_slug(self, department_template_id: str, slug: str) -> dict | None:
        try:
            res = (
                self._db.table("workflow_templates")
                .select("*")
                .eq("department_template_id", department_template_id)
                .eq("slug", slug)
                .eq("is_active", True)
                .limit(1)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"get_template_by_slug failed: {e}")
            return None

    def upsert_template(self, department_template_id: str, seed: dict) -> dict | None:
        slug = seed["slug"]
        definition = {
            "inputs": seed.get("inputs") or [],
            "steps": seed.get("steps") or [],
        }
        row = {
            "department_template_id": department_template_id,
            "slug": slug,
            "name": seed["name"],
            "description": seed.get("description") or "",
            "definition": definition,
            "version": seed.get("version") or 1,
            "is_active": True,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            existing = self.get_template_by_slug(department_template_id, slug)
            if existing:
                res = (
                    self._db.table("workflow_templates")
                    .update(row)
                    .eq("id", existing["id"])
                    .execute()
                )
                return res.data[0] if res.data else existing
            res = self._db.table("workflow_templates").insert(row).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"upsert_template failed [{slug}]: {e}")
            return None

    def department_template_id_for_name(self, name: str) -> str | None:
        try:
            res = (
                self._db.table("department_templates")
                .select("id")
                .eq("name", name)
                .limit(1)
                .execute()
            )
            return res.data[0]["id"] if res.data else None
        except Exception:
            return None

    # ── Runs ──────────────────────────────────────────────────────────────────

    def create_run(
        self,
        *,
        company_id: str,
        department_id: str,
        template: dict,
        inputs: dict,
        started_by: str | None,
    ) -> dict | None:
        row = {
            "company_id": company_id,
            "department_id": department_id,
            "template_id": template.get("id"),
            "template_slug": template.get("slug"),
            "template_version": template.get("version") or 1,
            "status": "pending",
            "current_step_index": 0,
            "inputs": inputs,
            "state": {"steps": {}, "context": {}},
            "started_by": started_by,
        }
        try:
            res = self._db.table("workflow_runs").insert(row).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"create_run failed: {e}")
            return None

    def get_run(self, run_id: str, company_id: str) -> dict | None:
        try:
            res = (
                self._db.table("workflow_runs")
                .select("*")
                .eq("id", run_id)
                .eq("company_id", company_id)
                .limit(1)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception:
            return None

    def list_runs(self, company_id: str, department_id: str | None = None, limit: int = 50) -> list:
        try:
            q = (
                self._db.table("workflow_runs")
                .select("id, template_slug, status, current_step_index, started_by, created_at, updated_at")
                .eq("company_id", company_id)
                .order("created_at", desc=True)
                .limit(limit)
            )
            if department_id:
                q = q.eq("department_id", department_id)
            return q.execute().data or []
        except Exception:
            return []

    def list_stuck_runs(self, older_than_minutes: int = 30, limit: int = 20) -> list:
        """Runs stuck in 'running' with no update for a while - candidates for
        auto-recovery after a crash or network drop mid-step. A live execution
        stamps updated_at after every step, so a long-stale 'running' run means
        the executor that owned it is gone."""
        from datetime import timedelta
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=older_than_minutes)).isoformat()
        try:
            return (
                self._db.table("workflow_runs")
                .select("id, company_id, department_id, template_id, template_slug, "
                        "status, current_step_index, updated_at")
                .eq("status", "running")
                .lt("updated_at", cutoff)
                .order("updated_at")
                .limit(limit)
                .execute()
                .data or []
            )
        except Exception as e:
            log.warning(f"list_stuck_runs failed: {e}")
            return []

    def update_run(self, run_id: str, company_id: str, data: dict) -> dict | None:
        data = {**data, "updated_at": datetime.now(timezone.utc).isoformat()}
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                res = (
                    self._db.table("workflow_runs")
                    .update(data)
                    .eq("id", run_id)
                    .eq("company_id", company_id)
                    .execute()
                )
                return res.data[0] if res.data else None
            except Exception as e:
                last_err = e
                log.warning(f"update_run failed (attempt {attempt + 1}/3): {e}")
                time.sleep(0.5 * (attempt + 1))
        log.error(f"update_run gave up after retries: {last_err}")
        return None
