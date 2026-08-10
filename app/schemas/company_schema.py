from pydantic import BaseModel, field_validator
from typing import Optional, List


def _clean_tags(value: str | List[str] | None) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p.strip() for p in str(value).replace("\n", ",").split(",") if p.strip()]


class CompanyProfileFields(BaseModel):
    website: Optional[str] = None
    industry: Optional[str] = None
    description: Optional[str] = None
    company_size: Optional[str] = None
    knowledge: Optional[str] = None
    target_audience: Optional[List[str]] = None
    target_markets: Optional[List[str]] = None
    competitors: Optional[List[str]] = None
    goals: Optional[List[str]] = None

    @field_validator("target_audience", "target_markets", "competitors", "goals", mode="before")
    @classmethod
    def normalize_tags(cls, v):
        if v is None:
            return None
        return _clean_tags(v)


class CreateCompanyRequest(BaseModel):
    name: str
    website: Optional[str] = None
    industry: Optional[str] = None
    description: Optional[str] = None
    company_size: Optional[str] = None
    knowledge: Optional[str] = None
    target_audience: Optional[List[str]] = None
    target_markets: Optional[List[str]] = None
    competitors: Optional[List[str]] = None
    goals: Optional[List[str]] = None

    @field_validator("target_audience", "target_markets", "competitors", "goals", mode="before")
    @classmethod
    def normalize_tags(cls, v):
        if v is None:
            return None
        return _clean_tags(v)


class UpdateCompanyProfileRequest(CompanyProfileFields):
    name: Optional[str] = None


class CompanyGuardrailsRequest(BaseModel):
    max_workflow_runtime_minutes: Optional[int] = None
    max_workflow_step_failures: Optional[int] = None
    max_paid_spend_inr: Optional[float] = None
    max_daily_paid_spend_inr: Optional[float] = None
    max_daily_agent_failures: Optional[int] = None
    monitoring_enabled: Optional[bool] = None
    alert_stale_approval_hours: Optional[int] = None
    # Let MarketingTick publish organic social copy unattended. Needed here as well as in
    # DEFAULT_GUARDRAILS: this model is what the PATCH body is parsed into, so a field absent
    # from it never reaches save_guardrails at all.
    auto_publish_organic: Optional[bool] = None


class InstallDepartmentsRequest(BaseModel):
    template_ids: List[str]
