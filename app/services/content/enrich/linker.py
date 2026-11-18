"""Links put into a finished article without changing a word of it. One model call chooses the exact
words each link sits on, for pages of the site and sources the research read; code places them and
keeps only what it can check: the address is one it was given, the words are in the prose as
written, and the paragraph is about the page or says what the source says. Done after the quality
gate, because an edit that adds or drops a link is refused there as a changed fact."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from app.core.logger import get_logger
from app.services.content.enrich.markdown_links import host, key, place, plain, unlink
from app.services.content.enrich.site_pages import SitePage, label
from app.services.content.enrich.sources import Source

log = get_logger(__name__)

#: Most links to the site's own pages, and most sources cited.
INTERNAL = 4
CITED = 3
#: Words a paragraph must share with what a source says to cite it, and with a page's name to link
#: it: a citation on a sentence its source never discussed sends the reader to a page that does not
#: back it. The homepage's own pages are exempt: named "Pricing", a link on "prices the Starter plan"
#: shared no word with it and was dropped.
_SOURCE_SHARED = 3
_PAGE_SHARED = 1

_SYSTEM = (
    "You add links to a finished article without changing a word of it.\n"
    "PAGES are pages on the site the article is published on. SOURCES are pages the research read, "
    "each with what it says.\n"
    f"Choose up to {INTERNAL} PAGES and up to {CITED} SOURCES, only where each truly fits:\n"
    "- A PAGE goes on words in a sentence about what that page offers or explains, so a reader who "
    "clicks finds more on the same thing.\n"
    "- A SOURCE goes on words in a sentence that uses what that source says - its finding, its "
    "definition, its checklist or its steps - as its citation. An article on a company's blog is a fine "
    "source; a product, pricing or sign-up page, a forum thread or a social post is not. Never on a "
    "sentence about the company the article is published by: no other site vouches for its product. None "
    "at all when no sentence uses what a source says.\n"
    "- The anchor is 2 to 7 consecutive words copied exactly from one sentence of the article's body, "
    "never from a heading, naming the thing itself - never 'click here', 'learn more' or 'this article'.\n"
    "- Each id once, one link per sentence, spread through the article.\n"
    'Return JSON {"links": [{"id": "P1", "anchor": "exact words"}], "sources_heading": "the word '
    "Sources in the article's language\"}. The list is empty when nothing fits.")


@dataclass(frozen=True)
class Linked:
    text: str
    internal: tuple[str, ...] = ()
    cited: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()      # links the writer made to addresses nobody gave it

    def as_dict(self) -> dict:
        return {"internal": list(self.internal), "cited": list(self.cited), "removed": list(self.removed)}


def _words(text: str) -> set[str]:
    from app.services.content.keyword_research import content_words
    return {w for w in content_words(plain(text)) if len(w) > 2}


def _heading(raw) -> str:
    words = " ".join(str(raw or "").replace("#", "").split())
    return words if words and len(words) <= 40 and len(words.split()) <= 4 else "Sources"


def _listing(ids: dict) -> str:
    rows = []
    for i, item in ids.items():
        if isinstance(item, Source):
            rows.append(f"{i}: {item.title} ({host(item.url)}): {item.snippet[:400]}")
        else:
            rows.append(f"{i}: {item.title} - {urlsplit(item.url).path or '/'}")
    return "\n".join(rows)


def link_article(md: str, *, ask, pages=(), sources=(), own_host: str = "", own_name: str = "") -> Linked:
    """The article with its links. `ask(system, user)` returns the model's JSON as a dict. Without
    pages or sources, or when the model cannot be reached, the article keeps its words unlinked.
    `own_name` is the company the article is published by: a paragraph naming it cites no source."""
    pages, sources = list(pages), list(sources)
    known = {key(p.url) for p in pages} | {key(s.url) for s in sources}
    own = host(own_host)

    def keep(url: str) -> bool:
        # The site's homepage is always real; any other address the writer typed may 404.
        return key(url) in known or bool(own and host(url) == own and not urlsplit(url).path.strip("/"))

    text, removed = unlink(md, keep)
    if removed:
        log.info(f"article links: took out {len(removed)} address(es) nobody gave the writer: {removed[:3]}")
    ids: dict[str, SitePage | Source] = {f"P{i}": p for i, p in enumerate(pages, 1)}
    ids.update({f"S{i}": s for i, s in enumerate(sources, 1)})
    if not ids or not text.strip():
        return Linked(text, removed=tuple(removed))
    try:
        data = ask(_SYSTEM, f"PAGES:\n{_listing({k: v for k, v in ids.items() if k[0] == 'P'}) or '(none)'}\n\n"
                            f"SOURCES:\n{_listing({k: v for k, v in ids.items() if k[0] == 'S'}) or '(none)'}\n\n"
                            f"ARTICLE:\n{text}")
    except Exception as e:
        log.info(f"article links not chosen: {type(e).__name__}")
        data = {}
    chosen = data.get("links") if isinstance(data, dict) else None
    internal: list[str] = []
    cited: list[Source] = []
    for item in chosen if isinstance(chosen, list) else []:
        target = ids.get(str((item or {}).get("id") or "").strip().upper()) if isinstance(item, dict) else None
        if target is None or key(target.url) in {key(u) for u in internal} | {key(s.url) for s in cited}:
            continue
        is_source = isinstance(target, Source)
        if len(cited if is_source else internal) >= (CITED if is_source else INTERNAL):
            continue
        placed = place(text, item.get("anchor"), target.url)
        if placed is None:
            continue
        candidate, paragraph = placed
        about = target.snippet if is_source else f"{target.title} {label(target.url)}"
        need = _SOURCE_SHARED if is_source else 0 if target.nav else _PAGE_SHARED
        if len(_words(paragraph) & _words(about)) < need:
            continue
        # A product making the same claim, cited on "In Our Co, a lead pastes the brief...", reads as
        # another site vouching for ours and sends the reader to it.
        if is_source and own_name.strip() and own_name.strip().lower() in plain(paragraph).lower():
            continue
        text = candidate
        if is_source:
            cited.append(target)
        else:
            internal.append(target.url)
    if cited:
        text = (text.rstrip() + f"\n\n## {_heading(data.get('sources_heading'))}\n\n"
                + "\n".join(f"- [{s.title}]({s.url})" for s in cited))
    log.info(f"article links: {len(internal)} to the site's own pages, {len(cited)} source(s) cited, "
             f"from {len(pages)} pages and {len(sources)} sources offered")
    return Linked(text, tuple(internal), tuple(s.url for s in cited), tuple(removed))
