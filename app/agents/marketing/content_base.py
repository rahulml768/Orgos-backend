"""Shared base for content-side marketing agents (SEO, Content Writer, Brand Voice).

Memory-aware LLM calls, auto-save, file publishing, and dynamic role briefs
(company + team memory status - not static-only prompts).
"""

from __future__ import annotations

import re

from app.agents.base import EmployeeAgent, MEM_SNIPPET_CHARS
from app.services.content.content_quality import ContentQuality
from app.core.logger import get_logger

log = get_logger(__name__)

# Web evidence handed to the writer. This was 720 characters - about two sentences -
# and the blog path passed none at all, so a 1,500-word article was generated from its
# own title. With nothing real to say, the model fills the space with structure: an
# opener, an objection, a summary, repeated per section. That scaffolding is what reads
# like a bot, and no prompt fixes it, because the prompt isn't the problem - the empty
# context is. Give it material and it has something to write instead of a template.
_WEB_CAP = 9000         # max chars of web evidence per tool call
_SNIPPET_CAP = 900      # max chars kept from a single search result
_MEM_CTX_CAP = 8        # max memory lines injected into LLM
_RESULT_SAMPLE = 3        # max items returned in tool JSON (full data is in files)

# Where copy invents things, and what to do about it. Attached to every grounded prompt.
#
# Measured on a real LinkedIn post Quinn wrote with the company fact sheet in context. The
# facts it HAD it used perfectly - which departments are live, that the unshipped ones are
# not charged for, that every action needs approval. Then it added "end-to-end encryption,
# role-based access, data never leaves your cloud environment", and "replace the cost of
# multiple hires with a predictable subscription".
#
# None of that is on the site. Security and pricing were simply ABSENT from the context,
# and absence is what a model fills. An "objection-busting" section is the worst case: the
# format demands an answer to every doubt, so a doubt with no recorded answer gets an
# invented one - stated as confidently as the true lines beside it.
#
# Four subjects are named because these are the ones that cost something real. A wrong
# adjective is embarrassing; a security claim is a lie told to a buyer, a price is a
# promise, a guarantee is a contract, and a customer result is a fabricated reference.
_CLAIM_RULE = (
    "GROUND EVERY CLAIM IN THE CONTEXT ABOVE. State only what the context supports. "
    "Where it is silent, WRITE NOTHING on that subject - do not reason from what is "
    "usually true of products like this, and never fill a gap because a section seems to "
    "need filling.\n"
    "These four are forbidden unless the context states them outright:\n"
    "- SECURITY and compliance: encryption, certifications, where data is stored, access "
    "controls. Say nothing rather than something plausible.\n"
    "- PRICING and billing: amounts, per-seat, per-department, subscriptions, discounts, "
    "what is charged for. \"Free while in early access\" is not a subscription model.\n"
    "- GUARANTEES: uptime, delivery times, results, refunds, SLAs.\n"
    "- CUSTOMER RESULTS: named customers, testimonials, percentages achieved.\n"
    "If an objection or a section cannot be answered from the context, drop it. Copy that "
    "says less and is true beats copy that answers everything and cannot be defended."
)

# Word-count enforcement. The brief's word_count was only ever a prompt hint - nothing
# measured the result, so a "1000-word" article shipped at 629 words and was still
# reported as ~1000. Count for real, expand what's short, and report the true number.
_WORDISH = re.compile(r"[A-Za-z0-9]")
_MD_LINE_PREFIX = re.compile(r"^\s{0,3}(#{1,6}\s+|[-*•]\s+|>\s+)", re.MULTILINE)
WORD_COUNT_TOLERANCE = 0.95   # within 5% of target counts as met
MAX_EXPAND_ROUNDS = 2


def count_words(text: str) -> int:
    """Words the way a person (or Word/Docs) counts them: whitespace-separated tokens
    containing at least one letter or digit, ignoring markdown heading/bullet markers."""
    if not text:
        return 0
    cleaned = _MD_LINE_PREFIX.sub("", text)
    return sum(1 for tok in cleaned.split() if _WORDISH.search(tok))


def parse_target_words(value) -> int | None:
    """'1200' / '~1000 words' / 1500 -> int. None when no number is present."""
    if value is None:
        return None
    m = re.search(r"\d{2,5}", str(value))
    return int(m.group()) if m else None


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
#: It matters because a buyer reads it as the pricing model. Zavorik's own answer today is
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


# ── Fabricated social proof gate ─────────────────────────────────────────────────
# The numbers gate above catches invented figures, but a model told not to invent facts
# still writes whole fake TESTIMONIALS (named customers, attributed quotes, results) and
# claims CERTIFICATIONS the company may not hold - and a prompt does not stop it (measured:
# "omit testimonials" in the brief, the draft kept four fabricated customers and only
# placeholdered their numbers). These are the most damaging fabrications: a fake customer
# quote is words put in a real-sounding company's mouth; a false ISO/SOC/GDPR claim is
# checkable and legally consequential. So they are gated deterministically, not by prompt.

# Well-known compliance / certification names. Claiming one absent from the sources = invented.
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
    r"(?:#\s?1|number\s+one|leading|best[\s-]in[\s-]class)\b)",
    re.IGNORECASE)


#: A gap left where a number belonged. `[]`, `[X]`, `[number]`, `___`, "by X weeks".
#: Markdown links are excluded - `[text](url)` is a link, not a blank.
_PLACEHOLDER_RE = re.compile(
    r"\[\s*\](?!\()|\[(?:[A-Za-z0-9 _%/.\-]{0,30})\](?!\()|_{3,}"
    r"|\bby\s+X+\s+(?:weeks?|days?|months?|hours?|%|percent)\b",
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


def invented_in_rewrite(before: str, after: str, sources: str) -> list[str]:
    """What the rewrite made up that the original did not claim.

    The refine loop asks a critic what is missing and then asks a writer to add it. That
    is sound only while the missing thing EXISTS. Measured on a live run for a pre-launch
    company with no customers, the critic's fix was "Add a concrete outcome, e.g., a client
    who cut campaign setup time by 50%" - and the writer obliged: "Zavorik's AI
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
        tail = new[m.end():m.end() + 240]
        if _RESULT_VERB_RE.search(tail) or _RESULT_VERB_RE.search(new[max(0, m.start() - 120):m.start()]):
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

    # 5. Unquantified social-proof/endorsement claims - only legitimate with a real
    #    testimonial in the sources, which (by 2 and 3 finding none) there is not.
    for m in _SOCIAL_PROOF_RE.finditer(text):
        add(f"unbacked social-proof claim: \"{m.group(0).strip()}\"")
    return out


# "write 1000 words", "a 1,200-word article", "~800 word page"
_TASK_WORDS_RE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d{2,5})\s*[-–—]?\s*word", re.IGNORECASE)


def words_from_task(task: str | None) -> int | None:
    """Pull the requested length out of the delegated task text.

    `word_count` is an OPTIONAL tool arg and the model routinely omits it - the user's
    "1000 words" arrives in the task string instead, the arg comes through as None, and
    the length silently degrades back into a suggestion (a 1000-word brief shipped at
    476). If the brief says a number, that number is the target whether or not the model
    bothered to fill the field.
    """
    if not task:
        return None
    m = _TASK_WORDS_RE.search(task)
    return int(m.group(1).replace(",", "")) if m else None


class ContentBaseAgent(EmployeeAgent):
    """Shared executor base for content-side marketing specialists."""

    ROLE: str = ""

    def __init__(self, company_id: str, node: dict, *, depth: int = 0):
        super().__init__(company_id, node, depth=depth)
        # Lazy, to keep the agents package out of an import cycle - see
        # ResearchAnalyst.__init__ for the whole story. Short version: this service
        # imports marketing.schemas, marketing/__init__ imports every agent, and every
        # agent imported this service, so whoever got there first decided whether it
        # worked. The proactive review got there first and lost, silently, every morning.
        from app.services.analytics.research_deliverable_service import (
            ResearchDeliverableService,
        )

        self._files = ResearchDeliverableService()
        self._quality = ContentQuality()
        self._artifacts: list[dict] = []
        self._mem_cache: dict[str, list] = {}
        # Everything we actually knew when writing - the fabrication gate's source of truth.
        self._last_sources: str = ""
        # Full prose deliverable to show the user IN CHAT (not just a summary).
        self._primary_deliverable: str = ""

    # ── Delegated work must go through a writing tool ──────────────────────────

    def _force_tool_on_delegate(self) -> bool:
        """Content deliverables MUST be produced by a write_* tool, never typed
        straight into the reply.

        The human-touch gate, the word-count enforcement and the file publishing all
        live INSIDE those tools (see `_humanize_publish`). The base class tells a
        delegated leaf specialist to "write the content directly; only call tools if
        you need a live fact" - for a content specialist that instruction skips every
        one of those, which is how un-humanised copy and a 762-word "1000-word" draft
        shipped while the gate sat there working perfectly and never being called.
        """
        return True

    def _delegated_task_suffix(self) -> str:
        # Directors still delegate rather than write - keep the base behaviour.
        if self._children:
            return super()._delegated_task_suffix()
        return (
            "\n\nThis is a delegated subtask - produce the full deliverable NOW by CALLING the "
            "right writing tool (write_blog_post, write_landing_page, write_social_posts, …). "
            "Do NOT write the content directly in your reply. Those tools run the human-touch "
            "gate, enforce the requested word count and publish the file; content typed straight "
            "into a reply skips all of it and is not a deliverable. If a length was requested, "
            "pass word_count - it is measured and enforced, not a hint."
        )

    # ── Dynamic role brief (not static) ───────────────────────────────────────

    def _specialty_brief(self) -> str:
        """Subclass hook - role-specific DO/DON'T rules."""
        return ""

    def _role_brief(self) -> str:
        return self._content_brief()

    def _content_brief(self) -> str:
        specialty = self._specialty_brief()
        status = self._live_status()
        return (
            f"{specialty}\n"
            f"STATUS: {status}\n"
            "MEMORY: recall before starting - build on past work, don't repeat. "
            "save_learning after every deliverable.\n"
            "NEVER INVENT FACTS ABOUT THE CLIENT OR THEIR CUSTOMERS. The test is whether you "
            "are ASSERTING SOMETHING HAPPENED that you cannot point to in the research, context "
            "or memory you were given - not whether you named it precisely. Stripping the "
            "specifics does not make an invented claim safe: an unnamed customer, an unquantified "
            "improvement and a vague timeframe are still a story about work that may never have "
            "been done, and it reads to the public as the client's own testimony. A page you "
            "cannot source is false advertising the CLIENT gets sued for, not you. So a client "
            "engagement, an outcome, a credential, a partnership or a track record either came "
            "from your material or does not go in - write the real benefit without the fake "
            "proof, or leave a clearly marked [PLACEHOLDER - needs a real example] for them to "
            "fill in. Sounding concrete is never worth manufacturing evidence.\n"
            "GET PROPER NOUNS EXACTLY RIGHT. A company, product or person's name is copied "
            "character-for-character from what you were given, never re-spelled from memory or "
            "from how it sounds. Copy that misspells the client's own name is unusable no matter "
            "how good the writing is, and it is the first thing they will notice.\n"
            "OUTPUT: produce the FULL finished deliverable as readable text the user can see in chat. "
            "Prose (blogs, landing pages, posts) → readable .md, never a spreadsheet. "
            "Structured data (calendars, email sequences, ad variants) → CSV/xlsx tables.\n"
            "NEVER PROMISE VISUALS YOU DID NOT PRODUCE. You write words; you cannot create "
            "images. Do not add an 'Image assets (to attach)' list, a 'suggested visuals' "
            "section, or describe a hero shot / screenshot / illustration as though it is "
            "part of the delivery - the user reads that as a file they are about to receive, "
            "and nothing was ever generated. If the piece needs a visual, say so in ONE plain "
            "line ('needs a hero image - the designer has not made one yet') and stop there. "
            "A described image is not an image."
        )

    def _live_status(self) -> str:
        """Lightweight, cached snapshot of memory + role-specific context."""
        parts: list[str] = []
        try:
            mine = self._cached_mem("agent", lambda: self._memory.get_agent_memory(
                self.company_id, self._agent_id, 3))
            dept = self._cached_mem("dept", lambda: self._memory.get_department_memory(
                self.company_id, self._dept_id, 2))
            if mine:
                parts.append(f"your past work: {len(mine)} entries")
            if dept:
                parts.append(f"team memory: {len(dept)} entries")
        except Exception:
            pass

        extra = self._role_status_extra()
        if extra:
            parts.append(extra)

        if self._artifacts:
            parts.append(f"files this run: {len(self._artifacts)}")

        return ", ".join(parts) if parts else "no prior memory - save learnings after first deliverable"

    def _role_status_extra(self) -> str:
        """Override for role-specific dynamic hints (brand voice on file, etc.)."""
        return ""

    def _cached_mem(self, key: str, fetcher) -> list:
        if key not in self._mem_cache:
            try:
                self._mem_cache[key] = fetcher() or []
            except Exception:
                self._mem_cache[key] = []
        return self._mem_cache[key]

    # ── Context-aware LLM (company + memory + evidence) ───────────────────────

    # A stand-in for a fact, not a fact. Bracketed slots, TBD, XXX and the word placeholder
    # are typographic conventions rather than domain vocabulary, so recognising them needs
    # no knowledge of what the value is meant to contain.
    _PLACEHOLDER_RE = re.compile(
        r"^\s*(?:[\[\{<(].*[\]\}>)]|tbd|tba|n/?a|xx+|\?+|"
        r"(?:the\s+)?(?:client|company|customer|brand)(?:'s)?\s*name)\s*$",
        re.I,
    )

    @classmethod
    def _is_placeholder(cls, value: str) -> bool:
        """True when a required argument was filled with a slot instead of a fact.

        A required-argument check only asks whether something was passed. Asked for a case
        study with no client on file, the model satisfied it with
        "[PLACEHOLDER - Trailer Manufacturer Name]" and the refusal path never ran - so
        instead of stopping to ask, it wrote three thousand words inventing that company's
        history, its dealer network, its USDA certifications and its 24-hour parts
        shipping. A placeholder is the model telling us it does not know; taking it as an
        answer is how "I need the facts" turns into a fabricated company profile.
        """
        v = " ".join((value or "").split())
        if not v:
            return True
        if cls._PLACEHOLDER_RE.match(v):
            return True
        return "placeholder" in v.lower()

    # Commercial specifics: the parts of a page a founder has to honour once it is live.
    # Money, quantities that read as plan limits, and countable social proof.
    _CLAIM_PATTERNS = (
        re.compile(r"[₹$€£]\s?\d[\d,]*(?:\.\d+)?(?:\s?/\s?\w+)?"),
        re.compile(r"\b\d[\d,]*(?:\.\d+)?\s?(?:USD|INR|EUR|GBP)\b", re.I),
        re.compile(r"\b\d[\d,]*\s?(?:GB|TB|MB|seats?|users?|projects?|licen[cs]es?)\b", re.I),
        re.compile(r"\b\d[\d,]*[-\s]?(?:day|month|year|week)s?\b", re.I),
        re.compile(r"\b(?:thousands|hundreds|millions|dozens)\s+of\s+\w+", re.I),
        re.compile(r"\b\d[\d,]*(?:\.\d+)?\s?%", re.I),
        re.compile(r"\b24\s?/\s?7\b"),
    )

    @classmethod
    def unconfirmed_claims(cls, copy: str, *sources: str) -> list[str]:
        """Commercial specifics in generated copy that no source we read actually states.

        Asked to rewrite an existing pricing page, the page was fetched and its own words
        were in hand - "the Starter plan is free forever, no credit card" - and the draft
        that came back priced Starter at $19/mo with 5 GB of storage, 24/7 support and
        "thousands of teams". A founder is one click from publishing prices their product
        does not charge, and the prompt forbidding this had already been written twice.

        Instruction cannot be the only guard here, because the failure IS the model
        overriding it. What we can check is arithmetic: every commercial specific in the
        output either appears in something we read, or it is ours. The ones that are ours
        are returned so they can be labelled as proposals rather than published as fact.
        """
        haystack = " ".join(s or "" for s in sources)

        def _norm(t: str) -> str:
            return re.sub(r"[\s,]", "", (t or "").lower())

        hay = _norm(haystack)
        found, seen = [], set()
        for pat in cls._CLAIM_PATTERNS:
            for m in pat.finditer(copy or ""):
                token = m.group(0).strip()
                key = _norm(token)
                if not key or key in seen:
                    continue
                seen.add(key)
                if key not in hay:
                    found.append(token)
        return found

    def critique(self, copy: str, *, sources: str = "", channel: str = "") -> dict:
        """Is what I just wrote worth reading? Available to every agent that inherits this.

        Deliberately here rather than in ContentWriter. Fifteen agents inherit this base -
        eleven marketing, four sales - and every one of them can produce a post, an email or
        a page. A critic living in one of them would grade a fraction of what goes out, and
        the fraction it missed is the fraction nobody was watching.

        This is the IMPROVEMENT call: cheap to act on here, because the agent still has its
        research in context and can add the missing fact in the same turn. The publish gate
        in MarketingTick calls the same critic as ENFORCEMENT, for anything that reaches
        publication by another route - including copy a person pasted in.

        Returns the critique as a plain dict so it can go straight into a tool result and be
        read by the model that has to act on it. Never raises: a critic that cannot run must
        not cost the deliverable it was judging.
        """
        try:
            from app.services.content.content_critic import ContentCritic

            # The company's own name is what the substitution test needs: swap it for a
            # competitor's and see whether the post is still true.
            return ContentCritic().review(
                copy,
                sources=sources or self._company_profile_line() or "",
                company_name=self._company_name(),
                channel=channel,
            ).as_dict()
        except Exception as e:
            log.warning(f"content critique skipped: {e}")
            return {"score": None, "scorable": False, "publishable": False,
                    "findings": ["critic unavailable"], "fix": ""}

    #: Rewrites allowed per piece. Bounded for the usual reason - each round is a search plus
    #: a write plus a judgement - but mostly because an unbounded loop against a scorer is a
    #: machine for finding the scorer's blind spots, which is the failure content_quality
    #: already recorded ("it grades exactly what `humanize` is prompted to move").
    REFINE_ROUNDS = 2

    def refine(self, copy: str, *, sources: str = "", channel: str = "",
               topic: str = "", rounds: int | None = None) -> dict:
        """Critique it, go and LEARN the missing thing, rewrite, judge again.

        The loop goes through RESEARCH, and that is the whole design. "Score it, rewrite,
        score again" cannot work here: a piece scores badly because there was nothing to say,
        and asking the same model to say the same nothing more beautifully produces the same
        score - or worse, a higher one for the same emptiness, because craft is the part a
        rewriter genuinely can move. So each round takes the critic's `fix` - which is written
        to name the missing INFORMATION, not a style change - and goes looking for it before
        writing anything.

        Three guards, and the middle one matters most:

          * bounded rounds (REFINE_ROUNDS)
          * STOP IF THE SCORE DID NOT IMPROVE. A rewrite that does not raise the score added
            no information, and every further round is then pure gradient ascent on whatever
            the critic cannot see. This is the guard that separates this from the loop that
            broke ai_likeness.
          * no evidence, no rewrite. If the search comes back empty there is nothing to add,
            and rewriting anyway is exactly the laundering this exists to prevent.

        Returns the BEST version seen, not the last - a rewrite can be worse, and shipping the
        last one because it was last would be superstition. The trail is included so an
        approval can say why it is being asked.
        """
        best = (copy or "").strip()
        verdict = self.critique(best, sources=sources, channel=channel)
        trail = [{"round": 0, "score": verdict.get("score"),
                  "findings": verdict.get("findings"), "fix": verdict.get("fix")}]
        if verdict.get("publishable") or not verdict.get("scorable"):
            # Nothing to do, or nothing written yet - a brief is not a bad post and must not
            # be sent round a rewrite loop that will only make the brief prettier.
            return {"copy": best, "critique": verdict, "rounds": trail, "improved": False}

        best_score = verdict.get("score") or 0.0
        for n in range(1, (rounds or self.REFINE_ROUNDS) + 1):
            gap = str(verdict.get("fix") or "").strip()
            if not gap:
                trail.append({"round": n, "stopped": "critic named no specific gap"})
                break

            evidence = self._evidence_for(gap, topic=topic)
            if not evidence:
                trail.append({"round": n, "stopped": "no evidence found for the gap",
                              "gap": gap})
                break

            rewritten = self._rewrite_with(best, gap=gap, evidence=evidence, channel=channel)
            if not rewritten:
                trail.append({"round": n, "stopped": "rewrite returned nothing"})
                break

            invented = invented_in_rewrite(best, rewritten, (sources + "\n" + evidence))
            if invented:
                trail.append({"round": n, "stopped": "rewrite invented proof we do not have",
                              "invented": invented, "gap": gap})
                break

            fresh = self.critique(rewritten, sources=(sources + "\n" + evidence).strip(),
                                  channel=channel)
            score = fresh.get("score") or 0.0
            trail.append({"round": n, "score": score, "gap": gap,
                          "findings": fresh.get("findings"), "fix": fresh.get("fix")})

            if score > best_score:
                best, best_score, verdict = rewritten, score, fresh
            if score <= (trail[n - 1].get("score") or 0.0):
                trail[-1]["stopped"] = ("score did not improve - the rewrite added no "
                                        "information, so further rounds would only be "
                                        "chasing the scorer")
                break
            if fresh.get("publishable"):
                break

        return {"copy": best, "critique": verdict, "rounds": trail,
                "improved": best_score > (trail[0].get("score") or 0.0)}

    def improve_before_showing(self, copy: str, *, channel: str = "",
                               topic: str = "", rounds: int = 1) -> str:
        """Put copy through the critic on its way to the founder.

        `refine` was written, tested and then never called from anywhere in the product.
        The critic it wraps DOES run - but only at the unattended publish gate in
        MarketingTick, which decides whether a queued post may go out by itself. Copy
        handed to the founder in chat passed no judgement at all, so the one path a person
        actually reads was the one nothing was watching. That is how a post the founder
        called unreadable reached them with nothing having flagged it.

        One round by default, not the usual two: a platform adaptation runs this per post,
        and the second round earns much less than the first (the loop stops itself as soon
        as a rewrite fails to raise the score). Returns the best version seen - never worse
        than what came in, and never raises: a critic that cannot run must not cost the
        deliverable it was judging.
        """
        text = (copy or "").strip()
        if not text:
            return copy
        try:
            out = self.refine(text, channel=channel, topic=topic, rounds=rounds)
        except Exception as e:
            log.warning(f"improve_before_showing skipped: {e}")
            return copy
        better = (out.get("copy") or "").strip()
        if better and better != text:
            log.info(f"content improved before showing ({channel or 'copy'}): "
                     f"{out.get('rounds')}")
        return better or copy

    def _evidence_for(self, gap: str, *, topic: str = "") -> str:
        """Go and find the thing the critic said was missing.

        Our own material first: the gap is usually something the company already knows and
        the writer simply was not given - a number from a past deliverable, what actually
        happened in an incident. The web is the fallback, not the default, because a fact
        about us is not on the web and a fact from the web is not about us.
        """
        parts: list[str] = []
        try:
            recalled = self._extra_llm_context(f"{gap} {topic}".strip())
            if recalled:
                parts.append(recalled)
        except Exception as e:
            log.debug(f"refine recall skipped: {e}")
        if not parts:
            try:
                found = self._search_web(f"{topic} {gap}".strip(), max_results=3)
                if found:
                    parts.append(found)
            except Exception as e:
                log.debug(f"refine search skipped: {e}")
        return "\n".join(parts).strip()

    def _rewrite_with(self, copy: str, *, gap: str, evidence: str, channel: str) -> str:
        """Rewrite to ADD the missing information - explicitly not to polish.

        Said out loud in the instruction because the model's reflex on "improve this" is to
        adjust rhythm and swap adjectives, which is the one change guaranteed not to help and
        the one the critic is built to ignore.
        """
        try:
            data = self._llm_json_ctx(
                "Rewrite this post so it carries the missing information named below.\n\n"
                f"WHAT IS MISSING: {gap}\n\n"
                f"WHAT WE NOW KNOW (use only what is here - inventing a fact is worse than "
                f"leaving the gap):\n{evidence[:4000]}\n\n"
                f"THE POST:\n{copy[:4000]}\n\n"
                "RULES:\n"
                "- ADD the information. Do NOT merely rephrase: rhythm, adjectives and a "
                "punchier opening are not what is missing here and will not help.\n"
                "- Keep what already worked. This is an edit, not a fresh draft.\n"
                "- Every specific you add must be traceable to WHAT WE NOW KNOW. If it is "
                "not in there, you do not know it.\n"
                f"- Same channel and length as the original ({channel or 'social'}).\n"
                "Return JSON: {\"copy\": str, \"added\": str (one line: what information you "
                "added and where it came from)}",
                max_tokens=1400,
            )
            return str((data or {}).get("copy") or "").strip()
        except Exception as e:
            log.warning(f"refine rewrite failed: {e}")
            return ""

    def _founder_supplied(self, value: str) -> bool:
        """Did the founder actually say this, or did we fill it in for them?

        Tool arguments arrive the same way whether a person typed them or the model chose
        them, and treating both as instructions is how a request becomes a different
        request. "Optimize the homepage" produced the keyword "data analytics platform" from
        the brand name; "write a landing page for nucleoanalytics.com" produced the offer
        "free 30-day trial" and the audience "BI pros" the same way, and a digital marketing
        agency got a dashboard-product page. What the founder wrote is a decision to build
        on; what we chose is an assumption to check against the evidence first.
        """
        v = " ".join((value or "").lower().split())
        if not v:
            return False
        task = " ".join(str(getattr(self, "_task", "") or "").lower().split())
        return v in task

    def _is_foreign_site(self, url: str) -> bool:
        """True when `url` is a live site that is not ours.

        The task text is not the only place a foreign target appears. A tool can be handed
        the URL in its arguments while the sentence names only a brand - "content brief for
        'nucleo analytics'" - and then the task-only check found nothing, our own
        positioning was injected, and the brief for a client's homepage came back pitching
        an "AI Workforce Platform: The Zavorik Advantage". Whoever knows the target says so.
        """
        try:
            from app.services.content.landing_page_target import hosts_match

            if not (url or "").strip():
                return False
            own = (self._company_website() or "").strip()
            return True if not own else not hosts_match(url, own)
        except Exception:
            return False

    def _task_targets_foreign_site(self) -> bool:
        """True when the job names a website that is not our stored company site.

        Principle: brand strategy belongs to the brand the page is FOR. If the founder
        pointed at another live site, our account profile / DaaS positioning is the wrong
        source of truth and must not contaminate the deliverable.
        """
        try:
            from app.services.content.landing_page_target import extract_url_from_text

            task_url = extract_url_from_text(getattr(self, "_task", "") or "")
            return self._is_foreign_site(task_url) if task_url else False
        except Exception:
            return False

    def _research_handoff_from_task(self) -> str:
        """Morgan's findings (or any 'Input from research_analyst' block) from the
        delegated task. Content tools that ignore _task silently drop the research
        handoff — pull it here so every _llm_json_ctx call can ground in it."""
        task = (getattr(self, "_task", None) or "").strip()
        if not task:
            return ""
        low = task.lower()
        marker = "input from research_analyst"
        idx = low.find(marker)
        if idx < 0 and "headline points" not in low:
            return ""
        chunk = task[idx:] if idx >= 0 else task
        return (
            "RESEARCH HANDOFF (ground claims here only — do not invent metrics, "
            "multipliers, or case studies absent from this block):\n"
            + chunk[:3500]
        )

    def _llm_json_ctx(self, instruction: str, evidence: str = "",  # noqa: C901
                      *, max_tokens: int = 2400, recall_query: str = "",
                      include_company_context: bool = True,
                      critique_copy: bool = True) -> dict:
        """Call the writing model with grounded context.

        `include_company_context=False` is for work explicitly commissioned for a
        different website/brand. In that case, injecting our account profile, brand
        strategy, or company memory would contaminate the deliverable with the wrong
        company. The caller must provide the target site's evidence instead.

        When the task itself names a foreign website, company context is skipped by
        default even if the caller forgot — otherwise capture-form / CTA tools silently
        re-inject our strategy while the landing page was meant for someone else.
        """
        if include_company_context and self._task_targets_foreign_site():
            include_company_context = False

        # Research from Morgan (or a prior hop that still carries it) must reach every
        # content tool, not only the ones that remembered to pass evidence=.
        handoff = self._research_handoff_from_task()
        if handoff:
            evidence = f"{evidence}\n\n{handoff}".strip() if evidence else handoff

        ctx_parts: list[str] = []
        query = recall_query or instruction[:80]

        # Who we are, always first - so the model builds for THIS company, not a
        # generic one, even when memory is thin. See _company_profile_line.
        if include_company_context:
            profile = self._company_profile_line()
            if profile:
                ctx_parts.append(profile)

            # Who it goes out AS, beside who the company IS. Without this the model has
            # the company name and nothing about the person, which is how a sendable
            # email ends up signed "[Your Name] - [Your Title]".
            sender = self._sender_identity()
            if sender:
                ctx_parts.append(sender)

            try:
                company = self._memory.search(self.company_id, query, limit=2)
                for r in (company or []):
                    c = (r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                    if c:
                        ctx_parts.append(f"[company] {c}")
            except Exception:
                pass

        if recall_query and include_company_context:
            try:
                mem_rows = self._memory.search(self.company_id, recall_query, limit=3)
                dept = self._memory.get_department_memory(self.company_id, self._dept_id, 2)
                mine = self._memory.get_agent_memory(self.company_id, self._agent_id, 2)
                for bucket in (mem_rows, dept, mine):
                    for r in (bucket or []):
                        c = (r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                        if c and c not in {p[10:] for p in ctx_parts if p.startswith("[company]")}:
                            ctx_parts.append(f"- {c}")
            except Exception:
                pass

        if include_company_context:
            extra_ctx = self._extra_llm_context(recall_query)
            if extra_ctx:
                ctx_parts.insert(0, extra_ctx)

        context_block = ""
        if ctx_parts:
            context_block = ("CONTEXT:\n" + "\n".join(ctx_parts[:_MEM_CTX_CAP])
                             + "\n\n" + _CLAIM_RULE + "\n\n")

        trimmed_evidence = evidence[:_WEB_CAP] if evidence else ""
        enriched = context_block + trimmed_evidence if trimmed_evidence else context_block
        # Remember what we actually knew going in - the fabrication gate checks the
        # finished copy's hard numbers against exactly this and nothing else.
        self._last_sources = "\n".join(
            p for p in (enriched.strip(), instruction, self._task or "") if p
        )
        data = self.llm_json(instruction, enriched.strip(), max_tokens=max_tokens)
        if critique_copy and include_company_context:
            data = self._improve_copy_fields(
                data, topic=(recall_query or instruction)[:80])
        return data

    #: Keys whose value is prose a person will READ. Taken from what the tools actually
    #: ask the model for, not guessed: `summary`, `status`, `platform`, `owner` and the
    #: rest are labels and internal fields, and putting a label through a writing critic
    #: would be nonsense. `reply` is Quinn's community_reply draft — same gate as a post.
    _COPY_KEYS = frozenset({"copy", "body", "content", "headline", "subject",
                            "caption", "post", "subhead", "script", "reply"})
    #: Below this it is a label, a fragment or an empty field, not a piece of writing.
    _COPY_MIN_CHARS = 25
    #: Bounded per call. A queue of twelve posts must not become twelve critic loops
    #: on one tool call; the first few are what the founder reads first anyway.
    _COPY_MAX_FIELDS = 4

    def _improve_copy_fields(self, data, *, topic: str = "", _budget: list | None = None):
        """Run the critic over the prose in a tool's result, wherever it sits.

        Wired HERE, at the one call every content tool already goes through, rather than
        at each tool. Fifteen agents inherit this base and there are over a hundred of
        those call sites; three of them were wired by hand first, which is precisely the
        mistake `critique`'s own docstring warns about - "a critic living in one of them
        would grade a fraction of what goes out, and the fraction it missed is the
        fraction nobody was watching."

        Walks the structure because copy is nested differently everywhere: posts[].copy,
        emails[].body, a bare headline. The key names decide what is prose; a length floor
        keeps labels out; a per-call budget keeps a twelve-slot queue from becoming twelve
        critic loops.

        Skipped for work commissioned for someone else's brand (include_company_context
        False) - the critic judges copy against WHO WE ARE, and that is the wrong yardstick
        for a page being written for another company.
        """
        budget = _budget if _budget is not None else [self._COPY_MAX_FIELDS]
        if budget[0] <= 0:
            return data
        if isinstance(data, list):
            return [self._improve_copy_fields(v, topic=topic, _budget=budget) for v in data]
        if not isinstance(data, dict):
            return data

        channel = str(data.get("platform") or data.get("channel") or "").strip()
        out = {}
        for k, v in data.items():
            if isinstance(v, (dict, list)):
                out[k] = self._improve_copy_fields(v, topic=topic, _budget=budget)
            elif (isinstance(v, str) and k in self._COPY_KEYS
                    and len(v.strip()) >= self._COPY_MIN_CHARS and budget[0] > 0):
                budget[0] -= 1
                out[k] = self.improve_before_showing(v, channel=channel, topic=topic)
            else:
                out[k] = v
        return out

    def _extra_llm_context(self, recall_query: str) -> str:
        """Subclass hook - e.g. Blake injects brand voice snippets."""
        return ""

    #: What each platform accepts. Here rather than on one agent: it is a property of
    #: where the post is going, and both Blake and Quinn write social copy.
    POST_LIMITS = {"twitter": 280, "x": 280, "linkedin": 3000,
                   "instagram": 2200, "facebook": 5000, "tiktok": 2200}

    #: Markdown emphasis, which no social platform renders and every one shows literally.
    _MD_EMPH = re.compile(r"\*{1,3}(.+?)\*{1,3}", re.S)
    _MD_HEAD = re.compile(r"^\s{0,3}#{1,6}\s+", re.M)

    @classmethod
    def plain_social(cls, text: str) -> str:
        """Strip what a feed will print as punctuation rather than render."""
        out = cls._MD_EMPH.sub(r"\1", str(text or ""))
        out = cls._MD_HEAD.sub("", out)
        return out.replace("`", "").strip()

    @classmethod
    def enforce_post_limits(cls, posts: list) -> list[dict]:
        """Clean each post, record its REAL length, and return the ones still too long.

        Counted as it will be published - caption plus hashtags - because that is the
        string the platform measures. A model asked for its own character count reports
        what it believed: one came back claiming 272 for copy that was 337.
        """
        over: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            plat = str(p.get("platform") or "").strip().lower()
            p["copy"] = copy = cls.plain_social(p.get("copy"))
            p["hashtags"] = tags = cls.plain_social(p.get("hashtags"))
            joined = copy if (not tags or tags.lower() in copy.lower()) else f"{copy}\n\n{tags}"
            p["char_count"] = str(len(joined))
            cap = cls.POST_LIMITS.get(plat)
            if cap and len(joined) > cap:
                p["over_limit_by"] = len(joined) - cap
                over.append({"platform": p.get("platform"), "limit": cap,
                             "actual": len(joined), "over_by": len(joined) - cap})
        return over

    def _brand_voice_snippet(self, *, limit: int = 1) -> str:
        """Compact brand-voice line for ops agents (Elliot, Quinn) adapting copy."""
        try:
            from app.agents.marketing.brand_voice_specialist import (
                BRAND_VOICE_MEMORY_TYPE,
            )
            rows = self._memory.search_by_type(
                self.company_id, "brand voice guidelines tone",
                BRAND_VOICE_MEMORY_TYPE, limit=limit)
            # Whole, like everywhere else the guide is read. Elliot and Quinn are
            # being told to honour it; 160 characters is one line of one dimension.
            from app.agents.marketing.brand_voice_specialist import (
                VOICE_GUIDE_CHARS,
            )
            lines = [(r.get("content") or "").strip()[:VOICE_GUIDE_CHARS]
                     for r in (rows or []) if (r.get("content") or "").strip()]
            if lines:
                return "BRAND VOICE (honour):\n" + "\n".join(f"- {c}" for c in lines)
        except Exception:
            pass
        return ""

    @staticmethod
    def _file_instruction(what: str) -> str:
        return f"Present the {what}. Name the exported CSV/xlsx file(s)."

    # ── Memory persistence ──────────────────────────────────────────────────────

    def _auto_save(self, summary: str) -> None:
        if not summary or len(summary) < 20:
            return
        try:
            self._memory.save(
                company_id=self.company_id,
                memory_type="agent_learning",
                title=f"{self.ROLE} learning",
                content=summary[:320],
                source=f"agent:{self.ROLE}",
                department_id=self._dept_id,
                agent_id=self._agent_id,
            )
            self._mem_cache.clear()
        except Exception as e:
            log.warning(f"auto_save failed: {e}")

    # ── File publishing ─────────────────────────────────────────────────────────

    def _keep(self, manifest: dict) -> dict:
        """Record a published manifest, superseding any earlier one with the same title.

        Every publish mints a fresh report_id but the filename is a slug of the title,
        so an agent that exports the same thing twice in a run (a retry, or once per
        platform) produced N identical-looking files the user then had to choose
        between. The later export is the corrected one, so it replaces the earlier
        rather than sitting beside it.
        """
        title = (manifest.get("title") or "").strip().lower()
        if title:
            for i, existing in enumerate(self._artifacts):
                if (existing.get("title") or "").strip().lower() == title:
                    self._artifacts[i] = manifest
                    return manifest
        self._artifacts.append(manifest)
        return manifest

    def _publish_table(self, title: str, headers: list[str], rows: list[list]) -> dict | None:
        if not rows:
            return None
        return self._keep(self._files.write_table(
            self.company_id,
            agent_role=self.node.get("role") or "",
            department_id=self._dept_id,
            title=title,
            headers=headers,
            rows=rows,
        ))

    # ── Human-touch quality gate ────────────────────────────────────────────────

    # destination -> the voice the quality gate humanises toward
    _DEST_TYPE = {
        "blog": "blog", "blog_post": "blog",
        "website": "website", "website_post": "website", "landing": "website",
        "third_party": "third_party", "guest": "third_party", "guest_post": "third_party",
    }

    # Cross-agent handoff, GENERAL - not one field. When any agent works out a brief for a
    # specific asset (the SEO specialist's length + keywords + subtopics + gaps for a page,
    # a designer's colours for a campaign, a brand note), it is saved against that asset.
    # Whoever works on the asset next pulls the WHOLE brief and writes to all of it. So it
    # is never "share the word count", it is "share what you know about this page" - a new
    # dimension of guidance needs no new field, and length is only special because it also
    # needs hard enforcement, which the parse below is for.
    _GUIDANCE_TYPE = "asset_guidance"
    _TGT_WORDS_RE = re.compile(
        r"(\d[\d,]{1,6})\s*(?:[-–—]|to)\s*(\d[\d,]{1,6})\s*words?|(\d[\d,]{1,6})\s*words?",
        re.IGNORECASE)

    def _save_asset_guidance(self, asset: str, guidance: str) -> None:
        """Save this agent's brief for an asset (a page URL, a campaign, a doc), so the
        next agent to touch it writes to it. Plain text a human reads and a peer recalls."""
        if not asset or not (guidance or "").strip():
            return
        try:
            self._memory.save(
                company_id=self.company_id, memory_type=self._GUIDANCE_TYPE,
                title="Asset guidance",
                content=f"Guidance for {asset} (from {self.node.get('role')}): "
                        f"{guidance.strip()[:650]}",
                source=f"agent:{self.node.get('role')}", department_id=self._dept_id)
            log.info(f"asset guidance saved for {asset}")
        except Exception as e:
            log.debug(f"guidance save skipped: {e}")

    def _recall_asset_guidance(self, hint: str) -> dict | None:
        """Any brief a teammate left for an asset like this: the FULL text (injected into
        the work so every dimension of it lands), plus a parsed word target when present
        (length is enforced deterministically; the rest informs the craft)."""
        if not hint:
            return None
        try:
            rows = self._memory.search_by_type(
                self.company_id, hint, self._GUIDANCE_TYPE, limit=3)
        except Exception:
            return None
        if not rows:
            return None
        text = "\n".join((r.get("content") or "").strip()[:400]
                         for r in rows[:2] if r.get("content"))
        target = None
        m = self._TGT_WORDS_RE.search(text)
        if m:
            target = int((m.group(2) or m.group(3) or m.group(1)).replace(",", ""))
        return {"text": text, "word_target": target}

    def _guidance_block(self, hint: str) -> str:
        """The teammate brief for this asset, formatted to drop into a writing prompt so
        the LLM writes to ALL of it (keywords, subtopics, tone) - not only the length."""
        g = self._recall_asset_guidance(hint)
        if not g or not g.get("text"):
            return ""
        return ("\n\nA TEAMMATE ALREADY BRIEFED THIS ASSET - follow their guidance, it is why "
                "this piece will be right rather than generic:\n" + g["text"])

    # ── Company brand profile (the strategist's one decision, read by every writer) ──
    # The company strategy (brand profile) helpers - _recall_brand_profile,
    # _save_brand_profile, _brand_profile_block and _BRAND_PROFILE_TYPE - now live on the
    # base EmployeeAgent, so EVERY agent (ads managers, director, any department) can apply
    # the same company positioning, not only the marketing content writers. Inherited here.

    def _target_words(self, arg_value=None) -> int | None:
        """The length to enforce: the tool arg if the model passed one, else whatever the
        delegated task asked for. When the founder gave no number, defer to any target a
        teammate already set for this asset - that is how the SEO brief's length reaches
        the writer (the rest of the brief flows through _guidance_block)."""
        explicit = parse_target_words(arg_value) or words_from_task(self._task)
        if explicit:
            return explicit
        g = self._recall_asset_guidance(self._task or "")
        if g and g.get("word_target"):
            log.info(f"Agent[{self.node.get('role')}] using teammate word target "
                     f"{g['word_target']} - no length given by the user")
            return g["word_target"]
        return None

    def _expand_to_word_count(self, text: str, target: int) -> tuple[str, int]:
        """Grow a short draft until it genuinely reaches `target` words.

        Returns (text, rounds_used). Stops early if a round makes no progress -
        better to report an honest short count than loop burning tokens.
        """
        floor = int(target * WORD_COUNT_TOLERANCE)
        current, rounds = text, 0
        n = count_words(current)
        while n < floor and rounds < MAX_EXPAND_ROUNDS:
            try:
                from app.agents.base import llm
                resp = llm(
                    [{"role": "system", "content":
                        "You are a senior human writer expanding your own draft to a required "
                        "length. Add REAL substance drawn from what the draft already knows. "
                        "NEVER pad with filler, restatement, or throat-clearing.\n"
                        "DO NOT APPLY A FORMULA TO EVERY SECTION. Listing techniques to a model "
                        "produces a checklist run identically on each one - thirteen sections all "
                        "reading 'A common objection is…', 'The reason for X is that…', 'X is not "
                        "good for Y'. That uniformity is a louder bot tell than the thinness you "
                        "were sent to fix, and it forces sentences that aren't English. Deepen "
                        "each section in whatever way that section actually needs, and leave the "
                        "ones that are already saying enough alone.\n"
                        "CRITICAL: do NOT invent facts to fill space. No new numbers, prices, "
                        "percentages, client names, case studies, dates or credentials - inventing "
                        "'22% fewer tickets' to reach a word count is a fabricated claim the client "
                        "publishes as their own. Add THINKING, never fake evidence.\n"
                        "WEAVE, DON'T BOLT ON. Deepen the paragraphs that are already there. Do NOT "
                        "append labelled add-on blocks - no 'Deeper look:', 'Further insight:', "
                        "'Additional nuance:', 'Deeper perspective:', 'Why it matters:'. Those "
                        "captions are the seam where padding got stapled to the draft, and they are "
                        "the loudest bot tell in the piece. The expanded version must read as though "
                        "it was written at this length the first time.\n"
                        "Keep the existing structure, headings, facts and voice intact. Keep it "
                        "sounding human: contractions, varied sentence length (short punchy ones "
                        "next to long winding ones), and no phrasing that is there for register "
                        "rather than meaning - if a word can be cut and the sentence loses nothing "
                        "but polish, cut it. Vary punctuation as well as sentence length: leaning "
                        "on one device throughout is as recognisable as any single word.\n"
                        "Output ONLY the full expanded piece - no preamble, no word count, no notes."},
                     {"role": "user", "content":
                        f"This draft is {n} words. It must be at least {target} words "
                        f"(~{max(target - n, 0)} more). Deepen the thin sections rather than "
                        f"bolting on filler ones.\n\n{current}"}],
                    None, 0.8, 4096,
                )
                out = (resp.choices[0].message.content or "").strip()
            except Exception as e:
                log.warning(f"word-count expansion failed: {e}")
                break
            grown = count_words(out)
            if not out or grown <= n:
                log.warning(f"word-count expansion made no progress ({n} -> {grown}) - stopping")
                break
            current, n = out, grown
            rounds += 1
        if n < floor:
            log.warning(f"word count short after {rounds} round(s): {n} vs target {target}")
        return current, rounds

    def _llm_fabrication_check(self, text: str, sources: str) -> list[str]:
        """The PRINCIPLE, not another category. The deterministic detectors each catch one
        shape of fabrication - a named testimonial, a certification, a scale count - and
        extending them one category at a time never ends: the next draft invents a shape no
        list anticipated. This asks the model to apply the single rule those categories are
        all instances of - a claim of FACT the sources do not support is invented - and to
        return every such claim whatever form it takes. It reads the finished copy against
        the exact material the writer had, and generalises to fabrications no regex was
        written for. Returns [] on any failure; the deterministic floor still stands."""
        if not text or len(text) < 120:
            return []
        import json as _json, re as _re
        try:
            from app.agents.base import llm
            resp = llm(
                [{"role": "system", "content":
                    "You fact-check marketing copy against the ONLY material the writer was "
                    "given. Flag a statement ONLY when it cites EXTERNAL EVIDENCE the material "
                    "does not contain - proof of the product's success in the world that a "
                    "reader would take as verified: who uses it (a named customer, or a count / "
                    "'trusted by X'), a measured statistic or metric, a result or outcome "
                    "someone got, an endorsement, review or rating, an award, a certification or "
                    "compliance, or a 'best / #1 / industry-leading' claim. Invented, these "
                    "mislead, because they are checkable and false.\n"
                    "Do NOT flag the product's OWN value proposition - what it does, what it "
                    "offers, how it works, or how fast or easy it is to use ('deploy in "
                    "minutes', 'set up in one click', 'no code needed', 'always in your "
                    "control'). That is the writer describing the offer, which they know, not "
                    "citing outside proof - leave it, even when it sounds bold. THE LINE: is it "
                    "EVIDENCE FROM THE WORLD (needs a source) or a DESCRIPTION OF THE OFFER (the "
                    "writer knows it)? Only the first is a fabrication. Quote each as it appears."},
                 {"role": "user", "content":
                    f"MATERIAL THE WRITER HAD:\n{(sources or '(nothing on file)')[:3500]}\n\n"
                    f"COPY TO CHECK:\n{text[:12000]}\n\n"
                    'Reply with JSON only: {"unsupported": ["exact quoted claim", ...]}'}],
                None, 0.1, 900, reasoning_effort="low",
            )
            txt = (resp.choices[0].message.content or "").strip()
            m = _re.search(r"\{.*\}", txt, _re.S)
            if not m:
                return []
            items = _json.loads(m.group(0)).get("unsupported") or []
            return [f"unsupported claim: \"{str(c).strip()[:120]}\"" for c in items if str(c).strip()][:30]
        except Exception as e:
            log.warning(f"llm fabrication check skipped: {e}")
            return []

    def _strip_unsourced_claims(self, text: str, sources: str) -> tuple[str, list[str]]:
        """Remove invented specifics, then re-check. Returns (text, claims_still_present).

        A bounded single rewrite - this deletes fabrications, it does not go looking for
        replacements, because there is nothing true to replace them with.
        """
        numbers = unsourced_claims(text, sources)
        proof = fabricated_proof(text, sources) + unsourced_billing(text, sources)
        judged = self._llm_fabrication_check(text, sources)
        # De-dupe against what the deterministic pass already caught, so the editor is not
        # told the same claim twice.
        _have = " | ".join(numbers + proof).lower()
        judged = [j for j in judged if j.lower()[:40] not in _have]
        claims = numbers + proof + judged
        if not claims:
            return text, []
        log.warning(f"fabrication gate: {len(numbers)} number(s), {len(proof)} proof claim(s) "
                    f"-> {claims[:6]}")
        try:
            from app.agents.base import llm
            resp = llm(
                [{"role": "system", "content":
                    "You are a fact-checking editor. The draft states specifics that are NOT in "
                    "the source material, so the writer invented them. Remove every one.\n"
                    "NUMBERS/CREDENTIALS: delete the invented figure and keep the underlying point "
                    "as a qualitative claim ('cut support tickets 22%' -> 'cut support tickets'), or "
                    "cut the sentence if nothing true survives. Where the client clearly needs a real "
                    "figure, write [PLACEHOLDER - needs a real figure] so they can fill it in.\n"
                    "TESTIMONIALS / NAMED CUSTOMERS: DELETE them outright - the whole quote, the "
                    "attribution, and the customer's result. There is NO real one to swap in, so do "
                    "NOT rewrite or placeholder them - remove the sentence/bullet entirely, and remove "
                    "any heading (e.g. 'Leaders Who…', 'Case Studies', 'Results') and intro line left "
                    "empty once its fabricated examples are gone.\n"
                    "CERTIFICATIONS (ISO 27001, SOC 2, GDPR, HIPAA…): delete the specific claim - drop "
                    "the certification name and any 'we are certified/compliant' phrasing around it.\n"
                    "Do NOT substitute a different fact. Do NOT add new facts. Change NOTHING else: "
                    "keep the remaining structure, voice and length as close as possible.\n"
                    "Output ONLY the corrected text."},
                 {"role": "user", "content":
                    "These appear nowhere in the source material and must go (delete fabricated "
                    "testimonials/customers/certifications entirely, do not placeholder them):\n"
                    + "\n".join(f"- {c}" for c in claims[:40])
                    + "\n\nReturn the piece IN FULL - every section through to the final "
                      f"sentence.\n\nDRAFT:\n{text[:40000]}"}],
                None, 0.2, 8000, reasoning_effort="low",
            )
            out = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.error(f"fabrication gate rewrite failed: {e}")
            return text, claims
        if not out:
            return text, claims
        # A rewrite that dropped the tail isn't a de-fabricated draft, it's an amputated
        # one. Keep the fabrications and report them - losing 500 words to hide a number
        # is a worse trade than flagging the number.
        from app.services.content.content_quality import ContentQuality
        if ContentQuality.looks_truncated(text, out):
            log.error(
                f"fabrication gate: rewrite truncated ({len(out)} vs {len(text)} chars) - "
                "keeping the original and reporting the claims instead",
            )
            return text, claims
        return out, unsourced_claims(out, sources) + fabricated_proof(out, sources)

    # ── Style gate (measure, then correct) ─────────────────────────────────────
    #
    # Telling the humaniser what not to do does not hold: it runs at high temperature
    # and its first instruction is to make the rhythm dramatic, which pushes it straight
    # back to the same devices. Measured across runs, prompt-only guidance left dash
    # density unchanged. What works in this codebase is the shape the fabrication gate
    # already uses - measure the finished text, and if it is out, spend one bounded
    # rewrite fixing exactly that.

    # A couple of dashes in a page reads as voice. A dozen reads as a signature, and it
    # is the first thing a reader clocks as machine-written.
    _DASH_PER_1000 = 8
    _MIN_WORDS_TO_JUDGE = 200

    @staticmethod
    def _dash_rate(text: str) -> tuple[int, float]:
        words = count_words(text)
        dashes = text.count("—") + text.count("–")
        return dashes, (dashes / words * 1000) if words else 0.0

    @staticmethod
    def _strip_em_dashes(text: str) -> str:
        """Remove the em/en dash CHARACTER deterministically - it is the clearest AI tell.
        A numeric range keeps a hyphen (2020-2021); everywhere else the dash was standing
        in for a comma or a full stop, so that is what it becomes. Cleans up the doubled
        punctuation that a blind swap would leave behind."""
        if not text or ("—" not in text and "–" not in text):
            return text
        # numeric range: 2020—2021, 10–20  -> hyphen
        text = re.sub(r"(?<=\d)\s*[—–]\s*(?=\d)", "-", text)
        # a dash already sitting next to sentence punctuation: drop it, keep the mark
        text = re.sub(r"\s*[—–]\s*([.,;:!?])", r"\1", text)
        text = re.sub(r"([.,;:!?])\s*[—–]\s*", r"\1 ", text)
        # remaining break dashes -> comma (spaced) so clauses stay separated, not run on
        text = re.sub(r"\s*[—–]\s*", ", ", text)
        # tidy artefacts a blind swap can leave: ", ," / doubled spaces / space-before-comma
        text = re.sub(r",\s*,", ",", text)
        text = re.sub(r"\s+,", ",", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
        return text

    @staticmethod
    def _misspelt_names(text: str, sources: str) -> list[tuple[str, str]]:
        """Names the draft spells differently from the material it was written from.

        Checked against the SOURCE rather than for internal disagreement, because the
        common failure is not a draft that wavers between two spellings: it is a draft
        that is confidently and uniformly wrong, having reconstructed the name from how
        it sounds. Nothing inside the text can reveal that; only the source can.

        Returns (as_written, as_in_source) pairs. Near-misses only: a token that already
        appears in the source is correct by definition, and one with no close relative
        there is a different word, not a misspelling.
        """
        import difflib
        from collections import Counter

        if not sources:
            return []
        # Only PROPER NOUNS from the source may act as corrections. Built from every
        # word, this compared names against ordinary vocabulary and rewrote "Ready" to
        # "reads" in a heading, because they share a prefix and most letters. A name can
        # only be a misspelling of another name.
        #
        # A capital alone does not make one: sentence-initial capitals are grammar. The
        # test is whether the word is capitalised MID-SENTENCE somewhere, which ordinary
        # vocabulary never is and a name almost always is.
        # Keyed lowercase for matching, but the VALUE keeps the source's own casing -
        # the correction that goes to the editor has to be the exact string to write, and
        # a lowercased one turns a fixed name into a differently broken one.
        ref: dict[str, str] = {}
        for m in re.finditer(r"\b[A-Z][A-Za-z]{3,}\b", sources):
            before = sources[:m.start()].rstrip()
            if before and before[-1] not in ".!?\n":
                ref.setdefault(m.group(0).lower(), m.group(0))
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for word, n in Counter(re.findall(r"\b[A-Z][A-Za-z]{4,}\b", text)).items():
            low = word.lower()
            if n < 2 or low in seen or low in ref:
                continue
            # A source token this one was probably meant to be. Prefix agreement is the
            # discriminator: a genuine misspelling keeps the opening and fumbles the
            # tail, while two unrelated words usually diverge from the start.
            near = [r for r in ref
                    if r[:4] == low[:4]
                    and difflib.SequenceMatcher(None, r, low).ratio() >= 0.8]
            if not near:
                continue
            seen.add(low)
            best = max(near, key=lambda r: difflib.SequenceMatcher(None, r, low).ratio())
            out.append((word, ref[best]))
        return out

    def _brand_name(self) -> str:
        """This company's own name, from its record - the one proper noun we must never
        let a draft respell."""
        try:
            from app.repositories.company_repository import CompanyRepository
            c = CompanyRepository().find_one(id=self.company_id) or {}
            return (c.get("name") or "").strip()
        except Exception:
            return ""

    def _brand_name_clashes(self, text: str) -> list[tuple[str, str]]:
        """The company's OWN name respelled - the costliest proper-noun error and exactly
        the one the generic prefix-matched gate misses ('Argos' for 'OrgOs' shares no
        prefix, so difflib never even compares them there). Compared ONLY against the one
        known brand name, so a fuzzy threshold is safe: there is a single right answer."""
        import difflib
        brand = self._brand_name()
        if not brand or len(brand) < 4:
            return []
        bl = brand.lower()
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for tok in set(re.findall(r"\b[A-Z][A-Za-z0-9]{2,}\b", text)):
            low = tok.lower()
            if low == bl or low in seen:
                continue
            if abs(len(low) - len(bl)) <= 1 and \
                    difflib.SequenceMatcher(None, low, bl).ratio() >= 0.8:
                seen.add(low)
                out.append((tok, brand))
        return out

    def _style_pass(self, text: str, sources: str = "") -> str:
        """One corrective rewrite for the tells a measurement can catch. Any failure
        returns the text untouched - a flagged draft beats a damaged one."""
        try:
            if count_words(text) < self._MIN_WORDS_TO_JUDGE:
                return text
            dashes, rate = self._dash_rate(text)
            # The task carries names too, often as the URL the user pasted, and it is
            # the one piece of source material we always have.
            reference = f"{sources}\n{self._task or ''}"
            clashes = self._misspelt_names(text, reference)
            # The brand name is checked separately, against the company record, because it
            # is both the highest-cost error and the one the source-prefix gate misses.
            brand_clashes = self._brand_name_clashes(text)
            for written, correct in brand_clashes:
                if (written, correct) not in clashes:
                    clashes.append((written, correct))
            problems = []
            if rate > self._DASH_PER_1000:
                problems.append(
                    f"This piece uses {dashes} dashes ({rate:.0f} per 1000 words). Bring that "
                    "down to a handful across the whole piece. Re-punctuate those sentences with "
                    "commas, full stops, colons or brackets - recast the sentence where the dash "
                    "was doing real work. Do not simply delete them and run clauses together."
                )
            for written, correct in clashes[:5]:
                problems.append(
                    f"The draft writes \"{written}\", but the source material spells it "
                    f"\"{correct}\". Correct every mention to the source spelling."
                )
            if not problems:
                return text

            log.warning(f"style gate: {len(problems)} issue(s); dashes={dashes} ({rate:.1f}/1k)"
                        + (f", name clashes={clashes[:3]}" if clashes else ""))
            from app.agents.base import llm
            resp = llm(
                [{"role": "system", "content":
                    "You are a copy editor doing a final pass. Fix ONLY what is listed. Keep the "
                    "meaning, facts, structure, headings, voice and length exactly as they are - "
                    "this is punctuation and spelling, not a rewrite. Output ONLY the corrected "
                    "text, in full, through to the final sentence."},
                 {"role": "user", "content":
                    "Fix these and nothing else:\n"
                    + "\n".join(f"- {p}" for p in problems)
                    + (f"\n\nSOURCE MATERIAL (authoritative for spellings):\n{sources[:2000]}"
                       if sources else "")
                    + f"\n\nDRAFT:\n{text[:40000]}"}],
                None, 0.3, 8000, reasoning_effort="low",
            )
            out = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.error(f"style gate failed, keeping original: {e}")
            return text
        if not out or ContentQuality.looks_truncated(text, out):
            log.error("style gate: rewrite empty or truncated - keeping the original")
            return text
        _, new_rate = self._dash_rate(out)
        log.info(f"style gate: dash rate {rate:.1f} -> {new_rate:.1f} per 1000 words")
        return out

    # Copy that ships as a CSV/xlsx table (email sequences, outreach steps, repurposed
    # posts) still has to READ human - an AI-sounding cold email is deleted, not replied
    # to. But it must NOT drag a stray .md into the workspace alongside its table. So the
    # gate and the publish are separate: `_humanize_text` for anything, `_humanize_publish`
    # for prose that also deserves a document.
    def _humanize_text(self, full_text: str, *, destination: str = "blog",
                       target_words: int | None = None, sources: str | None = None) -> dict | None:
        """The human-touch gate WITHOUT publishing anything.

        Runs: word-count enforcement -> grammar -> de-AI rewrite -> meaning guard ->
        truncation guard -> fabrication gate -> measured count. Returns the quality
        report (with `final`), or None when there's too little text to be worth it.
        """
        if not full_text or len(full_text) < 200:
            return None
        content_type = self._DEST_TYPE.get((destination or "blog").lower(), "blog")

        # Expand BEFORE humanising so the humaniser works on the full-length piece.
        rounds = 0
        if target_words:
            full_text, rounds = self._expand_to_word_count(full_text, target_words)

        report = self._quality.polish(full_text, content_type)
        final = report.get("final") or full_text

        # Fabrication gate - AFTER humanising, because the humaniser is itself prompted
        # to sound concrete and will happily add a number of its own.
        src = sources if sources is not None else self._last_sources
        final, leftover = self._strip_unsourced_claims(final, src)
        report["final"] = final
        report["unsourced_claims"] = leftover
        report["fabrication_clean"] = not leftover
        if leftover:
            log.error(f"fabrication gate: {len(leftover)} claim(s) SURVIVED the rewrite -> {leftover[:6]}")
        # Where the gate pulled an invented figure it leaves a marker for the client to
        # fill. That is the right call - but a marker that ships unannounced is just a
        # different way to publish something broken. Count them so the agent must say so.
        placeholders = len(re.findall(r"\[PLACEHOLDER[^\]]*\]", final))
        report["placeholders"] = placeholders
        if placeholders:
            log.warning(f"content has {placeholders} [PLACEHOLDER] marker(s) needing a real figure")

        # Humanising and de-fabricating both cut text, so re-check the count last and
        # top up if we dropped under target.
        if target_words:
            final, extra = self._expand_to_word_count(final, target_words)
            rounds += extra
            report["final"] = final

        # Style gate AFTER the expansion, not before. Measured: a pass placed earlier
        # took dash density from 27 to 5, and the expander then wrote the piece back up
        # to 25 - every stage that generates prose reintroduces the tell, so the check
        # only means anything once nothing else is going to rewrite the text.
        final = self._style_pass(final, src or "")
        # Deterministic last word on the em/en dash - the single clearest machine-writing
        # tell. The style gate only fires above a density threshold and rewrites via a
        # model that often leaves the CHARACTER in; this guarantees none ship, whatever the
        # count. Runs after every other rewrite so nothing can reintroduce them.
        final = self._strip_em_dashes(final)
        report["final"] = final
        report["dash_per_1000"] = round(self._dash_rate(final)[1], 1)

        counted = count_words(final)
        report["word_count"] = counted
        report["word_count_target"] = target_words
        report["word_count_rounds"] = rounds
        report["word_count_met"] = (
            target_words is None or counted >= int(target_words * WORD_COUNT_TOLERANCE)
        )
        return report

    def _humanize_items(self, items: list[str], *, destination: str = "blog") -> list[str]:
        """Humanise several SHORT pieces (a cold-email sequence, LinkedIn steps) in one pass.

        Why a batch: each piece is a few hundred characters - below the length where the
        prose gate even engages, and running the full gate per item would cost N times the
        calls for copy that is mostly subject lines. But this is exactly the copy where
        sounding like AI is fatal: a cold email that reads generated gets deleted, not
        replied to. So they go through together, keeping a consistent voice across the
        sequence.

        Guarded: if the rewrite doesn't come back as the same number of pieces, the
        originals are kept. A sequence with its emails merged or reordered is worse than
        one that reads slightly stiff.
        """
        clean = [(s or "").strip() for s in items]
        if not any(clean):
            return items
        sep = "\n\n@@@ITEM@@@\n\n"
        joined = sep.join(clean)
        tone = {
            "cold_email": "a real person typing a short, direct note - not a marketing sequence",
            "linkedin": "a peer sending a short message, not a pitch",
        }.get(destination, "natural and human")
        try:
            from app.agents.base import llm
            resp = llm(
                [{"role": "system", "content":
                    f"Rewrite each piece to read like {tone}. Keep the meaning, the offer and "
                    "any real facts EXACTLY. Contractions, short sentences, no corporate voice, "
                    "no 'I hope this email finds you well', no 'I wanted to reach out'. Do NOT "
                    "invent names, numbers, companies or results.\n"
                    "Vary the pieces - if every one opens the same way it reads generated, which "
                    "is the whole problem you are solving.\n"
                    f"The pieces are separated by {sep.strip()}. Return EXACTLY the same number "
                    "of pieces, in the same order, separated by that same marker. No preamble, "
                    "no numbering, no commentary."},
                 {"role": "user", "content": joined}],
                None, 0.9, 4000,
            )
            out = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"batch humanise failed, keeping originals: {e}")
            return items
        parts = [p.strip() for p in out.split(sep.strip())]
        if len(parts) != len(clean) or not all(parts):
            log.warning(
                f"batch humanise returned {len(parts)} pieces for {len(clean)} inputs - "
                "keeping originals rather than shipping a scrambled sequence",
            )
            return items
        return parts

    def _humanize_publish(self, title: str, full_text: str, *, destination: str = "blog",
                          target_words: int | None = None, sources: str | None = None) -> dict | None:
        """The gate, plus a published .md of the result. For prose deliverables (blog,
        landing page, case study, proposal) that the user should get as a document.

        The report carries the MEASURED word count so the agent states a counted number
        instead of inventing a plausible one.
        """
        report = self._humanize_text(
            full_text, destination=destination, target_words=target_words, sources=sources)
        if report is None:
            return None
        self._keep(self._files.write_doc(
            self.company_id,
            agent_role=self.node.get("role") or "",
            department_id=self._dept_id,
            title=title,
            markdown=report["final"],
        ))
        return report

    # ── Helpers ─────────────────────────────────────────────────────────────────

    def _get_team_assets(self, query: str = "", platform: str = "", limit: int = 5) -> list[dict]:
        """Retrieve stored visual assets from the Creative Designer's library."""
        try:
            from app.services.content.asset_generation_service import AssetGenerationService
            svc = AssetGenerationService()
            return svc.find_assets(
                self.company_id, query=query, platform=platform, limit=limit)
        except Exception as e:
            log.warning(f"_get_team_assets failed: {e}")
            return []

    def _search_web(self, query: str, *, max_results: int = 3) -> str:
        try:
            out = self._search.search(self.company_id, query, max_results=max_results)
            results = out.get("results") or ""
            if isinstance(results, str):
                return results[:_WEB_CAP]
            lines = []
            for r in results[:max_results]:
                title = r.get("title") or ""
                # 240 chars is a headline, not evidence - you cannot write a paragraph
                # from it, let alone an article. Keep enough of each source to actually
                # learn something from it.
                snippet = (r.get("content") or r.get("snippet") or "")[:_SNIPPET_CAP]
                url = r.get("url") or r.get("link") or ""
                if title or snippet:
                    lines.append(f"- {title}{f' ({url})' if url else ''}: {snippet}")
            return "\n".join(lines)[:_WEB_CAP]
        except Exception as e:
            log.warning(f"search_web failed: {e}")
            return ""

    @staticmethod
    def _opt(label: str, value: str | None) -> str:
        v = (value or "").strip()
        return f", {label}: {v}" if v else ""

    @staticmethod
    def _opt_list(label: str, items: list | None) -> str:
        vals = [str(x).strip() for x in (items or []) if str(x).strip()]
        return f", {label}: {', '.join(vals)}" if vals else ""

    def _sample(self, items: list, k: int = _RESULT_SAMPLE) -> list:
        return items[:k] if items else []

    def _push_to_product_calendar(
        self,
        slots: list[dict],
        *,
        default_status: str = "draft",
    ) -> list[dict]:
        """Write slots to marketing_calendar_items for the Planner UI."""
        if not slots:
            return []
        try:
            from app.services.scheduling.calendar_service import CalendarService
            return CalendarService().ingest_agent_slots(
                self.company_id,
                self._dept_id,
                slots,
                author_name=self.node.get("name") or "Agent",
                author_role=self.node.get("role") or self.ROLE,
                default_status=default_status,
            )
        except Exception as e:
            log.warning(f"push_to_product_calendar failed: {e}")
            return []

    def _err(self, tool_name: str, msg: str) -> tuple[dict, dict]:
        return {"error": msg}, {"type": "error", "tool": tool_name, "agent": self.ROLE}

    def _empty_llm(self, tool_name: str) -> tuple[dict, dict]:
        return (
            {"error": "LLM returned empty - retry or provide more context."},
            {"type": "error", "tool": tool_name, "agent": self.ROLE},
        )

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        base = super()._result(output, actions, delegations)
        # Show the FULL produced content in chat. Without this the tool returns only
        # metadata and the agent falls back to a "saved to memory" summary - the user
        # never sees the actual blog/copy. Meaning unchanged; just surfacing it.
        if self._primary_deliverable and len(self._primary_deliverable) > 200:
            deliverable = self._primary_deliverable.strip()
            if deliverable not in (base.get("output") or ""):
                base["output"] = deliverable
        if self._artifacts:
            base["artifacts"] = self._artifacts
            out = base.get("output") or ""
            # The deterministic report hand-back (base.py _deterministic_report_handback)
            # already lists every artifact by its TITLE - checking membership by raw
            # filename here missed that and re-added a "**Files:** foo.html" line, exactly
            # the raw-filename clutter the presentation rule forbids (files already show
            # as chips). Check by title instead so the safety net only fires when an
            # artifact genuinely went unmentioned.
            titles = [a.get("title") for a in self._artifacts if a.get("title")]
            if titles and not any(t in out for t in titles):
                names = sorted({f["name"] for a in self._artifacts for f in a.get("files", [])})
                if names:
                    base["output"] = out.rstrip() + "\n\n**Files:** " + ", ".join(names)
        return base
