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


#: An option that is the writer's word for us rather than a name: "us", "our brand", "Our Co (us)".
_US = r"(?:us|we|ours|ourselves|our(?:\s+own)?\s+\w+)"
_US_ALONE = re.compile(rf"(?i)\s*\(?\s*(?P<p>{_US})\s*\)?\s*")
_US_TAGGED = re.compile(rf"(?i)\s*(?:(?P<before>.+?)\s*\(\s*(?P<p1>{_US})\s*\)"
                        rf"|(?P<p2>{_US})\s*\(\s*(?P<inside>.+?)\s*\))\s*")


def as_named(options: list[str], own_name: str) -> list[str]:
    """The options with "us" written as our stored name, so our row is read from our profile.

    Given "us" as an option, a founder's matrix carried a row called "us" that matched no stored
    identity and said "not on file". "US" in capitals is the country and stays as it is. Without a
    stored name there is nothing to call us, and the row is left out.
    """
    out: list[str] = []
    for option in options:
        text = str(option or "").strip()
        alone, tagged = _US_ALONE.fullmatch(text), _US_TAGGED.fullmatch(text)
        said = alone.group("p") if alone else (tagged.group("p1") or tagged.group("p2")) if tagged else ""
        if said and said != "US":
            named = (tagged.group("before") or tagged.group("inside") or "") if tagged and not alone else ""
            text = own_name.strip() or named.strip()
        if text and _name(text) not in {_name(o) for o in out}:
            out.append(text)
    return out


def own_company_context(company: dict, options: list[str]) -> dict | None:
    """Match exact tenant name/domain aliases and snapshot only stored identity facts."""
    name = str(company.get("name") or "").strip()
    website = str(company.get("website") or company.get("url") or company.get("domain") or "").strip()
    domain = _domain(website)
    names = {_name(name)} - {""}
    # A stored 'Agentra' at agentra.live is also referred to as 'Agentra'. Domain
    # aliases require an exact host match: agentra.live.evil must remain external.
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
