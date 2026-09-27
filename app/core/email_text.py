"""
The readable words of an email, whatever shape it arrived in.

MOST MAIL IS HTML AND WE WERE READING THE MARKUP. Measured on the connected mailbox: 77 of
134 non-bulk messages carry no plain-text part at all, so every path that fell back to the
HTML body handed `<!DOCTYPE html><html lang="en"><head><meta charset=...` to a model and
asked it what the message said. The judge decided whether a person wrote it by reading a
doctype; the extraction looked for names and relationships in a stylesheet.

Nothing about that failed loudly. The answers came back confident and wrong - a project
tool's "New post: Welcome On Board" read as correspondence from a colleague, and the
founder was told somebody was waiting on a reply to it.

TEXT FIRST, ALWAYS. A sender who provided a plain-text part wrote it for a reader, and it is
better than anything derivable from their HTML. This only converts when there is no such
part, which is the case this exists for.
"""

from __future__ import annotations

import re
from html import unescape

from app.core.logger import get_logger

log = get_logger(__name__)

#: Markup that means "this is a document, not a message" - if these show up at the start,
#: whatever we are holding is HTML however it was labelled.
_LOOKS_HTML = re.compile(r"<\s*(!doctype|html|head|body|table|div|p|br|meta)\b", re.I)

#: Elements whose CONTENT is not content: a stylesheet's rules and a script's source read as
#: sentences to anything that only strips tags.
_DROP_TREES = ("script", "style", "head", "noscript")


def looks_like_html(text: str) -> bool:
    return bool(_LOOKS_HTML.search((text or "")[:2000]))


def to_text(value: str) -> str:
    """Readable text from an HTML fragment, or the value unchanged if it is not HTML."""
    raw = (value or "").strip()
    if not raw or not looks_like_html(raw):
        return raw
    try:
        import lxml.html as LH

        doc = LH.fromstring(raw)
        for tag in _DROP_TREES:
            for el in doc.findall(f".//{tag}"):
                el.getparent().remove(el)
        text = doc.text_content()
    except Exception as e:
        # A parser that choked is not a reason to hand back markup. Tags stripped crudely
        # still beats a doctype, and this is the path that only runs when lxml refused.
        log.debug(f"html parse failed, falling back to tag strip: {e}")
        text = re.sub(r"<[^>]+>", " ", raw)

    text = unescape(text)
    # Blank lines collapse but line breaks survive: a quoted reply and a signature are
    # structure, and flattening everything to one line loses where the message ends.
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def body_of(raw: dict | None) -> str:
    """The message body from a stored `raw` payload, in the order worth trusting.

    `preview` is last and deliberately: it is a truncated teaser the provider generated, so
    a message that reaches it has been read as its first sentence and nothing else.
    """
    raw = raw if isinstance(raw, dict) else {}
    for key in ("TextBody", "StrippedTextReply", "text_body", "body"):
        candidate = str(raw.get(key) or "").strip()
        if candidate and not looks_like_html(candidate):
            return candidate
    for key in ("HtmlBody", "html_body", "TextBody", "body"):
        candidate = str(raw.get(key) or "").strip()
        if candidate:
            converted = to_text(candidate)
            if converted:
                return converted
    return str(raw.get("preview") or "").strip()


_QUOTE_MARKERS = (
    re.compile(r"(?ims)^\s*on\s.{1,300}?\bwrote:\s*$"),
    re.compile(r"(?im)^\s*-{2,}\s*original message\s*-{2,}\s*$"),
    re.compile(r"(?im)^\s*from:\s.+\n\s*(?:sent|date):\s"),
    re.compile(r"(?m)^\s*>+\s?"),
)


def latest_text(body: str) -> str:
    """Only the words written in THIS message, above the quoted conversation.

    A reply carries everything said before it. Read whole, the other side's "can you send
    the deck?" looks like part of our message, and last week's promise is found again in
    every reply that quotes it.
    """
    body = str(body or "")
    cuts = [m.start() for pattern in _QUOTE_MARKERS if (m := pattern.search(body))]
    return body[:min(cuts)].strip() if cuts else body.strip()
