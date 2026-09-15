"""Bind synthesis citations to this investigation's evidence, not model-supplied URLs.

This checks provenance, not whether a source entails every claim in the synthesis.
"""

from urllib.parse import urldefrag, urlsplit, urlunsplit


def _url(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(urldefrag(value.strip())[0])
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(),
                           parsed.path or "/", parsed.query, ""))
    except ValueError:
        return None


def bind_sources(data, evidence):
    by_url = {_url(hit.url): hit for hit in evidence if _url(hit.url)}
    by_label = {f"{hit.source_type}-{i}": hit for i, hit in enumerate(evidence, 1)}
    rejected = 0

    def visit(value):
        nonlocal rejected
        if isinstance(value, list):
            for item in value:
                visit(item)
            return
        if not isinstance(value, dict):
            return
        rejected_before = rejected
        source_fields = {"sources", "conflicting_sources", "supporting_evidence", "contradicting_evidence"}
        for key in source_fields:
            if key not in value:
                continue
            sources = value[key]
            sources = sources if isinstance(sources, list) else [sources]
            bound = []
            for source in sources:
                source = {"url": source} if isinstance(source, str) else source
                if not isinstance(source, dict):
                    rejected += 1
                    continue
                hit = by_url.get(_url(source.get("url")))
                if not source.get("url"):
                    label = source.get("label")
                    hit = by_label.get(label) if isinstance(label, str) else None
                if hit is None:
                    rejected += 1
                    continue
                origin = ("prior_work" if hit.source_type == "memory" else
                          "official" if hit.source_type == "web_official" else "third_party")
                # Only a verbatim excerpt actually retrieved can be presented as a quote.
                excerpt = source.get("excerpt") or ""
                if not isinstance(excerpt, str) or excerpt not in hit.text:
                    excerpt = ""
                bound.append({**source, "url": hit.url, "source_type": hit.source_type,
                              "origin": origin, "excerpt": excerpt,
                              "label": hit.title or source.get("label") or hit.url or hit.source_type})
            value[key] = bound
        if "headline" in value and not value.get("sources"):
            value["confidence"] = "low"
            value["why_we_believe"] = "Unverified: no citation matched retrieved evidence. Treat as a research gap."
        elif "headline" in value and rejected > rejected_before and value.get("confidence") == "high":
            value["confidence"] = "medium"
        for key, item in value.items():
            if key not in source_fields:
                visit(item)

    visit(data)
    verdict_sources = (data.get("supporting_evidence") or []) + (data.get("contradicting_evidence") or [])
    verdict_without_sources = ("verdict" in data or "safe_to_cite" in data) and not any(
        source.get("origin") != "prior_work" for source in verdict_sources)
    if rejected or not evidence or verdict_without_sources:
        if "safe_to_cite" in data or "verdict" in data:
            data["safe_to_cite"] = False
            data["verdict"] = "inconclusive"
        note = (f"Removed {rejected} citation(s) that did not match retrieved evidence."
                if rejected and evidence else "No retrieved evidence supports this verdict."
                if evidence else "No live evidence was retrieved for this investigation.")
        field = "caveats" if "verdict" in data else "gaps"
        gaps = data.get(field) or []
        data[field] = (gaps if isinstance(gaps, list) else [gaps]) + [note]
    return data
