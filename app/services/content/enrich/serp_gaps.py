"""What the pages that rank for an article's topic cover and the article does not. Asked before the
draft to cover what belongs, a writer can still leave out what most of the top pages share; this
reads the draft against them and hands the quality gate the gap as a fix."""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

#: Gaps sent back at most, and the ranking pages that must share one: what one page covers is
#: that page's angle, not what the topic needs.
MOST = 2
SHARED_BY = 2

_FIND = (
    "You compare an article with the pages that rank on the first page of search for its topic. "
    "PAGES lists each ranking page's section headings, numbered. Ignore page furniture: newsletters, "
    "comments, related posts, author boxes, menus.\n"
    f"Name at most {MOST} subtopics that at least {SHARED_BY} of the pages cover, that a reader of the "
    "article's title expects answered, and that the article does not cover at all - not in other words, "
    "not inside another section. Never a company, product, brand, price, statistic or list of tools, and "
    "never what a page covers only to sell its own product. A good article often misses nothing: the list "
    "is empty then.\n"
    'Return JSON {"missing": [{"subtopic": "a few plain words", "pages": [1, 3]}]}.')

_RECHECK = (
    "For each numbered SUBTOPIC, decide whether the article now covers it, in any words. "
    'Return JSON {"missing": [the numbers of the subtopics it still does not cover]}.')


def _fault(subtopic: str) -> str:
    return (f'The pages that rank for this topic cover "{subtopic}", and this article does not. Add it '
            "where it belongs, as a short paragraph or short section of practical advice from the "
            "material, within the length; it adds no figure, name or product.")


class GapCheck:
    """Called with each draft by the quality gate. The first call finds the gaps; later calls only ask
    whether those are filled - a fresh look each round finds new ones, and a draft would never pass."""

    def __init__(self, page_headings, *, ask):
        cleaned = [[" ".join(str(h).split())[:90] for h in (hs or []) if str(h).strip()][:14]
                   for hs in (page_headings or [])]
        self.pages = [hs for hs in cleaned if hs]
        self.ask = ask
        self.gaps: list[str] | None = None

    def __call__(self, md: str) -> list[str]:
        if len(self.pages) < SHARED_BY or not (md or "").strip():
            return []
        try:
            missing = self._find(md) if self.gaps is None else self._recheck(md)
        except Exception as e:
            log.info(f"ranking-page gaps not read: {type(e).__name__}")
            if self.gaps is None:
                self.gaps = []     # not paid for again every round
            return []
        return [_fault(s) for s in missing]

    def _find(self, md: str) -> list[str]:
        self.gaps = []
        pages = "\n".join(f"{i}. " + " | ".join(hs) for i, hs in enumerate(self.pages, 1))
        data = self.ask(_FIND, f"PAGES:\n{pages}\n\nARTICLE:\n{md}")
        for item in (data.get("missing") if isinstance(data, dict) else None) or []:
            if not isinstance(item, dict):
                continue
            subtopic = " ".join(str(item.get("subtopic") or "").split()).strip(" .\"'")
            shared = {n for n in (item.get("pages") or []) if isinstance(n, int) and 1 <= n <= len(self.pages)}
            if 1 < len(subtopic.split()) <= 8 and len(shared) >= SHARED_BY and subtopic not in self.gaps:
                self.gaps.append(subtopic)
        self.gaps = self.gaps[:MOST]
        log.info(f"ranking-page gaps in the draft: {self.gaps or 'none'} ({len(self.pages)} pages read)")
        return list(self.gaps)

    def _recheck(self, md: str) -> list[str]:
        if not self.gaps:
            return []
        listed = "\n".join(f"{i}. {s}" for i, s in enumerate(self.gaps, 1))
        data = self.ask(_RECHECK, f"SUBTOPICS:\n{listed}\n\nARTICLE:\n{md}")
        numbers = (data.get("missing") if isinstance(data, dict) else None) or []
        return [self.gaps[n - 1] for n in dict.fromkeys(numbers)
                if isinstance(n, int) and 1 <= n <= len(self.gaps)]
