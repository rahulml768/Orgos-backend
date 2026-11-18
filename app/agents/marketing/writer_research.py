"""What the writer reads before it writes: the client's own site and the post the founder
linked, the pages that rank for the topic, and keywords from real searches when the
founder named none (docs/content-writer-decisions.md)."""

from __future__ import annotations

import json as _json
import re
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import urljoin, urlparse

from app.core.logger import get_logger

log = get_logger(__name__)

#: SERP study limits: pages read concurrently, each bounded in time and size, and the
#: whole study bounded so a slow result page cannot hold up the article.
_SERP_MAX_BYTES = 2_000_000
_SERP_DEADLINE = 20.0


class WriterResearchMixin:
    """Part of ContentWriter: research for an article."""

    def _external_research_allowed(self, args: dict) -> bool:
        """Off when the tool call says so (the agent read the founder's words) or when the
        brief recorded "use only my facts" / "don't browse" on this or an earlier turn."""
        flag = args.get("external_research")
        if flag is False or str(flag).strip().lower() in {"false", "no", "0"}:
            return False
        brief = getattr(getattr(self, "_job", None), "brief_value", lambda key: "")
        return brief("research") != "not allowed"

    def _serp_structure(self, keyword: str, max_pages: int = 5) -> dict:
        """What ranks for this keyword, measured from the live top results: length,
        headings and question headings. {} when nothing could be read - the article
        still writes, without the competitive shape."""
        try:
            import httpx
            from app.services.analytics.site_reader import get_public
            from app.services.seo.seo_audit_service import _H2, _NONTEXT, _text
        except Exception:
            return {}
        # As typed: what ranks for the keyword, not for the keyword with our industry added.
        results = self._search_results(keyword, max_results=8, factual=True)
        urls, hosts = [], set()
        for r in results if isinstance(results, list) else []:
            url = str(r.get("url") or r.get("link") or "").strip()
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower()
            if parsed.scheme in ("http", "https") and host and host not in hosts:
                hosts.add(host)
                urls.append(url)
        urls = urls[:max_pages + 2]      # a couple spare for pages that fail
        if not urls:
            return {}

        def read(url: str) -> dict | None:
            # get_public refuses private addresses and checks every redirect hop.
            try:
                r = get_public(url, _SERP_MAX_BYTES, timeout=httpx.Timeout(8.0, connect=3.0))
            except Exception:
                return None
            ctype = r.headers.get("content-type", "")
            if r.status_code != 200 or (ctype and "html" not in ctype):
                return None
            h2s = [_text(h)[:80] for h in _H2.findall(r.text)[:14]]
            return {"url": url, "word_count": len(_text(_NONTEXT.sub(" ", r.text)).split()),
                    "headings": h2s}

        pool = ThreadPoolExecutor(max_workers=min(5, len(urls)))
        futures = [pool.submit(read, u) for u in urls]
        done, _ = wait(futures, timeout=_SERP_DEADLINE)
        # Not a `with` block: that would wait for a stalled page past the deadline.
        pool.shutdown(wait=False, cancel_futures=True)
        pages = [f.result() for f in futures if f in done and f.result()][:max_pages]
        if not pages:
            return {}
        all_h2 = [h for p in pages for h in p["headings"]]
        faqs = [h for h in all_h2 if h.strip().endswith("?")]
        wcs = sorted(p["word_count"] for p in pages)
        return {
            "pages_measured": len(pages),
            "median_words": wcs[len(wcs) // 2],
            "range_words": [wcs[0], wcs[-1]],
            "competitor_headings": all_h2[:24],
            "questions_they_answer": list(dict.fromkeys(faqs))[:10],
            "ranking_titles": [str(r.get("title"))[:120] for r in results[:8]
                               if isinstance(r, dict) and r.get("title")],
            # Page by page, for the check of what most of them cover (enrich.GapCheck).
            "page_headings": [p["headings"] for p in pages],
        }

    #: Paragraphs read per page: a site's menus alone can fill read_site's default 30,
    #: and a blog post read at 30 lost its second half.
    _SITE_BLOCKS = 150

    #: An article's address - a post is not a page about what the company offers.
    _POST_PATH = re.compile(r"/(?:blog|news|posts?|articles?)/.+", re.I)

    def _client_site_brief(self, topic: str = "") -> str:
        """The client's own site - the only source for what a client offers and where.
        "" when the job is for us or the site cannot be read."""
        pages = self._client_pages(topic)
        home = pages.get("home")
        if not home:
            return ""
        caps = {"About page": 1600, "Service page": 1500}
        out = ("CLIENT - the company this article is written for, from its own site "
               f"({home['url']}). This is the only source for what it offers and where:\n"
               f"Title: {home['title']}\nDescription: {home['description']}\n"
               f"Headings: {' | '.join(home['headings'])[:900]}\n"
               + (f"Its pages: {'; '.join(pages['labels'])[:900]}\n" if pages["labels"] else "")
               + (f"On every page: {pages['sitewide'][:400]}\n" if pages["sitewide"] else "")
               + f"Page text: {home['text'][:2600]}")
        out += "".join(f"\n{label} ({p['url']}): {p['text'][:caps.get(label, 1500)]}"
                       for label, p in pages["subpages"])
        linked = pages.get("linked")
        if linked:
            out += ("\n\nTHE CLIENT'S EXISTING POST on this topic, linked by the founder "
                    f"({linked['url']}, {linked['words']} words). What it says about the "
                    "client is client material like the rest of this block. Write the better "
                    "article: never reuse its sentences or its headings.\n"
                    f"Title: {linked['title']}\nHeadings: {' | '.join(linked['headings'])}\n"
                    f"Text: {linked['text'][:4500]}")
        return out

    #: Characters of the company's own writing the writer matches, per piece and in all.
    _VOICE_PIECE = 2200
    _VOICE_CHARS = 4400
    #: A site's list of posts, when its homepage links none directly.
    _BLOG_INDEX = re.compile(r"^/(?:blog|news|articles?|posts|insights|resources)/?$", re.I)

    def _voice_sample(self, topic: str = "") -> str:
        """Writing the company this article is for published itself, for the writer to
        match: two of its blog posts, never one on this topic, or its own site pages
        when it has no blog. "" when none of its writing could be read.

        Measured on ZeroGPT, one NCA Excavating article: the house voice 96.2%, a
        register rule alone 88%, the client's posts as a sample 73% (twice), its site
        pages 70%, the rule and a sample together 32.9%. A voice written into the prompt
        is one voice for every client, and it is the model's own."""
        cache = self.__dict__.setdefault("_voice_read", {})
        if topic in cache:
            return cache[topic]
        cache[topic] = ""
        client = self._foreign_site_url() if hasattr(self, "_foreign_site_url") else ""
        site = client or (self._company_website() or "")
        if not site:
            return ""
        parsed = urlparse(site if "://" in site else f"https://{site}")
        root = f"{parsed.scheme}://{parsed.netloc}/"
        posts = []
        for url in self._post_links(root, topic)[:4]:
            prose = self._page_paragraphs(url)
            if sum(len(p.split()) for p in prose) >= 150:
                posts.append(prose)
            if len(posts) == 2:
                break
        if posts:
            # A paragraph in both posts is the menu, the author box or the footer.
            both = set(posts[0]) & set(posts[1]) if len(posts) == 2 else set()
            pieces = ["\n\n".join(p for p in prose if p not in both)[:self._VOICE_PIECE]
                      for prose in posts]
        elif client:
            pages = self._client_pages(topic)
            pieces = [p["text"][:self._VOICE_PIECE] for p in
                      [pages.get("home") or {}] + [e for _, e in pages.get("subpages") or []]
                      if p.get("text")]
        else:
            pieces = ["\n\n".join(self._page_paragraphs(root))[:self._VOICE_PIECE]]
        cache[topic] = "\n\n---\n\n".join(p for p in pieces if p.strip())[:self._VOICE_CHARS]
        return cache[topic]

    def _post_links(self, root: str, topic: str) -> list[str]:
        """The site's own posts, newest first as its pages list them, without the one on
        this topic - the writer would be matching its own subject. Read from the page's
        anchors: read_site keeps 60 links and a blog's menus fill them first."""
        from app.services.analytics.site_reader import get_public
        from app.services.content.keyword_research import content_words
        host = self._site_host(root)

        def hrefs(url: str) -> list[str]:
            try:
                res = get_public(url, 3_000_000, timeout=10)
                html = res.text if res.status_code == 200 else ""
            except Exception as e:
                log.info(f"voice sample: {url} not read: {e}")
                return []
            out: list[str] = []
            for raw in re.findall(r"""href=["']([^"'#\s]+)""", html):
                u = urljoin(url, raw).split("?", 1)[0].rstrip("/")
                if self._site_host(u) == host and u not in out:
                    out.append(u)
            return out

        links = hrefs(root)
        posts = [u for u in links if self._POST_PATH.search(urlparse(u).path)]
        if not posts:
            index = next((u for u in links if self._BLOG_INDEX.match(urlparse(u).path)), "")
            posts = [u for u in hrefs(index) if self._POST_PATH.search(urlparse(u).path)] \
                if index else []
        want = set(content_words(topic))

        def same_topic(u: str) -> bool:
            slug = set(content_words(urlparse(u).path.rstrip("/").rsplit("/", 1)[-1]
                                     .replace("-", " ")))
            return bool(slug) and len(slug & want) >= max(2, len(slug) // 2)

        return [u for u in posts if not same_topic(u)]

    def _page_paragraphs(self, url: str) -> list[str]:
        """A page's prose paragraphs: long enough to be sentences, not menu labels."""
        try:
            from app.services.analytics.site_reader import read_site
            page = read_site(url, max_blocks=self._SITE_BLOCKS)
        except Exception:
            return []
        if not page.get("success"):
            return []
        return [t for t in (self._clean_site_text(str(b.get("text") if isinstance(b, dict) else b))
                            for b in page.get("text_blocks") or []) if len(t.split()) >= 12]

    @staticmethod
    def _clean_site_text(text: str) -> str:
        """A site that serves Windows quotes as UTF-8 reads "household�s"."""
        text = re.sub(r"(?<=\w)�(?=\w)", "'", text or "")
        return " ".join(text.replace("�", "-").split())

    def _client_pages(self, topic: str = "") -> dict:
        """The client's site as read for this article, read once: the homepage, the page
        the founder linked for this topic, and the About and closest service pages, each
        without the menus and footer that every page repeats. {} when the job is for us
        or the homepage cannot be read."""
        cache = self.__dict__.setdefault("_client_read", {})
        if topic in cache:
            return cache[topic]
        cache[topic] = {}
        url = self._foreign_site_url() if hasattr(self, "_foreign_site_url") else ""
        if not url:
            return {}
        try:
            from app.services.analytics.site_reader import read_site
        except Exception:
            return {}

        def read(u: str) -> dict:
            try:
                return read_site(u, max_blocks=self._SITE_BLOCKS)
            except Exception as e:
                log.info(f"client page not read ({u}): {e}")
                return {}

        parsed = urlparse(url)
        root = f"{parsed.scheme}://{parsed.netloc}/"
        site = read(root)
        if not site.get("success") and root.rstrip("/") != url.rstrip("/"):
            site = read(url)
        if not site.get("success"):
            return {}
        linked_url = self._linked_page(topic, site.get("url") or root)
        linked = read(linked_url) if linked_url else {}
        parent = linked_url.rstrip("/").rsplit("/", 1)[0] + "/"
        if linked_url and not linked.get("success") and urlparse(parent).path.count("/") > 2:
            # Text typed straight after a link ("...simi-valley/in3 ke bna") joins it.
            linked = read(parent)
        subpages = self._client_subpages(site, read, topic, skip=(linked_url,))
        read_pages = [site] + ([linked] if linked.get("success") else []) + [p for _, _, p in subpages]
        blocks = lambda p: [self._clean_site_text(str(b.get("text") if isinstance(b, dict) else b))
                            for b in (p.get("text_blocks") or [])]
        # A paragraph on two pages is the menu, the footer or the address, not the page.
        seen_on: dict[str, int] = {}
        for p in read_pages:
            for b in set(blocks(p)):
                seen_on[b] = seen_on.get(b, 0) + 1
        shared = {b for b, n in seen_on.items() if n > 1}

        def entry(p: dict) -> dict:
            text = " ".join(b for b in blocks(p) if b and b not in shared)
            return {"url": p.get("url") or "", "title": self._clean_site_text(p.get("title") or ""),
                    "description": self._clean_site_text(p.get("description") or ""),
                    "headings": [self._clean_site_text(str(h.get("text") if isinstance(h, dict) else h))
                                 for h in (p.get("headings") or []) if h][:20],
                    "text": text, "words": len(text.split())}

        labels = []
        for link in site.get("links") or []:
            label = self._clean_site_text(str(link.get("text") if isinstance(link, dict) else ""))
            if label and len(label) <= 60 and label.lower() not in {"home", "read more"}:
                labels.append(label)
        cache[topic] = {
            "home": entry(site),
            "linked": entry(linked) if linked.get("success") else None,
            "subpages": [(label, entry(p)) for label, _, p in subpages],
            "labels": list(dict.fromkeys(labels))[:60],
            # Short site-wide lines (address, phone) say where it works; menus do not.
            "sitewide": " | ".join(b for b in dict.fromkeys(blocks(site))
                                   if b in shared and 2 < len(b.split()) <= 25),
        }
        return cache[topic]

    def _founder_texts(self) -> list[str]:
        job = getattr(self, "_job", None)
        return [getattr(self, "_task", "") or "", getattr(job, "request", "") or ""]

    def _client_links(self, home: str) -> list[tuple[str, str]]:
        """The founder's links to pages on the client's site, as (url, the words of its
        address: "what services should you expect from a family dentist")."""
        host, out = self._site_host(home), {}
        for text in self._founder_texts():
            for raw in re.findall(r"https?://[^\s)\]>,\"']+", text or ""):
                u = raw.rstrip(".,;")
                segments = [s for s in urlparse(u).path.split("/") if s]
                if self._site_host(u) == host and segments and u not in out:
                    out[u] = max(segments, key=lambda s: s.count("-")).replace("-", " ")
        return list(out.items())

    def _linked_page(self, topic: str, home: str) -> str:
        """The page on the client's site the founder linked for this topic (their existing
        post), found by its address sharing the topic's words; with three posts linked in
        one message, each article gets its own. "" when none was linked."""
        from app.services.content.keyword_research import content_words
        want = set(content_words(topic))
        best, best_score = "", (0, 0.0)
        for u, name in self._client_links(home):
            slug = set(content_words(name))
            if not slug:
                continue
            overlap = len(slug & want)
            score = (overlap, overlap / len(slug))
            if score > best_score:
                best, best_score = u, score
        return best if best_score[0] >= 2 else ""

    @staticmethod
    def _site_host(url: str) -> str:
        return (urlparse(url).hostname or "").lower().removeprefix("www.")

    def _client_subpages(self, site: dict, read_site, topic: str = "",
                         skip=()) -> list[tuple[str, str, dict]]:
        """The client's About page (who runs it) and the two pages closest to the topic
        (what it actually does), as (label, url, page). Links are resolved against the
        homepage and kept only when they are on the client's own host; read_site refuses
        private addresses."""
        home = str(site.get("url") or "").strip()
        home_host = self._site_host(home)
        if not home_host:
            return []
        from app.services.content.keyword_research import content_words
        job = getattr(self, "_job", None)
        asked = topic or f"{getattr(job, 'request', '') or ''} {getattr(self, '_task', '') or ''}"
        want = {w for w in content_words(asked) if len(w) > 2}
        about, candidates = "", []
        seen = {home.rstrip("/")} | {str(s).rstrip("/") for s in skip if s}
        for link in site.get("links") or []:
            raw = str(link.get("url") if isinstance(link, dict) else link).strip()
            label = str(link.get("text") if isinstance(link, dict) else "")
            href = urljoin(home, raw).split("#", 1)[0].rstrip("/")
            parsed = urlparse(href)
            if (parsed.scheme not in ("http", "https") or self._site_host(href) != home_host
                    or href in seen):
                continue
            seen.add(href)
            words = {w for w in content_words(f"{parsed.path} {label}") if len(w) > 2}
            if not about and "about" in words:
                about = href
            elif not self._POST_PATH.search(parsed.path):
                candidates.append((words, href))
        # Rarer words decide: a place name in every address ("simi-valley") says nothing
        # about which page fits the topic.
        df: dict[str, int] = {}
        for words, _ in candidates:
            for w in words:
                df[w] = df.get(w, 0) + 1
        scored = [(sum(1 / df[w] for w in words & want), href)
                  for words, href in candidates if words & want]
        closest = [h for _, h in sorted(scored, key=lambda x: -x[0])[:2]]
        out = []
        for label, href in [("About page", about)] + [("Service page", h) for h in closest]:
            if not href:
                continue
            try:
                page = read_site(href)
            except Exception:
                continue
            if page.get("success") and page.get("text_blocks"):
                out.append((label, href, {**page, "url": page.get("url") or href}))
        return out

    def _blog_evidence(self, topic: str, kw: str, request: str, destination: str,
                       research: bool) -> tuple[str, dict, list]:
        """(evidence, serp, results). With research allowed: the web, the client's own site and
        the SERP study, and the search results themselves for citing. Without it: the founder's
        own words and the client's site they named.

        Research off keeps the web out, not the client. A site the founder put in the
        brief is their own material and the only source for what the client offers:
        with research switched off by the agent (it read "using the provided keywords"
        as "use only what was given"), an NCA Excavating article never named NCA."""
        if not research:
            client = self._client_site_brief(topic) if self._foreign_site_url() else ""
            log.info(f"blog research: founder's material only for '{topic[:60]}'"
                     + (" (and the client's own site)" if client else ""))
            return (f"{client}\n\n{request}".strip() if client else request), {}, []
        found = self._search_found(f"{topic} {kw}", max_results=6)
        evidence, results = self._found_text(found, 6), self._found_rows(found, 6)
        client = self._client_site_brief(topic)
        if client:
            evidence = f"{client}\n\n{evidence}".strip()
        if evidence:
            log.info(f"blog research: {len(evidence)} chars of evidence for '{topic[:60]}'")
        else:
            log.warning(f"blog research returned nothing for '{topic[:60]}'")
        # A guest post is judged by its host, not the SERP.
        serp = self._serp_structure(kw) if destination in ("blog", "website") else {}
        if serp:
            log.info(f"blog SERP study: {serp['pages_measured']} ranking pages, "
                     f"median {serp['median_words']}w")
        return evidence, serp, results if isinstance(results, list) else []

    @staticmethod
    def _serp_brief(serp: dict) -> str:
        if not serp:
            return ""
        shape = {k: v for k, v in serp.items() if k != "page_headings"}
        return ("\n\nWHAT RANKS FOR THIS KEYWORD (measured from the live top results - shape "
                "the outline to compete with it, do not copy it):\n"
                + _json.dumps(shape, indent=1)[:2200]
                + "\n\nA piece far thinner than everything that ranks will not compete. COVER "
                  "the subtopics in competitor_headings that genuinely belong, and ANSWER the "
                  "questions_they_answer that fit inside the sections, not by piling them into "
                  "the FAQ. Do not add a heading only because a competitor has it.")

    def _founder_named(self, keywords: list[str]) -> list[str]:
        """The keywords the founder actually gave: every word of the keyword is in what they
        wrote after the word "keyword" (links aside). One the delegating agent guessed from
        a topic or a post's address is not theirs - it gets researched."""
        from app.services.content.keyword_research import content_words
        job = getattr(self, "_job", None)
        said = " ".join([getattr(job, "request", "") or "",
                         *(getattr(job, "earlier_requests", None) or [])]) if job else ""
        said = re.sub(r"https?://\S+", " ", said or getattr(self, "_task", "") or "")
        # What follows the word "keyword", up to a blank line: "Keywords - a, b" or a list
        # under "Use these keywords:". A topic line elsewhere names no keyword.
        named = " ".join(said[m.end():m.end() + 400].split("\n\n", 1)[0] for m in
                         re.finditer(r"key\s*-?\s*(?:words?|phrases?)", said, re.I))
        have = set(content_words(named))
        return [k for k in keywords if content_words(k) and set(content_words(k)) <= have]

    def _research_keywords(self, topic: str, guessed: list[str], serp: dict):
        """Keywords from real searches, what ranks and the client's own site, when the
        founder named none (keyword_research). None when nothing could be grounded."""
        from app.services.content import keyword_research as kr
        pages = self._client_pages(topic)
        home, linked = pages.get("home") or {}, pages.get("linked") or {}
        site_lines = [home.get("title", ""), home.get("description", ""),
                      *home.get("headings", []), *pages.get("labels", [])]
        mine = self._linked_page(topic, home.get("url", ""))
        others = [name for u, name in self._client_links(home.get("url", "")) if u != mine]
        found = kr.searches(kr.seeds(topic, " ".join(site_lines), guessed, others))
        body = re.split(r"(?<=[.!?])\s+", home.get("text", ""))
        signals = {
            "google searches": found,
            "ranking page titles": (serp or {}).get("ranking_titles", []),
            "ranking page headings": (serp or {}).get("competitor_headings", []),
            "client site": [x for x in site_lines + body if x],
            "client's existing post": [x for x in [linked.get("title", ""),
                                                   linked.get("description", ""),
                                                   *linked.get("headings", [])] if x],
        }
        client = (f"{home.get('title', '')}\n{home.get('description', '')}\n"
                  f"Pages: {'; '.join(pages.get('labels', []))}\n{home.get('text', '')}")
        existing = (f"{linked['url']} ({linked['words']} words)\nTitle: {linked['title']}\n"
                    f"Headings: {' | '.join(linked['headings'])}\n{linked['text']}"
                    if linked else "")
        # Choosing among researched phrases is a judgment, made on the editor's chain with the audit.
        research = kr.choose(lambda system, user: self._editorial_json(system, user),
                             topic, client=client if home else "", existing=existing,
                             signals=signals, anchor=f"{topic} {client}",
                             identity=f"{home.get('title', '')} {home.get('description', '')}",
                             homepage=home.get("title", ""), others=others,
                             given=[g for g in guessed if g != topic])
        log.info(f"keyword research for '{topic[:60]}': "
                 + (f"{research.primary} + {list(research.secondary)} from {len(found)} searches"
                    if research else f"nothing grounded ({len(found)} searches)"))
        return research
