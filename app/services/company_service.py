from uuid import UUID
from app.repositories.company_repository import CompanyRepository
from app.repositories.search_config_repository import SearchConfigRepository
from app.core.exceptions import NotFoundException
from app.core.logger import get_logger

log = get_logger(__name__)

_SEARCH_FIELDS = (
    "target_audience", "target_markets", "competitors", "goals",
    "must_include_topics", "must_exclude_topics",
)


class CompanyService:

    def __init__(self):
        self._company_repo = CompanyRepository()
        self._search_cfg = SearchConfigRepository()

    def _search_payload(self, data: dict) -> dict:
        out = {}
        for k in _SEARCH_FIELDS:
            if k in data and data[k] is not None:
                out[k] = data[k]
        return out

    def _merge_profile(self, company: dict, search_cfg: dict | None) -> dict:
        cfg = search_cfg or {}
        return {
            "id": company.get("id"),
            "name": company.get("name"),
            # The company's public address (careers page). Null until something of this
            # company's is actually published.
            "public_slug": company.get("public_slug"),
            "website": company.get("website"),
            "industry": company.get("industry"),
            "description": company.get("description"),
            "company_size": company.get("company_size"),
            "knowledge": company.get("knowledge"),
            "onboarding_completed": company.get("onboarding_completed"),
            "created_at": company.get("created_at"),
            "target_audience": cfg.get("target_audience") or [],
            "target_markets": cfg.get("target_markets") or [],
            "competitors": cfg.get("competitors") or [],
            "goals": cfg.get("goals") or [],
        }

    def get_profile(self, company_id: str) -> dict:
        company = self._company_repo.get_by_id(UUID(company_id))
        if not company:
            raise NotFoundException("Company not found")
        cfg = self._search_cfg.get(company_id)
        return self._merge_profile(company, cfg)

    def save_profile(self, company_id: str, data: dict) -> dict:
        company = self._company_repo.get_by_id(UUID(company_id))
        if not company:
            raise NotFoundException("Company not found")

        company_update = {}
        for k in ("name", "website", "industry", "description", "company_size", "knowledge"):
            if k in data and data[k] is not None:
                company_update[k] = data[k]

        if company_update:
            company = self._company_repo.update(UUID(company_id), company_update)

        search_update = self._search_payload(data)
        if search_update:
            self._search_cfg.upsert(company_id, search_update)

        cfg = self._search_cfg.get(company_id)
        log.info(f"Company profile updated: {company_id}")
        return self._merge_profile(company, cfg)

    def get_guardrails(self, company_id: str) -> dict:
        from app.services.guardrail_service import GuardrailService
        return GuardrailService().get_guardrails(company_id)

    def save_guardrails(self, company_id: str, data: dict) -> dict:
        from app.services.guardrail_service import GuardrailService
        updates = {k: v for k, v in data.items() if v is not None}
        return GuardrailService().save_guardrails(company_id, updates)
