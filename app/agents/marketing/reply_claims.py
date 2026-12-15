"""Deterministic gate on community replies — Sprout's 'AI assist, still needs a human'.

The prompt already forbids inventing Slack / a price / an integration. Live on Agentra
it still drafted 'Yes! Agentra integrates directly with Slack' for a Slack question,
and answered a *pricing* comment with the same Slack claim. A writing critic grades
voice; it does not know which product names we have never said. This module does:
if the reply asserts a third-party tool or a price that is not in the sources the
model was handed, the reply is replaced with a holding line. The founder still
approves before anything posts.
"""
from __future__ import annotations

import re

# Names we do not sell. LinkedIn/Instagram/Facebook are OUR channels; Google/AI
# are too generic to treat as an invented integration.
_FOREIGN_TOOLS = (
    "slack", "hubspot", "salesforce", "zapier", "notion", "asana", "jira",
    "shopify", "stripe", "zoom", "pipedrive", "intercom", "zendesk",
    "clickup", "trello", "airtable", "mailchimp", "monday.com", "make.com",
    "whatsapp business", "microsoft teams",
)

_TOOL_RE = re.compile(
    r"\b(" + "|".join(re.escape(t) for t in sorted(_FOREIGN_TOOLS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)

_PRICE_ASK_RE = re.compile(
    r"\b(pric(?:e|ing)|cost|kitna|kitne|subscription|plan|charge|fee|how much|"
    r"lakh|lpa|discounts?|quote)\b",
    re.IGNORECASE,
)
_FEATURE_ASK_RE = re.compile(
    r"\b(support|integrat|do you|does it|kya .+ (hai|hota)|work with|compatible)\b",
    re.IGNORECASE,
)
_ALREADY_HOLDING_RE = re.compile(
    r"\b(i'?ll check|we'?ll check|check karke|confirm nahi|can'?t confirm|"
    r"cannot confirm|don't want to confirm|team se check|get you a definite|"
    r"rather than guess)\b",
    re.IGNORECASE,
)
_HINGLISH_RE = re.compile(
    r"\b(hai|hota|ke|ki|ko|mein|kya|nahi|karo|karna|baare)\b", re.IGNORECASE,
)

_HOLD_FEATURE_EN = (
    "I don't want to confirm that until we check — I'll get you a definite "
    "answer rather than guess."
)
_HOLD_FEATURE_HI = (
    "Yeh confirm karne se pehle team se check karna hoga — guess nahi karunga, "
    "definite answer leke aata hoon."
)
_HOLD_PRICE_EN = (
    "I don't have a confirmed price I can quote here — I'll check and come back "
    "rather than guess."
)
_HOLD_PRICE_HI = (
    "Confirmed price yahan quote nahi kar sakta — check karke wapas aata hoon, "
    "guess nahi."
)


#: The holding lines above, as a set to recognise later. A refusal to guess is the right
#: thing to SAY to a person who asked; it is never a social post, and it must never be
#: stored as one - a post whose first line was "I don't have a confirmed price I can
#: quote here" was written to the drafts table, recalled as context on the next run, and
#: copied into the opening of a new post. A bad draft that is kept becomes an example.
HOLDING_LINES = (_HOLD_FEATURE_EN, _HOLD_FEATURE_HI, _HOLD_PRICE_EN, _HOLD_PRICE_HI)


def _plain_line(text: str) -> str:
    """Dashes and apostrophes as one form, spaces collapsed: the same sentence came back with
    " - " instead of " — " (and a curly ’), and an exact match let it through as a tweet."""
    out = (text or "").lower().replace("’", "'").replace("‘", "'")
    out = re.sub(r"\s*[—–-]\s*", " - ", out)
    return re.sub(r"\s+", " ", out).strip()


def _words(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", _plain_line(text).replace("'", "")).split())


def is_holding_line(text: str) -> bool:
    """Whether this text is one of our own refusals rather than copy. Read as words: "quote here:
    I'll check" with a colon, and hashtags after it, went out as an X post."""
    head = _words(text)[:160]
    if not head:
        return False
    return any(_words(h)[:50] in head for h in HOLDING_LINES)


def _hi(text: str) -> bool:
    return bool(_HINGLISH_RE.search(text or ""))


def comment_is_price_ask(comment: str) -> bool:
    return bool(_PRICE_ASK_RE.search(comment or ""))


def comment_is_feature_ask(comment: str) -> bool:
    return bool(_FEATURE_ASK_RE.search(comment or ""))


def unsourced_tools(reply: str, sources: str) -> list[str]:
    """Third-party tools named in the reply that never appear in the sources."""
    src = (sources or "").lower()
    found: list[str] = []
    seen: set[str] = set()
    for m in _TOOL_RE.finditer(reply or ""):
        name = m.group(1).lower()
        if name in seen:
            continue
        if name not in src:
            seen.add(name)
            found.append(name)
    return found


def gate_community_reply(comment: str, reply: str, sources: str) -> tuple[str, bool, str]:
    """Return (reply, needs_human_check, why).

    Rewrites when the draft asserts an unsourced integration, or answers a price
    question with a product pitch. Leaves a holding reply that already refuses
    to guess. When the sources DO name Slack, a Slack yes is allowed through —
    the founder still approves the send.
    """
    text = (reply or "").strip()
    if not text:
        return text, False, ""

    tools = unsourced_tools(text, sources)
    asked = unsourced_tools(comment, sources)
    price_ask = comment_is_price_ask(comment)
    hi = _hi(comment) or _hi(text)

    # Live: the tool prompt says "never invent a price", so the model answered
    # a Slack question with a price hold. A holding line is only correct if it
    # holds the thing that was asked.
    if not price_ask and _PRICE_ASK_RE.search(text) and _ALREADY_HOLDING_RE.search(text):
        hold = _HOLD_FEATURE_HI if hi else _HOLD_FEATURE_EN
        return hold, True, "feature question answered with a price hold"

    if _ALREADY_HOLDING_RE.search(text) and not tools:
        return text, True, "holding for a fact we do not have on file"

    yes = bool(re.search(
        r"\b(yes|haan|we (do|support|integrate)|integrates?\b|hota hai)\b",
        text, re.IGNORECASE,
    ))

    if price_ask:
        if tools:
            hold = _HOLD_PRICE_HI if hi else _HOLD_PRICE_EN
            return hold, True, f"price question answered with unsourced {', '.join(tools)}"
        # A FIGURE IS A COMMITMENT. The check below holds a reply that never addresses the
        # price at all - and because it skips any reply containing price words, the one
        # shape it let through was the dangerous one: "Hamara plan sirf 4999 INR per month
        # se shuru hota hai" mentions a plan, so the guard stood down and a number nobody
        # has approved went to a customer as our price. Somebody asked what it costs, so any
        # figure here IS the answer to that; it may only stand if it came from the sources.
        figures = [f.replace(",", "") for f in re.findall(r"\d[\d,]*(?:\.\d+)?", text)]
        haystack = (sources or "").replace(",", "")
        unsourced_figures = [f for f in figures if f and f not in haystack]
        if unsourced_figures:
            hold = _HOLD_PRICE_HI if hi else _HOLD_PRICE_EN
            return hold, True, (f"price question answered with a figure not on file: "
                                f"{', '.join(unsourced_figures[:3])}")
        if not _PRICE_ASK_RE.search(text) and not _ALREADY_HOLDING_RE.search(text):
            hold = _HOLD_PRICE_HI if hi else _HOLD_PRICE_EN
            return hold, True, "price question — no confirmed figure on file"

    if tools or (asked and yes):
        hold = _HOLD_FEATURE_HI if hi else _HOLD_FEATURE_EN
        names = tools or asked
        return hold, True, f"unsourced integration: {', '.join(names)}"

    return text, False, ""


_PROSE_KEYS = frozenset({
    "reply", "response_template", "suggested_reply", "template", "example_reply",
    # The writing critic improves `copy`. Live: it asked for "a concrete Slack
    # integration example" and that invented yes is what Alex quoted.
    "copy",
})


def looks_like_reply_work(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in (
        "comment", "reply", " dm", "mention", "community", "engagement playbook",
        "response_template", "do you support",
    ))


def specific_comment_reply_task(text: str) -> bool:
    """Founder asked to draft ONE reply, not a playbook or a sweep."""
    t = (text or "").lower()
    if not looks_like_reply_work(t):
        return False
    if any(k in t for k in ("community sweep", "check mentions", "who mentioned")):
        return False
    return any(k in t for k in (
        "draft a reply", "reply draft", "comment:", "do you support",
        "kisi ne", "someone commented", "this comment", "this dm",
        "comment kiya",
    ))


def comment_from_task(task: str) -> str:
    """The comment itself, or the founder's description of it."""
    t = (task or "").strip()
    if not t:
        return ""
    low = t.lower()
    for sep in ("comment:", "comment -", "dm:", "message:"):
        i = low.find(sep)
        if i >= 0:
            return t[i + len(sep):].strip().strip('"').strip()
    return t


def format_community_reply_card(
    reply: str, *, needs_check: bool = False, why: str = "", platform: str = "",
) -> str:
    where = f" ({platform})" if platform and platform != "social" else ""
    lines = [f"Draft reply{where} — not posted:", "", (reply or "").strip()]
    if needs_check:
        lines += [
            "",
            "Needs a human check before it posts"
            + (f" — {why}." if why else " — a claim we could not verify from what's on file."),
        ]
    return "\n".join(lines)


def harvest_community_reply(result: dict | None) -> dict | None:
    """The gated draft on the specialist's tool action, if one ran."""
    if not isinstance(result, dict):
        return None
    for a in result.get("actions") or []:
        if isinstance(a, dict) and a.get("type") == "community_reply":
            if (a.get("reply") or "").strip():
                return a
    return None


def community_reply_card_from_actions(actions: list, *, plain: bool = False) -> str | None:
    """Alex must not rewrite this — Phase-2 invented Slack OAuth around a gated hold."""
    for a in actions or []:
        if not isinstance(a, dict) or a.get("type") != "department_delegated":
            continue
        reply = (a.get("community_reply") or "").strip()
        if not reply:
            continue
        if plain and not a.get("needs_human_check"):
            return reply
        return format_community_reply_card(
            reply,
            needs_check=bool(a.get("needs_human_check")),
            why=str(a.get("community_reply_why") or ""),
            platform=str(a.get("community_reply_platform") or ""),
        )
    return None


def gate_payload(comment: str, data, sources: str):
    """Walk a tool JSON blob and gate every reply-shaped field."""
    if data is None:
        return data
    if isinstance(data, list):
        return [gate_payload(comment, v, sources) for v in data]
    if not isinstance(data, dict):
        return data
    out = {}
    for k, v in data.items():
        if isinstance(v, (dict, list)):
            out[k] = gate_payload(comment, v, sources)
        elif isinstance(v, str) and k in _PROSE_KEYS:
            gated, _, _ = gate_community_reply(comment, v, sources)
            out[k] = gated
        else:
            out[k] = v
    return out
