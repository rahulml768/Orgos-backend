"""Read the account's own site before cold outreach: is it this business, and is it a buyer?"""
import json

from app.services.outreach.public_contacts import read_page, _ask


def _plain(value) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def on_competitor_list(name, domain, competitors) -> str | None:
    """The tracked competitor this account IS, by name or by its domain's name - else None.

    The company's own watch-list is a record, not a judgement: an account on it is not
    re-argued by a model reading a homepage. 'Sintra AI', 'sintra' and sintra.ai are one.
    """
    own = {_plain(name), _plain(str(domain or "").split(".")[0])} - {""}
    for comp in competitors or []:
        key = _plain(comp)
        if key and (key in own or (key.endswith("ai") and key[:-2] in own)):
            return str(comp)
    return None


def check_buyer_site(name, domain, segment, *, ask=None, we_sell: str = "",
                     competitors=()):
    """Confirm from the account's own website that it fits and is not a competitor.

    `segment` may be empty: membership is then not asked, but the competitor question
    still is. It used to be answered only from a search snippet ("raises Series B for AI
    sales platform"), which is too little to tell a rival from a customer. Their own site
    says what they sell; the answer is a named field and the consequence is code's. A
    competitor is any company whose product does one of our main jobs: Surfe (B2B
    prospecting and enrichment) was sent a follow-up offering it an AI sales department,
    and the founder's verdict was "it is a GTM tool itself, why would it buy?".
    """
    tracked = on_competitor_list(name, domain, competitors)
    if tracked:
        return {"confirmed": False, "competitor": True,
                "reason": f"Competitor - '{tracked}' is on our own competitor list."}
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
        "Check the actual website below against the proposed account. "
        "A name shared by a band, agency or another business is not this account.\n"
        + ("FIRST, assess segment membership. The buyer segment describes the prospect "
           "business itself, NOT the prospect's customers or target audience. Judge what "
           "this company IS and sells, not whether its customers belong to our buyer segment. "
           "For example, inventory SaaS sold to businesses is a B2B SaaS company even when "
           "its customers are retailers or manufacturers rather than other SaaS companies. "
           "An agency, consultant or directory serving B2B SaaS companies is not itself a "
           "B2B SaaS company unless its own product is evidenced as business SaaS. A business "
           "can be a prospective buyer without documented purchase intent.\n" if segment else "")
        + "Segment membership and competitor status are INDEPENDENT judgments. A core "
        "product unlike ours is NOT a segment-membership failure: a business can belong to "
        "our buyer segment and sell a different product. Do not require it to sell or buy "
        "our jobs to answer matches_segment true.\n"
        "SECOND, assess competitor status independently. "
        + "Does its own core product do any one of the main jobs OUR product does (given "
        "below), for its customers? Go job by job. If it does, it is a competitor: a company "
        "that sells a job does not buy that job from someone else, and offering it what it "
        "sells makes us look like we never read its site. Sharing only a technology or a "
        "customer market is not doing the job, and funding or growth plans do not change "
        "the answer.\n"
        # Reason first, booleans as choices: with `"sells_what_we_sell": false` as the
        # template's value, the model wrote "it is a competitor" in its reason and copied
        # false into the field - for every competitor tested.
        "Return ONLY JSON: {\"reason\": \"...\", \"matches_segment\": true|false, "
        "\"sells_what_we_sell\": true|false, \"evidence_ids\": [0]} - write the reason first "
        "with separate membership and competitor findings; set each answer to agree with "
        "its own finding, without making one answer depend on the other. Select 1-3 numeric IDs of the website "
        "excerpts that describe its business/product. Do not rewrite or synthesise a "
        "quotation. Use matches_segment false when evidence is missing or the business is "
        "different.",
        json.dumps({"account": name, "buyer_segment": segment or None,
                    "what_we_sell": (we_sell or "")[:900] or None,
                    "url": page["url"], "website_excerpts": excerpts}))
    ids = data.get("evidence_ids")
    valid = [i for i in ids if type(i) is int and 0 <= i < len(excerpts)] if isinstance(ids, list) else []
    quote = "\n".join(excerpts[i]["text"] for i in dict.fromkeys(valid))[:1200]
    member = data.get("matches_segment") is True or not segment
    competitor = data.get("sells_what_we_sell") is True and bool(we_sell)
    confirmed = member and not competitor and bool(valid) and len(quote.split()) >= 4
    reason = str(data.get("reason") or "Buyer membership is not evidenced on this website.")[:400]
    if competitor:
        reason = "Competitor - its own site shows it sells what we sell: " + reason[:300]
    elif member and not confirmed:
        reason = "Buyer assessment lacks a valid website evidence excerpt; identity needs research."
    return {"confirmed": confirmed, "competitor": competitor, "source_url": page["url"],
            "evidence": quote, "reason": reason}
