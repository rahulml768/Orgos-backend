"""The company's brand dictionary: the exact spellings of its own names, and the words it avoids.

It used to exist only when someone asked for one, and no workspace had: the checks that read it
had nothing to check. It is now seeded from the company record when the voice guide is written -
the stored name, and the brand and product names the guide reads out of the facts, each kept only
in the spelling the company itself uses - and our own finished copy is held to it: a wrong spelling
of one of our names is put right, and a word the company avoids sends the copy back.
"""

from __future__ import annotations

import json
import re
from collections import Counter

from app.core.logger import get_logger

log = get_logger(__name__)

DICT_TYPE = "brand_dictionary"

#: Links, addresses, domains and code: a name inside one is spelled the way the address is.
_URLISH = re.compile(r"https?://\S+|\]\([^)]*\)|[\w.+-]+@[\w-]+\.[\w.-]+"
                     r"|\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b(?:/\S*)?|`[^`]*`")


def _pattern(term: str) -> re.Pattern:
    words = [re.escape(w) for w in term.split()]
    return re.compile(r"(?<![A-Za-z0-9])" + r"\s+".join(words) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def load(memory, company_id: str) -> dict:
    try:
        rows = memory.get_by_type(company_id, DICT_TYPE, limit=1) or []
    except Exception as e:
        log.debug(f"brand dictionary unreadable for {company_id}: {e}")
        return {}
    raw = str(rows[0].get("content") or "") if rows else ""
    start = raw.find("{")
    try:
        data = json.loads(raw[start:]) if start >= 0 else {}
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def seed(memory, company_id: str, *, name: str, proposed: list[str], record_text: str) -> dict:
    """Add our stored name and the `proposed` names to the dictionary, as the company spells them.

    A proposed name stays out unless the company's own text has it, and out when that text also
    writes it in lower case - then it is an ordinary word to them ("tasks", "projects"), and putting
    capitals on it in a sentence would be wrong. Our stored name always goes in; written in lower case
    in our own text it is a word as well as a name, so only its other wrong spellings are corrected.
    The dictionary's existing terms and avoided words stay as they are."""
    current = load(memory, company_id)
    canonical = [str(t) for t in current.get("canonical_terms") or [] if str(t).strip()]
    lowercase_ok = {str(t) for t in current.get("lowercase_ok") or []}
    have = {t.casefold() for t in canonical}
    plain = _URLISH.sub(" ", record_text or "")
    for term, ours in [(name, True), *((p, False) for p in proposed or [])]:
        term = " ".join(str(term or "").split())
        if len(term) < 2 or term.casefold() in have:
            continue
        forms = Counter(" ".join(m.group(0).split()) for m in _pattern(term).finditer(plain))
        lower = [f for f in forms if f == f.lower() and f != f.upper()]
        if ours:
            if lower and term != term.lower():
                lowercase_ok.add(term)
        else:
            if not forms or lower:
                continue
            top = max(forms.values())
            term = term if forms.get(term) == top else forms.most_common(1)[0][0]
        canonical.append(term)
        have.add(term.casefold())
    if canonical == list(current.get("canonical_terms") or []) and \
            lowercase_ok == set(current.get("lowercase_ok") or []):
        return current
    data = {"canonical_terms": canonical, "avoid_terms": current.get("avoid_terms") or [],
            "lowercase_ok": sorted(lowercase_ok)}
    try:
        old = [r["id"] for r in (memory.get_by_type(company_id, DICT_TYPE, limit=10) or []) if r.get("id")]
        row = memory.save(company_id, DICT_TYPE, title="Brand dictionary", content=json.dumps(data),
                          source="brand_voice", permanent=True)
        if row:
            memory.delete_ids([i for i in old if i != row.get("id")])
    except Exception as e:
        log.warning(f"brand dictionary not saved for {company_id}: {e}")
        return current
    return data


def _protected(text: str) -> list[tuple[int, int]]:
    return [m.span() for m in _URLISH.finditer(text)]


def respell(text: str, dictionary: dict) -> tuple[str, list[str]]:
    """`text` with each wrong spelling of a canonical name put right, and what was changed. Left alone:
    the name inside a link or address, a name set in capitals, and the lower-case word where the
    company writes it as a word too."""
    lowercase_ok = {str(t).casefold() for t in dictionary.get("lowercase_ok") or []}
    fixed: list[str] = []
    out = text or ""
    for term in sorted((str(t) for t in dictionary.get("canonical_terms") or [] if str(t).strip()),
                       key=len, reverse=True):
        spans = _protected(out)

        def put_right(m: re.Match, term=term, spans=spans) -> str:
            found = m.group(0)
            if found == term or any(a < m.end() and m.start() < b for a, b in spans):
                return found
            if found.isupper() and not term.isupper():
                return found
            if found == found.lower() and term.casefold() in lowercase_ok:
                return found
            if term == term.lower() and found == found[:1].upper() + found[1:]:
                return found   # a lower-case name opening a sentence
            fixed.append(f"{found} -> {term}")
            return term

        out = _pattern(term).sub(put_right, out)
    return out, list(dict.fromkeys(fixed))


def avoided(text: str, dictionary: dict) -> list[str]:
    """Fixes for each word the company avoids that `text` uses, outside links and addresses."""
    spans = _protected(text or "")
    out = []
    for a in dictionary.get("avoid_terms") or []:
        term = str((a.get("term") if isinstance(a, dict) else a) or "").strip()
        instead = str((a.get("use_instead") if isinstance(a, dict) else "") or "").strip()
        if not term:
            continue
        hit = next((m.group(0) for m in _pattern(term).finditer(text or "")
                    if not any(s < m.end() and m.start() < e for s, e in spans)), None)
        if hit:
            out.append(f'Our brand never says "{hit}"' + (f' - use "{instead}" instead.' if instead
                                                         else " - say it another way."))
    return out
