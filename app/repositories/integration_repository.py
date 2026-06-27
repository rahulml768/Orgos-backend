from app.db.base_repository import BaseRepository


class IntegrationRepository(BaseRepository):

    def __init__(self):
        super().__init__("integrations")

    def get_by_company(self, company_id: str) -> list:
        result = self._db.table(self._table).select("*").eq("company_id", company_id).execute()
        return result.data or []

    def get_by_company_and_provider(self, company_id: str, provider: str):
        return self.find_one(company_id=company_id, provider=provider)

    def get_active(self, company_id: str) -> list:
        result = (
            self._db.table(self._table)
            .select("provider, status, connection_id")
            .eq("company_id", company_id)
            .eq("status", "connected")
            .execute()
        )
        return result.data or []

    def upsert(self, data: dict):
        result = self._db.table(self._table).upsert(
            data, on_conflict="company_id,provider"
        ).execute()
        return result.data[0] if result.data else None

    def disconnect(self, company_id: str, provider: str):
        result = (
            self._db.table(self._table)
            .update({"status": "disconnected", "connection_id": None})
            .eq("company_id", company_id)
            .eq("provider", provider)
            .execute()
        )
        return result.data[0] if result.data else None

    def merge_config(self, company_id: str, provider: str, patch: dict) -> dict | None:
        existing = self.get_by_company_and_provider(company_id, provider)
        if existing:
            base = dict(existing.get("config") or {})
            if "action_permissions" in patch:
                merged_permissions = {
                    **(base.get("action_permissions") or {}),
                    **patch["action_permissions"],
                }
                base = {**base, **patch, "action_permissions": merged_permissions}
            else:
                base = {**base, **patch}
            config = base
            status = existing.get("status") or "configured"
            connection_id = existing.get("connection_id")
        else:
            config = patch
            status = "configured"
            connection_id = None

        return self.upsert({
            "company_id": company_id,
            "provider": provider,
            "status": status,
            "connection_id": connection_id,
            "config": config,
        })
