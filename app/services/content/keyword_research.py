"""Keywords for an article when the founder named none.

Real searches (Google autocomplete), what ranks for the topic (titles and headings) and
the client's own site are gathered; one model call chooses a primary keyword, secondary
keywords and the angle; code then drops any keyword that was not actually seen in those
sources. Why: a brief that gave only a topic reached the writer with the topic itself as
its "keyword", so nothing was researched and keyword use could not be checked at all.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from urllib.parse import quote_plus

from app.core.logger import get_logger

log = get_logger(__name__)

_SUGGEST = "https://suggestqueries.google.com/complete/search?client=firefox&hl=en&gl=us&q="
_DEADLINE = 8.0
_STOP = set("""
a an and are as at be by can do does for from how i in is it my of on or should the to
what when where which who why will with you your yours our we us
""".split())
#: Headline words that make poor autocomplete seeds ("How to Choose the Right ...").
_FILLER = set("need needs right best whole expect choose choosing guide tips top ways know"
              .split())
#: Words beyond which a phrase reads as a headline unless a real search has it.
_LONG = 6
#: A direct question reads wrong inside a sentence ("wondered what does a family dentist
#: do"): it is answered under its own heading, not repeated as a keyword. "how to ..."
#: embeds fine and stays a keyword.
_QUESTION = re.compile(r"^(?:what|why|when|where|which|who|whose|can|could|should|is|are|"
                       r"do|does|did|will|would|how(?! to\b))\b", re.I)
#: Modifiers that make a search about something other than reading an article.
_JUNK = re.compile(r"\b(?:near me|reviews?|photos?|jobs?|hours|careers?|salary|login|"
                   r"coupons?|phone number|address|reddit|yelp)\b", re.I)


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower().replace("’", "'"))


def content_words(text: str) -> list[str]:
    return [w for w in words(text) if w not in _STOP and len(w) > 1]


def distinct_words(topic: str, others: list[str] | tuple = ()) -> list[str]:
    """The topic's words the other articles in the request do not share - what this
    article is about that its siblings are not ("schedule", "services")."""
    theirs = set(content_words(" ".join(others)))
    return [w for w in dict.fromkeys(content_words(topic))
            if others and w not in theirs and w not in _FILLER and len(w) > 3]


def seeds(topic: str, site_text: str, extra: list[str] | tuple = (),
          others: list[str] | tuple = ()) -> list[str]:
    """What to ask autocomplete: the longest run of the topic's words that the client's
    own site also uses (its core phrase, "family dentist simi valley"), the two-word runs
    from it, the topic's own lead-in up to the trade ("how to choose the right family
    dentist"), the questions people ask about the trade ("what does a family dentist",
    "family dentist vs"), the trade with each word only this article has ("schedule
    family dentist" found "how to schedule a dentist appointment"), then any keyword
    guessed upstream. At most twelve.

    The questions matter: seeded with the core phrase alone, all three Alamo posts found
    only "family dentist simi valley" variants and chose their headlines as keywords,
    while "how to choose the right dentist for your family" and "family dentist vs
    pediatric dentist" are what people type."""
    topic_words = [w for w in content_words(topic) if w not in _FILLER]
    site = f" {' '.join(w for w in content_words(site_text) if w not in _FILLER)} "
    runs: list[list[str]] = []
    for n in (4, 3, 2):
        for i in range(len(topic_words) - n + 1):
            run = topic_words[i:i + n]
            if len(set(run)) == n and f" {' '.join(run)} " in site:
                runs.append(run)
    out: list[str] = []
    pairs = [r for r in runs if len(r) == 2]
    if runs:
        out.append(" ".join(runs[0]))
        out += [" ".join(r) for r in pairs]
    if pairs:
        trade = " ".join(pairs[0])
        lead = words(topic)
        end = next((i for i in range(len(lead) - 1) if lead[i:i + 2] == pairs[0]), -1)
        if end > 0:
            out.append(" ".join(lead[:end + 2]))
        out += [f"what does a {trade}", f"{trade} vs"]
        for w in distinct_words(topic, others)[:2]:
            out += [f"{w} {trade}", f"{trade} {w}"]
    out += [" ".join(content_words(e)) for e in extra if e]
    return list(dict.fromkeys(s for s in out if s))[:12]


def suggest(seed: str, *, timeout: float = 5.0) -> list[str]:
    """Google's autocomplete for a seed: what people actually type. [] on any failure."""
    from app.services.analytics.site_reader import get_public
    try:
        r = get_public(_SUGGEST + quote_plus(seed), 200_000, timeout=timeout)
        if r.status_code != 200:
            return []
        data = json.loads(r.content.decode("utf-8", "replace"))
    except Exception:
        return []
    return [str(s) for s in (data[1] if isinstance(data, list) and len(data) > 1 else [])
            if isinstance(s, str)][:10]


def searches(seed_list: list[str]) -> list[str]:
    """Autocomplete for every seed, in parallel, under one deadline."""
    if not seed_list:
        return []
    pool = ThreadPoolExecutor(max_workers=min(5, len(seed_list)))
    futures = [pool.submit(suggest, s) for s in seed_list]
    done, _ = wait(futures, timeout=_DEADLINE)
    pool.shutdown(wait=False, cancel_futures=True)
    found = [q for f in futures if f in done for q in f.result()]
    return list(dict.fromkeys(q for q in found if not _JUNK.search(q)))


@dataclass(frozen=True)
class Research:
    primary: str
    secondary: tuple[str, ...] = ()
    intent: str = ""
    angle: str = ""
    must_cover: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
    seen_in: dict = field(default_factory=dict)
    searches: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()

    def brief(self) -> str:
        """The research as the writer and the coach read it."""
        lines = ["KEYWORD RESEARCH - the founder named no keywords, so these were chosen from "
                 "real searches, the pages that rank and the client's own site:",
                 f"Primary keyword: '{self.primary}'"]
        if self.secondary:
            lines.append("Secondary keywords: " + ", ".join(f"'{k}'" for k in self.secondary))
        lines.append("A keyword is written the way a sentence carries it: normal capitals, "
                     "and a small word between its words where the sentence needs one "
                     "('family dental care simi valley' is written 'family dental care in "
                     "Simi Valley'). That still counts as the keyword.")
        if self.questions:
            # Never section headings: sections named after them opened with definitions,
            # and that post scored 82.4% on ZeroGPT.
            lines.append("QUESTIONS PEOPLE SEARCH - FAQ entries answered as advice, never "
                         "as a section heading and never forced into a sentence word for "
                         "word: " + "; ".join(f"'{q}'" for q in self.questions))
        if self.intent:
            lines.append(f"SEARCH INTENT: {self.intent}")
        if self.angle:
            lines.append(f"ANGLE: {self.angle}")
        if self.must_cover:
            lines.append("MUST COVER: " + "; ".join(self.must_cover))
        if self.gaps:
            lines.append("WHAT THE CLIENT'S EXISTING POST MISSES (cover it): "
                         + "; ".join(self.gaps))
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {"primary": self.primary, "secondary": list(self.secondary),
                "intent": self.intent, "angle": self.angle,
                "must_cover": list(self.must_cover), "gaps": list(self.gaps),
                "questions": list(self.questions), "seen_in": dict(self.seen_in),
                "searches_studied": len(self.searches)}


_SYSTEM = (
    "You are an SEO strategist choosing keywords for one article for a local business. "
    "You get the article topic, the client's own site (what it offers and where), real "
    "Google autocomplete searches, the titles and headings of pages that rank for the "
    "topic, and the client's existing post on this topic when there is one.\n"
    "Choose:\n"
    "- primary: the one search phrase this article should rank for. It matches the topic's "
    "intent and what the client offers, and it comes from the searches, the ranking titles "
    "or the client's site - never one you made up. Prefer the wording people actually "
    "type, from GOOGLE SEARCHES. A headline is not a keyword: never the article's title or "
    "a ranking page's title word for word.\n"
    "- secondary: 4 or 5 related phrases, same rule, each distinct (not the primary with one "
    "word swapped), covering what readers of this topic also search for.\n"
    "A blog post never takes as its primary the head term the client's homepage already "
    "targets (the trade and place in its title): the homepage should rank for that, and a "
    "post chasing it competes with its own site. Choose the specific phrase THIS topic "
    "answers, and keep the broad phrase as a secondary at most. When other articles are "
    "in the same request, the primary carries what THIS topic has that theirs do not "
    "(its own words, marked DISTINCT below), so no two share a primary.\n"
    "- questions: 2 to 4 direct questions from GOOGLE SEARCHES this article answers ('what "
    "does a family dentist do'). A direct question is never a keyword - it is answered "
    "under a heading worded as the question. 'how to ...' phrases may be keywords.\n"
    "Write every keyword the way it reads inside a sentence ('family dentist in Simi "
    "Valley', not 'family dentist simi valley'), so the writer can use it word for word. "
    "Never a competitor's name, never 'near me', 'reviews', 'photos', 'jobs', 'hours' or an "
    "address.\n"
    "Then the plan the writer follows:\n"
    "- intent: what the searcher wants to know or do, one sentence.\n"
    "- angle: what will make this article more useful than what ranks, one sentence.\n"
    "- must_cover: 3 to 6 subtopics it must cover, from the ranking pages and searches.\n"
    "- gaps: up to 4 things the client's existing post misses or handles poorly; [] when "
    "there is none.\n"
    'Return JSON only: {"primary": "", "secondary": [], "questions": [], "intent": "", '
    '"angle": "", "must_cover": [], "gaps": []}'
)


def _lines(signals: dict) -> list[tuple[str, str]]:
    return [(source, line) for source, items in signals.items() for line in items if line]


def grounded(keyword: str, signals: dict, anchor: str, identity: str = "") -> str:
    """Where a keyword was seen: every content word of it in one search, title, heading or
    page label - the client's own trade and place words (`identity`, its title and
    description) may be added to what was seen, so "Emergency Dentist" on its menu
    grounds "emergency dentist in Simi Valley". A word not in the topic or on the
    client's site must also appear in a second line - one autocomplete entry is how a
    competitor's name gets in. "" when the keyword was not seen: it is an invention."""
    need = set(content_words(keyword))
    if not need or _JUNK.search(keyword):
        return ""
    lines = _lines(signals)
    known = set(content_words(anchor))
    for w in need - known:
        if sum(w in set(content_words(line)) for _, line in lines) < 2:
            return ""
    core = need - set(content_words(identity)) or need
    for source, line in lines:
        if core <= set(content_words(line)):
            return source
    return ""


def head_term(keyword: str, homepage: str) -> bool:
    """The keyword is the homepage's own target: every word of it is in its title."""
    need = set(content_words(keyword))
    return bool(need) and need <= set(content_words(homepage))


def choose(ask_json, topic: str, *, client: str, existing: str, signals: dict,
           anchor: str, identity: str = "", homepage: str = "", others: list | tuple = (),
           given: list[str] | tuple = ()) -> Research | None:
    """One model call to choose; code keeps only what was seen, moves direct questions out
    of the keywords, and never lets a post take the homepage's head term - or, in a
    series, a phrase without this topic's own words - as its primary while a better one
    is on the list. `ask_json(system, user)` returns a dict. None when nothing survives."""
    distinct = distinct_words(topic, others)
    user = (f"TOPIC: {topic}\n\n"
            + (f"DISTINCT (this topic's own words): {', '.join(distinct)}\n\n"
               if distinct else "")
            + (f"THE HOMEPAGE ALREADY TARGETS: {homepage}\n\n" if homepage else "")
            + (f"OTHER ARTICLES IN THIS SAME REQUEST (each gets its own primary): "
               f"{'; '.join(others)}\n\n" if others else "")
            + (f"KEYWORDS GUESSED UPSTREAM (not from the founder; use only if the data "
               f"supports them): {', '.join(given)}\n\n" if given else "")
            + f"CLIENT SITE:\n{client[:3500]}\n\n"
            + (f"CLIENT'S EXISTING POST ON THIS TOPIC:\n{existing[:3500]}\n\n" if existing
               else "")
            + "\n\n".join(f"{source.upper()}:\n" + "\n".join(f"- {x}" for x in items[:40])
                          for source, items in signals.items() if items))
    try:
        data = ask_json(_SYSTEM, user) or {}
    except Exception as e:
        log.warning(f"keyword research call failed: {e}")
        data = {}
    text = lambda v: " ".join(str(v or "").split())[:300]
    listed = lambda v, n: tuple(text(x) for x in (v if isinstance(v, list) else [])
                                if text(x))[:n]
    searched = [set(content_words(q)) for q in signals.get("google searches", ())]
    seen_in: dict[str, str] = {}
    questions: list[str] = []
    for k in [text(data.get("primary")), *listed(data.get("secondary"), 8),
              *listed(data.get("questions"), 6)]:
        where = grounded(k, signals, anchor, identity)
        # A long phrase is a headline unless people type it: all of it in one search.
        if len(words(k)) > _LONG and not any(set(content_words(k)) <= q for q in searched):
            where = ""
        if not where:
            continue
        if _QUESTION.match(k):
            if k.lower() not in {q.lower() for q in questions}:
                questions.append(k)
        elif k.lower() not in {s.lower() for s in seen_in}:
            seen_in[k] = where
    if not seen_in:
        # The model gave nothing usable: the core phrase, when people search it.
        core = seeds(topic, anchor)[:1]
        where = grounded(core[0], signals, anchor, identity) if core else ""
        if not where:
            return None
        seen_in = {core[0]: where}
    ident = set(content_words(identity))
    core = lambda k: frozenset(set(content_words(k)) - ident)
    # One keyword per idea: "family dentist simi valley", "family dentistry simi valley
    # ca" and "dentist simi valley ca" are the client's name for itself said three ways,
    # and each would be used twice over.
    chosen, cores = [], set()
    for k in seen_in:
        if core(k) not in cores:
            cores.add(core(k))
            chosen.append(k)
    generic = lambda k: head_term(k, homepage) or not core(k)
    if generic(chosen[0]):
        specific = next((k for k in chosen[1:] if not generic(k)), None)
        if specific:
            chosen.remove(specific)
            chosen.insert(0, specific)
    own_word = lambda k: bool(set(content_words(k)) & set(distinct)) and not generic(k)
    if distinct and not own_word(chosen[0]):
        own = next((k for k in chosen[1:] if own_word(k)), None)
        if own:
            chosen.remove(own)
        else:
            # The model kept to the shared phrase; what people search with this topic's
            # own word is on the list ("how to schedule a dentist appointment").
            own = next((q for q in signals.get("google searches", ())
                        if own_word(q) and not _QUESTION.match(q) and len(words(q)) <= _LONG
                        and core(q) not in cores and grounded(q, signals, anchor, identity)),
                       None)
            if own:
                seen_in[own] = "google searches"
        if own:
            chosen.insert(0, own)
    # Five at most: each is used at least twice, in an article of about 1,200 words.
    return Research(primary=chosen[0], secondary=tuple(chosen[1:6]),
                    intent=text(data.get("intent")), angle=text(data.get("angle")),
                    must_cover=listed(data.get("must_cover"), 6),
                    gaps=listed(data.get("gaps"), 4) if existing else (),
                    seen_in=seen_in, searches=tuple(signals.get("google searches", ())),
                    questions=tuple(questions[:4]))
