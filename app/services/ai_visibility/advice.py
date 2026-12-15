"""What would raise the score: how competitors fare, what to fix on the site, what to write, where to be mentioned."""
from __future__ import annotations

import json

from app.core.logger import get_logger
from app.services.ai_visibility import scoring

log = get_logger(__name__)

_ACTIONS = 5
_SITES = 6
_THIN_PAGE_WORDS = 150            # below this, a crawler that runs no JavaScript sees an empty page
# The crawlers that fetch pages while answering; training crawlers only shape later models.
_ANSWER_TIME = {"OAI-SearchBot", "ChatGPT-User", "Claude-SearchBot", "Claude-User", "PerplexityBot", "Perplexity-User"}

_SYSTEM = (
    "You advise a company on being named by AI answer engines (ChatGPT, Gemini, Perplexity) when buyers "
    "ask them questions. Below: what the company sells in its own site's words, the buyer questions where "
    "the engines did not name it, who they named instead, and the sites they cited. For up to {n} of those "
    "questions, write ONE concrete action each: the page to publish on the company's own site (its title "
    "and what it must say), or the comparison or alternatives page to write, so an engine answering that "
    "question has the company's own page to cite. Use only what the company says it sells - never a "
    "customer, number, price or feature it does not state. A question about something it does not sell "
    "today - or calls coming soon or planned - gets no action: skip it. Plain words, one or two sentences "
    "per action.\n"
    'Return ONLY JSON: {{"actions": [{{"question": "...", "do": "...", "kind": "page|comparison|alternatives"}}]}}'
)


_BRANDS = (
    "Below are answers AI engines gave to buyer questions, numbered. For EACH answer, list the products, "
    "tools or companies it recommends or names as an option - not generic categories, not the engine "
    "itself, not review or news sites. Use each brand's usual name; an answer that names none gets []. "
    'Return ONLY JSON: {"answers": [{"n": answer number, "brands": ["..."]}]}'
)
_BRAND_CHARS = 1500
_BRAND_BATCH = 5                  # answers per call: small enough to read each one properly


def advise(company: dict, summary: dict, *, raw_answers: list | None = None, ask=None, crawlers=None,
           topic=None) -> dict:
    """The insights a scan row keeps; any part that cannot be worked out is simply left out."""
    our_name = str(company.get("name") or "")
    domain = str(company.get("website") or "")
    out = {"competitors": _top_competitors(summary, our_name),
           "cited_sites": _sites_to_be_on(summary, domain)}
    try:
        out["named_brands"] = _named_brands(raw_answers or [], our_name, ask)
    except Exception as e:
        log.debug(f"ai visibility advice: brands not read: {e}")
    try:
        out["site_access"] = _site_access(domain, crawlers)
    except Exception as e:
        log.debug(f"ai visibility advice: site access unreadable: {e}")
    try:
        out["actions"] = _content_actions(company, summary, ask, topic)
    except Exception as e:
        log.warning(f"ai visibility advice: actions not written: {e}")
    return out


def _top_competitors(summary: dict, our_name: str) -> list[dict]:
    """Each tracked rival's own rate - how often the engines name it - most named first."""
    rates = summary.get("brand_rates") or {}
    rows = [{"name": b, "rate": r} for b, r in rates.items() if b != our_name]
    return sorted(rows, key=lambda r: -r["rate"])


def _named_brands(raw_answers: list, our_name: str, ask=None) -> list[dict]:
    """Every brand the engines actually recommend, listed or not - who wins these answers, by rate.
    The model lists each answer's brands a few answers at a time; the counting is done here."""
    answered = [a for a in raw_answers if "error" not in a and str(a.get("_text") or a.get("excerpt") or "").strip()]
    if not answered:
        return []
    from app.services.ai_visibility.questions import _ask_json
    spelling: dict[str, str] = {}                       # first spelling seen, so two spellings of one brand count once
    counts: dict[str, int] = {}
    for start in range(0, len(answered), _BRAND_BATCH):
        batch = answered[start:start + _BRAND_BATCH]
        numbered = "\n\n".join(f"[{i}] Q: {a.get('question')}\nA: {str(a.get('_text') or a.get('excerpt'))[:_BRAND_CHARS]}"
                               for i, a in enumerate(batch, 1))
        # No randomness: the same answers must give the same rates every week.
        raw = ask(_BRANDS, numbered) if ask else _ask_json(_BRANDS, numbered, max_tokens=2500, temperature=0)
        for row in (raw or {}).get("answers") or []:
            if not isinstance(row, dict) or not (str(row.get("n")).isdigit() and 1 <= int(row["n"]) <= len(batch)):
                continue
            seen_here = set()
            for name in row.get("brands") or []:
                name = " ".join(str(name).split())[:60]
                key = name.lower()
                if not name or key == our_name.lower() or key in seen_here:
                    continue
                seen_here.add(key)
                spelling.setdefault(key, name)
                counts[key] = counts.get(key, 0) + 1
    rows = [{"name": spelling[k], "rate": round(100 * n / len(answered))} for k, n in counts.items()]
    return sorted(rows, key=lambda r: (-r["rate"], r["name"]))[:10]


def _sites_to_be_on(summary: dict, domain: str) -> list[str]:
    """Sites the engines read for these questions, minus our own - where a mention counts."""
    own = scoring.host(domain) if domain else ""
    return [h for h, _n in (summary.get("top_cited_sites") or []) if h and h != own][:_SITES]


def _site_access(domain: str, crawlers=None) -> dict:
    """Can the answer engines read the site at all: blocked crawlers, llms.txt, text without JavaScript."""
    if not domain:
        return {}
    if crawlers is None:
        from app.services.seo.ai_visibility_service import crawler_check as crawlers
    r = crawlers(domain)
    words = r.get("homepage_words_without_js")
    return {
        "blocked": [c["agent"] for c in r.get("crawlers") or [] if c.get("blocked") and c.get("agent") in _ANSWER_TIME],
        "llms_txt": bool(r.get("llms_txt")),
        "thin_without_js": words is not None and words < _THIN_PAGE_WORDS,
        "words_without_js": words,
    }


def _content_actions(company: dict, summary: dict, ask=None, topic=None) -> list[dict]:
    """One page or comparison to publish per question the engines answered without us."""
    answers = summary.get("answers") or []
    missed = [g["question"] for g in summary.get("gaps") or []]
    for a in answers:                                   # then questions nobody named us on at all
        q = a.get("question")
        if q and q not in missed and not any(x.get("mentioned") for x in answers if x.get("question") == q):
            missed.append(q)
    missed = missed[:_ACTIONS]
    if not missed:
        return []
    named = {q: sorted({b for a in answers if a.get("question") == q for b in a.get("named") or []}) for q in missed}
    cited = {q: sorted({h for a in answers if a.get("question") == q for h in a.get("cited_hosts") or []})[:5] for q in missed}
    if topic is None:
        from app.services.ai_visibility.questions import company_topic
        topic = company_topic(company)
    if not topic:
        return []
    from app.services.ai_visibility.questions import _ask_json
    raw = (ask or _ask_json)(_SYSTEM.format(n=len(missed)), json.dumps({
        "company": company.get("name"), "site": company.get("website"), "what_it_sells": topic[:1600],
        "questions": [{"question": q, "named_instead": named[q], "sites_cited": cited[q]} for q in missed],
    }, ensure_ascii=False))
    actions = []
    for item in (raw or {}).get("actions") or []:
        if isinstance(item, dict) and str(item.get("do") or "").strip():
            actions.append({"question": str(item.get("question") or "")[:300], "do": str(item["do"]).strip()[:500],
                            "kind": str(item.get("kind") or "page")[:20]})
    return actions[:_ACTIONS]
