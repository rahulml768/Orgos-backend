"""Structured research output models - validated after LLM synthesis."""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, Field


class Confidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Verdict(str, Enum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    INCONCLUSIVE = "inconclusive"


class SourceOrigin(str, Enum):
    OFFICIAL = "official"        # the subject's own domain (web_official evidence)
    THIRD_PARTY = "third_party"  # independent web, news, or prior internal research
    INFERRED = "inferred"        # the model's own reasoning, not tied to one excerpt


class SourceRef(BaseModel):
    label: str = ""
    source_type: str = Field(default="", description="web | news | memory")
    excerpt: str = ""
    url: str | None = None
    confidence: Confidence = Confidence.MEDIUM
    origin: SourceOrigin = SourceOrigin.THIRD_PARTY


# ── Tolerant coercion ────────────────────────────────────────────────────────
# These models validate LLM synthesis output, so a shape the model reasonably picks must
# not throw. It is not cosmetic: parse_report() raising means the whole research tool
# fails, and the agent then answers the founder from its own training data instead - which
# is how a dossier came back with invented pricing and no files attached at all.


def _as_list(v: Any) -> Any:
    """A single item where a list was asked for (or null) is a list of one."""
    if v is None:
        return []
    if isinstance(v, (str, dict)):
        return [v]
    return v


def _coerce_source(v: Any) -> Any:
    """A plain string where a SourceRef was asked for - a bare URL or a site name."""
    if isinstance(v, str):
        s = v.strip()
        return {"label": s, "url": s} if s.startswith("http") else {"label": s}
    return v


def _coerce_finding(v: Any) -> Any:
    """A plain string where a Finding was asked for - the shape these fields had before
    they carried sources, and still the model's first instinct for a bullet list."""
    if isinstance(v, str):
        return {"headline": v.strip()}
    return v


SourceLike = Annotated[SourceRef, BeforeValidator(_coerce_source)]
SourceList = Annotated[list[SourceLike], BeforeValidator(_as_list)]
StrList = Annotated[list[str], BeforeValidator(_as_list)]


class Finding(BaseModel):
    headline: str
    detail: str = ""
    confidence: Confidence = Confidence.MEDIUM
    sources: SourceList = Field(default_factory=list)
    implications: str = ""
    why_we_believe: str = ""
    conflicting_sources: SourceList = Field(default_factory=list)
    conflict_note: str = ""


FindingLike = Annotated[Finding, BeforeValidator(_coerce_finding)]
FindingList = Annotated[list[FindingLike], BeforeValidator(_as_list)]


class ResearchBriefReport(BaseModel):
    title: str
    executive_summary: StrList = Field(default_factory=list)
    findings: FindingList = Field(default_factory=list)
    gaps: StrList = Field(default_factory=list)
    recommended_actions: StrList = Field(default_factory=list)


class CompetitorDossierReport(BaseModel):
    competitor: str
    overview: FindingList = Field(default_factory=list)     # founded, HQ, funding, size, revenue
    positioning: FindingList = Field(default_factory=list)
    products: FindingList = Field(default_factory=list)     # core products/features/tools
    pricing_signals: FindingList = Field(default_factory=list)
    audience: FindingList = Field(default_factory=list)     # target segments, company size, geography
    channels: StrList = Field(default_factory=list)
    recent_moves: FindingList = Field(default_factory=list)
    strengths: FindingList = Field(default_factory=list)
    weaknesses: FindingList = Field(default_factory=list)
    counter_moves: StrList = Field(default_factory=list)
    findings: FindingList = Field(default_factory=list)


class ClaimVerdictReport(BaseModel):
    claim: str
    verdict: Verdict = Verdict.INCONCLUSIVE
    summary: str = ""
    why_we_believe: str = ""
    supporting_evidence: SourceList = Field(default_factory=list)
    contradicting_evidence: SourceList = Field(default_factory=list)
    safe_to_cite: bool = False
    caveats: StrList = Field(default_factory=list)


class ComparisonRow(BaseModel):
    option: str
    best_for: str = ""
    pros: StrList = Field(default_factory=list)
    cons: StrList = Field(default_factory=list)
    evidence_strength: Confidence = Confidence.MEDIUM
    notes: str = ""


class ComparisonMatrixReport(BaseModel):
    title: str
    criteria: StrList = Field(default_factory=list)
    rows: Annotated[list[ComparisonRow], BeforeValidator(_as_list)] = Field(default_factory=list)
    recommendation: str = ""
    findings: FindingList = Field(default_factory=list)


OUTPUT_MODELS: dict[str, type[BaseModel]] = {
    "research_brief": ResearchBriefReport,
    "competitor_dossier": CompetitorDossierReport,
    "claim_verdict": ClaimVerdictReport,
    "comparison_matrix": ComparisonMatrixReport,
}


def parse_report(report_type: str, data: dict[str, Any]) -> BaseModel:
    model = OUTPUT_MODELS.get(report_type)
    if not model:
        raise ValueError(f"unknown report type: {report_type}")
    return model.model_validate(data)
