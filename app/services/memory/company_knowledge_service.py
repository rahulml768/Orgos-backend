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

    lines = extract_facts(company.get("name") or "", f"own website ({site})", text)
    if not lines:
        return {"ok": False, "error": "nothing extractable from the site"}

    # ONLY THE SITE'S OWN SECTION IS REPLACED. This used to write the whole column, which
    # was harmless while the site was the only thing that ever wrote here - and is not now
    # that the founder answers gaps and uploads documents into the same sheet. A re-crawl
    # must not quietly throw away the price they typed in because the page still hides it.
    # Read again at write time, not reused from above: the crawl takes long enough for the
    # founder to answer a gap in the meantime, and writing back the copy read before it
    # started would erase that answer.
    facts = write_section(company_id, f"From {site} {SITE_TAG}:", lines,
                          replace_kind="site")
    if facts is None:
        return {"ok": False, "error": "could not save the fact sheet"}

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


def extract_facts(name: str, source: str, text: str) -> list[str]:
    """Source text -> the statements it makes, as plain lines.

    Asked for extraction, not description. The model is told to quote what the text says
    and to write NOT STATED where it says nothing - which is the difference between a fact
    sheet a public reply can be built from and a paragraph of marketing that reads as one.

    `source` names what the text is ("own website (https://...)", "pricing sheet
    pricing.pdf"); the rules are the same whichever it is, because the sheet is read the
    same way whichever wrote it.
    """
    from app.agents.intent_router import IntentRouter

    prompt = (
        f"Below is the text of {name or 'a company'}'s {source}.\n\n"
        "Extract ONLY what the text actually states, as short factual lines a support "
        "agent could quote back to a customer. Start with what the business sells as a whole: "
        "every product line and category the pages show, and who each is for. A promotion, a "
        "launch or one featured item is one line of its own, never the description of the "
        "business - the home page of a large catalogue often leads with one campaign. Then "
        "cover, where present: what the product "
        "is, who it is for, pricing and plans, what is included, shipping or delivery, "
        "returns and refunds, support hours, guarantees, and anything else stated as a "
        "commitment.\n\n"
        "Rules that matter more than completeness:\n"
        "- Quote figures exactly as written. Never round, convert or estimate.\n"
        "- Only statements the company makes about ITSELF count. Websites and decks are "
        "full of illustrations - sample dashboards, example reports, demo conversations, "
        "mock data, hypothetical customers - and a number or policy shown inside one is "
        "not the company's own. When a statement is presented as an example of what the "
        "product does, or describes someone else's business, leave it out.\n"
        "- If the text does not state something, write that heading followed by "
        "'NOT STATED'. Do not infer it from context and do not leave it out silently - "
        "an agent needs to know the gap exists.\n"
        "- No marketing language, no adjectives the text did not use, no summary of "
        "positioning. This is a fact sheet, and a public reply may be written from it.\n\n"
        f"TEXT:\n{text[:9000]}\n\n"
        'Return JSON: {"facts": [str]}'
    )
    try:
        # Generous, because the primary model reasons before it answers and a budget that
        # only fits the answer is spent entirely on the thinking - the call then returns
        # `finish=length` with no text at all, which looks exactly like a source that had
        # nothing in it.
        data = IntentRouter._llm_json(prompt, max_tokens=4000) or {}
    except Exception as e:
        log.warning(f"knowledge distillation failed: {e}")
        return []
    return _unglue(str(f) for f in (data.get("facts") or []))


# ── The sheet, in sections ───────────────────────────────────────────────────
#
# `companies.knowledge` is one text column, and for a long time one writer: the site
# crawl. Now three things write it - the crawl, the founder answering a gap, and a document
# they upload - and each has to be able to replace its OWN part without touching the
# others. So the sheet is a run of sections, each opened by a provenance header:
#
#     From https://acme.com (auto-extracted):
#     - Pricing: NOT STATED
#
#     From the founder (stated directly):
#     - Pricing: Rs 999/month
#
# Plain text on purpose: Alex's prompt and the comment classifier read this column as it
# is, and the header is what tells them where each line came from. Anything above the first
# header - what the founder typed at signup, or on the profile page - is kept verbatim.

SITE_TAG = "(auto-extracted)"
FOUNDER_HEADER = "From the founder (stated directly):"
DOCUMENT_TAG = "(uploaded document)"

#: Only headers this module writes. A looser "From ...:" would read a line of the
#: founder's own notes - "From Monday to Friday we deliver:" - as a section, and rewrite
#: everything under it as bullets.
_HEADER = re.compile(r"^(From .+ \((auto-extracted|uploaded document)\):"
                     r"|From the founder \(stated directly\):)$")


def section_kind(header: str) -> str:
    h = (header or "").strip().rstrip(":").strip()
    if h.endswith(SITE_TAG):
        return "site"
    if h == FOUNDER_HEADER.rstrip(":"):
        return "founder"
    if h.endswith(DOCUMENT_TAG):
        return "document"
    return "other"


def parse_sections(raw: str) -> tuple[str, list[tuple[str, list[str]]]]:
    """The sheet as (preamble, [(header, [line, ...]), ...]).

    Lines are kept without their "- " bullet. A header is only recognised on a line of its
    own, and only in one of the three shapes the writers here produce.
    """
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    for line in (raw or "").splitlines():
        stripped = line.strip()
        if _HEADER.match(stripped):
            sections.append((stripped, []))
            continue
        if not sections:
            preamble.append(line.rstrip())
            continue
        if stripped.startswith("- "):
            sections[-1][1].append(stripped[2:].strip())
        elif stripped:
            sections[-1][1].append(stripped)
    return "\n".join(preamble).strip(), sections


def line_label(line: str) -> str:
    label, sep, value = (line or "").partition(":")
    return label.strip().lower() if sep and value.strip() else ""


def not_stated(line: str) -> bool:
    return bool(re.search(r"\bnot stated\b", line or "", re.I))


#: Which section gives up lines first when the sheet is over budget. The founder's own
#: words go last: they are the part nobody can re-derive by crawling again.
_TRIM_ORDER = ("site", "other", "document", "founder")


def compose(preamble: str, sections: list[tuple[str, list[str]]]) -> str:
    """Write the sheet back out - without contradicting itself, and within budget.

    A "Pricing: NOT STATED" from the site sitting under the founder's "Pricing: Rs 999"
    would hand every reader both answers, and the comment classifier holds back on any
    doubt. So a NOT STATED line is dropped once any other section states that label.
    """
    stated = {line_label(l) for _h, lines in sections for l in lines
              if line_label(l) and not not_stated(l)}
    cleaned = [(h, [l for l in lines
                     if not (not_stated(l) and line_label(l) in stated)])
               for h, lines in sections]
    cleaned = [(h, lines) for h, lines in cleaned if lines]

    def render(secs) -> str:
        parts = [preamble] if preamble else []
        parts += [h + "\n" + "\n".join(f"- {l}" for l in lines) for h, lines in secs]
        return "\n\n".join(parts).strip()

    text = render(cleaned)
    for kind in _TRIM_ORDER:
        while len(text) > MAX_KNOWLEDGE_CHARS:
            idx = next((i for i in range(len(cleaned) - 1, -1, -1)
                        if section_kind(cleaned[i][0]) == kind and cleaned[i][1]), None)
            if idx is None:
                break
            h, lines = cleaned[idx]
            cleaned[idx] = (h, lines[:-1])
            cleaned = [(hh, ll) for hh, ll in cleaned if ll]
            text = render(cleaned)
    return text[:MAX_KNOWLEDGE_CHARS]


def merge_section(raw: str, header: str, lines: list[str], *,
                  replace_kind: str | None = None, by_label: bool = False) -> str:
    """`raw` with one section put in place.

    `replace_kind` drops every section of that kind first (a site's URL can change, and the
    old reading is superseded either way). `by_label` merges into an existing section with
    the same header instead of replacing it: a newer line for "Pricing" replaces the older
    one, and other labels stay.
    """
    preamble, sections = parse_sections(raw)
    lines = [re.sub(r"^-\s+", "", str(l).strip()) for l in (lines or []) if str(l).strip()]
    if replace_kind:
        sections = [(h, ls) for h, ls in sections if section_kind(h) != replace_kind]
    existing = next((i for i, (h, _ls) in enumerate(sections) if h == header), None)
    if existing is not None and by_label:
        new_labels = {line_label(l) for l in lines if line_label(l)}
        kept = [l for l in sections[existing][1]
                if not (line_label(l) and line_label(l) in new_labels) and l not in lines]
        sections[existing] = (header, kept + lines)
    elif existing is not None:
        sections[existing] = (header, lines)
    else:
        # The founder's section leads: it is what a reader should believe first.
        if section_kind(header) == "founder":
            sections.insert(0, (header, lines))
        else:
            sections.append((header, lines))
    return compose(preamble, sections)


def has_site_section(raw: str) -> bool:
    return any(section_kind(h) == "site" for h, _ls in parse_sections(raw)[1])


def write_section(company_id: str, header: str, lines: list[str], *,
                  replace_kind: str | None = None, by_label: bool = False,
                  current: str | None = None) -> str | None:
    """Read the sheet, put one section in place, write it back. Returns the new sheet, or
    None if it could not be saved."""
    from app.db.client import supabase

    if current is None:
        try:
            row = (supabase.table("companies").select("knowledge")
                   .eq("id", company_id).maybe_single().execute())
            current = str(((row.data if row else None) or {}).get("knowledge") or "")
        except Exception as e:
            log.warning(f"knowledge read failed for {company_id}: {e}")
            return None
    text = merge_section(current, header, lines,
                         replace_kind=replace_kind, by_label=by_label)
    try:
        supabase.table("companies").update({"knowledge": text}).eq("id", company_id).execute()
    except Exception as e:
        log.warning(f"knowledge save failed for {company_id}: {e}")
        return None
    _invalidate_alex(company_id)
    return text


def record_founder_facts(company_id: str, answers: list[dict]) -> str | None:
    """The founder closing gaps in the sheet, in their own words.

    Deterministic - no model between what they typed and what is stored. They are the
    authority on their own pricing, and a rewrite of "Rs 999 a month, billed yearly" is
    exactly the kind of paraphrase this sheet exists to avoid.
    """
    lines = []
    for a in answers or []:
        label = " ".join(str(a.get("label") or "").split())[:80].rstrip(":")
        value = " ".join(str(a.get("answer") or "").split())[:600]
        if label and value:
            lines.append(f"{label}: {value}")
    if not lines:
        return None
    return write_section(company_id, FOUNDER_HEADER, lines, by_label=True)


def record_founder_text(company_id: str, text: str) -> str | None:
    """Free text from the founder - a pasted product description, an answer to "we could
    not read your site" - distilled into labelled lines under their own header."""
    from app.db.client import supabase

    name = ""
    try:
        row = (supabase.table("companies").select("name")
               .eq("id", company_id).maybe_single().execute())
        name = str(((row.data if row else None) or {}).get("name") or "")
    except Exception:
        pass
    lines = [l for l in extract_facts(name, "founder's own description of the company",
                                       text) if not not_stated(l)]
    if not lines:
        # Nothing labelled came back, but they still told us something. Kept as written
        # rather than lost - it is their own words, which is the safest thing to store.
        lines = [" ".join(text.split())[:1200]]
    return write_section(company_id, FOUNDER_HEADER, lines, by_label=True)


def _invalidate_alex(company_id: str) -> None:
    """Alex's company snapshot carries this sheet and is cached for two minutes."""
    try:
        from app.agents.ceo.agent import _invalidate_snapshot
        _invalidate_snapshot(company_id)
    except Exception as e:
        log.debug(f"snapshot not invalidated after knowledge write: {e}")
