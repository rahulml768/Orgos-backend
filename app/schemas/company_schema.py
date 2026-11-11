from pydantic import BaseModel, Field, field_validator
from typing import Optional, List


def _clean_tags(value: str | List[str] | None) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p.strip() for p in str(value).replace("\n", ",").split(",") if p.strip()]


def _valid_zone(v):
    """An IANA zone, or a refusal.

    Checked at the boundary because nothing downstream can. `company_clock` resolves an
    unknown zone by logging once and falling back to UTC - which is the right thing for it
    to do and indistinguishable, from the founder's side, from never having set one: their
    morning briefing keeps arriving in the afternoon and the settings screen keeps showing
    the value they chose. A typo has to be refused where somebody is still looking at it.
    """
    if v is None:
        return None
    zone = str(v).strip()
    if not zone:
        return None
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        raise ValueError(f"'{zone}' is not an IANA timezone (e.g. Europe/Berlin, "
                         f"America/New_York, Asia/Kolkata)")
    return zone


class CompanyProfileFields(BaseModel):
    website: Optional[str] = None
    industry: Optional[str] = None
    description: Optional[str] = None
    company_size: Optional[str] = None
    knowledge: Optional[str] = None
    #: IANA zone for everything scheduled: the morning briefing, the proactive review, the
    #: weekly roster. Null means nobody has said, and the fallback is UTC - which is why the
    #: sign-up form sends the browser's own zone rather than leaving this for a settings
    #: screen nobody visits. See migration 082.
    timezone: Optional[str] = None
    target_audience: Optional[List[str]] = None
    target_markets: Optional[List[str]] = None
    competitors: Optional[List[str]] = None
    goals: Optional[List[str]] = None

    @field_validator("timezone", mode="before")
    @classmethod
    def check_timezone(cls, v):
        return _valid_zone(v)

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
    #: Sent by the sign-up form from the browser (`Intl.DateTimeFormat().resolvedOptions()
    #: .timeZone`), because this is the one moment the answer is free and certain. Asked for
    #: at creation rather than left to a settings screen: until it is set the company runs
    #: on UTC, and a founder in Berlin or Sydney gets their MORNING briefing in the middle
    #: of the afternoon or the middle of the night - working software, arriving at the wrong
    #: end of the day, which for a morning briefing is the same as not working.
    #:
    #: The browser is authoritative about where someone is right now, which is why this is
    #: not a guess in the way reading it off a company address would be - a registered
    #: office is often a different country from the person running the company.
    timezone: Optional[str] = None
    target_audience: Optional[List[str]] = None
    target_markets: Optional[List[str]] = None
    competitors: Optional[List[str]] = None
    goals: Optional[List[str]] = None

    @field_validator("timezone", mode="before")
    @classmethod
    def check_timezone(cls, v):
        return _valid_zone(v)

    @field_validator("target_audience", "target_markets", "competitors", "goals", mode="before")
    @classmethod
    def normalize_tags(cls, v):
        if v is None:
            return None
        return _clean_tags(v)


class UpdateCompanyProfileRequest(CompanyProfileFields):
    name: Optional[str] = None
    #: The company's logo as a small image data URL; an empty string removes it.
    logo_url: Optional[str] = None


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
    # What THIS account may post. Same reason as the field above: this model is what the
    # PATCH body parses into, so a key missing here never reaches save_guardrails and the
    # setting silently stays null however many times it is sent.
    post_char_limit_twitter: Optional[int] = None
    post_char_limit_linkedin: Optional[int] = None


class InstallDepartmentsRequest(BaseModel):
    template_ids: List[str]
    #: Which parts of a department that comes in parts to install (Marketing's modules);
    #: left out, everything is installed.
    modules: Optional[List[str]] = None


class AddModulesRequest(BaseModel):
    modules: List[str]


class GapAnswer(BaseModel):
    """One line the site did not state, in the founder's own words. `label` is the gap as
    GET /onboarding/learned listed it ("Pricing"); `answer` is stored exactly as typed."""
    label: str = Field(min_length=1, max_length=80)
    answer: str = Field(min_length=1, max_length=600)


class AnswerGapsRequest(BaseModel):
    answers: List[GapAnswer] = Field(min_length=1, max_length=20)


class BrandColor(BaseModel):
    hex: str
    name: Optional[str] = None
    use: Optional[str] = None


class BrandVoiceRule(BaseModel):
    dimension: str
    guideline: str
    say: Optional[str] = None
    never: Optional[str] = None


class BrandStrategyEdit(BaseModel):
    category: Optional[str] = None
    positioning: Optional[str] = None
    primary_message: Optional[str] = None
    worldview: Optional[str] = None
    audience: Optional[List[str]] = None


class BrandReviewRequest(BaseModel):
    """The brand confirm step. Every part is optional: "Looks right" sends only
    `confirm: true`; an edit sends the parts that changed, with or without confirming."""
    strategy: Optional[BrandStrategyEdit] = None
    colors: Optional[List[BrandColor]] = None
    voice: Optional[List[BrandVoiceRule]] = None
    confirm: bool = False
