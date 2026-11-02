"""What onboarding actually learned about a company, in one readable answer.

Signup ends and roughly a hundred seconds of work begins: the site is crawled, the fact
sheet distilled, named competitors researched, the brand strategy set. All of it lands in
places built for agents to read - `companies.knowledge`, a `brand_profile` memory, a row
per competitor - and none of it was ever shown to the person it is about.

That is a strange thing to hide. It is the most convincing evidence the product has that
it did something, it arrives before the founder has asked for anything, and its gaps are
the founder's own to close: a site that could not be read, a pricing page that never
states a price, competitors nobody has named yet.

DELIBERATELY NOT A CHAT MESSAGE. Alex speaking would frame this as a claim to be trusted;
the point is that every line here was read off their own site, and it reads better as a
record than as an assistant telling them about themselves. So this returns data and the
screen renders it.

`status` is the other half. The research runs in a background thread and the founder can
be on this screen well before it finishes, so "still reading your site" is a real answer
and a better one than an empty state pretending nothing is happening.
"""
from __future__ import annotations

import json
import re

from app.core.logger import get_logger

log = get_logger(__name__)

#: A fact sheet line the distiller marked as absent. These are kept, not filtered: the
#: gaps are the actionable half - each one is a question a customer will ask that nothing
#: in the company can currently answer.
_NOT_STATED = re.compile(r"\bnot stated\b", re.I)


def _knowledge_lines(raw: str) -> tuple[list[dict], str]:
    """Split the stored fact sheet into labelled lines, and lift the site's provenance.

    The sheet is in sections now - the site, the founder, each uploaded document - so every
    fact says which one it came from (`origin`, `source`). A founder looking at "Pricing:
    Rs 999" needs to see that it is theirs, and one looking at a gap needs to see that it is
    the SITE that does not say.
    """
    from app.services.memory.company_knowledge_service import parse_sections, section_kind

    source = ""
    facts: list[dict] = []
    preamble, sections = parse_sections(raw or "")
    blocks = [("", [l.strip()[2:].strip() for l in preamble.splitlines()
                    if l.strip().startswith("- ")])] + sections
    for header, lines in blocks:
        kind = section_kind(header) if header else "profile"
        label_src = header.rstrip(":").strip()
        if kind == "site" and not source:
            source = label_src
        for body in lines:
            label, _, value = body.partition(":")
            if not value.strip():
                label, value = "", body
            facts.append({
                "label": label.strip(),
                "value": value.strip() or body,
                "stated": not _NOT_STATED.search(body),
                "origin": kind,
                "source": label_src,
            })
    return facts, source


def _document_name(source: str) -> str:
    """'From deck.pdf (uploaded document)' -> 'deck.pdf'."""
    from app.services.memory.company_knowledge_service import DOCUMENT_TAG
    name = source[5:] if source.startswith("From ") else source
    return name.replace(DOCUMENT_TAG, "").strip()


def _brand_profile(company_id: str) -> dict:
    """The strategist's profile, reduced to the few fields worth showing a person."""
    from app.db.client import supabase

    try:
        rows = (supabase.table("memories").select("content")
                .eq("company_id", company_id)
                .eq("memory_type", "brand_profile")
                .order("created_at", desc=True).limit(1).execute()).data or []
    except Exception as e:
        log.debug(f"brand profile read failed for {company_id}: {e}")
        return {}
    if not rows:
        return {}
    blob = re.search(r"\{.*\}", str(rows[0].get("content") or ""), re.S)
    if not blob:
        return {}
    try:
        data = json.loads(blob.group(0))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    hierarchy = data.get("messaging_hierarchy") or {}
    proof = data.get("proof_strategy") or {}
    return {
        "category": data.get("company_category") or "",
        "category_confidence": data.get("category_confidence"),
        # What we are NOT is the half a founder actually reacts to - it is where a
        # miscategorisation becomes visible, and it is one click to correct.
        "category_is_not": [
            str(x.get("category") or "") for x in (data.get("category_is_not") or [])
            if isinstance(x, dict) and x.get("category")
        ][:3],
        "positioning": data.get("company_positioning") or "",
        "worldview": data.get("core_worldview") or "",
        "primary_message": hierarchy.get("primary_message") or "",
        "audience": [str(a) for a in (data.get("target_audience") or [])][:4],
        "proof_allowed": [str(p) for p in (proof.get("allowed_social_proof") or [])][:4],
        "proof_not_allowed": [str(p) for p in (proof.get("not_allowed") or [])][:4],
    }


def _competitors(company_id: str) -> list[dict]:
    from app.db.client import supabase

    try:
        rows = (supabase.table("memories").select("content,created_at")
                .eq("company_id", company_id)
                .eq("memory_type", "competitor_intel")
                .order("created_at", desc=True).execute()).data or []
    except Exception as e:
        log.debug(f"competitor read failed for {company_id}: {e}")
        return []
    # ONE ROW PER RIVAL, THE NEWEST. Research is re-runnable and a name can be researched
    # again - after a correction, or because someone asked twice - so the raw rows carry
    # duplicates and, where a name was once resolved to the wrong company, the old wrong
    # answer sits alongside the right one. Newest-first plus first-seen-wins shows the
    # current answer and buries the superseded one.
    out: list[dict] = []
    seen: set[str] = set()
    for r in rows:
        text = str(r.get("content") or "")
        m = re.search(r"COMPETITOR\s+(.+?)\s+\(([^)]+)\):\s*(.*)", text, re.S)
        if not m:
            continue
        name = m.group(1).strip()
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "name": name,
            "domain": m.group(2).strip(),
            "what_they_do": m.group(3).split(". Positioning:")[0].strip()[:240],
        })
    # The ones the search found on its own. A founder who was never asked to name rivals has no
    # researched ones, and the screen must not read as "no competitors" because of that. The
    # founder's own named rivals come first; a search hit for the same company adds nothing.
    for found in _discovered_competitors(company_id):
        if found["name"].lower() not in seen:
            seen.add(found["name"].lower())
            out.append(found)
    return out[:6]


def _discovered_competitors(company_id: str) -> list[dict]:
    """Companies marketing setup found by searching, saved as one memory with a JSON list."""
    import json
    from urllib.parse import urlsplit
    from app.db.client import supabase

    try:
        rows = (supabase.table("memories").select("content,created_at")
                .eq("company_id", company_id)
                .eq("memory_type", "competitor_discovery")
                .order("created_at", desc=True).limit(1).execute()).data or []
        items = json.loads(str(rows[0].get("content") or "[]")) if rows else []
    except Exception as e:
        log.debug(f"discovered competitors read failed for {company_id}: {e}")
        return []
    out = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        url = str(item.get("url") or "")
        out.append({
            "name": str(item["name"])[:100],
            "domain": (urlsplit(url).hostname or "").removeprefix("www."),
            "what_they_do": str(item.get("reason") or "")[:240],
            "url": url,
            "found_by": "search",
        })
    return out


def _open_questions(company_id: str) -> list[dict]:
    """What the system knows it still needs from the founder - and only what it STILL needs.

    This read every row ever asked, answered or not, so a founder who had already told us
    their competitors kept seeing the question. Each comes with its id: the screen answers
    it in place through POST /alex/questions/{id}/answer, the same route the Alex page
    uses, so the answer is routed to whatever asked for it (competitor names start the
    research, an unreadable-site answer lands in the fact sheet).
    """
    from app.db.client import supabase

    try:
        rows = (supabase.table("open_questions").select("id,question,subject_kind")
                .eq("company_id", company_id)
                .is_("answered_at", "null").execute()).data or []
    except Exception as e:
        log.debug(f"open question read failed for {company_id}: {e}")
        return []
    return [{"id": r.get("id"), "question": str(r.get("question") or "").strip(),
             "kind": r.get("subject_kind") or ""}
            for r in rows if r.get("question")][:4]


def learned(company_id: str) -> dict:
    """Everything onboarding found, plus whether it is still looking."""
    from app.db.client import supabase

    company = {}
    try:
        row = (supabase.table("companies")
               .select("name,website,knowledge,onboarding_completed")
               .eq("id", company_id).maybe_single().execute())
        company = (row.data if row else None) or {}
    except Exception as e:
        log.warning(f"learned() could not read company {company_id}: {e}")
        return {"status": "unknown", "facts": [], "brand": {}, "competitors": []}

    facts, source = _knowledge_lines(company.get("knowledge") or "")
    questions = _open_questions(company_id)
    brand = _brand_profile(company_id)
    rivals = _competitors(company_id)

    # THREE STATES, NOT TWO. "Nothing yet" and "still working" look identical in the data
    # and mean opposite things to someone watching: one is a failure to report, the other
    # is a reason to wait. A company with a website and no facts yet is mid-crawl; one
    # with no website was never going to have any.
    #
    # Only the SITE'S facts count towards "done reading the site". The founder can answer
    # a gap or upload a deck while the crawl is still running, and that must not flip the
    # screen to ready - nor release the welcome email, which waits on this - before the
    # site has been read.
    site_read = any(f["origin"] == "site" for f in facts)
    if site_read or brand:
        status = "ready"
    elif (company.get("website") or "").strip():
        status = "working"
    elif facts:
        status = "ready"
    else:
        status = "nothing_to_read"

    return {
        "status": status,
        "company": company.get("name") or "",
        "site": company.get("website") or "",
        "source": source,
        "facts": facts,
        # Answerable in place: POST /onboarding/gaps with these labels.
        "gaps": [f["label"] for f in facts if not f["stated"] and f["label"]],
        "brand": brand,
        "competitors": rivals,
        "questions": [q["question"] for q in questions],
        "open_questions": questions,
        "documents": sorted({_document_name(f["source"]) for f in facts
                             if f["origin"] == "document"}),
    }
