"""Copy a JS-rendering crawler would see that the served HTML does not paint on its own.

SHARED, because two different crawlers need it and only one had it. The SEO audit learned
to read hydration payloads after calling a 4,000-word homepage "thin content at 279 words"
- a verdict about the site that was really a fact about our fetcher. The general website
crawler, which builds the company profile and reads competitors, never learned: it still
saw the markup alone, so a JS-heavy competitor came back looking like it had nothing to say.

Nothing here executes JavaScript. Next.js, Nuxt, SvelteKit and Remix all ship their copy as
JSON string literals inside script tags, so the prose is already in the response - it just
is not in the markup. This reads it out.
"""

from __future__ import annotations

import re
from html import unescape as _unescape

_SCRIPTS = re.compile(r"<script[^>]*>(.*?)</script>", re.I | re.S)
# A quoted string long enough, and spaced enough, to be prose rather than a class name,
# a URL, a module id or a CSS rule. Framework payloads are mostly the latter.
_PROSE_LITERAL = re.compile(r'"((?:[^"\\]|\\.){40,600})"')


def _hydration_text(html: str, already_visible: str) -> str:
    """Copy a JS-rendering crawler would see that this HTML does not paint on its own.

    A page built on a streaming framework ships most of its copy as hydration data inside
    script tags, not as markup. Counting only the markup called a 4,000-word homepage
    "thin content at 279 words" - a verdict about the site that was really a fact about
    our fetcher. Googlebot renders JavaScript, so it reads the whole page; a report that
    does not cannot tell a genuinely empty page from a client-rendered one.

    Nothing here is framework-specific: Next.js, Nuxt, SvelteKit and Remix all embed their
    copy as JSON string literals, so long spaced literals are extracted and counted. Text
    already painted in the markup is excluded, so the two counts never overlap.
    """
    payload = " ".join(_SCRIPTS.findall(html or ""))
    if not payload:
        return ""
    payload = (payload.replace("\\u003c", "<").replace("\\u003e", ">")
               .replace('\\"', '"').replace("\\n", " ").replace("\\/", "/"))
    seen = already_visible.lower()
    out, taken = [], set()
    for lit in _PROSE_LITERAL.findall(payload):
        # Prose has spaces and is mostly letters; ids, URLs and CSS are neither.
        if lit.count(" ") < 5 or "://" in lit:
            continue
        letters = sum(c.isalpha() or c.isspace() for c in lit)
        if letters / len(lit) < 0.85:
            continue
        key = lit[:40].lower()
        if key in seen or key in taken:       # already painted, or already collected
            continue
        taken.add(key)
        out.append(_unescape(lit))
    return " ".join(out)


def _hydration_words(html: str, already_visible: str) -> int:
    return len(_hydration_text(html, already_visible).split())
