"""Claims a reader takes as fact, checked against the sources in code: figures, prices
and billing terms, credentials, named customers and results, and placeholders left in.
Used by every writing agent before copy is shown or published."""

from __future__ import annotations

import re


# ── Fabrication gate ─────────────────────────────────────────────────────────────
# Specifics a reader takes as fact. If they are not in the research we actually did,
# the model invented them - and about a real company that is false advertising (their
# own claims) or defamation (a third party's). Prompt rules do not stop this: with
# "NEVER INVENT FACTS" in the brief, a 1,200-word draft still shipped 15 invented
# figures ($12,000, 68%, …), an invented employee, and "NSDAP-certified" - a garbling
# of NESHAP into the acronym of the Nazi party - on a real contractor's blog.
_CLAIM_PATTERNS = (
    ("money", re.compile(r"[$₹€£]\s?\d[\d,]*(?:\.\d+)?\s?[kKmM]?\b")),
    # No trailing \b after '%': it sits between two non-word chars ("20 % of"), so the
    # boundary never matches and every percentage slipped through the gate untouched.
    ("percent", re.compile(r"\b\d+(?:\.\d+)?\s?%|\b\d+(?:\.\d+)?\s?percent\b", re.IGNORECASE)),
    # "NSDAP-certified", "SOC2 compliant" - an unsourced credential claim is the most
    # dangerous kind: it is checkable, and wrong is catastrophic.
    ("credential", re.compile(r"\b([A-Z][A-Z0-9]{2,9})[-\s](?:certified|compliant|accredited)\b")),
)


_NUM_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?")


def _source_numbers(sources: str) -> set[str]:
    return set(_NUM_TOKEN_RE.findall((sources or "").replace(",", "")))


#: Ways of describing how a company charges, without ever naming a figure.
#:
#: The number gate below cannot see these - there is no number in "predictable
#: subscription" or "activate only the departments you need" - and the prompt rule does
#: not stop them either, because to a model these read as positioning rather than as
#: price. Measured: with the rule in place, security and guarantee claims disappeared from
#: a real post and this one survived verbatim.
#:
#: It matters because a buyer reads it as the pricing model. Agentra's own answer today is
#: "free while in early access, plans not decided" - a page we deliberately rewrote rather
#: than leave a $79 on. Copy that says "predictable subscription" undoes that in one line.
#: An actual amount of money. Sources that name one are describing real pricing, whatever
#: words they wrap it in.
_AMOUNT_RE = re.compile(
    r"[$€£₹]\s?\d|\d+(?:[.,]\d+)?\s?(?:usd|eur|gbp|inr|rs\.?)",
    re.IGNORECASE,
)


_BILLING_SHAPE_RE = re.compile(
    r"\b(?:predictable |flat |simple |transparent |monthly |annual |flexible )?"
    r"(?:subscriptions?|pricing model|per[- ]seat|per[- ]user|per[- ]department|"
    r"pay[- ]as[- ]you[- ]go|billed (?:monthly|annually)|price plans?|paid plans?|pricing page|price list|our plans)\b"
    r"|\bactivate only the (?:departments|teams|features) you (?:need|want)\b"
    r"|\bonly pay for what you (?:use|need)\b",
    re.IGNORECASE,
)


def unsourced_billing(text: str, sources: str) -> list[str]:
    """How-we-charge claims with nothing in the sources describing how we charge.

    Narrow on purpose, like the number gate beside it: this fires only when the copy
    describes a BILLING SHAPE and the sources contain no pricing language at all. A
    company whose own material talks about plans keeps its copy untouched; a company whose
    only recorded answer is "free while in early access" does not get a subscription
    model invented for it.
    """
    if not text:
        return []
    # Do the sources themselves describe how this company charges? Judged with the SAME
    # test applied to the copy, plus a real amount.
    #
    # A keyword list was the first attempt and it was wrong in the worst direction: it
    # exempted any source containing the word "plan", so "plans are not decided yet" -
    # the very sentence that proves there is no pricing - switched the gate off.
    if _BILLING_SHAPE_RE.search(sources or "") or _AMOUNT_RE.search(sources or ""):
        return []
    return [f"billing shape: {m.group(0)}" for m in _BILLING_SHAPE_RE.finditer(text)][:5]


def unsourced_claims(text: str, sources: str) -> list[str]:
    """Checkable specifics in `text` that appear nowhere in `sources`.

    Deliberately narrow: money, percentages and credential claims only. Those are the
    categories that are (a) read as hard fact, (b) trivially checkable by a reader, and
    (c) legally dangerous when wrong. Vaguer claims are left to the prompt.
    """
    if not text:
        return []
    src = sources or ""
    src_low = src.lower()
    src_nums = _source_numbers(src)
    out: list[str] = []
    seen: set[str] = set()
    for kind, pat in _CLAIM_PATTERNS:
        for m in pat.finditer(text):
            raw = m.group(0).strip()
            if raw in seen:
                continue
            if kind == "credential":
                if m.group(1).lower() in src_low:
                    continue
            else:
                nums = _NUM_TOKEN_RE.findall(raw.replace(",", ""))
                if not nums or all(n in src_nums for n in nums):
                    continue
            seen.add(raw)
            out.append(f"{kind}: {raw}")
    return out


# Well-known compliance / certification names. Claiming one absent from the sources = invented.
# ── Fabricated social proof gate ─────────────────────────────────────────────────
# The numbers gate above catches invented figures, but a model told not to invent facts
# still writes whole fake TESTIMONIALS (named customers, attributed quotes, results) and
# claims CERTIFICATIONS the company may not hold - and a prompt does not stop it (measured:
# "omit testimonials" in the brief, the draft kept four fabricated customers and only
# placeholdered their numbers). These are the most damaging fabrications: a fake customer
# quote is words put in a real-sounding company's mouth; a false ISO/SOC/GDPR claim is
# checkable and legally consequential. So they are gated deterministically, not by prompt.
_CERTIFICATIONS = (
    "iso 27001", "iso27001", "iso 9001", "soc 2", "soc2", "soc ii", "soc-2",
    "gdpr", "hipaa", "pci dss", "pci-dss", "ccpa", "fedramp", "ferpa", "hitrust",
)


# A quote handed to a named source: '"…great." — Maya Patel' / '"…" - Acme Corp'.
_ATTRIB_RE = re.compile(r'["””]\s*[—–\-]\s*([A-Z][A-Za-z.]+(?:\s+[A-Z][A-Za-z.]+){0,3})')


# A named customer with an attributed outcome at the start of a line/paragraph:
# "Euro Bank (Germany) – … month-end close time shrank …".
_NAMED_CUSTOMER_RE = re.compile(
    r"^\s*>?\s*([A-Z][A-Za-z0-9&.'’]+(?:\s+[A-Z][A-Za-z0-9&.'’]+){0,3})\s*"
    r"(?:\([^)]{2,30}\))?\s*[–—\-]\s",
    re.MULTILINE)


_RESULT_VERB_RE = re.compile(
    r"\b(cut|lifted|doubled|tripled|halved|reduc\w+|accelerat\w+|shrank|shrunk|shrink\w*|"
    r"saved|grew|boost\w+|increas\w+|slash\w+|automat\w+|onboard\w+|lower\w+|improv\w+)\b",
    re.IGNORECASE)


# A quantified SCALE / ADOPTION claim: a number attached to a base of users or usage
# ("over 1,200 companies", "50,000 users", "1.2 billion data points"). The number is a
# checkable business fact; invented, it is the most confident-sounding fabrication there
# is. The audience/usage word is what separates it from a harmless number in the copy.
_SCALE_NOUN = (r"(?:compan(?:y|ies)|customers?|clients?|users?|teams?|businesses|brands?|"
               r"organi[sz]ations?|members?|subscribers?|installs?|downloads?|"
               r"data[\s-]?points?|marketers?|founders?|startups?|enterprises?)")


_SCALE_CLAIM_RE = re.compile(
    r"\b(?:over|more than|about|nearly|up to|join(?:ed)?|trusted by|used by|\+)?\s*"
    r"(\d[\d,]*(?:\.\d+)?)\s*(?:million|billion|thousand|k|m|bn)?\+?\s+" + _SCALE_NOUN,
    re.IGNORECASE)


# An UNQUANTIFIED social-proof / endorsement claim - trust or adoption asserted with no
# name and no number to check ("trusted by teams worldwide", "customers rely on us",
# "users report great results"). Inherently unverifiable, so it is only legitimate when a
# real customer/testimonial exists in the sources; here they never do. This is a
# fabrication-detection set (safety validation), NOT routing logic.
_SOCIAL_PROOF_RE = re.compile(
    r"\b(trusted by|relied on by|rely on (?:us|our|the platform|orgos)|loved by|"
    r"(?:customers?|users?|clients?|teams?|marketers?)\s+(?:report|say|love|rave|trust|choose|prefer)|"
    r"rated\s+\d|reviews?\s+from|award[\s-]winning|industry[\s-]leading|"
    # "leading" only as a ranking claim ("a leading platform"), never the verb: bare, it
    # flagged "leading to burnout" as fake social proof and told the founder so.
    r"(?:#\s?1|number\s+one|best[\s-]in[\s-]class|leading\s+(?:provider|platform|solution|"
    r"company|brand|tool|agency|vendor|player|choice|expert)s?)\b)",
    re.IGNORECASE)


#: A gap left where a number belonged. `[]`, `[X]`, `[number]`, `___`, "by X weeks".
#: Markdown links are excluded - `[text](url)` is a link, not a blank.
_PLACEHOLDER_RE = re.compile(
    r"\[\s*\](?!\()|\[(?:[A-Za-z0-9 _%/.\-]{0,30})\](?!\()|_{3,}"
    r"|\bby\s+X+\s+(?:weeks?|days?|months?|hours?|%|percent)\b"
    # A PRICE LEFT BLANK. "no hidden fees, just $X each time an AI agent is called"
    # shipped as finished copy: the writer had no price on file, correctly refused to
    # invent one, and left the gap in the sentence rather than saying there was one.
    r"|[$\u00a3\u20ac\u20b9]\s?X+(?![A-Za-z])"    # "$X", "$XX", "GBP X" - the shape a missing price actually takes.
    r"|\b(?:USD|EUR|GBP|INR)\s+X+\b",
    re.IGNORECASE,
)


#: An unnamed customer carrying a result: "a fast-growing startup", "one client", "a
#: leading SMB" followed by an outcome. fabricated_proof catches NAMED entities; this is
#: the anonymous version, which is the easier lie to write and reads just as convincingly.
_ANON_CUSTOMER_RE = re.compile(
    r"\b(?:a|one|another|several|many)\s+"
    r"(?:fast[- ]growing\s+|leading\s+|major\s+|large\s+|small\s+|early\s+)*"
    r"(?:startup|client|customer|company|business|brand|team|agency|smb|firm)s?\b",
    re.IGNORECASE,
)
#: A result told as having happened. "When a client sends a brief, the tool automatically lists the
#: subtasks" is a scenario, not a customer's result: read with any outcome word in the next 240
#: characters, every rewrite of an agency's post that kept "a client" was thrown away as invented.
_TOLD_RESULT_RE = re.compile(
    r"\b(cut|lifted|doubled|tripled|halved|reduced|accelerated|shrank|shrunk|saved|grew|boosted|"
    r"increased|slashed|automated|onboarded|lowered|improved|helped)\b", re.IGNORECASE)


#: An amount of time spelled out: "the first hour", "half a day". Figures in digits are caught with
#: every other number; in words, "eats up the first hour of every new project" went out with no
#: source for the hour. Only hours and whole days, so "three posts a week" is not read as one.
_TIME_AMOUNT_RE = re.compile(
    r"\b(?:an?|one|two|three|four|five|six|several|the first|half an?|an extra)\s+hours?\b"
    r"|\b(?:half a|a full|a whole|an entire)\s+(?:day|week)\b", re.IGNORECASE)


def unsourced_time_amounts(text: str, sources: str) -> list[str]:
    """Amounts of time in `text`, in words, that `sources` never gives."""
    src = (sources or "").lower()
    return [m.group(0) for m in _TIME_AMOUNT_RE.finditer(text or "") if m.group(0).lower() not in src]


def _sentence_around(text: str, start: int, end: int) -> str:
    """The sentence that holds text[start:end]."""
    left = max(text.rfind(c, 0, start) for c in ".!?\n") + 1
    rights = [i for i in (text.find(c, end) for c in ".!?\n") if i != -1]
    return text[left:min(rights) if rights else len(text)]


#: A bracketed note left in long copy - anything in square brackets that is not a link.
#: A client article came back with two sections reading "[Duplicate section placeholder
#: to satisfy two references; merge into the preceding section.]": the writer, told to use
#: a keyword N times, wrote itself instructions instead of copy. Too long for
#: _PLACEHOLDER_RE's 30 characters, and in mixed case for the report's "[PLACEHOLDER".
_BRACKET_NOTE_RE = re.compile(r"\[[^\]\n]{1,300}\](?!\()")


def bracket_notes(text: str) -> list[str]:
    """Square-bracketed notes still in the copy, links excluded. Published web prose has
    no bracketed asides; every one found was a gap or a note to self."""
    return list(dict.fromkeys(m.group(0) for m in _BRACKET_NOTE_RE.finditer(text or "")))[:6]


def placeholders_left(text: str) -> list[str]:
    """Gaps still in the copy where a fact belonged.

    invented_in_rewrite catches these too, but only as a DIFFERENCE - it exists to reject
    a rewrite that introduced one. A placeholder written into the first draft was never
    compared against anything, so it shipped: a tweet went out reading "just $X each time
    an AI agent is called".
    """
    out: list[str] = []
    seen: set[str] = set()
    for m in _PLACEHOLDER_RE.finditer(text or ""):
        raw = m.group(0).strip()
        if raw.lower() in seen:
            continue
        seen.add(raw.lower())
        out.append(raw)
    return out[:4]


def invented_in_rewrite(before: str, after: str, sources: str) -> list[str]:
    """What the rewrite made up that the original did not claim.

    The refine loop asks a critic what is missing and then asks a writer to add it. That
    is sound only while the missing thing EXISTS. Measured on a live run for a pre-launch
    company with no customers, the critic's fix was "Add a concrete outcome, e.g., a client
    who cut campaign setup time by 50%" - and the writer obliged: "Agentra's AI
    Department-as-a-Service cut recruitment time by [] weeks for a fast-growing startup".
    An invented customer, and a blank where the number should have been. It scored 10/10,
    because the scorer asks whether the copy is specific, not whether it is true.

    So the writer's "do not invent" instruction is not enough on its own, and neither is
    the critic: the loop needs an acceptance test that does not care what either of them
    intended. Checked as a DIFFERENCE - copy that already said something keeps saying it;
    only what the rewrite introduced is judged - so this rejects new lies without
    demanding the original be perfect.

    Fails closed: a rewrite that trips this is discarded and the loop stops, leaving the
    honest weaker version. Weak copy is a bad post; invented proof is a false claim about
    the company, and those are not the same size of mistake.
    """
    new = (after or "").strip()
    old = (before or "").strip()
    if not new:
        return []
    out: list[str] = []

    for m in _PLACEHOLDER_RE.finditer(new):
        if m.group(0) not in old:
            out.append(f"placeholder left where a fact belonged: {m.group(0).strip()!r}")
            break

    src_low = (sources or "").lower()
    for m in _ANON_CUSTOMER_RE.finditer(new):
        phrase = m.group(0)
        if phrase.lower() in old.lower() or phrase.lower() in src_low:
            continue
        if _TOLD_RESULT_RE.search(_sentence_around(new, m.start(), m.end())):
            out.append(f"invented customer result for {phrase!r}")
            break

    out.extend(f for f in fabricated_proof(new, sources) if f not in fabricated_proof(old, sources))
    return out


def fabricated_proof(text: str, sources: str) -> list[str]:
    """Fabricated testimonials, named customers and certifications in `text` that appear
    nowhere in `sources`. Returned as human-readable flags for the removal editor."""
    if not text:
        return []
    src_low = (sources or "").lower()
    out: list[str] = []
    seen: set[str] = set()

    def add(flag: str):
        if flag not in seen:
            seen.add(flag)
            out.append(flag)

    # 1. Certifications the copy claims but the sources never mention.
    tl = text.lower()
    for cert in _CERTIFICATIONS:
        if cert in tl and cert not in src_low:
            add(f"certification: {cert.upper()} (claimed but not in your records)")

    # 2. Quotes attributed to a named person/company not in the sources.
    for m in _ATTRIB_RE.finditer(text):
        name = m.group(1).strip()
        if name.lower() not in src_low:
            add(f"fabricated testimonial attributed to \"{name}\"")

    # 3. Named-customer-with-result lines (no quote needed): the entity is a proper noun,
    #    an outcome verb follows within the same claim, and it is absent from the sources.
    for m in _NAMED_CUSTOMER_RE.finditer(text):
        entity = m.group(1).strip()
        if entity.lower() in src_low or len(entity) < 4:
            continue
        tail = text[m.end():m.end() + 240]
        if _RESULT_VERB_RE.search(tail):
            add(f"fabricated customer result for \"{entity}\"")

    # 4. Quantified scale/adoption claims whose number is nowhere in the sources.
    src_nums = _source_numbers(sources)
    for m in _SCALE_CLAIM_RE.finditer(text):
        nums = _NUM_TOKEN_RE.findall(m.group(1).replace(",", ""))
        if nums and not all(n in src_nums for n in nums):
            add(f"unsourced scale claim: \"{m.group(0).strip()}\"")

    # 5. Unquantified social-proof/endorsement claims - only legitimate when the company says
    #    it itself. A site reading "Trusted by 500+ teams" had every post that repeated it
    #    thrown away as invented; a number added to it is still caught by 4.
    for m in _SOCIAL_PROOF_RE.finditer(text):
        if m.group(0).strip().lower() not in src_low:
            add(f"unbacked social-proof claim: \"{m.group(0).strip()}\"")
    return out


# ── Offers that have ended ───────────────────────────────────────────────────────
# The facts a post is written from were read off the site on some earlier day. A post written
# on 16 November offered "an extra 15% off when you check out before 5 October" because the
# site's banner said so when it was read; the brief's own rule against ended offers was in the
# prompt and lost. A date a reader can check is checked here instead.
_MONTHS = {m: i for i, names in enumerate((
    ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
    ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
    ("oct", "october"), ("nov", "november"), ("dec", "december")), 1) for m in names}
_MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
# Only a date given as the end of something: "before 5 October", "until Oct 5", "ends 5th October".
_DEADLINE_RE = re.compile(
    r"\b(?:before|until|till|through|by|ends?|ending|expires?|valid\s+(?:until|till|through)|last\s+day)\s+"
    r"(?:(?:the|on)\s+)?(?:(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + r"|" + _MONTH
    + r"\s+(\d{1,2})(?:st|nd|rd|th)?)(?:,?\s+(\d{4}))?", re.I)


def ended_offers(text: str, today=None) -> list[str]:
    """The deadline phrases in `text` whose date has passed, as written. A date without a year is
    taken as this year's, unless that is more than four months gone - then it is next year's,
    as "until 5 January" means in November."""
    from datetime import date
    today = today or date.today()
    out = []
    for m in _DEADLINE_RE.finditer(text or ""):
        day, month = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        key = month.lower().rstrip(".")
        try:
            when = date(int(m.group(5)) if m.group(5) else today.year,
                        _MONTHS.get(key) or _MONTHS[key[:3]], int(day))
        except (KeyError, ValueError):
            continue
        if not m.group(5) and (today - when).days > 120:
            continue
        if when < today:
            out.append(m.group(0))
    return out
