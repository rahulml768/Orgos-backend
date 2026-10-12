"""Who a company says its people are - read from its own public pages.

Apollo and Hunter turn a company into a contactable person. With neither connected there
was nothing between "here is a list of companies" and "nobody to write to", and that gap
is exactly where an agent started filling names in.

A company's own site usually closes part of it honestly: an About or Team page names the
people who run it, and sometimes an address is printed next to them. That is public, it is
theirs to publish, and it comes with the page it was read on.

WHAT THIS IS NOT. It does not read LinkedIn (their terms forbid it and they block it), and
it never builds an address from a name - "first.last@domain" is a guess, and a guessed
address is a bounce or a stranger. An address is returned only when the page prints it.

EVERYTHING RETURNED WAS READ. The model chooses which links to open and lists the people
it sees; neither is trusted. A name is kept only if it appears in the page text, an address
only if the page contains it, and each carries the URL it was found on.
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from app.core.logger import get_logger
from app.services.content.people_checks import named_in

log = get_logger(__name__)

#: Pages opened per company besides the home page. A team page, an about page, a contact
#: page and one more is where this information lives; past that it is a crawl.
PAGES = 4
_PAGE_BYTES = 2_500_000
_TEXT_PER_PAGE = 14_000

_EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+\-]*@[A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,}")
#: What an address is not: a file that happens to contain an @ (retina images are named
#: logo@2x.png, and a page full of them reads as a page full of addresses).
_NOT_AN_ADDRESS = re.compile(r"\.(png|jpe?g|gif|svg|webp|css|js|ico|woff2?)$", re.I)


def _published_address(value: str) -> bool:
    """A single ordinary email, rather than a template, asset name or malformed link."""
    if len(value) > 254 or not _EMAIL.fullmatch(value) or _NOT_AN_ADDRESS.search(value):
        return False
    local, domain = value.rsplit("@", 1)
    if len(local) > 64 or local.endswith(".") or ".." in local:
        return False
    return all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?", label)
               for label in domain.split("."))


def _cloudflare_address(encoded: str) -> str | None:
    """Decode only the site's published CF email bytes; never construct an address.

    Cloudflare's client email decoder XORs each byte with the first byte. This is
    presentation encoding on a public email element, not a contact pattern to infer.
    """
    if not isinstance(encoded, str) or not 8 <= len(encoded) <= 510 or len(encoded) % 2:
        return None
    if not re.fullmatch(r"[A-Fa-f0-9]+", encoded):
        return None
    try:
        data = bytes.fromhex(encoded)
        address = bytes(byte ^ data[0] for byte in data[1:]).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    return address if _published_address(address) else None


class _Visible(HTMLParser):
    """Visible words, page links and published mailto/CF-protected email addresses."""

    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.words: list[str] = []
        self.links: list[dict] = []
        self.mailto: list[str] = []
        self._skip = 0
        self._href: str | None = None
        self._link_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "template"):
            self._skip += 1
            return
        if self._skip:
            return
        attributes = dict((k.lower(), v or "") for k, v in attrs)
        if tag in ("a", "span") and "__cf_email__" in attributes.get("class", "").split():
            decoded = _cloudflare_address(attributes.get("data-cfemail", ""))
            if decoded:
                self._add_address(decoded)
        if tag == "a":
            href = attributes.get("href", "").strip()
            if href.lower().startswith("mailto:"):
                address = href[7:].split("?")[0].strip()
                if _published_address(address):
                    self._add_address(address)
            elif urlparse(href).path == "/cdn-cgi/l/email-protection":
                decoded = _cloudflare_address(urlparse(href).fragment)
                if decoded:
                    self._add_address(decoded)
            elif href and not href.startswith(("#", "javascript:", "tel:")):
                self._href, self._link_text = urljoin(self.base, href).split("#")[0], []

    def _add_address(self, address: str):
        if address not in self.mailto:
            self.mailto.append(address)
            # Public contact parsing and its later name/email grounding see the same
            # address a browser displays after the site's email decoder runs.
            self.words.append(address)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "template"):
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag == "a" and self._href:
            self.links.append({"url": self._href,
                               "text": " ".join("".join(self._link_text).split())[:80]})
            self._href = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._href is not None:
            self._link_text.append(data)
        if data.strip():
            self.words.append(data.strip())


def read_page(url: str) -> dict | None:
    """One public page as {url, text, links, addresses}, or None if it cannot be read."""
    from app.services.analytics.site_reader import get_public, is_public_http

    if not is_public_http(url):
        return None
    try:
        r = get_public(url, _PAGE_BYTES)
    except Exception as e:
        log.debug(f"public page unreadable {url}: {str(e)[:100]}")
        return None
    if r.status_code >= 400 or "html" not in (r.headers.get("content-type") or "html").lower():
        return None
    final = str(r.url)
    page = _Visible(final)
    try:
        page.feed(r.text)
    except Exception as e:
        log.debug(f"public page parse stopped early {url}: {e}")
    visible = " ".join(" ".join(page.words).split())
    text = visible[:_TEXT_PER_PAGE]
    addresses = [a for a in dict.fromkeys(page.mailto + _EMAIL.findall(visible))
                 if _published_address(a)]
    return {"url": final, "text": text, "links": page.links, "addresses": addresses}


def _same_site(url: str, host: str) -> bool:
    return (urlparse(url).hostname or "").removeprefix("www.") == host


def company_pages(domain: str, choose) -> list[dict]:
    """The home page, plus the few pages most likely to say who works there.

    `choose(links) -> [url]` picks them. It is a model's choice and so only ever a subset
    of links that are really on the home page and on the same site - it cannot send this
    anywhere else.
    """
    home = read_page("https://" + domain.strip().removeprefix("https://").removeprefix("http://").strip("/"))
    if not home:
        return []
    host = (urlparse(home["url"]).hostname or "").removeprefix("www.")
    seen, links = {home["url"].rstrip("/")}, []
    for link in home["links"]:
        key = link["url"].rstrip("/")
        if key not in seen and link["url"].startswith("http") and _same_site(link["url"], host):
            seen.add(key)
            links.append(link)
    def priority(link):
        path = urlparse(link["url"]).path.lower().rstrip("/")
        words = path + " " + link["text"].lower()
        return (0 if path == "/sales" or re.search(r"contact|talk[ /_-]+to|reach[ /_-]+us", words)
                else 1 if re.search(r"about|team|founder|people", words) else 2)
    links.sort(key=priority)
    offered = {l["url"] for l in links}
    wanted = []
    try:
        wanted = [u for u in (choose(links[:80]) or []) if u in offered][:PAGES]
    except Exception as e:
        log.warning(f"choosing which pages to read failed for {domain}: {e}")
    # Keep actual contact links even if the model only chooses team/about pages.
    contacts = [l["url"] for l in links if priority(l) == 0][:2]
    wanted = list(dict.fromkeys(contacts + wanted))[:PAGES]
    if not wanted:
        wanted = [l["url"] for l in links if priority(l) < 2][:PAGES]
    pages = [home]
    for url in wanted:
        page = read_page(url)
        if page and page["text"]:
            pages.append(page)
    return pages


def people_on(pages: list[dict], listed: list[dict]) -> dict:
    """Keep only what the pages actually say. Pure - the model's list comes in as data.

    `listed` is [{name, title, email}] as a model read it off the pages. Returns
    {"contacts": [...], "company_addresses": [...]}: a contact is a person the pages name,
    with the address the pages print for them if there is one; every other address on the
    site is the company's, and is said to be the company's.
    """
    everything = "\n".join(p["text"] for p in pages)
    addresses = {a.lower(): a for p in pages for a in p["addresses"]}

    def found_on(needle: str) -> str:
        for p in pages:
            if needle and (needle.lower() in p["text"].lower() or needle in p["addresses"]):
                return p["url"]
        return pages[0]["url"] if pages else ""

    contacts, claimed = [], set()
    for row in listed or []:
        if not isinstance(row, dict):
            continue
        name = " ".join(str(row.get("name") or "").split())
        if len(name.split()) < 2 or not named_in(name, everything):
            continue                                   # not on the page: not a person we found
        email = str(row.get("email") or "").strip().lower()
        if email not in addresses:
            email = ""                                 # the page does not print it
        else:
            claimed.add(email)
        source = next((p["url"] for p in pages if named_in(name, p["text"])), found_on(name))
        title = " ".join(str(row.get("title") or "").split())[:120]
        contacts.append({
            "name": name,
            # A title is kept only if the page says it too; a role the model supplied
            # from what such people are usually called is not something we read.
            "title": title if title and named_in(title, everything) else "",
            "email": addresses.get(email, ""),
            "email_available": bool(email),
            "source_url": source,
        })
    company = [{"email": a, "source_url": found_on(a)}
               for low, a in addresses.items() if low not in claimed]
    return {"contacts": contacts, "company_addresses": company}


def read_company_people(company_name: str, domain: str, *, limit: int = 3, ask=None) -> dict:
    """The people a company's own site names. {"success", "provider": "website", ...}.

    `ask(system, user) -> dict` makes the two small model calls (which links, which
    people); injected so this can be tested without one.
    """
    ask = ask or _ask
    if not (domain or "").strip():
        return {"success": False, "reason": "domain_required", "provider": "website",
                "message": f"{company_name} has no website on record, so there is nothing "
                           "to read."}

    def choose(links: list[dict]) -> list[str]:
        data = ask(
            "You are given the links on a company's home page. Choose the ones most likely "
            "to say WHO works at this company or how to reach them - in whatever language "
            f"the site is written. At most {PAGES}. Return ONLY JSON: "
            '{"urls": ["..."]} using URLs copied exactly from the list.',
            json.dumps(links, ensure_ascii=False)[:9000])
        urls = data.get("urls") if isinstance(data, dict) else None
        return [str(u) for u in urls] if isinstance(urls, list) else []

    pages = company_pages(domain, choose)
    if not pages:
        return {"success": False, "reason": "site_unreadable", "provider": "website",
                "message": f"{domain} could not be read."}
    data = ask(
        "Below is the text of a company's own public pages. List the people it names as "
        "working there. Copy each name exactly as written. Give a title only if the page "
        "states one for that person, and an email only if the page prints one for that "
        "person - never build an address from a name. People quoted as customers, "
        "authors of testimonials and anyone at another company are not this company's "
        'people. Return ONLY JSON: {"people": [{"name": "...", "title": "...", '
        '"email": "..."}]} - an empty list when it names nobody.',
        "\n\n".join(f"PAGE {p['url']}\n{p['text']}" for p in pages)[:48000])
    listed = data.get("people") if isinstance(data, dict) else None
    kept = people_on(pages, listed if isinstance(listed, list) else [])
    return {
        "success": True, "provider": "website",
        "contacts": kept["contacts"][:max(1, limit)],
        "company_addresses": kept["company_addresses"][:5],
        "pages_read": [p["url"] for p in pages],
        "message": ("" if kept["contacts"] else
                    f"{company_name}'s own pages name nobody - which is not the same as the "
                    "company having nobody."),
    }


def _ask(system: str, user: str) -> dict:
    from app.agents.ceo.agent import GROQ_MODEL, _llm_call_resilient

    resp = _llm_call_resilient(
        model=GROQ_MODEL, grok_fast=True, temperature=0, max_tokens=1500,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    raw = (resp.choices[0].message.content or "").strip()
    start, end = raw.find("{"), raw.rfind("}")
    try:
        value = json.loads(raw[start:end + 1]) if 0 <= start < end else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}
