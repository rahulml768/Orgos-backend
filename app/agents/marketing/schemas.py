"""Structured research output models - validated after LLM synthesis."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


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
    label: str
    source_type: str = Field(description="web | news | memory")
    excerpt: str = ""
    url: str | None = None
    confidence: Confidence = Confidence.MEDIUM
    origin: SourceOrigin = SourceOrigin.THIRD_PARTY


class Finding(BaseModel):
    headline: str
    detail: str
    confidence: Confidence = Confidence.MEDIUM
    sources: list[SourceRef] = Field(default_factory=list)
    implications: str = ""
    why_we_believe: str = ""
    conflicting_sources: list[SourceRef] = Field(default_factory=list)
    conflict_note: str = ""


class ResearchBriefReport(BaseModel):
    title: str
    executive_summary: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)


class CompetitorDossierReport(BaseModel):
    competitor: str
    overview: list[Finding] = Field(default_factory=list)     # founded, HQ, funding, size, revenue
    positioning: list[Finding] = Field(default_factory=list)
    products: list[Finding] = Field(default_factory=list)     # core products/features/tools
    pricing_signals: list[Finding] = Field(default_factory=list)
    audience: list[Finding] = Field(default_factory=list)     # target customer segments, company size, geography
    channels: list[str] = Field(default_factory=list)
    recent_moves: list[Finding] = Field(default_factory=list)
    strengths: list[Finding] = Field(default_factory=list)
    weaknesses: list[Finding] = Field(default_factory=list)
    counter_moves: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)


class ClaimVerdictReport(BaseModel):
    claim: str
    verdict: Verdict
    summary: str
    why_we_believe: str = ""
    supporting_evidence: list[SourceRef] = Field(default_factory=list)
    contradicting_evidence: list[SourceRef] = Field(default_factory=list)
    safe_to_cite: bool = False
    caveats: list[str] = Field(default_factory=list)


class ComparisonRow(BaseModel):
    option: str
    best_for: str = ""
    pros: list[str] = Field(default_factory=list)
    cons: list[str] = Field(default_factory=list)
    evidence_strength: Confidence = Confidence.MEDIUM
    notes: str = ""


class ComparisonMatrixReport(BaseModel):
    title: str
    criteria: list[str] = Field(default_factory=list)
    rows: list[ComparisonRow] = Field(default_factory=list)
    recommendation: str = ""
    findings: list[Finding] = Field(default_factory=list)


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
