"""Deterministic ATS skills checklist against résumé evidence.

Skills lists are ALWAYS per-role (role_spec.screening_skills or legacy must_haves).
Nothing here invents a default checklist for SEO, engineering, or any other field -
a Backend Engineer and an SEO Analyst get different must/nice lists from scoping /
JD extract. The synonym map only helps match aliases when THAT role already lists
the skill (e.g. role says "Google Analytics" and the résumé says "GA4").
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.core.logger import get_logger

log = get_logger(__name__)

# Optional aliases when a role already requires the skill. Not a global required set.
# Adjacent stacks (NestJS → Node) are primarily judged by LLM; these are cheap exact hits.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "google analytics": ("ga4", "ga 4", "google analytic", "universal analytics"),
    "google search console": ("gsc", "search console", "webmaster tools"),
    "ahrefs": ("ahref",),
    "semrush": ("sem rush",),
    "javascript": ("js", "ecmascript", "node.js", "nodejs", "node js"),
    "node.js": ("nodejs", "node js", "node", "nestjs", "nest.js", "nest js",
                "express", "express.js", "expressjs", "fastify", "koa"),
    "nodejs": ("node.js", "node js", "node", "nestjs", "nest.js", "express"),
    "typescript": ("ts",),
    "react": ("reactjs", "react.js", "next.js", "nextjs", "next js"),
    "next.js": ("nextjs", "next js"),
    "python": ("py", "django", "flask", "fastapi"),
    "postgresql": ("postgres", "psql"),
    "mongodb": ("mongo", "mongoose"),
    "kubernetes": ("k8s",),
    "amazon web services": ("aws",),
    "google cloud": ("gcp", "google cloud platform"),
    "microsoft azure": ("azure",),
    "search engine optimization": ("seo",),
    "pay per click": ("ppc",),
    "customer relationship management": ("crm",),
}


def _fold(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").casefold()).strip()


def _skill_entry(raw: Any) -> dict | None:
    """One skill as {label, aliases}. Strings and {label, aliases} both accepted."""
    if isinstance(raw, str):
        label = raw.strip()
        return {"label": label, "aliases": []} if label else None
    if isinstance(raw, dict):
        label = str(raw.get("label") or raw.get("name") or raw.get("skill") or "").strip()
        if not label:
            return None
        aliases = raw.get("aliases") or raw.get("aka") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        return {
            "label": label,
            "aliases": [str(a).strip() for a in aliases if str(a or "").strip()][:12],
        }
    return None


def normalize_skills(role_spec: dict | None) -> dict:
    """Pull must/nice from role_spec. Empty must → ATS gate is skipped for that role."""
    spec = role_spec if isinstance(role_spec, dict) else {}
    block = spec.get("screening_skills") if isinstance(spec.get("screening_skills"), dict) else {}

    must_raw = block.get("must") if block else None
    nice_raw = block.get("nice") if block else None
    if must_raw is None:
        must_raw = spec.get("must_haves") or []
    if nice_raw is None:
        nice_raw = spec.get("nice_to_haves") or []

    must, nice, seen = [], [], set()
    for raw in (must_raw or []):
        entry = _skill_entry(raw)
        if not entry:
            continue
        key = _fold(entry["label"])
        if key in seen:
            continue
        seen.add(key)
        must.append(entry)
    for raw in (nice_raw or []):
        entry = _skill_entry(raw)
        if not entry:
            continue
        key = _fold(entry["label"])
        if key in seen:
            continue
        seen.add(key)
        nice.append(entry)
    return {"must": must[:40], "nice": nice[:40]}


def _terms_for(skill: dict) -> list[str]:
    label = skill.get("label") or ""
    terms = [_fold(label)]
    for a in skill.get("aliases") or []:
        t = _fold(str(a))
        if t:
            terms.append(t)
    for syn in _SYNONYMS.get(_fold(label), ()):
        terms.append(_fold(syn))
    # Dedupe, drop empties and very short noise (except known 2-letter tools like JS).
    out, seen = [], set()
    for t in terms:
        if not t or t in seen:
            continue
        if len(t) < 2:
            continue
        seen.add(t)
        out.append(t)
    return out


def _matches(haystack: str, skill: dict) -> bool:
    for term in _terms_for(skill):
        if len(term) <= 3:
            # Short tokens (JS, GA, SQL): word-ish boundary so "gas" ≠ "ga".
            if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", haystack):
                return True
        elif term in haystack:
            return True
    return False


def match_skills(evidence_text: str, skills: dict) -> dict:
    """Split must/nice into matched vs missed against plain evidence text."""
    hay = _fold(evidence_text)
    matched_must, missed_must = [], []
    matched_nice, missed_nice = [], []
    for s in skills.get("must") or []:
        label = s["label"]
        (matched_must if _matches(hay, s) else missed_must).append(label)
    for s in skills.get("nice") or []:
        label = s["label"]
        (matched_nice if _matches(hay, s) else missed_nice).append(label)
    return {
        "matched_must": matched_must,
        "missed_must": missed_must,
        "matched_nice": matched_nice,
        "missed_nice": missed_nice,
    }


def llm_adjacent_covers(
    evidence_text: str,
    missed: list[str],
    *,
    role_title: str = "",
) -> dict[str, str]:
    """Which missed checklist items the résumé still covers via adjacent skills.

    Example: must has "Node.js", résumé says "NestJS + Express" → Node.js is covered.
    Returns {skill_label: reason}. Empty on failure - never invents coverage.
    """
    missed = [m for m in (missed or []) if str(m).strip()]
    if not missed or not (evidence_text or "").strip():
        return {}
    try:
        from app.agents.base import GROQ_TEMPERATURE_CHAT, llm

        resp = llm(
            [
                {"role": "system",
                 "content":
                     "You judge whether a résumé covers required skills via the SAME or "
                     "CLOSELY RELATED stack (NestJS/Express → Node.js, Next.js → React, "
                     "Django → Python). Adjacent = same primary language/runtime/ecosystem "
                     "or a framework built on that skill. NOT adjacent = unrelated domains "
                     "(Kubernetes does not cover Node.js; Java does not cover Node.js). "
                     "Only credit what the evidence actually shows. "
                     'Return ONLY JSON: {"covered":[{"skill":"<exact label from list>",'
                     '"via":"<what on the resume covers it>"}]} '
                     "Omit skills that are still missing. Empty covered is fine."},
                {"role": "user",
                 "content":
                     f"Role: {role_title or '(unspecified)'}\n"
                     f"Missed checklist skills: {json.dumps(missed)}\n\n"
                     f"Evidence:\n{evidence_text[:5000]}"},
            ],
            None,
            GROQ_TEMPERATURE_CHAT,
            max_tokens=600,
        )
        raw = (resp.choices[0].message.content or "").strip()
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            return {}
        data = json.loads(raw[start:end + 1])
        allowed = {_fold(m): m for m in missed}
        out: dict[str, str] = {}
        for row in data.get("covered") or []:
            if not isinstance(row, dict):
                continue
            key = _fold(str(row.get("skill") or ""))
            if key not in allowed:
                continue
            via = str(row.get("via") or "").strip()[:200]
            out[allowed[key]] = via or "adjacent skill on résumé"
        return out
    except Exception as e:
        log.warning(f"llm_adjacent_covers failed: {e}")
        return {}


def resolve_ats_policy(
    role_spec: dict | None = None,
    company_guardrails: dict | None = None,
) -> dict:
    """Company + optional role override for how strict the must-have gate is.

    Defaults: strict=True (every must-have required) ≡ minimum_must_match 100.
    Flexible company: ats_strict=False, ats_minimum_must_match=80 → 80% of musts enough.
    Role can override via role_spec.ats_policy: {strict, minimum_must_match}.
    """
    g = company_guardrails if isinstance(company_guardrails, dict) else {}
    strict = g.get("ats_strict")
    if strict is None:
        strict = True
    else:
        strict = bool(strict)
    try:
        minimum = float(g.get("ats_minimum_must_match")
                        if g.get("ats_minimum_must_match") is not None else 100)
    except (TypeError, ValueError):
        minimum = 100.0
    # Allow 0-1 fractions as well as 0-100 percentages.
    if 0 < minimum <= 1:
        minimum = minimum * 100.0
    minimum = max(0.0, min(100.0, minimum))

    spec = role_spec if isinstance(role_spec, dict) else {}
    override = spec.get("ats_policy") if isinstance(spec.get("ats_policy"), dict) else {}
    if "strict" in override:
        strict = bool(override["strict"])
    if override.get("minimum_must_match") is not None:
        try:
            minimum = float(override["minimum_must_match"])
            if 0 < minimum <= 1:
                minimum = minimum * 100.0
            minimum = max(0.0, min(100.0, minimum))
        except (TypeError, ValueError):
            pass
    if strict:
        minimum = 100.0
    return {"strict": strict, "minimum_must_match": minimum}


def _must_pass(matched_count: int, total: int, policy: dict) -> bool:
    if total <= 0:
        return True
    if policy.get("strict", True):
        return matched_count >= total
    need = float(policy.get("minimum_must_match") or 100)
    pct = (matched_count / total) * 100.0
    return pct + 1e-9 >= need


def build_ats_explanation(
    *,
    matched_must: list[str],
    missed_must: list[str],
    matched_nice: list[str],
    missed_nice: list[str],
    adjacent_must: dict[str, str],
    must_match_pct: float | None,
    policy: dict,
    passed: bool,
) -> dict:
    """Structured recruiter-facing breakdown (also drives board UI)."""
    matched_rows = []
    for skill in matched_must:
        via = (adjacent_must or {}).get(skill)
        matched_rows.append({
            "skill": skill,
            "how": "adjacent" if via else "exact",
            "via": via,
        })
    missing_rows = [{"skill": s} for s in missed_must]
    adjacent_rows = [
        {"skill": skill, "via": via}
        for skill, via in (adjacent_must or {}).items()
    ]
    nice_matched = [{"skill": s} for s in matched_nice]
    nice_missing = [{"skill": s} for s in missed_nice]

    lines = []
    if matched_rows:
        lines.append("Matched:")
        for row in matched_rows:
            if row["how"] == "adjacent" and row.get("via"):
                lines.append(f"✓ {row['skill']} (via {row['via']})")
            else:
                lines.append(f"✓ {row['skill']}")
    if missing_rows:
        if lines:
            lines.append("")
        lines.append("Missing:")
        for row in missing_rows:
            lines.append(f"✗ {row['skill']}")
    if adjacent_rows:
        if lines:
            lines.append("")
        lines.append("Adjacent:")
        for row in adjacent_rows:
            lines.append(f"✓ {row.get('via') or '?'} → {row['skill']}")
    if nice_matched or nice_missing:
        if lines:
            lines.append("")
        if nice_matched:
            lines.append("Nice matched: " + ", ".join(r["skill"] for r in nice_matched))
        if nice_missing:
            lines.append("Nice missing: " + ", ".join(r["skill"] for r in nice_missing))
    if must_match_pct is not None:
        if lines:
            lines.append("")
        mode = "strict (100%)" if policy.get("strict") else f"min {policy.get('minimum_must_match'):.0f}%"
        lines.append(
            f"Must-have match: {must_match_pct:.0f}% · policy {mode} · "
            f"{'PASS' if passed else 'FAIL'}"
        )

    return {
        "matched": matched_rows,
        "missing": missing_rows,
        "adjacent": adjacent_rows,
        "nice_matched": nice_matched,
        "nice_missing": nice_missing,
        "summary": "\n".join(lines),
    }


def ats_verdict(
    evidence_text: str,
    role_spec: dict | None,
    *,
    role_title: str = "",
    use_llm_adjacent: bool = True,
    company_guardrails: dict | None = None,
    policy: dict | None = None,
) -> dict:
    """Run the checklist against résumé evidence.

    1) Exact/alias match (NestJS string ↔ Node.js synonyms).
    2) If musts still missed and use_llm_adjacent: LLM credits related stack evidence.
    3) Pass rule from policy: strict → zero misses; else minimum_must_match %.

    When must is empty, `skipped` is True - caller should go straight to AI screen.
    """
    skills = normalize_skills(role_spec)
    pol = policy or resolve_ats_policy(role_spec, company_guardrails)
    if not skills["must"]:
        return {
            "skipped": True,
            "passed": True,
            "nice_hit_rate": None,
            "must_match_pct": None,
            "must_total": 0,
            "must_matched_count": 0,
            "matched_must": [],
            "missed_must": [],
            "matched_nice": [],
            "missed_nice": [],
            "adjacent_must": {},
            "policy": pol,
            "explanation": {
                "matched": [], "missing": [], "adjacent": [],
                "nice_matched": [], "nice_missing": [],
                "summary": "No must-have checklist on this role — ATS gate skipped.",
            },
            "skills": skills,
        }
    matched = match_skills(evidence_text, skills)
    # Exact hits before adjacent moves labels around.
    exact_must = list(matched["matched_must"])
    adjacent_must: dict[str, str] = {}
    if use_llm_adjacent and matched["missed_must"]:
        adjacent_must = llm_adjacent_covers(
            evidence_text, matched["missed_must"], role_title=role_title)
        if adjacent_must:
            still = []
            for label in matched["missed_must"]:
                if label in adjacent_must:
                    matched["matched_must"].append(label)
                else:
                    still.append(label)
            matched["missed_must"] = still
    if use_llm_adjacent and matched["missed_nice"]:
        adj_nice = llm_adjacent_covers(
            evidence_text, matched["missed_nice"], role_title=role_title)
        if adj_nice:
            still_n = []
            for label in matched["missed_nice"]:
                if label in adj_nice:
                    matched["matched_nice"].append(label)
                else:
                    still_n.append(label)
            matched["missed_nice"] = still_n

    must_total = len(skills["must"])
    must_matched_count = len(matched["matched_must"])
    must_pct = (must_matched_count / must_total) * 100.0 if must_total else 100.0
    # Flexible policy: skills still "missing" for the board, but may still pass.
    soft_missed = list(matched["missed_must"])
    passed = _must_pass(must_matched_count, must_total, pol)
    n_nice = len(skills["nice"])
    nice_rate = (len(matched["matched_nice"]) / n_nice) if n_nice else None
    explanation = build_ats_explanation(
        matched_must=matched["matched_must"],
        missed_must=soft_missed,
        matched_nice=matched["matched_nice"],
        missed_nice=matched["missed_nice"],
        adjacent_must=adjacent_must,
        must_match_pct=must_pct,
        policy=pol,
        passed=passed,
    )
    return {
        "skipped": False,
        "passed": passed,
        "nice_hit_rate": nice_rate,
        "must_match_pct": must_pct,
        "must_total": must_total,
        "must_matched_count": must_matched_count,
        "exact_must": exact_must,
        "adjacent_must": adjacent_must,
        "policy": pol,
        "explanation": explanation,
        **matched,
        "skills": skills,
    }


def format_ats_evidence(verdict: dict) -> str:
    """Checklist summary injected into the AI screen prompt after must-haves pass."""
    if verdict.get("skipped"):
        return ""
    expl = verdict.get("explanation") or {}
    summary = (expl.get("summary") or "").strip()
    if summary:
        return (
            "ATS SKILLS CHECKLIST (recruiter view):\n"
            f"{summary}\n\n"
            "Weigh substance and depth for these skills; do not invent skills not in the evidence."
        )
    lines = ["ATS SKILLS CHECKLIST (must-haves cleared for this policy):"]
    if verdict.get("matched_must"):
        lines.append("Must matched: " + ", ".join(verdict["matched_must"]))
    if verdict.get("missed_must"):
        lines.append("Must still missing (policy allowed pass): "
                     + ", ".join(verdict["missed_must"]))
    lines.append(
        "Weigh substance and depth for these skills; do not invent skills not in the evidence."
    )
    return "\n".join(lines)


def ats_reject_notes(verdict: dict) -> str:
    expl = (verdict.get("explanation") or {}).get("summary") or ""
    if expl:
        return "[ATS] " + expl.replace("\n", " · ")
    missed = verdict.get("missed_must") or []
    matched = verdict.get("matched_must") or []
    pct = verdict.get("must_match_pct")
    parts = ["[ATS] missing must-haves: " + (", ".join(missed) if missed else "(none)")]
    if matched:
        parts.append("matched: " + ", ".join(matched))
    if pct is not None:
        parts.append(f"must match {pct:.0f}%")
    return ". ".join(parts)


def ats_scorecard_payload(verdict: dict) -> dict:
    """Compact record for candidate.scorecard.ats and the hiring board."""
    return {
        "matched_must": list(verdict.get("matched_must") or []),
        "missed_must": list(verdict.get("missed_must") or []),
        "matched_nice": list(verdict.get("matched_nice") or []),
        "missed_nice": list(verdict.get("missed_nice") or []),
        "adjacent_must": dict(verdict.get("adjacent_must") or {}),
        "exact_must": list(verdict.get("exact_must") or []),
        "passed": bool(verdict.get("passed")),
        "skipped": bool(verdict.get("skipped")),
        "nice_hit_rate": verdict.get("nice_hit_rate"),
        "must_match_pct": verdict.get("must_match_pct"),
        "must_total": verdict.get("must_total"),
        "must_matched_count": verdict.get("must_matched_count"),
        "policy": dict(verdict.get("policy") or {}),
        "explanation": dict(verdict.get("explanation") or {}),
        "by": "ats",
    }


def parse_screening_skills_blob(raw: str | dict | None) -> dict | None:
    """Parse LLM/JSON output into screening_skills {must, nice}, or None."""
    data = raw
    if isinstance(raw, str):
        text = raw.strip()
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(text[start:end + 1])
        except Exception:
            return None
    if not isinstance(data, dict):
        return None
    # Nested under screening_skills or top-level must/nice / must_haves.
    block = data.get("screening_skills") if isinstance(data.get("screening_skills"), dict) else data
    normalized = normalize_skills({
        "screening_skills": {
            "must": block.get("must") or block.get("must_haves") or [],
            "nice": block.get("nice") or block.get("nice_to_haves") or [],
        }
    })
    if not normalized["must"] and not normalized["nice"]:
        return None
    return {"must": normalized["must"], "nice": normalized["nice"]}


def extract_skills_from_role_text(title: str, role_text: str) -> dict | None:
    """One-shot LLM extract of must/nice for THIS role's text. No static defaults."""
    blob = (role_text or "").strip()
    if len(blob) < 40:
        return None
    try:
        from app.agents.base import GROQ_TEMPERATURE_CHAT, llm

        resp = llm(
            [
                {"role": "system",
                 "content":
                     "Extract a hiring skills checklist for THIS role title and text only. "
                     "Return ONLY JSON: "
                     '{"must":[{"label":"...","aliases":["..."]}],'
                     '"nice":[{"label":"...","aliases":["..."]}]} '
                     "Ground every label in the role: a 'Node.js Developer' must list "
                     "Node.js / JavaScript ecosystem skills (Express, NestJS, TypeScript as "
                     "aliases where relevant) - NOT Kubernetes, Docker, or unrelated stacks "
                     "unless the text explicitly requires them. Same rule for every domain: "
                     "SEO role → SEO skills; sales role → sales skills. "
                     "On each must item, put close-stack aliases (NestJS/Express under Node.js). "
                     "Must = required for THIS job; nice = helpful. 3-8 must, 0-8 nice. "
                     "If the text has no clear skills, return {\"must\":[],\"nice\":[]}."},
                {"role": "user",
                 "content": f"Role title: {title or '(untitled)'}\n\nRole text:\n{blob[:5000]}"},
            ],
            None,
            GROQ_TEMPERATURE_CHAT,
            max_tokens=900,
        )
        return parse_screening_skills_blob(
            (resp.choices[0].message.content or "").strip())
    except Exception as e:
        log.warning(f"extract_skills_from_role_text failed: {e}")
        return None


def ensure_screening_skills_on_req(req: dict, *, persist: bool = True) -> dict:
    """Return role_spec with screening_skills filled; optionally write back to DB.

    Order: existing screening_skills / must_haves → else extract once from JD/mission.
    Never injects a hardcoded skill list for a domain.
    """
    from app.services.hiring_service import HiringService

    spec = dict(req.get("role_spec") or {})
    existing = normalize_skills(spec)
    if existing["must"]:
        return spec

    text_bits = [
        req.get("title") or "",
        spec.get("mission") or "",
        spec.get("job_listing_draft") or "",
        req.get("public_description") or "",
        # Free-form scoped prose if director stored it.
        spec.get("scoped_prose") or "",
    ]
    # Flatten any leftover must_haves prose strings into extract fodder.
    for key in ("must_haves", "nice_to_haves"):
        val = spec.get(key)
        if isinstance(val, list):
            text_bits.extend(str(x) for x in val)
        elif isinstance(val, str):
            text_bits.append(val)

    extracted = extract_skills_from_role_text(
        req.get("title") or "", "\n\n".join(t for t in text_bits if t))
    if not extracted or not extracted.get("must"):
        return spec

    spec["screening_skills"] = extracted
    if persist and req.get("id"):
        try:
            HiringService()._reqs.set_public(req["id"], {"role_spec": spec})
            req["role_spec"] = spec
        except Exception as e:
            log.warning(f"persist screening_skills failed: {e}")
    return spec
