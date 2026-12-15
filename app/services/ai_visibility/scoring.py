"""A scan summarised, and two scans compared. Pure: no database, no network."""
from __future__ import annotations

from urllib.parse import urlparse

_EXCERPT = 240


def host(url: str) -> str:
    h = (urlparse(url if "://" in url else "https://" + url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def visible(answer: dict, our_host: str) -> bool:
    """Named in the answer, or our site among the pages it cites - Wellows' explicit and implicit."""
    return bool(answer.get("mentioned")) or bool(our_host and our_host in (answer.get("cited_hosts") or []))


#: The summary fields a scan row stores as columns; the rest travel in insights or the report.
STORED = ("score", "engines", "share_of_voice", "gaps", "top_cited_sites", "answers")


def summarize(result: dict, domain: str) -> dict:
    """The fields a scan row stores, from what ai_visibility_service.scan returned."""
    our = host(domain) if domain else ""
    answered = [a for a in result.get("answers") or [] if "error" not in a]
    brands = list((result.get("share_of_voice") or {}).keys())
    brand_rates = ({b: round(100 * sum(1 for a in answered if b in (a.get("named") or [])) / len(answered)) for b in brands}
                   if answered else {})                  # each brand's own rate, ours and every rival's
    engines = {}
    for name, stats in (result.get("engines") or {}).items():
        got = [a for a in answered if a.get("engine") == name]
        engines[name] = {**stats, "visible_rate": round(100 * sum(visible(a, our) for a in got) / len(got)) if got else None}
    answers = [{"question": a.get("question"), "engine": a.get("engine"), "web": a.get("web"),
                "mentioned": bool(a.get("mentioned")), "position": a.get("position"),
                "named": a.get("named") or [], "cited_hosts": (a.get("cited_hosts") or [])[:10],
                "our_site_cited": bool(our and our in (a.get("cited_hosts") or [])),
                "excerpt": str(a.get("excerpt") or "")[:_EXCERPT]} for a in answered]
    return {
        "score": round(100 * sum(visible(a, our) for a in answered) / len(answered), 1) if answered else None,
        "engines": engines,
        "share_of_voice": result.get("share_of_voice") or {},
        "gaps": (result.get("gaps") or [])[:15],
        "top_cited_sites": [list(x) for x in (result.get("top_cited_sites") or [])],
        "answers": answers,
        "brand_rates": brand_rates,
    }


def compare(current: dict, previous: dict | None) -> dict:
    """This week against last week: score change, per engine, and the questions won and lost.
    A changed question set is a new baseline, never a trend."""
    if not previous:
        return {"comparable": False, "reason": "first scan"}
    if set(current.get("questions") or []) != set(previous.get("questions") or []):
        return {"comparable": False, "reason": "the questions changed"}
    # An engine that answered last week failed this week: one engine's score set against three engines'.
    now, was = answering(current), answering(previous)
    if now and was and now != was:
        return {"comparable": False, "reason": "different engines answered"}

    def key(a):
        return (a.get("question"), a.get("engine"))

    was = {key(a): a for a in previous.get("answers") or []}
    now = {key(a): a for a in current.get("answers") or []}
    seen = [k for k in now if k in was]                              # only answers asked both weeks
    won = [{"question": k[0], "engine": k[1]} for k in seen
           if _shown(now[k]) and not _shown(was[k])]
    lost = [{"question": k[0], "engine": k[1]} for k in seen
            if _shown(was[k]) and not _shown(now[k])]
    engines = {}
    for name, stats in (current.get("engines") or {}).items():
        before = ((previous.get("engines") or {}).get(name) or {}).get("visible_rate")
        if stats.get("visible_rate") is not None and before is not None:
            engines[name] = stats["visible_rate"] - before
    score, before = current.get("score"), previous.get("score")
    return {
        "comparable": True,
        "score_change": round(float(score) - float(before), 1) if score is not None and before is not None else None,
        "engines": engines, "won": won, "lost": lost,
        "share_change": {b: v - (previous.get("share_of_voice") or {}).get(b, 0)
                         for b, v in (current.get("share_of_voice") or {}).items()},
    }


def answering(scan: dict) -> set:
    """The engines that answered at least one question in this scan."""
    return {name for name, stats in (scan.get("engines") or {}).items()
            if stats.get("answered") or stats.get("visible_rate") is not None}


def _shown(answer: dict) -> bool:
    return bool(answer.get("mentioned")) or bool(answer.get("our_site_cited"))
