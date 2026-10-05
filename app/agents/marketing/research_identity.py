"""Resolve a comparison's own-company option from tenant data, never name search."""
from __future__ import annotations

import re
from urllib.parse import urlsplit


def _name(value) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", str(value or "").casefold()).split())


def _domain(value) -> str:
    text = str(value or "").strip().lower()
    if not text or any(c.isspace() for c in text):
        return ""
    try:
        parsed = urlsplit(text if "://" in text else "https://" + text)
        host = (parsed.hostname or "").removeprefix("www.").rstrip(".")
    except ValueError:
        return ""
    return host if "." in host else ""


def own_company_context(company: dict, options: list[str]) -> dict | None:
    """Match exact tenant name/domain aliases and snapshot only stored identity facts."""
    name = str(company.get("name") or "").strip()
    website = str(company.get("website") or company.get("url") or company.get("domain") or "").strip()
    domain = _domain(website)
    names = {_name(name)} - {""}
    # A stored 'Zavorik AI' at zavorik.com is also referred to as 'Zavorik'. Domain
    # aliases require an exact host match: zavorik.com.evil must remain external.
    first = domain.split(".")[0] if domain else ""
    if first and _name(name).split()[:1] == [first] and len(first) >= 4:
        names.add(first)
    own_options = [option for option in options if _name(option) in names
                   or (domain and _domain(option) == domain)]
    if not own_options:
        return None
    aliases = list(dict.fromkeys([name, *own_options, domain, *sorted(names)]))
    return {"name": name, "website": website, "domain": domain,
            "description": str(company.get("description") or "").strip()[:4000],
            "industry": str(company.get("industry") or "").strip()[:300],
            "knowledge": str(company.get("knowledge") or "").strip()[:9000],
            "options": own_options, "aliases": [alias for alias in aliases if alias]}


def references_own_company(text: str, identity: dict) -> bool:
    """Recognize a named identity with word boundaries, including URL/domain forms."""
    for alias in identity.get("aliases") or []:
        domain = _domain(alias)
        words = _name(alias).split()
        if not words:
            continue
        pattern = r"(?:www\.)?" + re.escape(domain) if domain else r"[\W_]+".join(map(re.escape, words))
        if re.search(r"(?<![\w.-])" + pattern + r"(?![\w.-])", str(text or ""), re.IGNORECASE):
            return True
    return False


def profile_text(identity: dict) -> str:
    fields = ("name", "website", "industry", "description", "knowledge")
    return "\n".join(f"{field}: {identity[field]}" for field in fields if identity.get(field))
