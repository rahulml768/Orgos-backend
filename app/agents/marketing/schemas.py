"""Structured research output models - validated after LLM synthesis."""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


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
    THIRD_PARTY = "third_party"  # independent web or news
    # Our own earlier report. Filed under THIRD_PARTY it read as independent corroboration
    # for something we had only said before, so a claim we got wrong once came back
    # confirmed - by us - at high confidence on every run after.
    PRIOR_WORK = "prior_work"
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


def _as_str_list(v: Any) -> Any:
    """A list of plain strings, tolerating the finding-shaped dicts the model reaches for.
    The synthesis prompt calls counter_moves and channels OUR JUDGEMENT, so the model
    sometimes gives them the full Finding shape (headline/detail/origin) - take the claim
    out instead of failing the entire report over a container type. Blanks are dropped so a
    stray empty entry never renders as an empty bullet."""
    items = _as_list(v)
    if not isinstance(items, list):
        return items
    out: list[Any] = []
    for item in items:
        if isinstance(item, dict):
            for key in ("headline", "point", "text", "label", "name", "detail"):
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    out.append(val.strip())
                    break
            continue
        if isinstance(item, str):
            if item.strip():
                out.append(item.strip())
            continue
        out.append(item)  # wrong type - let pydantic report it
    return out


def _as_text(v: Any) -> Any:
    """One string where a list or a source was given: a matrix's notes came back as the list of
    sources behind the row, and the whole comparison failed validation over it."""
    if isinstance(v, (list, tuple)):
        parts = []
        for item in v:
            if isinstance(item, dict):
                label = str(item.get("label") or item.get("headline") or item.get("text") or "").strip()
                url = str(item.get("url") or "").strip()
                if url.startswith("http"):
                    parts.append(f"[{label or url}]({url})")
                elif label:
                    parts.append(label)
            elif str(item or "").strip():
                parts.append(str(item).strip())
        return "; ".join(parts)
    if isinstance(v, dict):
        return _as_text([v])
    return "" if v is None else v


Text = Annotated[str, BeforeValidator(_as_text)]
SourceLike = Annotated[SourceRef, BeforeValidator(_coerce_source)]
SourceList = Annotated[list[SourceLike], BeforeValidator(_as_list)]
StrList = Annotated[list[str], BeforeValidator(_as_str_list)]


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


class TimelineEvent(BaseModel):
    """One dated move, for the competitor's trajectory. `period` is whatever the evidence
    actually says - "2024", "Q3 2025", "Apr 2023" - never a date narrowed beyond it."""
    model_config = ConfigDict(extra="ignore")
    period: str
    event: str
    detail: str = ""
    sources: SourceList = Field(default_factory=list)


class DimensionScore(BaseModel):
    """OUR rating of the competitor on one dimension, 0-10. An assessment, never a measured
    figure - so the rationale is required: a bare number invites being read as data."""
    dimension: str
    score: float = Field(ge=0, le=10)
    rationale: str = ""


class ComparisonRowFeature(BaseModel):
    """One row of the feature grid. Values are short verdicts ("yes" / "no" / "partial" /
    "not on file"), not prose - the grid is scanned, not read."""
    feature: str
    us: str = ""
    competitor: str = ""
    others: StrList = Field(default_factory=list)
    note: str = ""


class PlanAction(BaseModel):
    """One move in the 90-day plan against a competitor. `horizon` buckets it; `rationale`
    ties it back to a researched fact so the plan is answerable, not aspirational."""
    horizon: str = ""
    action: str
    rationale: str = ""


class Alert(BaseModel):
    """A change since the last dossier on this competitor. Computed by DIFFING two stored
    reports, never written by a model - the whole point is that it is verifiably new."""
    kind: str = Field(default="changed", description="new | changed | removed")
    section: str = ""
    headline: str
    detail: str = ""
    sources: SourceList = Field(default_factory=list)


TimelineList = Annotated[list[TimelineEvent], BeforeValidator(_as_list)]
PlanList = Annotated[list[PlanAction], BeforeValidator(_as_list)]
AlertList = Annotated[list[Alert], BeforeValidator(_as_list)]
ScoreList = Annotated[list[DimensionScore], BeforeValidator(_as_list)]
ComparisonFeatureList = Annotated[list[ComparisonRowFeature], BeforeValidator(_as_list)]


class CompetitorDossierReport(BaseModel):
    competitor: str
    overview: FindingList = Field(default_factory=list)     # founded, HQ, ownership, scale
    # Hard metrics a founder sizes a rival by: traffic, headcount, funding, revenue estimate,
    # tech stack, hiring trend, top countries, named customers, integrations. Every figure
    # here must carry its source or be left out - these are exactly the numbers that get
    # invented most readily.
    firmographics: FindingList = Field(default_factory=list)
    positioning: FindingList = Field(default_factory=list)
    products: FindingList = Field(default_factory=list)     # core products/features/tools
    pricing_signals: FindingList = Field(default_factory=list)
    audience: FindingList = Field(default_factory=list)     # target segments, company size, geography
    channels: StrList = Field(default_factory=list)
    recent_moves: FindingList = Field(default_factory=list)
    timeline: TimelineList = Field(default_factory=list)    # their trajectory, by period
    # Full SWOT. strengths/weaknesses are theirs; opportunities/threats are what the market
    # opens up or closes on them; moat is what would be hard for anyone to copy.
    strengths: FindingList = Field(default_factory=list)
    weaknesses: FindingList = Field(default_factory=list)
    opportunities: FindingList = Field(default_factory=list)
    threats: FindingList = Field(default_factory=list)
    moat: FindingList = Field(default_factory=list)
    scores: ScoreList = Field(default_factory=list)         # our 0-10 read, per dimension
    comparison: ComparisonFeatureList = Field(default_factory=list)  # us vs them vs others
    counter_moves: StrList = Field(default_factory=list)    # where WE can win
    action_plan: PlanList = Field(default_factory=list)     # 90-day moves against them
    # What changed since the last dossier on this competitor. Filled by diffing the stored
    # previous report, so a dossier reads as live rather than as a snapshot.
    alerts: AlertList = Field(default_factory=list)
    # The "so what" - what the founder should conclude. Last in the schema because it is
    # written from everything above.
    key_takeaways: StrList = Field(default_factory=list)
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
    best_for: Text = ""
    pros: StrList = Field(default_factory=list)
    cons: StrList = Field(default_factory=list)
    evidence_strength: Confidence = Confidence.MEDIUM
    notes: Text = ""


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


def _demote_prior_work_only(report: BaseModel) -> BaseModel:
    """A claim resting only on our own earlier report is not high confidence.

    Nothing about it was checked this run - it is what we said last time, carried forward.
    Left at high confidence it hardens: a dossier cited itself as corroboration, so a claim
    we got wrong once came back confirmed, by us, on every run after, and the badge said
    the evidence was strong. The instruction to the model says this too; the rule lives
    here as well because an instruction is a request and this is a guarantee.
    """
    for field in type(report).model_fields:
        items = getattr(report, field, None)
        if not isinstance(items, list):
            continue
        for item in items:
            srcs = getattr(item, "sources", None)
            if not isinstance(srcs, list) or not srcs:
                continue
            if all(getattr(s, "origin", None) == SourceOrigin.PRIOR_WORK for s in srcs):
                fields = getattr(type(item), "model_fields", {})
                if "confidence" in fields and getattr(item, "confidence", None) == Confidence.HIGH:
                    item.confidence = Confidence.MEDIUM
                if "why_we_believe" not in fields:
                    continue
                why = (getattr(item, "why_we_believe", "") or "").strip()
                note = "carried over from earlier research; not re-verified in this run"
                if note not in why.lower():
                    item.why_we_believe = f"{why} ({note})".strip() if why else note.capitalize()
    return report


def parse_report(report_type: str, data: dict[str, Any]) -> BaseModel:
    model = OUTPUT_MODELS.get(report_type)
    if not model:
        raise ValueError(f"unknown report type: {report_type}")
    return _demote_prior_work_only(model.model_validate(data))
