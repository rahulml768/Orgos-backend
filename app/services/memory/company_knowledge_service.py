"""The company's own website, turned into facts the agents can answer with.

The crawler was already here and already good. It just had nowhere to put what it read:
`_crawl_and_extract`, the landing-page builder and the brand strategist each crawl the
site, use the text for their one task, and throw it away. So `companies.knowledge` - the
field Alex's prompt reads, and now the one the comment classifier answers from - stayed
whatever the founder typed at signup, which for most workspaces is nothing.

That gap is expensive in a specific way. The comment sweep holds back every question
needing a fact, and the questions worth answering are exactly those: what does it cost, do
you ship here, does it do X. With no recorded facts, the most valuable half of the inbox
was held back by design and the founder still wrote those replies by hand. The answers
were on their own pricing page the whole time.

WHAT THIS DOES NOT DO. It does not summarise, characterise or sell. It extracts statements
the site makes, and marks anything it could not find as not found rather than filling the
gap - because the whole point of this text is that a public reply may be built from it. A
plausible price extracted from a page that does not state one is worse than no knowledge
at all: it turns a cautious system into a confident wrong one.
"""
from __future__ import annotations

import re

from app.core.logger import get_logger

log = get_logger(__name__)

#: Kept short enough to sit in every prompt that reads it. This is a fact sheet, not an
#: archive - the long text stays in the documents/memory the deeper tools already search.
MAX_KNOWLEDGE_CHARS = 4000


def refresh(company_id: str, *, url: str = "") -> dict:
    """Crawl this company's own site and record what it actually states.

    Returns what happened rather than raising: this is called from onboarding and from a
    background refresh, and a site being down must not fail either.
    """
    from app.db.client import supabase

    try:
        row = (supabase.table("companies").select("name,website,knowledge")
               .eq("id", company_id).maybe_single().execute())
        company = (row.data if row else None) or {}
    except Exception as e:
        return {"ok": False, "error": f"could not read company: {str(e)[:120]}"}

    site = (url or company.get("website") or "").strip()
    if not site:
        return {"ok": False, "error": "no website on the company profile"}

    from app.services.seo.website_crawler import WebsiteCrawler
    crawl = WebsiteCrawler().crawl(site)
    text = (crawl.get("combined_text") or "").strip()
    if not text:
        # WHY nothing came back decides what to tell the founder, and the three reasons
        # need three different sentences: their site really is sparse, its copy only
        # appears once JavaScript runs, or the site refused us outright. Writing an empty
        # fact sheet over their own notes is wrong in all three - but so is saying "your
        # site has no content" when what happened is that we could not read it.
        return {"ok": False,
                "error": crawl.get("note") or crawl.get("error")
                         or "site returned no readable text",
                "thin": bool(crawl.get("thin")),
                "client_fetched": bool(crawl.get("client_fetched")),
                "unreadable": bool(crawl.get("unreadable"))}

    facts = _distil(company.get("name") or "", site, text)
    if not facts:
        return {"ok": False, "error": "nothing extractable from the site"}

    try:
        supabase.table("companies").update(
            {"knowledge": facts[:MAX_KNOWLEDGE_CHARS]}).eq("id", company_id).execute()
    except Exception as e:
        return {"ok": False, "error": f"could not save: {str(e)[:120]}"}

    log.info(f"knowledge refreshed for {company_id[:8]} from {site} "
             f"({len(crawl.get('pages') or [])} pages, {len(facts)} chars)")
    return {"ok": True, "pages": crawl.get("pages") or [], "chars": len(facts),
            "knowledge": facts}


#: The wreckage of an array the model escaped instead of separating: quote, comma, quote,
#: sitting INSIDE what came back as a single string.
_GLUED = re.compile(r'"\s*,\s*"')


def _unglue(facts) -> list[str]:
    """Model facts as separate lines, including the ones it failed to separate.

    Seen on a live onboarding: nine facts arrived as one string - `Target Audience: NOT
    STATED","Pricing: NOT STATED","Plans: ...` - and rendered as a single unreadable
    bullet. Intermittent, so it cannot be prompted away with any confidence, and the
    tell is unambiguous: a fact does not contain JSON array punctuation. Repairing the
    parse is honest here in a way that guessing at content would not be - every word
    still comes from the model, only the separators are restored.
    """
    out: list[str] = []
    for raw in facts:
        for part in _GLUED.split(str(raw)):
            part = part.strip().strip('"').strip()
            if part:
                out.append(part)
    return out


def _distil(name: str, site: str, text: str) -> str:
    """Site text -> the statements it makes, as plain lines.

    Asked for extraction, not description. The model is told to quote what the page says
    and to write NOT STATED where it says nothing - which is the difference between a fact
    sheet a public reply can be built from and a paragraph of marketing that reads as one.
    """
    from app.agents.intent_router import IntentRouter

    prompt = (
        f"Below is the text of {name or 'a company'}'s own website ({site}).\n\n"
        "Extract ONLY what the site actually states, as short factual lines a support "
        "agent could quote back to a customer. Cover, where present: what the product "
        "is, who it is for, pricing and plans, what is included, shipping or delivery, "
        "returns and refunds, support hours, guarantees, and anything else stated as a "
        "commitment.\n\n"
        "Rules that matter more than completeness:\n"
        "- Quote figures exactly as written. Never round, convert or estimate.\n"
        "- Only statements the company makes about ITSELF count. Websites are full of "
        "illustrations - sample dashboards, example reports, demo conversations, mock "
        "data, hypothetical customers - and a number or policy shown inside one is not "
        "the company's own. When a statement is presented as an example of what the "
        "product does, or describes someone else's business, leave it out.\n"
        "- If the site does not state something, write that heading followed by "
        "'NOT STATED'. Do not infer it from context and do not leave it out silently - "
        "an agent needs to know the gap exists.\n"
        "- No marketing language, no adjectives the site did not use, no summary of "
        "positioning. This is a fact sheet, and a public reply may be written from it.\n\n"
        f"SITE TEXT:\n{text[:9000]}\n\n"
        'Return JSON: {"facts": [str]}'
    )
    try:
        # Generous, because the primary model reasons before it answers and a budget that
        # only fits the answer is spent entirely on the thinking - the call then returns
        # `finish=length` with no text at all, which looks exactly like a site that had
        # nothing on it.
        data = IntentRouter._llm_json(prompt, max_tokens=4000) or {}
    except Exception as e:
        log.warning(f"knowledge distillation failed: {e}")
        return ""
    lines = _unglue(str(f) for f in (data.get("facts") or []))
    if not lines:
        return ""
    return (f"From {site} (auto-extracted):\n" + "\n".join(f"- {line}" for line in lines))
