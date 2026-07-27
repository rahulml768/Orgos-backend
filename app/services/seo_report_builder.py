"""
Two-level SEO audit models: Executive (founder, 30–60s) + Deep Dive (implementation).

Built from the SAME crawl + PageSpeed + issue list as the classic audit - no invented
traffic/ROI. The split is presentation: decide fast, then dig in on demand.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse


def _host(url: str) -> str:
    try:
        return urlparse(url).netloc or url.replace("https://", "").replace("http://", "").split("/")[0]
    except Exception:
        return url


def _short(u: str | None) -> str:
    return (u or "").replace("https://", "").replace("http://", "")


def _pct(x: float) -> int:
    return round(x * 100)


def _sev_status(sev: str | None) -> str:
    return {"critical": "issue", "warning": "warning", "info": "info"}.get(
        (sev or "").lower(), "info"
    )


def _score_label(score: int) -> str:
    if score >= 90:
        return "Excellent"
    if score >= 75:
        return "Good"
    if score >= 60:
        return "Needs Work"
    if score >= 40:
        return "Developing"
    return "Critical Gap"


def _effort_for(sev: str | None) -> str:
    return {"critical": "Low–Medium", "warning": "Medium", "info": "Low"}.get(
        (sev or "").lower(), "Medium"
    )


def build_seo_audit_bundle(
    url: str,
    facts: dict,
    psi: dict | None,
    issues: list[dict],
) -> dict[str, Any]:
    """Return {scores, overall, pages, executive_preview, executive_spec, deep_dive_preview, deep_dive_spec}."""
    clean = _short(url).rstrip("/")
    host = _host(url)
    pages, seen = [], set()
    for p in facts.get("pages") or []:
        if p.get("status") == 200 and (p.get("url") or "") not in seen:
            seen.add(p.get("url") or "")
            pages.append(p)
    sm = facts.get("sitemap") or {}
    rb = facts.get("robots") or {}
    n = max(1, len(pages))

    canon_ok = True
    for p in pages[:1]:
        c = p.get("canonical") or ""
        ch = c.split("/")[2] if "://" in c else ""
        if ch and host and ch != host:
            canon_ok = False

    ai_ready = sum(
        1
        for p in pages
        if (set(p.get("jsonld_types") or []) & {"FAQPage", "HowTo", "QAPage"})
        or any((h or "").strip().endswith("?") for h in (p.get("h2_sample") or []))
    )
    ai_score = _pct(ai_ready / n) if pages else 0

    scores: list[dict] = []

    def add_score(label: str, val: Any) -> None:
        if isinstance(val, (int, float)):
            scores.append({"label": label, "value": int(val), "status": _score_label(int(val))})

    if psi:
        add_score("Performance", psi.get("performance_score"))
        add_score("Accessibility", psi.get("accessibility_score"))
        add_score("SEO", psi.get("seo_score"))
        add_score("Best practices", psi.get("best_practices_score"))
    tech = (
        (25 if url.lower().startswith("https") else 0)
        + (25 if rb.get("exists") else 0)
        + (25 if sm.get("reachable") else 0)
        + (25 if canon_ok else 0)
    )
    add_score("Technical", tech)
    if pages:
        meta_cov = sum(1 for p in pages if p.get("meta_description")) / n
        title_cov = sum(1 for p in pages if p.get("title")) / n
        h2_cov = sum(1 for p in pages if (p.get("h2_count") or 0) > 0) / n
        add_score("On-page", _pct(meta_cov * 0.35 + title_cov * 0.3 + h2_cov * 0.35))
    add_score("AI SEO", ai_score)

    overall = (
        round(sum(s["value"] for s in scores) / len(scores))
        if scores
        else max(0, 100 - sum(1 for i in issues if i.get("severity") == "critical") * 12)
    )

    # Enrich issues for deep dive + executive tops
    enriched: list[dict] = []
    for i, raw in enumerate(issues or []):
        sev = (raw.get("severity") or "info").lower()
        score_hit = {"critical": 8, "warning": 4, "info": 1}.get(sev, 2)
        enriched.append({
            "id": f"issue-{i + 1}",
            "title": raw.get("issue") or "Issue",
            "category": raw.get("category") or "SEO",
            "severity": sev,
            "status": _sev_status(sev),
            "score_impact": score_hit,
            "recommendation": raw.get("recommendation") or "",
            "impact": raw.get("impact") or "",
            "why_matters": raw.get("impact")
            or raw.get("recommendation")
            or "Affects how search engines understand and rank this site.",
            "evidence": raw.get("evidence")
            or f"Observed during live crawl of {clean} ({len(pages)} pages).",
            "fix_steps": raw.get("fix_steps")
            or ([raw.get("recommendation")] if raw.get("recommendation") else ["Review and remediate based on crawl evidence."]),
            "effort": _effort_for(sev),
            "affected_pages": raw.get("affected_pages") or [clean],
            "schema_code": raw.get("schema_code"),
            "detected_by": {"name": "Reese", "role": "SEO Specialist"},
            "ready_for": "Development / Engineering",
        })

    # Fact-derived issues that LLM may have missed (honest crawl signals)
    fact_issues: list[dict] = []
    if not rb.get("exists"):
        fact_issues.append(_fact_issue(
            "robots.txt missing or inaccessible", "Technical", "critical",
            "Ensure /robots.txt is reachable and includes a Sitemap: directive.",
            "Googlebot may not know what to crawl or block.",
            score_hit=8, pages=[clean],
        ))
    if not sm.get("reachable"):
        fact_issues.append(_fact_issue(
            "XML sitemap not reachable", "Technical", "critical",
            "Publish a valid sitemap.xml and reference it from robots.txt.",
            "Discovery of deep pages is slower without a sitemap.",
            score_hit=8, pages=[clean],
        ))
    schema_missing = [p for p in pages if not (p.get("jsonld_types") or [])]
    if schema_missing and len(schema_missing) == len(pages):
        fact_issues.append(_fact_issue(
            "No structured data / schema markup detected", "Technical", "critical",
            "Add Organization, LocalBusiness, FAQPage, Article JSON-LD where relevant.",
            "Rich results and entity understanding depend on schema.",
            score_hit=8, pages=[_short(p.get("url")) for p in schema_missing[:6]],
            schema_hint=True,
        ))
    og_missing = [p for p in pages if not (p.get("og_title") or p.get("og_image"))]
    if og_missing and len(og_missing) >= max(1, len(pages) // 2):
        fact_issues.append(_fact_issue(
            "Open Graph / social meta tags incomplete", "Social", "critical",
            "Add og:title, og:description, og:image, twitter:card on key pages.",
            "Shares on LinkedIn/Facebook/WhatsApp show as bare links without OG tags.",
            score_hit=6, pages=[_short(p.get("url")) for p in og_missing[:6]],
        ))

    # Merge fact issues that aren't already covered by LLM titles
    titles = {(e.get("title") or "").lower() for e in enriched}
    for fi in fact_issues:
        key = (fi.get("title") or "").lower()
        if not any(key[:28] in t or t[:28] in key for t in titles if t):
            enriched.append(fi)

    critical = [e for e in enriched if e.get("severity") == "critical"]
    warnings = [e for e in enriched if e.get("severity") == "warning"]
    infos = [e for e in enriched if e.get("severity") == "info"]

    quick_wins = sorted(
        [e for e in enriched if e.get("effort", "").startswith("Low")],
        key=lambda e: {"critical": 0, "warning": 1, "info": 2}.get(e.get("severity"), 3),
    )[:5]
    if len(quick_wins) < 5:
        for e in enriched:
            if e not in quick_wins:
                quick_wins.append(e)
            if len(quick_wins) >= 5:
                break

    top_critical = critical[:5] or warnings[:5]
    strengths = _strengths(url, rb, sm, pages, psi)
    gaps = [e["title"] for e in (critical + warnings)[:7]]
    long_term = [
        e["title"] for e in enriched
        if e.get("severity") in ("critical", "warning")
        and e not in quick_wins
    ][:6]
    if not long_term:
        long_term = [
            "Full schema markup across key templates",
            "Core Web Vitals optimization",
            "Author / E-E-A-T content where relevant",
        ]

    categories = _build_categories(
        url=url, pages=pages, rb=rb, sm=sm, psi=psi, canon_ok=canon_ok,
        scores=scores, enriched=enriched, ai_score=ai_score, n=n,
    )

    summary_blurb = (
        f"{clean} was audited live across {len(pages)} page(s). "
        f"Overall SEO health is {overall}/100 ({_score_label(overall)}). "
        f"{len(critical)} critical and {len(warnings)} warning issues need attention."
    )

    generated_at = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    meta = {
        "url": url,
        "host": clean,
        "pages_audited": len(pages),
        "audit_date": generated_at,
        "sitemap_urls": sm.get("url_count"),
        "platform_hint": None,
    }

    executive_preview = {
        "variant": "seo_executive",
        "title": f"Comprehensive SEO Audit — {clean}",
        "subtitle": f"Full-site SEO evaluation · {len(pages)} pages · {generated_at}",
        "overall": overall,
        "overall_label": _score_label(overall),
        "grade": ("A" if overall >= 90 else "B" if overall >= 75 else "C"
                  if overall >= 60 else "D" if overall >= 40 else "F"),
        "scores": scores,
        "categories": categories,
        "summary_blurb": summary_blurb,
        "counts": {
            "critical": len(critical),
            "warnings": len(warnings),
            "info": len(infos),
            "total": len(enriched),
        },
        "top_critical": [
            {"id": e["id"], "title": e["title"], "category": e["category"],
             "score_impact": e["score_impact"], "effort": e["effort"],
             "severity": e.get("severity")}
            for e in top_critical
        ],
        "quick_wins": [
            {"id": e["id"], "title": e["title"], "category": e["category"],
             "effort": e["effort"], "score_impact": e["score_impact"],
             "severity": e.get("severity")}
            for e in quick_wins
        ],
        "long_term_wins": long_term,
        "strengths": strengths,
        "gaps": gaps,
        "meta": meta,
        "team": {
            "detected_by": {"name": "Reese", "role": "SEO Specialist"},
        },
        "deep_dive_available": True,
    }

    deep_dive_preview = {
        "variant": "seo_deep_dive",
        "title": f"SEO Deep Dive — {clean}",
        "subtitle": f"Implementation guide · {len(enriched)} issues",
        "overall": overall,
        "overall_label": _score_label(overall),
        "scores": scores,
        "categories": categories,
        "issues": enriched,
        "meta": meta,
        "team": executive_preview["team"],
    }

    executive_spec = _executive_html_spec(executive_preview, clean, len(pages))
    deep_dive_spec = _deep_dive_html_spec(
        url, clean, host, facts, pages, psi, enriched, scores, overall, rb, sm, canon_ok,
    )

    return {
        "overall": overall,
        "scores": scores,
        "pages": pages,
        "issues": enriched,
        "executive_preview": executive_preview,
        "deep_dive_preview": deep_dive_preview,
        "executive_spec": executive_spec,
        "deep_dive_spec": deep_dive_spec,
        "meta": meta,
    }


def _fact_issue(
    title: str, category: str, severity: str, recommendation: str, why: str,
    *, score_hit: int, pages: list[str], schema_hint: bool = False,
) -> dict:
    schema = None
    if schema_hint:
        schema = (
            '{\n  "@context": "https://schema.org",\n  "@type": "Organization",\n'
            '  "name": "Your Company",\n  "url": "https://example.com"\n}'
        )
    return {
        "id": f"fact-{sum(ord(c) for c in title) % 10_000}",
        "title": title,
        "category": category,
        "severity": severity,
        "status": _sev_status(severity),
        "score_impact": score_hit,
        "recommendation": recommendation,
        "impact": why,
        "why_matters": why,
        "evidence": "Confirmed from live crawl facts in this audit run.",
        "fix_steps": [recommendation],
        "effort": _effort_for(severity),
        "affected_pages": pages,
        "schema_code": schema,
        "detected_by": {"name": "Reese", "role": "SEO Specialist"},
        "ready_for": "Development / Engineering",
    }


def _strengths(url: str, rb: dict, sm: dict, pages: list, psi: dict | None) -> list[str]:
    out = []
    if url.lower().startswith("https"):
        out.append("HTTPS enabled")
    if sm.get("reachable"):
        out.append(f"XML sitemap reachable ({sm.get('url_count') or '?'} URLs)")
    if rb.get("exists"):
        out.append("robots.txt present")
    if pages and all(p.get("title") for p in pages):
        out.append("Unique title tags on crawled pages")
    if psi and (psi.get("accessibility_score") or 0) >= 90:
        out.append("Strong accessibility score")
    if psi and (psi.get("seo_score") or 0) >= 90:
        out.append("Strong Lighthouse SEO score")
    return out[:7]


def _cat_score(scores: list[dict], *labels: str) -> int | None:
    want = {l.lower() for l in labels}
    for s in scores:
        if (s.get("label") or "").lower() in want:
            return int(s["value"])
    return None


def _issues_for_category(enriched: list[dict], keys: tuple[str, ...]) -> list[dict]:
    out = []
    for e in enriched:
        blob = f"{e.get('category', '')} {e.get('title', '')}".lower()
        if any(k in blob for k in keys):
            out.append({
                "title": e["title"],
                "detail": e.get("why_matters") or e.get("recommendation") or "",
                "severity": e.get("severity") or "warning",
            })
    return out[:8]


def _build_categories(
    *,
    url: str,
    pages: list,
    rb: dict,
    sm: dict,
    psi: dict | None,
    canon_ok: bool,
    scores: list[dict],
    enriched: list[dict],
    ai_score: int,
    n: int,
) -> list[dict]:
    """Monday-style category cards: score + What's Present + Issues Found."""
    cats: list[dict] = []

    # 1. Technical
    tech_score = _cat_score(scores, "Technical") or 0
    tech_present = []
    if url.lower().startswith("https"):
        tech_present.append({"title": "HTTPS Enabled",
                             "detail": "Site runs on HTTPS. No plain-HTTP primary URL."})
    if sm.get("reachable"):
        tech_present.append({"title": "XML Sitemap Exists",
                             "detail": f"Sitemap reachable with {sm.get('url_count') or '?'} URLs."})
    if rb.get("exists"):
        tech_present.append({"title": "robots.txt Present",
                             "detail": "robots.txt is reachable and readable."})
    if canon_ok:
        tech_present.append({"title": "Canonical Host Consistent",
                             "detail": "Canonical tags match the served host on checked pages."})
    tech_issues = _issues_for_category(
        enriched, ("technical", "robots", "sitemap", "canonical", "structured data", "schema", "hreflang"),
    )
    cats.append({
        "id": "technical", "name": "Technical SEO", "icon": "⚙️", "index": 1,
        "score": tech_score, "status": _score_label(tech_score),
        "present": tech_present, "issues": tech_issues,
    })

    # 2. On-page
    onpage = _cat_score(scores, "On-page", "On-Page") or 0
    on_present, on_issues = [], []
    if pages and all(p.get("title") for p in pages):
        on_present.append({"title": "Title Tags Present",
                           "detail": "Every crawled page has a <title> tag."})
    if pages and sum(1 for p in pages if p.get("meta_description")) == len(pages):
        on_present.append({"title": "Meta Descriptions Present",
                           "detail": "Meta descriptions found on crawled pages."})
    elif pages:
        missing_meta = sum(1 for p in pages if not p.get("meta_description"))
        if missing_meta:
            on_issues.append({"title": "Meta Descriptions Incomplete",
                              "detail": f"{missing_meta} crawled page(s) missing a meta description.",
                              "severity": "warning"})
    if pages and all((p.get("h1_count") or 0) == 1 for p in pages):
        on_present.append({"title": "Single H1 Per Page",
                           "detail": "Each crawled page has exactly one H1."})
    on_issues += _issues_for_category(enriched, ("on-page", "on page", "title", "meta", "heading", "h1", "alt text", "breadcrumb"))
    # dedupe by title
    seen_t = set()
    uniq = []
    for it in on_issues:
        if it["title"] not in seen_t:
            seen_t.add(it["title"])
            uniq.append(it)
    cats.append({
        "id": "onpage", "name": "On-Page SEO", "icon": "📄", "index": 2,
        "score": onpage, "status": _score_label(onpage),
        "present": on_present, "issues": uniq[:8],
    })

    # 3. Content
    words = [p.get("word_count") or 0 for p in pages]
    avg_w = round(sum(words) / n) if pages else 0
    content_score = 78 if avg_w >= 800 else 65 if avg_w >= 300 else 45 if pages else 50
    # Prefer LLM content issues for score pressure
    content_issues = _issues_for_category(
        enriched, ("content", "thin", "duplicate", "author", "blog", "cannibal", "pricing"),
    )
    if any(0 < w < 300 for w in words):
        content_issues.insert(0, {
            "title": "Thin content on some pages",
            "detail": "At least one crawled page is under 300 words.",
            "severity": "warning",
        })
        content_score = min(content_score, 60)
    content_present = []
    if avg_w >= 300:
        content_present.append({"title": "Solid Content Depth",
                                "detail": f"Average ~{avg_w} words across crawled pages."})
    if pages:
        content_present.append({"title": "Pages Indexed in Crawl",
                                "detail": f"{len(pages)} live page(s) returned 200 OK."})
    cats.append({
        "id": "content", "name": "Content SEO", "icon": "✍️", "index": 3,
        "score": content_score, "status": _score_label(content_score),
        "present": content_present, "issues": content_issues[:8],
    })

    # 4. Performance / UX (from PSI when available)
    perf = _cat_score(scores, "Performance")
    if perf is not None:
        perf_present, perf_issues = [], []
        if perf >= 75:
            perf_present.append({"title": "Solid Performance Score",
                                 "detail": f"Lighthouse performance {perf}/100 (mobile)."})
        else:
            perf_issues.append({"title": "Performance Needs Work",
                                "detail": f"Lighthouse performance {perf}/100 (mobile).",
                                "severity": "warning" if perf >= 50 else "critical"})
        if psi and psi.get("lcp"):
            perf_issues.append({"title": f"LCP {psi.get('lcp')}",
                                "detail": "Largest Contentful Paint from PageSpeed lab/field data.",
                                "severity": "info"})
        perf_issues += _issues_for_category(enriched, ("performance", "lcp", "cls", "cwv", "pagespeed", "javascript", "css"))
        cats.append({
            "id": "performance", "name": "User Experience", "icon": "🖥️", "index": 4,
            "score": perf, "status": _score_label(perf),
            "present": perf_present, "issues": perf_issues[:8],
        })

    # 5. Social / OG
    og_ok = sum(1 for p in pages if p.get("og_title") or p.get("og_image"))
    tw_ok = sum(1 for p in pages if p.get("twitter_card"))
    social_score = _pct(((og_ok / n) * 0.6 + (tw_ok / n) * 0.4)) if pages else 35
    social_present, social_issues = [], []
    if og_ok == len(pages) and pages:
        social_present.append({"title": "Open Graph Tags Present",
                               "detail": "OG tags found on crawled pages."})
    else:
        social_issues.append({"title": "Open Graph Incomplete",
                              "detail": f"OG tags on {og_ok}/{len(pages) or 0} crawled pages.",
                              "severity": "critical" if og_ok == 0 else "warning"})
    if tw_ok == len(pages) and pages:
        social_present.append({"title": "Twitter Card Tags Present",
                               "detail": "twitter:card found on crawled pages."})
    else:
        social_issues.append({"title": "Twitter Card Tags Incomplete",
                              "detail": f"Twitter cards on {tw_ok}/{len(pages) or 0} crawled pages.",
                              "severity": "critical" if tw_ok == 0 else "warning"})
    social_issues += _issues_for_category(enriched, ("social", "open graph", "og:", "twitter"))
    cats.append({
        "id": "social", "name": "Social / OG Tags", "icon": "📱", "index": 5,
        "score": social_score, "status": _score_label(social_score),
        "present": social_present, "issues": social_issues[:8],
    })

    # 6. AI SEO
    ai_present, ai_issues = [], []
    if ai_score >= 50:
        ai_present.append({"title": "AI-search signals present",
                           "detail": "FAQ/HowTo schema or question-style H2s detected on some pages."})
    else:
        ai_issues.append({"title": "Weak AI-search readiness",
                          "detail": "Few FAQ/HowTo/Q&A signals on crawled pages.",
                          "severity": "warning"})
    ai_issues += _issues_for_category(enriched, ("ai seo", "faq", "howto", "schema", "structured"))
    cats.append({
        "id": "ai", "name": "AI SEO", "icon": "🤖", "index": 6,
        "score": ai_score, "status": _score_label(ai_score),
        "present": ai_present, "issues": ai_issues[:8],
    })

    # Overall chip as last card (like Monday)
    overall = round(sum(c["score"] for c in cats) / len(cats)) if cats else 0
    cats.append({
        "id": "overall", "name": "Overall Score", "icon": "📊", "index": 7,
        "score": overall, "status": _score_label(overall),
        "present": [], "issues": [],
    })
    return cats


def _executive_html_spec(preview: dict, clean: str, page_count: int) -> dict:
    """Monday-style executive HTML for download."""
    scores = [{"label": s["label"], "value": s["value"]} for s in preview.get("scores") or []]
    sections: list[dict] = [
        {
            "heading": "Executive Summary",
            "icon": "📊",
            "note": preview.get("summary_blurb") or "",
            "items": [
                {"label": "Key Strengths", "status": "pass",
                 "detail": " · ".join(preview.get("strengths") or []) or "—"},
                {"label": "Critical Gaps", "status": "issue",
                 "detail": " · ".join(preview.get("gaps") or []) or "—"},
                {"label": "Quick Wins (This Week)", "status": "warning",
                 "detail": " · ".join(i.get("title", "") for i in (preview.get("quick_wins") or [])) or "—"},
                {"label": "Long-Term Wins", "status": "info",
                 "detail": " · ".join(preview.get("long_term_wins") or []) or "—"},
            ],
        },
    ]
    for cat in preview.get("categories") or []:
        if cat.get("id") == "overall":
            continue
        items = []
        for p in cat.get("present") or []:
            items.append({"label": p.get("title"), "status": "pass", "detail": p.get("detail") or ""})
        for iss in cat.get("issues") or []:
            sev = (iss.get("severity") or "warning").lower()
            st = "issue" if sev == "critical" else "warning" if sev == "warning" else "info"
            items.append({"label": iss.get("title"), "status": st, "detail": iss.get("detail") or ""})
        sections.append({
            "heading": f"{cat.get('index', '')}. {cat.get('name')} — Score {cat.get('score')}/100",
            "icon": cat.get("icon") or "📄",
            "note": cat.get("status") or "",
            "items": items or [{"label": "No findings in this category", "status": "info", "detail": ""}],
        })

    counts = preview.get("counts") or {}
    action_plan = [
        {
            "priority": "high",
            "action": i["title"],
            "when": "This week",
            "impact": f"+{i.get('score_impact')} potential",
        }
        for i in (preview.get("top_critical") or [])[:5]
    ]
    return {
        "title": f"SEO Executive Report — {clean}",
        "subtitle": f"{page_count} pages · {counts.get('critical', 0)} critical · "
                    f"{counts.get('warnings', 0)} warnings · founder glance",
        "score": preview.get("overall"),
        "score_label": "Overall SEO health",
        "scores": scores,
        "summary": [
            f"Grade {preview.get('grade')} — {preview.get('overall_label')}",
            preview.get("summary_blurb") or "",
            "Ask for the Deep Dive report for evidence and step-by-step fixes.",
        ],
        "stats": [
            {"label": "Overall", "value": f"{preview.get('overall')}/100"},
            {"label": "Critical", "value": str(counts.get("critical", 0))},
            {"label": "Warnings", "value": str(counts.get("warnings", 0))},
            {"label": "Pages", "value": str(page_count)},
        ],
        "sections": sections,
        "action_plan": action_plan,
        "footer": "Executive Report · Detected by Reese (SEO Specialist) · Zavorik AI",
        "report_variant": "seo_executive",
    }


def _deep_dive_html_spec(
    url: str, clean: str, host: str, facts: dict, pages: list, psi: dict | None,
    issues: list[dict], scores: list[dict], overall: int, rb: dict, sm: dict, canon_ok: bool,
) -> dict:
    """Full implementation report — expandable-equivalent HTML for download."""
    n = max(1, len(pages))
    sev_to_status = {"critical": "issue", "warning": "warning", "info": "info"}
    sections: list[dict] = []

    # CWV
    cwv: list[dict] = []
    if psi:
        for lbl, key in [
            ("LCP (lab)", "lcp"), ("FCP (lab)", "fcp"), ("CLS (lab)", "cls"), ("TBT (lab)", "tbt"),
        ]:
            if psi.get(key) is not None:
                cwv.append({"label": lbl, "status": "info", "detail": str(psi[key])})
        if psi.get("field_lcp_ms"):
            v = psi["field_lcp_ms"] / 1000
            st = "pass" if v < 2.5 else "warning" if v < 4 else "issue"
            cwv.insert(0, {"label": "Largest Contentful Paint (LCP)", "status": st,
                           "detail": f"{round(v, 3)} s"})
    if cwv:
        sections.append({"heading": "Core Web Vitals", "icon": "⚡",
                         "note": "Real-user field data where available, else lab.", "items": cwv})

    sections.append({"heading": "Technical foundation", "icon": "⚙️", "items": [
        {"label": "HTTPS", "status": "pass" if url.lower().startswith("https") else "issue",
         "detail": "Served over HTTPS" if url.lower().startswith("https") else "Not secured"},
        {"label": "robots.txt", "status": "pass" if rb.get("exists") else "warning",
         "detail": "Present and readable" if rb.get("exists") else "Not found"},
        {"label": "XML sitemap", "status": "pass" if sm.get("reachable") else "warning",
         "detail": f"Reachable - {sm.get('url_count')} URLs" if sm.get("reachable") else "Not reachable"},
        {"label": "Canonical consistency", "status": "pass" if canon_ok else "issue",
         "detail": "Canonicals match host" if canon_ok else "Canonical host mismatch"},
    ]})

    # Per-issue deep cards
    for e in issues:
        item: dict[str, Any] = {
            "label": e["title"],
            "status": sev_to_status.get(e.get("severity"), "info"),
            "detail": (
                f"{e.get('category')} · Severity: {e.get('severity')} · "
                f"Score impact: −{e.get('score_impact')} · "
                f"Affected: {', '.join((e.get('affected_pages') or [])[:4])}\n"
                f"Why: {e.get('why_matters')}\n"
                f"Evidence: {e.get('evidence')}\n"
                f"Fix: {' → '.join(e.get('fix_steps') or [])}\n"
                f"Detected by {e.get('detected_by', {}).get('name')}"
                + (f" · Ready for {e.get('ready_for')}" if e.get("ready_for") else "")
            ),
            "impact": e.get("impact"),
            "effort": e.get("effort"),
        }
        if e.get("schema_code"):
            item["code"] = e["schema_code"]
            item["code_lang"] = "json"
            item["recommended"] = "Paste into a <script type=\"application/ld+json\"> block"
        sections.append({
            "heading": e["title"][:80],
            "icon": "🔍",
            "status": item["status"],
            "note": f"{e.get('category')} · −{e.get('score_impact')} potential",
            "items": [item],
        })

    # Meta table (compact)
    meta_rows = []
    for p in pages:
        u = _short(p.get("url"))
        meta_rows.append([
            u, p.get("title_length") or 0, p.get("meta_description_length") or 0,
            "yes" if (p.get("og_title") or p.get("og_image")) else "no",
            "yes" if p.get("twitter_card") else "no",
        ])
    if meta_rows:
        sections.append({
            "heading": "Meta tags by page", "icon": "🏷️",
            "table": {"headers": ["Page", "Title len", "Meta len", "OG", "Twitter"], "rows": meta_rows},
        })

    schema_counter: Counter = Counter()
    for p in pages:
        for t in p.get("jsonld_types") or []:
            schema_counter[t] += 1
    if schema_counter:
        sections.append({
            "heading": "Structured data", "icon": "🧩",
            "chart": {"type": "pie", "data": [{"label": k, "value": v}
                                              for k, v in schema_counter.most_common()]},
        })

    when = {"critical": "Today", "warning": "This week", "info": "Later"}
    plan = sorted(issues, key=lambda i: {"critical": 0, "warning": 1, "info": 2}.get(i.get("severity"), 3))
    action_plan = [{
        "priority": "high" if i.get("severity") == "critical" else
                    "medium" if i.get("severity") == "warning" else "low",
        "action": i.get("recommendation") or i.get("title"),
        "when": when.get(i.get("severity"), "Later"),
        "impact": i.get("impact"),
    } for i in plan]

    return {
        "title": f"SEO Deep Dive — {clean}",
        "subtitle": f"{len(pages)} pages · {len(issues)} issues · implementation guide",
        "score": overall,
        "score_label": "Overall SEO health",
        "scores": [{"label": s["label"], "value": s["value"]} for s in scores],
        "sections": sections,
        "action_plan": action_plan,
        "footer": "Deep Dive · Detected by Reese (SEO Specialist) · Zavorik AI",
        "report_variant": "seo_deep_dive",
    }
