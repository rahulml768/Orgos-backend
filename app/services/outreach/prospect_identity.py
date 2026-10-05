"""Require buyer-segment evidence on the actual account site before cold outreach."""
import json

from app.services.outreach.public_contacts import read_page, _ask


def check_buyer_site(name, domain, segment, *, ask=None):
    if not domain:
        return {"confirmed": False, "reason": "Account identity has no evidenced website domain."}
    page = read_page("https://" + domain)
    if not page or not page.get("text"):
        return {"confirmed": False, "reason": "Account website could not be read; buyer identity needs research."}
    text = page["text"][:12000]
    # Let the model choose source excerpts by ID; copying long HTML text caused
    # valid buyers to fail because the model inserted ellipses or changed dashes.
    excerpts = [{"id": i, "text": text[start:start+400]}
                for i, start in enumerate(range(0, len(text), 400))]
    data = (ask or _ask)(
        "Check the actual website below against the proposed account and buyer segment. "
        "A name shared by a band, agency or another business is not this account. "
        "For B2B SaaS, the site must evidence a software product sold to businesses; "
        "agencies serving SaaS companies and directories are not members. "
        "A software company can be a prospective buyer without documented purchase intent. "
        "Return ONLY JSON: {\"matches_segment\": true, \"evidence_ids\": [0], "
        "\"reason\": \"...\"}. Select 1-3 numeric IDs of the website excerpts that "
        "describe its business/product. Do not rewrite or synthesise a quotation. "
        "Use false when evidence is missing or the business is different.",
        json.dumps({"account": name, "buyer_segment": segment,
                    "url": page["url"], "website_excerpts": excerpts}))
    ids = data.get("evidence_ids")
    valid = [i for i in ids if type(i) is int and 0 <= i < len(excerpts)] if isinstance(ids, list) else []
    quote = "\n".join(excerpts[i]["text"] for i in dict.fromkeys(valid))[:1200]
    confirmed = data.get("matches_segment") is True and bool(valid) and len(quote.split()) >= 4
    reason = str(data.get("reason") or "Buyer membership is not evidenced on this website.")[:400]
    if data.get("matches_segment") is True and not confirmed:
        reason = "Buyer assessment lacks a valid website evidence excerpt; identity needs research."
    return {"confirmed": confirmed, "source_url": page["url"], "evidence": quote,
            "reason": reason}
