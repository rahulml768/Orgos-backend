"""Require buyer-segment evidence on the actual account site before cold outreach."""
import json
import re

from app.services.outreach.public_contacts import read_page, _ask


def check_buyer_site(name, domain, segment, *, ask=None):
    if not domain:
        return {"confirmed": False, "reason": "Account identity has no evidenced website domain."}
    page = read_page("https://" + domain)
    if not page or not page.get("text"):
        return {"confirmed": False, "reason": "Account website could not be read; buyer identity needs research."}
    data = (ask or _ask)(
        "Check the actual website below against the proposed account and buyer segment. "
        "A name shared by a band, agency or another business is not this account. "
        "For B2B SaaS, the site must evidence a software product sold to businesses; "
        "agencies serving SaaS companies and directories are not members. "
        "A software company can be a prospective buyer without documented purchase intent. "
        "Return ONLY JSON: {\"matches_segment\": true, \"evidence\": \"exact words copied "
        "from this website describing its business/product\", \"reason\": \"...\"}. "
        "Use false when evidence is missing or the business is different.",
        json.dumps({"account": name, "buyer_segment": segment,
                    "url": page["url"], "website_text": page["text"][:12000]}))
    quote = str(data.get("evidence") or "").strip()
    flat = lambda s: re.sub(r"\s+", " ", s).casefold()
    confirmed = (data.get("matches_segment") is True and len(quote.split()) >= 4
                 and flat(quote) in flat(page["text"]))
    return {"confirmed": confirmed, "source_url": page["url"], "evidence": quote,
            "reason": str(data.get("reason") or "Buyer membership is not evidenced on this website.")[:400]}
