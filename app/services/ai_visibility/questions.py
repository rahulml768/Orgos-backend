"""The fixed weekly questions: what a buyer types into an AI engine before they know the company."""
from __future__ import annotations

import json

from app.core.logger import get_logger

log = get_logger(__name__)

_SYSTEM = (
    "Write {count} questions a potential buyer would type into ChatGPT or Perplexity while looking "
    "for a product or service like the one described. Mix: 'best X for Y', 'how do I solve "
    "<problem>', 'X vs Y', 'alternatives to <competitor>', and questions naming the buyer's "
    "situation. Plain buyer wording, no marketing language. NEVER include the company's own name. "
    "Only what the company sells today: nothing it calls coming soon, planned or not yet available. "
    'Return ONLY JSON: {{"questions": ["..."]}}'
)


class _Workspace:
    """Just what site_story reads off an agent: whose site, and its name."""

    def __init__(self, company: dict):
        self.company_id, self._company = company.get("id"), company

    def _company_website(self) -> str:
        return str(self._company.get("website") or "")

    def _company_name(self) -> str:
        return str(self._company.get("name") or "")


def company_topic(company: dict) -> str:
    """What the company sells: its own site's words first, then its record, then its homepage title."""
    bits = [str(company.get(k) or "").strip() for k in ("name", "description", "industry")]
    record = " - ".join(b for b in bits if b)[:400]
    try:
        from app.services.content.site_story import render, site_story
        story = site_story(_Workspace(company)) if company.get("id") else {}
        if story:
            return (render(story, story.get("site", ""))[:1600] + ("\n" + record if record else "")).strip()
    except Exception as e:
        log.debug(f"ai visibility: site story unavailable: {e}")
    if record or not company.get("website"):
        return record
    try:
        from app.services.seo.seo_audit_service import SeoAuditService
        page = SeoAuditService()._page(str(company["website"]))
        return " ".join(x for x in (page.get("title") or "", page.get("meta_description") or "") if x)[:400]
    except Exception as e:
        log.debug(f"ai visibility: homepage unreadable for topic: {e}")
        return ""


def competitors_on_file(company_id: str, limit: int) -> list[str]:
    """The competitors the workspace already keeps, so answers naming them can be counted."""
    try:
        from app.repositories.search_config_repository import SearchConfigRepository
        cfg = SearchConfigRepository().get(company_id) or {}
        return [str(c).strip() for c in (cfg.get("competitors") or []) if str(c).strip()][:limit]
    except Exception:
        return []


def buyer_questions(company: dict, competitors: list[str], count: int, ask=None) -> list[str]:
    """Up to `count` questions that never name the company - one naming it measures nothing."""
    topic = company_topic(company)
    if not topic:
        return []
    raw = (ask or _ask_json)(_SYSTEM.format(count=count),
                             f"What the company sells: {topic}\nCompetitors: {', '.join(competitors) or 'unknown'}")
    name = str(company.get("name") or "").strip().lower()
    seen, out = set(), []
    for q in (raw or {}).get("questions") or []:
        q = " ".join(str(q).split())
        if q and q.lower() not in seen and not (name and name in q.lower()):
            seen.add(q.lower())
            out.append(q)
    return out[:count]


def _ask_json(system: str, user: str, max_tokens: int = 1500, temperature: float = 0.4) -> dict:
    from app.agents.ceo.agent import GROQ_MODEL, _llm_call_resilient
    resp = _llm_call_resilient(model=GROQ_MODEL, grok_fast=True, temperature=temperature, max_tokens=max_tokens,
                               messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    raw = (resp.choices[0].message.content or "").strip()
    start, end = raw.find("{"), raw.rfind("}")
    try:
        value = json.loads(raw[start:end + 1]) if 0 <= start < end else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}
