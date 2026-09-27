"""
Product understanding - what the company sells, for whom, the problem it removes, how, and
why a buyer would choose it over what they do today.

Every writer and the designer had the company's facts (the site's fact sheet) and its
strategy (category, positioning). None of them had the BUYER: who is on the other side of
the post, what their week looks like, why they cannot simply do this themselves - no time,
no expertise, no budget for a team, tools that do not talk to each other. Without that,
copy explained the product's mechanism three times over and the designer drew metaphors,
because "what does it do" was the only question anyone had been given an answer to.

Derived once by reasoning over what the company has said about itself, stored as company
memory, and refreshed when asked. It is an UNDERSTANDING, not a fact sheet: the reasoning
about a buyer's situation is ours and may be stated as the reader's own situation, but it
never becomes a claim about customers, results or numbers the sources do not hold.
"""

from __future__ import annotations

import json

from app.core.logger import get_logger

log = get_logger(__name__)

MEMORY_TYPE = "product_understanding"

_PROMPT = """You are the head of product marketing, doing the deep dive every marketer on
this team will work from. Read everything below about this company and think it through
before you write: who actually buys this, what their days look like, what goes wrong for
them today, and why this product - rather than what they do now - changes that.

Answer from the evidence. You may reason about a buyer's situation from what the company
says it does and who it says it is for; you may NOT add a customer, a result, a number, a
price or a feature the evidence does not contain. Where the evidence is silent, say so in
`unknowns` instead of filling it.

Return JSON:
{
 "what": "what the product does, in the plain words a buyer would use - no category jargon",
 "for_whom": [
   {"who": "a specific kind of buyer",
    "situation": "what their week looks like today, concretely",
    "why_they_cannot_do_it_now": "the real blocker - time, expertise, cost of a team, tools
      that do not connect, or whatever the evidence points to",
    "what_they_want": "the outcome they are actually after, in their terms"}
 ],
 "problems": [
   {"problem": "a problem the product removes",
    "why_it_hurts": "what it costs them - hours, missed revenue, stress, quality",
    "how_the_product_solves_it": "the mechanism, only from the evidence"}
 ],
 "why_this_over_alternatives": [
   {"alternative": "what they would do instead - hire, freelancers, an agency, a single
      AI tool, doing it themselves",
    "why_this_instead": "the honest reason, from the evidence"}
 ],
 "fears": ["what would stop them buying - control, quality, trust, effort - and what in
   the evidence answers it"],
 "limitations": ["documented constraints, prerequisites, costs or trade-offs; never invent
   a drawback or claim there are none when the evidence is silent"],
 "not_for": ["buyers or use cases the evidence explicitly excludes; do not guess"],
 "showable": ["real things a picture or a post can SHOW that are true: parts of the actual
   product, its flow, its outputs, its people or characters, as the evidence describes them"],
 "their_words": ["phrases a buyer would use for the problem - not the company's slogans"],
 "unknowns": ["what the evidence does not establish and must never be asserted"]
}
Use up to 4 entries per list; leave unsupported lists empty and explain the gap in
unknowns. Distinguish a stated audience from a hypothesised buyer situation. Never treat
competitor claims as this product's features. Specific over general: a line that would fit any software company
has not understood this one."""


_ROW_FIELDS = {
    "for_whom": ("who", "situation", "why_they_cannot_do_it_now", "what_they_want"),
    "problems": ("problem", "why_it_hurts", "how_the_product_solves_it"),
    "why_this_over_alternatives": ("alternative", "why_this_instead"),
}
_TEXT_LISTS = ("fears", "limitations", "not_for", "showable", "their_words", "unknowns")


def _normalise(data) -> dict:
    """Keep bounded, usable evidence even when a model or old memory has bad fields."""
    def sentence(value):
        return value.strip()[:1000] if isinstance(value, str) else ""

    if not isinstance(data, dict) or not sentence(data.get("what")):
        return {}
    out = {"what": sentence(data["what"])}
    for key in (*_ROW_FIELDS, *_TEXT_LISTS):
        values = data.get(key)
        if isinstance(values, (str, dict)):
            values = [values]
        cleaned = []
        for row in values if isinstance(values, list) else []:
            if isinstance(row, dict) and key in _ROW_FIELDS:
                item = {f: sentence(row.get(f)) for f in _ROW_FIELDS[key]
                        if sentence(row.get(f))}
            else:
                item = sentence(row)
            if item:
                cleaned.append(item)
            if len(cleaned) == 4:
                break
        out[key] = cleaned
    return out


def _evidence(company_id: str) -> str:
    from app.services.company.growth_plan_service import gather

    g = gather(company_id)
    company = g.get("company") or {}
    # A name, URL and category alone cannot establish what the product actually does.
    if not any((company.get("description"), g.get("site_facts"),
                any((g.get("stated") or {}).values()), any((g.get("strategy") or {}).values()))):
        return ""
    parts = [f"COMPANY: {json.dumps(g.get('company') or {}, default=str)}",
             f"WHAT ITS OWN SITE SAYS:\n{(g.get('site_facts') or '')[:4000]}",
             f"WHAT THE FOUNDER TOLD US: {json.dumps(g.get('stated') or {}, default=str)}",
             f"STRATEGY: {json.dumps(g.get('strategy') or {}, default=str)[:3500]}"]
    if g.get("competitor_research"):
        parts.append("COMPETITORS:\n" + "\n".join(g["competitor_research"][:3]))
    # The company's own sentences, whole - the fact sheet paraphrases them.
    try:
        from app.repositories.memory_repository import MemoryRepository
        rows = MemoryRepository().get_by_type(company_id, "brand_visual", limit=1)
        raw = (rows[0].get("content") or "") if rows else ""
        i = raw.find("{")
        voice = (json.loads(raw[i:]).get("voice") or []) if i >= 0 else []
        if voice:
            parts.append("ITS OWN SENTENCES:\n" + "\n".join(f"- {v}" for v in voice[:10]))
    except Exception as e:
        log.debug(f"product understanding: site sentences unavailable: {e}")
    return "\n\n".join(p for p in parts if p.strip())


def get(company_id: str) -> dict:
    """The stored understanding, or {} when none has been derived yet."""
    try:
        from app.repositories.memory_repository import MemoryRepository
        rows = MemoryRepository().get_by_type(company_id, MEMORY_TYPE, limit=1)
    except Exception:
        return {}
    raw = (rows[0].get("content") or "") if rows else ""
    if not isinstance(raw, str):
        return {}
    i = raw.find("{")
    try:
        data = json.loads(raw[i:]) if i >= 0 else {}
    except ValueError:
        return {}
    return _normalise(data)


def derive(company_id: str, *, force: bool = False) -> dict:
    """Think it through once and keep it. Never raises; {} when it could not be done."""
    have = get(company_id)
    if not force:
        if have.get("what"):
            return have
    try:
        evidence = _evidence(company_id)
        if not evidence.strip():
            return have
        from app.agents.ceo.agent import _llm_call_resilient
        resp = _llm_call_resilient(
            messages=[{"role": "system", "content": _PROMPT},
                      {"role": "user", "content": evidence}],
            temperature=0.3, max_tokens=5000, reasoning_effort="medium")
        raw = (resp.choices[0].message.content or "").strip()
        i, j = raw.find("{"), raw.rfind("}")
        data = json.loads(raw[i:j + 1]) if i >= 0 and j > i else {}
    except Exception as e:
        log.warning(f"product understanding not derived for {company_id}: {e}")
        return have
    data = _normalise(data)
    if not data:
        return have
    try:
        from app.repositories.memory_repository import MemoryRepository
        mem = MemoryRepository()
        previous = mem.get_by_type(company_id, MEMORY_TYPE, limit=10) or []
        saved = mem.save(company_id=company_id, memory_type=MEMORY_TYPE,
                 title="Product understanding", content=json.dumps(data),
                 source="product_understanding", permanent=True)
        # A failed insert must never erase the last usable understanding.
        if saved and saved.get("id"):
            for r in previous:
                if r.get("id") and r["id"] != saved["id"]:
                    mem.delete(r["id"])
    except Exception as e:
        log.warning(f"product understanding not stored for {company_id}: {e}")
    log.info(f"product understanding derived for {company_id}")
    return data


def prompt_block(company_id: str, *, derive_if_missing: bool = True) -> str:
    """The understanding as a block any writer or designer reads before starting."""
    u = _normalise(get(company_id)) or (
        _normalise(derive(company_id)) if derive_if_missing else {})
    if not u.get("what"):
        return ""

    def rows(key: str, fields: tuple) -> str:
        out = []
        for x in (u.get(key) or [])[:4]:
            if isinstance(x, dict):
                out.append("- " + " | ".join(f"{f}: {x.get(f)}" for f in fields if x.get(f)))
            elif x:
                out.append(f"- {x}")
        return "\n".join(out)

    parts = [
        "WHAT WE SELL, FOR WHOM, AND WHY THEY NEED IT - the team's shared understanding. "
        "Write and design for the person described here. Their situation may be told as "
        "a hypothetical reader situation; it is never a measured audience insight, "
        "customer story or result. Current founder corrections and verified product "
        "facts take precedence over this derived understanding.",
        f"WHAT IT DOES: {u.get('what')}",
        "WHO IT IS FOR:\n" + rows("for_whom", ("who", "situation",
                                              "why_they_cannot_do_it_now", "what_they_want")),
        "PROBLEMS IT REMOVES:\n" + rows("problems", ("problem", "why_it_hurts",
                                                    "how_the_product_solves_it")),
        "WHY THIS OVER WHAT THEY DO TODAY:\n" + rows("why_this_over_alternatives",
                                                    ("alternative", "why_this_instead")),
        "WHAT WOULD STOP THEM:\n" + rows("fears", ()),
        "LIMITATIONS AND TRADE-OFFS:\n" + (rows("limitations", ()) or
            "Not established in the available evidence. Do not claim there are none."),
        "WHO IT IS NOT FOR:\n" + (rows("not_for", ()) or
            "Not established. Do not invent exclusions or promise suitability for everyone."),
        "WHAT A PICTURE OR POST CAN HONESTLY SHOW:\n" + rows("showable", ()),
        "HOW THEY SAY IT:\n" + rows("their_words", ()),
        "NEVER ASSERT:\n" + rows("unknowns", ()),
    ]
    return "\n\n".join(p for p in parts if p.split(":", 1)[-1].strip())
