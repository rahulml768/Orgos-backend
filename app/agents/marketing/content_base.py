"""Shared base for content-side marketing agents (SEO, Content Writer, Brand Voice).

Memory-aware LLM calls, auto-save, file publishing, and dynamic role briefs
(company + team memory status - not static-only prompts).
"""

from __future__ import annotations

import re
import threading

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
    "These are forbidden unless the context states them outright:\n"
    "- SECURITY and compliance: encryption, certifications, where data is stored, access "
    "controls. Say nothing rather than something plausible.\n"
    "- PRICING and billing: amounts, per-seat, per-department, subscriptions, discounts, "
    "what is charged for. \"Free while in early access\" is not a subscription model.\n"
    "- GUARANTEES: uptime, delivery times, results, refunds, SLAs.\n"
    "- CUSTOMER RESULTS: named customers, testimonials, percentages achieved.\n"
    "- HOW TO GET IT: a waitlist, a demo booking, a trial length or a sign-up step the "
    "context does not describe. Point to what the context says exists, or to nothing.\n"
    "- WHAT THE PRODUCT DOES, STRONGER THAN SAID: how fast ('within minutes'), how "
    "automatically, where results appear, or that it learns and improves on its own. "
    "Describe a capability exactly as the context does - an inflated one is an invented "
    "claim too, and the easiest kind to write without noticing.\n"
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

    # ── Per-piece state that survives parallel tool calls ─────────────────────
    #
    # A round's tool calls run in parallel threads on ONE agent. Two plain attributes were
    # shared between them: `_primary_deliverable`, which the last article to finish
    # overwrote (asked for several, the founder saw one), and `_last_sources`, which the
    # fabrication gate of one article read while another article's research sat in it.

    @property
    def _last_sources(self) -> str:
        tls = self.__dict__.get("_sources_tls")
        return getattr(tls, "value", "") if tls is not None else ""

    @_last_sources.setter
    def _last_sources(self, value: str) -> None:
        tls = self.__dict__.setdefault("_sources_tls", threading.local())
        tls.value = value or ""

    @property
    def _primary_deliverable(self) -> str:
        pieces = self.__dict__.get("_deliverables") or []
        return "\n\n---\n\n".join(p for p in pieces if p)

    @_primary_deliverable.setter
    def _primary_deliverable(self, value: str) -> None:
        """Adds a piece; a new version of a piece already here (same first line - its
        title) replaces it rather than printing both. Empty resets."""
        lock = self.__dict__.setdefault("_deliverables_lock", threading.Lock())
        with lock:
            pieces = self.__dict__.setdefault("_deliverables", [])
            text = (value or "").strip()
            if not text:
                pieces.clear()
                return
            head = text.split("\n", 1)[0].strip().lstrip("#").strip().lower()
            for i, p in enumerate(pieces):
                if p.split("\n", 1)[0].strip().lstrip("#").strip().lower() == head:
                    pieces[i] = text
                    return
            pieces.append(text)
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
                # REMOVING IS AN EDIT TOO. When the critic caught an invented story its fix
                # read "remove it", and this prompt answered with its only move - ADD - by
                # pasting the brand's own sentences in where the story had been, so one post
                # came back saying "AI Organization OS" four times in stitched slogans.
                "- When WHAT IS MISSING says to remove something, the edit is removing it. "
                "Close the gap in the post's own voice, from its own point.\n"
                "- Weave information in; never paste lines from WHAT WE NOW KNOW as they "
                "stand, and never say a thing the post already says. A slogan repeated is "
                "not information.\n"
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
        return bool(self._foreign_site_url())

    def _foreign_site_url(self) -> str:
        """The other company's site this job is for, or "" when it is for us.

        Read from the founder's own words as well as the brief. Alex restates the ask for
        the specialist, and a restatement drops things: "write a blog for NCA Excavating
        ... using the provided keywords" reached the writer with neither the site nor the
        keywords, so the check found no foreign site and our own strategy was loaded into
        a client's article. The job file keeps what the founder actually wrote."""
        try:
            from app.services.content.landing_page_target import extract_url_from_text

            job = getattr(self, "_job", None)
            for text in (getattr(self, "_task", "") or "", getattr(job, "request", "") or ""):
                url = extract_url_from_text(text)
                if url and self._is_foreign_site(url):
                    return url
        except Exception:
            pass
        return ""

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
            # WHO IS ON THE OTHER SIDE OF THE POST. The facts say what we sell and the
            # strategy where we stand; neither said who buys it, why they cannot do this
            # themselves, or what they fear - so copy explained the mechanism and pictures
            # drew metaphors. Derived once, then read by every writer and the designer.
            understanding = self._product_understanding_block()
            if understanding:
                ctx_parts.append(understanding)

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

        trimmed_evidence = evidence[:max(_WEB_CAP, self._EVIDENCE_CHARS - 2000)] if evidence else ""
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
        # Non-breaking hyphens and spaces: invisible in the draft, odd on the feed, and
        # a tell - "Early\u2011access" is not how anybody types.
        out = (out.replace("\u2011", "-").replace("\u2010", "-")
                  .replace("\u00a0", " ").replace("\u202f", " "))
        out = cls._MD_HEAD.sub("", out)
        return cls._no_stutter(out.replace("`", "").strip())

    _SOCIAL_URL_RE = re.compile(
        r"(?i)(?:https?://|www\.)[^\s<>\]\[()]+"
        r"|\b(?:[a-z0-9-]+\.)+(?:com|co|io|ai|app|live|net|org)"
        r"(?:/[^\s<>\]\[()]*)?"
    )

    @staticmethod
    def canonical_social_platform(value: str) -> str:
        from app.services.content.social_channel_strategy import canonical_platform
        return canonical_platform(value)

    def ensure_social_platforms(
        self, posts: list, requested: list[str], *, topic: str = "",
    ) -> list:
        """Recover a requested channel the batch model silently omitted.

        A combined Twitter + LinkedIn request repeatedly returned LinkedIn only.
        Re-ask only for missing channels, then merge; never regenerate good posts.
        """
        out = [p for p in (posts or []) if isinstance(p, dict)
               and isinstance(p.get("copy"), str) and p["copy"].strip()]
        wanted: list[str] = []
        for platform in requested or []:
            canonical = self.canonical_social_platform(platform)
            if canonical and canonical not in wanted:
                wanted.append(canonical)
        present = {
            self.canonical_social_platform(p.get("platform"))
            for p in out if str(p.get("copy") or "").strip()
        }
        missing = [p for p in wanted if p not in present]
        if not missing:
            return out
        try:
            retry = self._llm_json_ctx(
                f"The requested social batch is missing: {', '.join(missing)}.\n"
                f"Topic: {topic}\n"
                "Write exactly ONE complete post for EACH missing platform. Do not "
                "return any platform already present. Twitter means X. No markdown "
                "emphasis, no invented URL, no decorative launch emoji.\n"
                + self.social_channel_brief(missing) + "\n"
                'Return JSON: {"posts": [{"platform": str, "copy": str, '
                '"hashtags": str, "cta": str, "format": str}]}',
                recall_query=f"social posts {topic}",
                max_tokens=1800,
            )
        except Exception as e:
            log.warning(f"missing social platform retry failed: {e}")
            return out
        retry_posts = retry.get("posts") if isinstance(retry, dict) else None
        for post in retry_posts if isinstance(retry_posts, list) else []:
            if not isinstance(post, dict):
                continue
            platform = self.canonical_social_platform(post.get("platform"))
            if platform in missing and isinstance(post.get("copy"), str) and post["copy"].strip():
                fixed = dict(post)
                fixed["platform"] = "Twitter" if platform == "twitter" else platform.title()
                out.append(fixed)
                missing.remove(platform)
        return out

    @staticmethod
    def social_channel_brief(platforms=None) -> str:
        from app.services.content.social_channel_strategy import channel_brief
        return channel_brief(platforms)

    def differentiate_social_posts(self, posts: list, *, topic: str = "") -> list:
        import json
        from app.services.content.social_channel_strategy import duplicate_channel_posts
        indices = duplicate_channel_posts(posts)
        if not indices:
            return posts
        targets = [{"index": i, "platform": posts[i].get("platform"),
                    "copy": posts[i].get("copy")} for i in indices]
        try:
            rewritten = self._llm_json_ctx(
                "These captions repeat another channel's copy. Rewrite only these indices "
                "with a different relevant angle, opening and structure; keep verified "
                "product facts. Changing hashtags alone is insufficient.\n"
                + self.social_channel_brief([p["platform"] for p in targets])
                + '\nReturn JSON: {"posts": [{"index": int, "copy": str, "hashtags": str, "cta": str}]}',
                evidence=json.dumps(targets, ensure_ascii=False),
                recall_query=f"social posts {topic}", max_tokens=2200, critique_copy=False)
        except Exception as exc:
            log.warning(f"channel rewrite unavailable: {exc}")
            return posts
        out = [dict(p) for p in posts]
        seen = set()
        rewrites = rewritten.get("posts") if isinstance(rewritten, dict) else None
        for row in rewrites if isinstance(rewrites, list) else []:
            if not isinstance(row, dict):
                continue
            index = row.get("index")
            if (type(index) is not int or index not in indices or index in seen
                    or not isinstance(row.get("copy"), str) or not row["copy"].strip()):
                continue
            seen.add(index)
            out[index].update({key: row[key] for key in ("copy", "hashtags", "cta")
                               if isinstance(row.get(key), str)})
        return out

    def ground_social_urls(self, posts: list, source_text: str = "") -> list:
        """Keep only exact, known destinations in generated social copy.

        Same-host invented paths are replaced with the stored company homepage
        (`agentra.live/registry` → `agentra.live`). Foreign/generated URLs are
        removed unless the founder explicitly supplied that exact URL.
        """
        from urllib.parse import urlsplit

        def clean_url(value: str) -> str:
            return value.rstrip(".,;:!?\"'")

        def parts(value: str) -> tuple[str, str]:
            candidate = value if "://" in value else "https://" + value.lstrip("/")
            parsed = urlsplit(candidate)
            return (parsed.netloc.lower().removeprefix("www."),
                    (parsed.path or "/").rstrip("/") or "/")

        explicit = {
            clean_url(m.group(0)).lower().rstrip("/")
            for m in self._SOCIAL_URL_RE.finditer(source_text or "")
        }
        own = clean_url(self._company_website() or "")
        own_host, own_path = parts(own) if own else ("", "/")
        replacement = own.rstrip("/") if own else ""

        grounded: list[dict] = []
        emoji_requested = "emoji" in (source_text or "").lower()
        for post in posts or []:
            if not isinstance(post, dict):
                continue
            fixed = dict(post)
            for key in ("copy", "cta"):
                text = str(fixed.get(key) or "")

                def replace(match) -> str:
                    matched = match.group(0)
                    raw = clean_url(matched)
                    suffix = matched[len(raw):]
                    if raw.lower().rstrip("/") in explicit:
                        return raw + suffix
                    host, path = parts(raw)
                    if own_host and host == own_host:
                        if path == own_path:
                            return raw + suffix
                        return replacement + suffix
                    return suffix

                fixed[key] = re.sub(r"[ \t]{2,}", " ", self._SOCIAL_URL_RE.sub(replace, text)).strip()
            if not emoji_requested:
                for key in ("copy", "cta"):
                    if fixed.get(key):
                        fixed[key] = self._no_emoji(str(fixed[key]))
            grounded.append(fixed)
        return grounded

    #: Pictographic emoji: the emoticon, symbol, transport, supplemental and dingbat
    #: blocks, plus the joiner and variation selector that glue sequences together.
    #: Deliberately NOT a list of the ones seen so far - the next post pads with one that
    #: is not on the list. Currency, arrows, (c)(r)(tm) and typographic dashes are not in
    #: these ranges and are left where they are.
    _EMOJI = re.compile(
        "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u20E3]+")

    @classmethod
    def _no_emoji(cls, text: str) -> str:
        """Take the emoji out and close the gap they leave.

        Removing a character mid-sentence leaves either a double space or a space sitting
        in front of the full stop, and a post with " ." in it reads worse than the emoji
        did.
        """
        out = cls._EMOJI.sub("", text or "")
        out = re.sub(r"[ 	]{2,}", " ", out)
        out = re.sub(r"[ 	]+([.,;:!?)\]])", r"\1", out)
        out = re.sub(r"([(\[])[ 	]+", r"\1", out)
        return re.sub(r"[ 	]+$", "", out, flags=re.MULTILINE).strip()

    #: A run of words repeated immediately after itself. Three words minimum: "had had"
    #: and "that that" are English, "confidence in provenance and confidence in
    #: provenance and" is a fault.
    _STUTTER = re.compile(r"\b(\w+(?:\s+\w+){2,}?)(\s+)\1\b", re.IGNORECASE)

    @classmethod
    def _no_stutter(cls, text: str) -> str:
        """Drop a phrase repeated immediately after itself.

        A writer asked to make a post longer pads, and one way it pads is by saying the
        same clause twice in a row: a LinkedIn post came back with "giving buyers
        confidence in provenance and buyers confidence in provenance and enabling
        secondary trades". Deleting the second copy of an adjacent exact repeat is the
        rare edit that cannot change what a sentence means, so it is done here rather
        than asked for - and asking is what failed, since the prompt already said not to
        repeat itself.

        Deliberately narrow. Only immediate repeats, only three words or more, and
        nothing that spans a sentence end.
        """
        out = str(text or "")
        for _ in range(3):  # a triple repeat needs more than one pass
            cleaned = cls._STUTTER.sub(r"\1", out)
            if cleaned == out:
                break
            out = cleaned
        return out

    #: The kinds of claim someone can come back and hold a company to. Everything else
    #: is description, and description is what marketing copy is made of.
    #:
    #: `named` was added after a post listed seven agents by name - "Agent Alpha",
    #: "Agent Zeta" - none of which exists. The judge saw them and labelled them `other`,
    #: so the filter dropped them as description. A name is not a description: it asserts
    #: that a specific thing exists, and a reader can go and look for it.
    _HELD_TO = frozenset({"guarantee", "roadmap", "number", "named"})

    def claim_sources(self) -> str:
        """Everything we have actually said about ourselves, for a claim to be checked against."""
        parts: list[str] = []
        try:
            from app.repositories.agent_repository import AgentRepository
            co = AgentRepository().get_company(self.company_id) or {}
            if co.get("description"):
                parts.append("WHAT THE FOUNDER TOLD US:\n" + str(co["description"])[:1200])
            if co.get("knowledge"):
                parts.append("READ OFF OUR OWN SITE:\n" + str(co["knowledge"])[:2000])
        except Exception as e:
            log.debug(f"claim sources unavailable: {e}")
        block = self._brand_profile_block()
        if block:
            parts.append("OUR AGREED STRATEGY:\n" + block[:1500])
        return "\n\n".join(parts)

    def unsourced_claims(self, text: str) -> list[str]:
        """Claims this copy makes about US that our own sources do not support.

        Empty means nothing to answer for - which is the normal case and must stay cheap
        to reach. A judge that fails good copy is abandoned within a week, so the question
        is deliberately narrow: not "is this provable", but "did we say this".
        """
        body = (text or "").strip()
        sources = self.claim_sources()
        if len(body) < 40 or not sources:
            return []
        try:
            out = self.llm_json(
                "You are checking one piece of marketing copy before it is published, "
                "against everything the company has actually said about itself.\n\n"
                f"THE COPY:\n{body[:2000]}\n\n"
                f"{sources[:4000]}\n\n"
                # THE TEST IS WHO COULD BE HELD TO IT. Asked whether a line was
                # "supported by the sources", the judge flagged "the AI-agent market is
                # still stuck on code snippets" - a view about the industry, which no
                # source was ever going to support and which nobody can hold us to.
                # Ownership is the sharper question and the one that matters.
                # SAY WHAT TO RETURN BEFORE ASKING THE QUESTION. Rewriting this to
                # lead with the ownership test lost the word ONLY, and the judge
                # started listing every claim with a note saying it WAS supported -
                # a check that returns the good copy as findings is worse than none.
                "Return ONLY the claims the sources do NOT support. A claim you can find in the sources is not a finding and must not be listed.\n"
                "One question per sentence: could a reader come back to THIS COMPANY "
                "later and say 'you told me this'?\n"
                "That is true of what we build, what it costs, who uses it, what we "
                "promise and what we say is coming - and those must appear in the "
                "sources above.\n"
                "It is NOT true of a view about the industry, a question, an "
                "observation about how the world is changing, or a fresh way of "
                "saying something the sources already cover. A post is allowed an "
                "opinion, and rephrasing our own facts is not a new claim.\n"
                "Two kinds matter most, because a reader really can hold us to them: "
                "what we GUARANTEE, and what we say is COMING. If the sources are "
                "silent on either, saying it is a claim.\n"
                "Be reluctant. When in doubt, leave it out - a check that flags good copy "
                "gets switched off, and then it protects nothing.\n"
                # THE DISTINCTION GOES IN THE OUTPUT, AND THE FILTER GOES IN CODE.
                # Told in prose to leave industry views alone, the judge flagged "the
                # AI-agent market is still stuck on code snippets" twice - correctly
                # observing it was not in our sources, which was never the question.
                # Made to label each line first, it has to decide what KIND of statement
                # it is before deciding whether we can be held to it.
                '"about" says whose statement it is: "us" for our product, price, '
                'customers, promises or roadmap; "world" for anything about the '
                'industry, an opinion, or a question. Label it before you judge it - '
                f'only "us" lines can be claims we owe a source for.\n'
                # NARROWED BY THE OUTPUT SHAPE, not by another plea to be reluctant.
                # "Be careful" lost to "list what is unsupported" and six posts in ten
                # came back flagged - including lines that ARE in the sources. A check
                # that flags most of the work gets switched off, and then it protects
                # nothing. Labelling the KIND forces the distinction to be made before
                # the finding is written, and code keeps only the kinds that can be held
                # against us in public.
                '"kind" is what sort of claim it is:\n'
                '  "guarantee" - a promise about reliability, support, uptime, outcomes\n'
                '  "roadmap"   - what is coming, in beta, in development, planned\n'
                '  "number"    - a price, a count, a percentage, a customer figure\n'
                # A NAME IS NOT A DESCRIPTION. A post listed seven agents by name and not
                # one of them existed; each was labelled "other" and dropped as
                # description. Saying what a product does in fresh words is description.
                # Saying a thing called X exists is a claim a reader can check by going
                # and looking for X.
                '  "named"     - a specific NAME presented as real: a product, feature, '
                'agent, plan, tier, integration or customer. Use this whenever the copy '
                'names a thing and that exact name is not in the sources - even if the '
                'description beside it sounds plausible.\n'
                '  "other"     - anything else\n'
                'Return JSON: {"claims": [{"quote": "the exact words", '
                '"about": "us|world", "kind": "guarantee|roadmap|number|named|other", '
                '"why": "one short sentence"}]}',
                max_tokens=500,
            )
        except Exception as e:
            log.debug(f"claim check unavailable: {e}")
            return []
        found: list[str] = []
        for c in (out.get("claims") or []) if isinstance(out, dict) else []:
            if not isinstance(c, dict):
                continue
            quote = str(c.get("quote") or "").strip()
            why = str(c.get("why") or "").strip()
            if not quote:
                continue
            # Only what we can be held to. The model labels it; this decides on the
            # label, so an industry observation cannot become a finding however
            # unsupported it is - no source was ever going to cover the state of a market.
            if str(c.get("about") or "us").strip().lower() != "us":
                continue
            # Only what a reader can hold us to in public. A description of our own
            # product phrased freshly is not a finding however loosely it maps to a
            # source sentence - it was flagging "Deploy Studio abstracts the blockchain",
            # which is on our own site almost word for word.
            if str(c.get("kind") or "other").strip().lower() not in self._HELD_TO:
                continue
            # A quote the copy does not contain is the model paraphrasing rather than
            # citing, and an instruction to cut words that are not there helps nobody.
            if quote.lower()[:40] not in body.lower():
                continue
            found.append(f'"{quote}" - {why}' if why else f'"{quote}"')
        return found[:4]

    def strip_unsourced(self, posts: list) -> list[dict]:
        """Check every post; return what could not be sourced, per post.

        Reported rather than deleted. Cutting a sentence out of someone's copy without
        telling them is how a post goes out saying less than its author meant; the
        founder gets the quote and decides.
        """
        flagged: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            claims = self.unsourced_claims(p.get("copy") or p.get("post_copy") or "")
            if claims:
                p["unsourced"] = claims
                flagged.append({"platform": p.get("platform"), "claims": claims})
        return flagged

    def posts_wrong_publish_language(self, posts: list) -> list[dict]:
        """Captions that are not in the language we actually publish in."""
        from app.agents.language_pref import (
            is_hinglish_latin, publish_register, wants_devanagari_hindi,
        )
        want = publish_register(getattr(self, "_task", "") or "")
        bad: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            copy = str(p.get("copy") or p.get("caption") or "")
            if want == "en" and (is_hinglish_latin(copy) or wants_devanagari_hindi(copy)):
                bad.append(p)
        return bad

    def ensure_publish_language(self, posts: list, topic: str = "") -> list:
        """Rewrite captions that leaked Hinglish into an English publish.

        Prompting was not enough: last turn's Hinglish draft sat in context and came
        back as the new caption even with PUBLISH LANGUAGE: English in the brief.
        """
        import json as _json
        from app.agents.language_pref import publish_language_instruction

        bad = self.posts_wrong_publish_language(posts)
        if not bad:
            return posts
        plats = [str(p.get("platform") or "") for p in bad]
        log.info("rewriting %s post(s) into English publish language", len(bad))
        retry = self._llm_json_ctx(
            publish_language_instruction(getattr(self, "_task", "") or "", topic)
            + "\nThese captions leaked Hinglish/Hindi. Rewrite ONLY those into natural "
              "English. Same facts, same point, same length band. No Roman Hindi, no "
              "Devanagari. Keep hashtags.\n"
            f"The posts: {_json.dumps(bad)[:2500]}\n"
            'Return JSON: {"posts": [{"platform": str, "copy": str, "hashtags": str}]}',
            recall_query=f"social posts {topic}",
            max_tokens=2800,
        )
        if retry.get("posts"):
            posts = self.merge_rewrite(posts, retry["posts"], plats)
        still = self.posts_wrong_publish_language(posts)
        if still:
            log.warning("publish-language rewrite left %s post(s) in Hinglish", len(still))
        return posts

    def social_shape_brief(self, *, recent: list[str] | None = None,
                           announcement: bool = False,
                           target_len: int | None = None) -> str:
        """What a company's feed should read like. Shared, because both writers write one.

        Three things, and none of them is a template - a shape, not a script:

        The order of interest. A feed of nothing but our own announcements is a feed
        nobody follows, however well each post is written. Lead with what is true in the
        reader's world; arrive at us.

        What we have already said. Sameness is a property of the SET, and one generation
        cannot see the set - eight posts opened with the identical sentence because each
        call was blind to the last.

        What the neighbours are doing, when anyone has looked. Not to copy: to stay off
        ground they already own.
        """
        # The numbers this account actually has, and the same ones under_target will
        # measure against - see post_targets. Read from there rather than restated,
        # because when the brief and the check each carried their own figure, the brief
        # asked for 900 and nothing enforced anything above 450.
        caps = self.account_post_limits()
        bands = self.post_targets(target_len)
        lengths = ""
        for plat, label, shape in (
                ("twitter", "Twitter", " including hashtags"),
                ("linkedin", "LinkedIn", ", three or four short paragraphs - it is a "
                                         "place people actually read. Only the first "
                                         "line or two show before '...see more', so the "
                                         "FIRST LINE is one sentence under 150 "
                                         "characters that states the sharpest point - "
                                         "not a greeting, not a question, not a setup. "
                                         "A blank line between paragraphs. End on a "
                                         "real question or a clear next step, not a "
                                         "slogan"),
                ("instagram", "Instagram", "")):
            lo, hi = bands[plat]
            lengths += (f"  {label}: aim {lo}-{hi} characters{shape}. Never over "
                        f"{caps.get(plat, hi)}.\n")
        # A LENGTH THE FOUNDER NAMED IS NOT A SUGGESTION. It outranks our own band:
        # they can see where the post is going and we cannot.
        asked_line = (
            f"The founder asked for posts of about {target_len} characters. That is the "
            f"length to write, on every platform whose limit can hold it.\n"
            if target_len else "")
        # AN ANNOUNCEMENT GETS A DIFFERENT BRIEF. Kept as an exception inside the
        # content-first rule, it lost three times running: a reader who has never heard
        # of us does not need the state of the market, and the writer gave it to them
        # anyway because the rule above the exception was louder.
        if announcement:
            lead = (
                "SAY WHAT HAPPENED, FIRST. This post IS our news - a launch, or the "
                "first thing on an account nobody follows yet. Open with what we are and "
                "what just went live, plainly, in the first sentence. Do not warm up to "
                f"your own news with an observation about the industry.\n"
                "One thing per post. A launch post that lists every feature is a "
                f"brochure, and nobody reads the second half.\n"
            )
        else:
            lead = (
                "MOST POSTS SHOULD NOT BE ABOUT US. Lead with something true and useful "
                "in the world our buyers work in - what is changing in their field, what "
                "a new release means for them, what people get wrong - and let us arrive "
                "at the end, as what you would do about it. Ours is the last thought, "
                f"not the first.\n"
            )

        parts: list[str] = [
            lead
            + self.social_channel_brief() + "\n"
            # A CAP IS NOT A TARGET. "Twitter 280" told the writer where to stop and
            # nothing about where to aim: tweets came out at 114 characters of an
            # available 280, LinkedIn posts at 250 of an available 3000.
            + "WRITE TO THESE LENGTHS. Targets, not ceilings - a limit says where to "
              "stop, a target says where to aim.\n"
            + lengths
            + asked_line
            + "Short is only better when there is nothing more worth saying. A post far "
              "under its target is usually missing the example, the consequence, or the "
              f"reason a reader should care.\n"
            + "Anything you assert about the WORLD - a release, a number, what someone "
              "shipped - has to come from research in context, never from memory."
        ]
        parts.append(
            "MORE THAN ONE POST FOR THE SAME PLATFORM: each is a different post, not the "
            "same one reworded. Different first sentence, different point, different "
            "ending. A tagline or sign-off appears in one of them at most.")
        if recent:
            parts.append(
                "These are how our recent posts OPENED. Start differently - a different "
                "angle, a different first noun, a different shape of sentence. Repeating "
                "an opening is how separate posts read as one post sent again:\n"
                + "\n".join(f"- {o}" for o in recent))
        rivals = self.rival_read()
        if rivals:
            parts.append(
                "WHAT OUR RIVALS PUBLISH, and the opening we decided is ours:\n"
                + rivals
                + "\nDo not copy them. Use it to stay off ground they own and to take "
                  "the angle they are leaving alone.")
        return "\n\n".join(parts)

    def rival_read(self) -> str:
        """The competitor teardown, if one has been done. Empty is a normal answer."""
        try:
            from app.agents.marketing.social_media_manager import SocialMediaManager
            rows = self._memory.search_by_type(
                self.company_id, "what rivals publish and our opening",
                SocialMediaManager.RIVAL_POSTS_MEMORY_TYPE, limit=1)
            return (rows[0].get("content") or "").strip()[:1200] if rows else ""
        except Exception as e:
            log.debug(f"rival read unavailable: {e}")
            return ""

    def recent_post_openings(self, limit: int = 8) -> list[str]:
        """How our last posts began, from the calendar every writer's posts land on."""
        try:
            from app.db.client import supabase
            rows = (supabase.table("marketing_calendar_items")
                    .select("body,created_at")
                    .eq("company_id", self.company_id)
                    .order("created_at", desc=True)
                    .limit(limit * 3).execute()).data or []
        except Exception as e:
            log.debug(f"recent openings unavailable: {e}")
            return []
        seen: set = set()
        out: list[str] = []
        for r in rows:
            body = str(r.get("body") or "").strip()
            if not body:
                continue
            first = body.splitlines()[0].strip()
            # Compared on the opening clause: two posts beginning "Agentra - the
            # marketplace that turns..." and "...where..." are the same habit, and a
            # whole-line match would call them different.
            key = first[:60].lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(first[:120])
            if len(out) >= limit:
                break
        return out

    #: What a post on each platform should aim for, as (floor, ceiling) of the target
    #: band. Under the floor is not a failure - it is a post that left most of its room
    #: unused, which on LinkedIn is the difference between a thought and a slogan.
    # LinkedIn aims 700-1300, not 1000-1800. Below the old floor every post was sent to
    # grow_post, whose brief adds "the mechanism" - so in a set of three, all three grew
    # the same paragraph about how Alex routes work, and padding is also where outcomes
    # nobody measured got written in. A strong LinkedIn post is a hook that lands before
    # "see more" and one idea carried through; it rarely needs 1000 characters to do it.
    POST_TARGETS = {"twitter": (200, 260), "x": (200, 260),
                    "linkedin": (700, 1300), "instagram": (400, 900),
                    "facebook": (400, 900), "tiktok": (300, 700)}

    def post_targets(self, asked: int | None = None) -> dict:
        """Where a post should AIM on each platform, for THIS account.

        One source for every place a length is stated - the brief the writer reads and
        the check that measures what came back. They were separate constants and they
        drifted: the brief asked for 900-1500 while nothing complained above 450, so a
        633-character LinkedIn post cleared a 900 target in silence.

        A TARGET IS NOT A CAP, and only the target is open to being asked for. A founder
        who wants a longer post gets one. Nobody moves the ceiling here - founder or
        model - because a post over the platform's limit cannot be published at all.
        """
        caps = self.account_post_limits()
        bands: dict = {}
        for plat, (lo, hi) in self.POST_TARGETS.items():
            cap = caps.get(plat) or hi
            if asked and 0 < asked <= cap:
                # The founder's own number, as a band around it. A single figure is a
                # target nobody hits exactly, and a rewrite loop over one character is
                # noise.
                #
                # Only where the platform can hold it. Clamped instead, "write 1400"
                # became "Twitter: aim 280-280" - a band collapsed onto the ceiling,
                # which is both self-contradictory and a guaranteed over-limit rewrite.
                # A platform too small for their number keeps its own.
                lo, hi = int(asked * 0.9), int(asked * 1.15)
            elif plat in ("twitter", "x") and cap > self.POST_LIMITS.get("twitter", 280):
                # The one platform whose ceiling depends on what the account pays for.
                # Not a fraction of the cap: three-quarters of a Premium 25,000 asked
                # for an 18,000-character tweet. The extra room buys an argument
                # instead of a claim, not an essay.
                lo, hi = 700, min(1500, cap)
            bands[plat] = (min(lo, cap), min(hi, cap))
        return bands

    def grow_thin(self, posts: list, bands: dict, topic: str = "") -> list:
        """Bring every post that came back short up to the length it was asked for.

        One call per short post - see grow_post. Posts already inside their band are not
        sent anywhere, so a batch where only LinkedIn is short costs exactly one extra
        call.
        """
        out = list(posts or [])
        for i, p in enumerate(out):
            if not isinstance(p, dict):
                continue
            band = bands.get(str(p.get("platform") or "").strip().lower())
            if not band:
                continue
            if len(str(p.get("copy") or p.get("post_copy") or "")) < band[0]:
                out[i] = self.grow_post(p, band[0], topic=topic)
        return out

    def grow_post(self, post: dict, minimum: int, topic: str = "") -> dict:
        """Rewrite ONE post at the length it should have had.

        Given the whole batch and told which member was short, the writer left the short
        one at 596 characters and lengthened its neighbour to 767 - on a platform whose
        limit is 280. One post per prompt removes the choice.

        Returns the original unchanged if the rewrite comes back no longer than what it
        was given, which is the honest reading of a failed attempt.
        """
        copy = str(post.get("copy") or post.get("post_copy") or "")
        plat = post.get("platform") or "social"
        try:
            out = self._llm_json_ctx(
                f"This {plat} post is {len(copy)} characters long. It must be at least "
                f"{minimum}, and as written it leaves most of the platform's room "
                f"unused.\n"
                "Rewrite it in full at that length. Keep the point, the voice and the "
                "opening sentence. What is missing is usually the mechanism - how the "
                "thing actually works - the consequence for the reader, or the reason "
                f"they should care.\n"
                "THE EXTRA LENGTH COMES FROM THE CONTEXT, NEVER FROM INVENTION. Asked "
                "once for an example, a writer supplied a customer, a timeframe and a "
                "revenue figure, none of which had happened. If the context holds no "
                "example, explain the mechanism or the consequence instead - both are "
                "true and both take words. Do not pad with adjectives and do not repeat "
                f"a sentence you have already written.\n"
                f"The post:\n{copy}\n"
                'Return JSON: {"copy": str, "hashtags": str}',
                recall_query=f"social post {topic}",
                max_tokens=1800,
            ) or {}
        except Exception as e:
            log.warning(f"could not lengthen the {plat} post: {e}")
            return post
        grown = self.plain_social(out.get("copy"))
        if len(grown) <= len(copy):
            log.info(f"{plat} post came back no longer ({len(grown)} vs {len(copy)}) - "
                     f"keeping the original")
            return post
        merged = dict(post)
        merged["copy"] = grown
        tags = self.plain_social(out.get("hashtags"))
        if tags:
            merged["hashtags"] = tags
        return merged

    @staticmethod
    def merge_rewrite(original: list, rewritten: list, platforms) -> list:
        """Keep the rewrite only for the platforms it was asked about.

        A rewrite prompt names the posts that need changing and says to leave the rest
        alone. That held until it did not: told one LinkedIn post was short, the writer
        returned a 1000-character tweet as well, and the 280-character limit was found
        out at publish time. The prompt still asks - this makes the asking true.

        Matched per platform and in order, so two LinkedIn posts in one batch keep their
        own rewrites rather than both taking the first.
        """
        wanted = {str(p).strip().lower() for p in (platforms or [])}
        queues: dict = {}
        for p in rewritten or []:
            if not isinstance(p, dict):
                continue
            plat = str(p.get("platform") or "").strip().lower()
            if plat in wanted:
                queues.setdefault(plat, []).append(p)
        out: list = []
        for p in original or []:
            plat = (str(p.get("platform") or "").strip().lower()
                    if isinstance(p, dict) else "")
            queue = queues.get(plat)
            out.append(queue.pop(0) if queue else p)
        return out

    @classmethod
    def under_target(cls, posts: list, targets: dict | None = None) -> list[dict]:
        """Posts that came back under the room they had.

        The floor itself, with no discount. It was half, then four-fifths, and each
        time the slack quietly became the real target: against a 1000-character floor a
        post came back at 862 and passed, because 862 clears 800. A floor marked down by
        a fifth is not the floor, it is a different floor nobody chose. The band comes
        from the caller so the number enforced is the one the writer was asked for,
        including when the founder set it.
        """
        thin: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            plat = str(p.get("platform") or "").strip().lower()
            band = (targets or cls.POST_TARGETS).get(plat)
            if not band:
                continue
            length = len(str(p.get("copy") or p.get("post_copy") or ""))
            if length < band[0]:
                thin.append({"platform": p.get("platform"), "actual": length,
                              "target": band[0]})
        return thin

    def account_post_limits(self) -> dict:
        """Platform limits for THIS workspace: the defaults, with any override applied.

        A method rather than a constant because the answer is per company. Read once per
        call and never from a tool argument - a writer that can raise its own ceiling has
        no ceiling.
        """
        limits = dict(self.POST_LIMITS)
        try:
            from app.services.company.guardrail_service import GuardrailService
            rails = GuardrailService().get_guardrails(self.company_id) or {}
        except Exception as e:
            log.debug(f"post limit override unavailable: {e}")
            return limits
        for plat in ("twitter", "linkedin", "instagram", "facebook"):
            raw = rails.get(f"post_char_limit_{plat}")
            try:
                value = int(raw) if raw else 0
            except (TypeError, ValueError):
                continue
            if value > 0:
                limits[plat] = value
                if plat == "twitter":
                    limits["x"] = value
        return limits

    @classmethod
    def enforce_post_limits(cls, posts: list, limits: dict | None = None) -> list[dict]:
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
            cap = (limits or cls.POST_LIMITS).get(plat)
            if cap and len(joined) > cap:
                p["over_limit_by"] = len(joined) - cap
                over.append({"platform": p.get("platform"), "limit": cap,
                             "actual": len(joined), "over_by": len(joined) - cap})
        return over

    #: Where one sentence ends and the next begins, or a line break of any size. The
    #: separator is captured so re.split hands back the exact whitespace to rejoin with.
    _SENTENCE_SPLIT = re.compile(r"((?<=[.!?\u2026])[ \t]*\n+|(?<=[.!?\u2026])[ \t]+|\n+)")

    @classmethod
    def _published_length(cls, copy: str, tags: str) -> int:
        """Length as the platform counts it - see enforce_post_limits."""
        joined = copy if (not tags or tags.lower() in copy.lower()) else f"{copy}\n\n{tags}"
        return len(joined)

    @classmethod
    def fit_to_limit(cls, posts: list, limits: dict | None = None) -> list[dict]:
        """Cut whole sentences off the end until the post can actually be published.

        The last thing tried, after the rewrite has already had its turn. Nothing here is
        reworded and nothing is added: the only operation is removing text from the end,
        which cannot change what the sentences that remain mean.

        Hashtags are kept - they are cheap, they are the part a founder notices missing,
        and the rewrite prompt already says to cut the sentence rather than the tags. If a
        single sentence is itself longer than the whole allowance it is cut at the last
        word that fits, because a short post publishes and a long one does not.

        Returns one entry per post it touched, so the caller can say so out loud.
        """
        trimmed: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            plat = str(p.get("platform") or "").strip().lower()
            cap = (limits or cls.POST_LIMITS).get(plat)
            copy = str(p.get("copy") or "")
            tags = str(p.get("hashtags") or "")
            before = cls._published_length(copy, tags)
            if not cap or before <= cap:
                continue

            # CHEAPEST REMOVAL FIRST. A trailing hashtag costs about twelve characters
            # and says the least of anything in the post; a sentence costs sixty and
            # carries an idea. Over by one character, cutting the sentence was both the
            # larger loss and the wrong one.
            dropped_tags: list = []
            tag_list = tags.split()
            if len(tag_list) > 1 and tags.lower() not in copy.lower():
                keep = list(tag_list)
                floor_n = max(1, len(tag_list) // 2)
                while (len(keep) > floor_n
                       and cls._published_length(copy, " ".join(keep)) > cap):
                    dropped_tags.append(keep.pop())
                if cls._published_length(copy, " ".join(keep)) <= cap:
                    p["hashtags"] = tags = " ".join(keep)
                    p["char_count"] = str(cls._published_length(copy, tags))
                    p.pop("over_limit_by", None)
                    trimmed.append({"platform": p.get("platform"), "limit": cap,
                                    "was": before, "now": cls._published_length(copy, tags),
                                    "removed": " ".join(reversed(dropped_tags))[:300]})
                    continue
                # Not enough on its own - put them back and cut the caption instead.
                dropped_tags = []

            # The room the caption itself has, once the hashtags are paid for.
            room = cap - (0 if (not tags or tags.lower() in copy.lower())
                          else len(tags) + 2)

            # Ending on a full stop is the nicer cut, so it is tried first.
            bits = cls._SENTENCE_SPLIT.split(copy)
            whole = ""
            for i in range(0, len(bits), 2):
                sep = bits[i - 1] if i else ""
                candidate = whole + sep + bits[i]
                if cls._published_length(candidate.strip(), tags) <= cap:
                    whole = candidate
                else:
                    break
            whole = whole.strip()

            # And the most text that fits, ending at a word.
            part = copy[:max(room, 0)].rsplit(" ", 1)[0].rstrip(" ,;:-\u2014")
            if part and part[-1] not in ".!?\u2026":
                part += "."

            # NICER IS NOT THE SAME AS BETTER. A post whose first sentence is two words
            # has a sentence boundary right at the start, and taking it threw away four
            # hundred characters to save a full stop - 415 in, 13 out, under the cap and
            # no longer a post. The clean ending is worth having only while it is not
            # costing most of the room.
            kept = whole if len(whole) >= 0.7 * len(part) else part

            removed = copy[len(kept):].strip()
            p["copy"] = kept
            p["char_count"] = str(cls._published_length(kept, tags))
            p.pop("over_limit_by", None)
            trimmed.append({"platform": p.get("platform"), "limit": cap,
                            "was": before, "now": cls._published_length(kept, tags),
                            "removed": removed[:300]})
        return trimmed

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
        """The length to enforce: when the founder's request or the delegated task asks
        for one, the tool arg if the model passed it, else that asked-for number. When
        nobody gave a number, defer to any target a teammate already set for this asset
        - that is how the SEO brief's length reaches the writer (the rest of the brief
        flows through _guidance_block)."""
        # A length someone ASKED for. A number the writer picked for itself is not
        # one: a client brief with no length came through with word_count 1200 from
        # the model, and reaching it filled a good 900-word draft with padding - the
        # same "Do X; X does Y" line closing every section, a list split from its
        # lead-in, and a wrong fact (utility flag colours) stated as advice. The
        # writer's own number still sizes the draft; only an asked-for one is enforced.
        job = getattr(self, "_job", None)
        asked = words_from_task(getattr(job, "request", "") or "") or words_from_task(self._task)
        if asked:
            return parse_target_words(arg_value) or asked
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
        # An article with its own sections grows by ADDING to them. Rewritten whole to
        # reach a length, a draft written as short question sections came back with a
        # rule line between every section, a bold title card, em dashes and paragraphs
        # of five and six sentences - what it had been written without.
        if len(re.findall(r"(?m)^#{2,6}\s+\S", current)) >= 3:
            while n < floor and rounds < MAX_EXPAND_ROUNDS:
                grown = self._expand_by_adding(current, target - n)
                if not grown or count_words(grown) <= n:
                    log.warning(f"word-count expansion made no progress ({n}) - stopping")
                    break
                current, n = grown, count_words(grown)
                rounds += 1
            if n < floor:
                log.warning(f"word count short after {rounds} round(s): {n} vs target {target}")
            return current, rounds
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
                        "KEEP THE SHAPE. Paragraphs stay two or three sentences: new substance "
                        "goes in as a further short paragraph, a list item or an FAQ answer, never "
                        "by stretching a paragraph long - long, evenly flowing paragraphs are "
                        "what reads as machine-written. Lists stay lists.\n"
                        "WEAVE, DON'T BOLT ON. Build on the sections that are already there. Do NOT "
                        "append labelled add-on blocks - no 'Deeper look:', 'Further insight:', "
                        "'Additional nuance:', 'Deeper perspective:', 'Why it matters:'. Those "
                        "captions are the seam where padding got stapled to the draft, and they are "
                        "the loudest bot tell in the piece. The expanded version must read as though "
                        "it was written at this length the first time.\n"
                        "Keep the existing structure, headings, facts and voice intact. Keep it "
                        "sounding human: one point per sentence, most under 15 words and none "
                        "over 25, and no phrasing that is there for register "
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

    def _expand_by_adding(self, text: str, need: int) -> str | None:
        """The article with new material inserted where it belongs, every existing
        word left as it was. The model returns only the additions, each anchored to the
        line it follows; None when nothing could be placed."""
        data = self._editor_json(
            "You are lengthening your own article by ADDING to it, never rewriting it: "
            "the article stays exactly as it is, and you return only new material and "
            "where it goes. Add real substance a reader of this article needs: a further "
            "step or check, a cost to plan for, a mistake to avoid, a question they still "
            "have. Deepen the thin sections; leave the full ones alone. Each addition "
            "matches the article's shape: short paragraphs of two or three sentences, "
            "most sentences under 15 words; list items in the form the article's lists "
            "use; new FAQ questions with their answers; or a new section under a question "
            "heading at the article's heading level. No new numbers, prices, percentages, "
            "timelines, names, credentials or claims about any company that the article "
            "does not already support. An addition never announces itself: no caption or "
            "label line, no second FAQ heading - a new FAQ question goes after an "
            "existing answer. A list item joins a list only if it is the same kind of "
            "item as the others there. Nothing goes after the article's closing lines. "
            "No rule lines."
            "\nReturn JSON: {\"additions\": [{\"after\": str (the exact last sentence of "
            "the paragraph, list item or answer the addition follows, copied from the "
            "article), \"markdown\": str}]}",
            f"The article needs about {need} more words.\n\nARTICLE:\n{text}",
            max_tokens=5000)
        def norm(h: str) -> str:
            return re.sub(r"[^a-z0-9 ]+", "", h.lower()).strip()

        placed = 0
        for add in data.get("additions") or []:
            if not isinstance(add, dict):
                continue
            md = self._strip_rule_lines(str(add.get("markdown") or "").strip())
            span = self._locate_once(text, str(add.get("after") or "").strip()) \
                if len(str(add.get("after") or "").strip()) >= 12 else None
            if not md or span is None:
                continue
            # Measured on the first additive run: a second "### FAQ", a "**FAQ Update**"
            # line, "**Additional step: Erosion control:**" and blocks placed after the
            # closing call to action. Each is the seam of a bolt-on, so each is refused.
            heads = {norm(h) for h in re.findall(r"(?m)^#{1,6}\s+(.+)$", text)}
            if any(norm(h) in heads for h in re.findall(r"(?m)^#{1,6}\s+(.+)$", md)):
                continue
            first = md.split("\n", 1)[0].strip()
            cap = re.match(r"\*\*([^*]+)\*\*", first)
            if cap and not first.startswith(("- ", "* ")) and not cap.group(1).strip().endswith("?"):
                continue
            if "\n\n" not in text[span[1]:].strip():
                continue
            line_end = text.find("\n", span[1])
            line_end = len(text) if line_end < 0 else line_end
            line = text[text.rfind("\n", 0, span[0]) + 1:line_end]
            if md.startswith(("- ", "* ")) and line.lstrip().startswith(("- ", "* ")):
                # A list item goes into the list, right under the item it follows.
                at, sep = line_end, "\n"
            else:
                block_end = text.find("\n\n", span[1])
                at, sep = (len(text) if block_end < 0 else block_end), "\n\n"
            text = text[:at] + sep + md + text[at:]
            placed += 1
        return text if placed else None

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
    def _unbold_keywords(text: str, keywords: list) -> str:
        """A keyword is ordinary prose. Set in bold it reads as stuffing - the exact look
        a keyword brief exists to avoid - so any bold or italic around one comes off."""
        for k in keywords or []:
            k = str(k).strip()
            if k:
                text = re.sub(r"(\*\*|__|\*|_)(" + re.escape(k) + r")\1", r"\2", text,
                              flags=re.I)
        return text

    #: Longest piece the editor reads in one call.
    _EDITOR_CHARS = 16000

    @staticmethod
    def _locate_once(text: str, find: str) -> tuple[int, int] | None:
        """Where `find` sits in `text`, ignoring markdown emphasis and spacing - or None
        unless it matches exactly once. The editor quotes prose, not markup: four of its
        right edits were dropped because the article said "**Ready to start...**" and
        the quote said "Ready to start...". Once, or not at all, still holds."""
        if text.count(find) == 1:
            i = text.find(find)
            return i, i + len(find)
        tokens = find.split()
        if not tokens:
            return None
        # The editor also quotes with its own characters: it writes "tear‑down" with a
        # non-breaking hyphen where the article, already cleaned, has a plain one. Any
        # hyphen matches any hyphen, any quote any quote.
        def token_rx(tok: str) -> str:
            rx = re.escape(tok.strip("*_"))
            rx = re.sub(r"(\\-|‐|‑|‒)", "[-‐‑‒]", rx)
            rx = re.sub(r"(\\'|'|’|‘)", "['‘’]", rx)
            return re.sub(r'(\\"|"|“|”)', '["“”]', rx)
        gap = r"[*_]{0,3}\s+[*_]{0,3}"
        pattern = r"[*_]{0,3}" + gap.join(token_rx(t) for t in tokens) + r"[*_]{0,3}"
        found = list(re.finditer(pattern, text))
        if len(found) != 1:
            return None
        return found[0].start(), found[0].end()

    def _editor_company_names(self, sources: str) -> list[str]:
        """Companies a piece can make claims about: ours, and a client's from its CLIENT
        block ("Title: NCA Excavating | Local ..." -> "NCA Excavating", and its first word
        "NCA", which is how articles tend to refer back to it)."""
        names: list[str] = []
        try:
            ours = (self._company_name() or "").strip()
            if ours:
                names.append(ours)
        except Exception:
            pass
        m = re.search(r"(?m)^Title:\s*([^|\-–—\n]+)", sources or "")
        if m and m.group(1).strip():
            client = m.group(1).strip()
            names.append(client)
            first = client.split()[0]
            if len(first) >= 3 and first.lower() not in {"the", "local", "best"}:
                names.append(first)
        return list(dict.fromkeys(names))

    def _editor_pass(self, text: str, sources: str, keywords: list | None = None) -> str:
        """Fix what a careful editor would, in three short reads rather than one long one.

        One call over the whole article missed most of it: across runs it caught two of
        five invented claims, then none, and never a heading written "Overlook Utility
        Disconnections" beside "Ignoring Permitting Requirements". Short inputs are read
        closely, so each job gets its own: every sentence about a company, checked against
        the sources one by one; the headings, as a list; then the whole piece for grammar
        and keyword sentences that read bolted on. Everything comes back as exact edits,
        applied only when the quoted text is found once and no keyword is lost. Never
        raises: whatever part fails, the text goes through as it was.
        """
        if not text or len(text) < 600 or len(text) > self._EDITOR_CHARS:
            return text
        counts = {"claim": 0, "heading": 0, "grammar": 0, "split": 0}
        text = self._editor_claims(text, sources, keywords, counts)
        text = self._editor_headings(text, counts)
        text = self._editor_general(text, sources, keywords, counts)
        text = self._editor_sentences(text, keywords, counts)
        text = self._break_long_paragraphs(text, counts)
        if any(counts.values()):
            log.info(f"editor pass applied: {counts}")
        return text

    def _editor_json(self, system: str, user: str, max_tokens: int = 2500,
                     *, strong: bool = False) -> dict:
        """One editor read as JSON. `strong` asks a stronger model first: judging claims
        against sources is where the default model was lenient - on a client article it
        passed an invented author, invented equipment and invented site practices."""
        import json as _json

        def _parse(resp) -> dict | None:
            raw = (resp.choices[0].message.content or "").strip()
            i, j = raw.find("{"), raw.rfind("}")
            try:
                data = _json.loads(raw[i:j + 1]) if i >= 0 and j > i else None
            except ValueError:
                return None
            return data if isinstance(data, dict) else None

        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            from app.agents.ceo.agent import _llm_call, _llm_call_resilient
            if strong:
                # The stronger model thinks before it answers and the thinking counts
                # against max_tokens: at the default budget it stopped mid-JSON on 13
                # sentences. A reply that does not parse falls through to the default.
                try:
                    data = _parse(_llm_call(True, provider_override="gemini",
                                            messages=messages, temperature=0.1,
                                            max_tokens=max_tokens * 4))
                    if data is not None:
                        return data
                    log.info("strong editor read did not parse, using the default")
                except Exception as e:
                    log.info(f"strong editor read unavailable, using the default: {e}")
            data = _parse(_llm_call_resilient(messages=messages, temperature=0.1,
                                              max_tokens=max_tokens))
            return data or {}
        except Exception as e:
            log.warning(f"editor read skipped: {e}")
            return {}

    def _apply_edit(self, text: str, find: str, repl: str, keywords: list | None) -> str | None:
        """The text with one edit made, or None when it cannot be made safely."""
        if len(find) < 6:
            return None
        span = self._locate_once(text, find)
        if span is None:
            log.info(f"editor edit skipped (no single match): {find[:80]!r}")
            return None
        repl = repl.replace("‑", "-").replace("‐", "-")
        candidate = text[:span[0]] + repl + text[span[1]:]
        # An edit may not cost a keyword the founder asked for. Measured: an editor
        # cutting a "bolted-on" sentence took the only mention of the TARGET keyword
        # with it, undoing the keyword pass that had just put it there.
        if keywords and (len(self._missing_keywords(candidate, keywords))
                         > len(self._missing_keywords(text, keywords))):
            log.info(f"editor edit skipped (would remove a keyword): {find[:80]!r}")
            return None
        return candidate

    def _company_sections(self, text: str, sources: str) -> list[tuple[str, list[str]]]:
        """Each section that names a company this piece can make claims about, as its
        heading and its sentences in order. Picking sentences by name plus a following
        pronoun missed most of what a client article invented: "The team uses
        industrial-grade vacuums" sat in a list item below the named sentence, "This
        reduces landfill fees" and "A site supervisor monitors compliance" opened with
        neither, and the invented author stood before the company name in the bio. And
        a sentence read alone is not a claim - "The team uses..." only is one beside the
        sentence that says whose team. Sections that never name the company are general
        advice and are left alone."""
        names = [n.lower() for n in self._editor_company_names(sources) if n]
        if not names:
            return []
        out, seen = [], set()
        for section in re.split(r"(?m)^(?=#{1,6}\s)", text):
            if not any(n in section.lower() for n in names):
                continue
            first = section.strip().split("\n", 1)[0]
            heading = first.lstrip("#").strip() if first.startswith("#") else ""
            sentences = []
            for s in re.split(r"(?<=[.!?])\s+|\n+", section):
                s_clean = s.strip()
                if len(s_clean) >= 12 and not s_clean.startswith("#") \
                        and s_clean.strip("-* ") and s_clean not in seen:
                    seen.add(s_clean)
                    sentences.append(s_clean)
            if sentences:
                out.append((heading, sentences))
        return out

    def _editor_claims(self, text: str, sources: str, keywords, counts: dict) -> str:
        sentences, listing = [], []
        for heading, group in self._company_sections(text, sources):
            listing.append(f"[Section: {heading or 'opening'}]")
            for s in group[:max(0, 70 - len(sentences))]:
                sentences.append(s)
                listing.append(f"{len(sentences)}. {s}")
        if not sentences:
            return text
        data = self._editor_json(
            "You check claims about companies before a piece is published. The numbered "
            "sentences are grouped by the section they sit in; read each in its section, "
            "because \"the team\", \"the crew\", \"they\", \"we\", \"this\" or a byline "
            "after the company is named speak for the company. For EACH numbered "
            "sentence: does the SOURCES support everything it says about the company - "
            "each service it lists, who works there, how it works, what it charges, what "
            "it achieved? A listed service counts only if the SOURCES name it for that "
            "company (or a plain synonym of one they name). A person the SOURCES do not "
            "name is never named, as author or staff; equipment, methods, billing and "
            "practices the SOURCES do not describe are not the company's to claim. General "
            "advice that claims nothing about the company is supported. For a sentence "
            "that is not fully supported, give a rewrite that keeps its point and says "
            "only what the SOURCES support - drop each unsupported item, or make it "
            "general advice that names no company. Advice to the reader is rewritten as "
            "advice, never dropped: a section emptied of its advice leaves an orphan line "
            "under its heading. \"\" only for a sentence that is nothing but an "
            "unsupported claim about the company. Keep markdown such as ** as it is. Keep "
            "these phrases wherever they "
            "appear: " + ("; ".join(map(str, keywords or [])) or "none")
            + ".\nReturn JSON: {\"verdicts\": [{\"n\": int, \"supported\": bool, "
            "\"rewrite\": str}]} with one entry per sentence; rewrite is \"\" when "
            "supported.",
            f"SOURCES:\n{(sources or '(none)')[:24000]}\n\nSENTENCES:\n" + "\n".join(listing),
            max_tokens=6000, strong=True)
        for v in data.get("verdicts") or []:
            if not isinstance(v, dict) or v.get("supported") is not False:
                continue
            try:
                s = sentences[int(v.get("n")) - 1]
            except (TypeError, ValueError, IndexError):
                continue
            new = self._apply_edit(text, s, str(v.get("rewrite") or "").strip(), keywords)
            if new is not None:
                text, counts["claim"] = new, counts["claim"] + 1
        return text

    def _editor_headings(self, text: str, counts: dict) -> str:
        lines = text.split("\n")
        idx = [i for i, ln in enumerate(lines) if re.match(r"#{2,6}\s", ln.strip())]
        if len(idx) < 2:
            return text
        heads = [lines[i].strip() for i in idx]
        # NAME THE FORM, THEN JUDGE IT. Asked only to "correct what is wrong", the same
        # model fixed a bare-verb heading in one run and passed it in the next. Made to
        # state each heading's grammatical form first, it has to look at every one.
        data = self._editor_json(
            "Proofread these article subheadings. For EACH one, first name its form - "
            "\"gerund\" (starts with an -ing verb), \"noun\" (a noun phrase), \"bare_verb\" "
            "(starts with a verb in its base form), or \"other\" - and whether it is "
            "grammatical. A heading is WRONG when it is ungrammatical, or when it is a "
            "bare_verb while its siblings share another form: it then reads as an "
            "instruction, not a topic. Give a correction ONLY for a wrong heading, changing "
            "the fewest words, keeping its meaning and any keyword. A heading that reads "
            "well stays exactly as it is - never rephrase for uniformity alone.\n"
            "Return JSON: {\"headings\": [{\"n\": int, \"form\": str, \"wrong\": bool, "
            "\"fix\": str}]} - one entry per heading, in order; \"fix\" is empty unless wrong.",
            "\n".join(f"{n}. {h.lstrip('#').strip()}" for n, h in enumerate(heads, 1)),
            max_tokens=1600)
        for entry in data.get("headings") or []:
            if not isinstance(entry, dict) or not entry.get("wrong"):
                continue
            try:
                k = int(entry.get("n")) - 1
                i, old = idx[k], heads[k]
            except (TypeError, ValueError, IndexError):
                continue
            # The level comes from the article, not the reply: asked for text, a model
            # returns text, and a check that the reply kept "###" rejected every fix.
            level = re.match(r"#+", old).group(0)
            new = str(entry.get("fix") or "").strip().lstrip("#").strip()
            if new and new != old.lstrip("#").strip():
                lines[i] = f"{level} {new}"
                counts["heading"] += 1
        return "\n".join(lines)

    def _editor_general(self, text: str, sources: str, keywords, counts: dict) -> str:
        """Grammar and bolted-on keyword sentences, paragraph by paragraph.

        Handed the whole article, the editor let "Overlook these details can lead to
        costly delays" through in two production runs - a sentence that does not parse,
        in the opening paragraph. Numbered paragraphs are read one by one, the way the
        claims list is, and only the paragraphs that need a fix come back.
        """
        paras = [p for p in re.split(r"\n\s*\n", text)
                 if len(p.strip()) > 40 and not p.strip().startswith("#")][:40]
        if not paras:
            return text
        data = self._editor_json(
            "You are the final copy editor. Read EACH numbered paragraph and correct only "
            "real errors: GRAMMAR (a sentence without a proper subject or verb, agreement, "
            "articles, a sentence that does not parse) and BOLTED-ON (a sentence or clause "
            "that exists only to hold a keyword - merge it into its neighbour). Change the "
            "fewest words; keep meaning, facts, markdown and length. Do not mark your "
            "changes - no bold or italics added. No edits for style you merely prefer. "
            "Keep these phrases present: "
            + ("; ".join(map(str, keywords or [])) or "none")
            + ".\nReturn JSON: {\"fixes\": [{\"n\": int, \"paragraph\": str}]} - only for "
            "paragraphs you changed, each returned whole; empty when all are clean.",
            "\n\n".join(f"[{n}] {p.strip()}" for n, p in enumerate(paras, 1)),
            max_tokens=4000)
        for fx in data.get("fixes") or []:
            if not isinstance(fx, dict):
                continue
            try:
                old = paras[int(fx.get("n")) - 1].strip()
            except (TypeError, ValueError, IndexError):
                continue
            new_p = str(fx.get("paragraph") or "").strip()
            # Asked to fix "Overlook these details", it returned "**Overlooking** these
            # details" - the correction marked like a tracked change. Emphasis a paragraph
            # did not have before the fix is not part of the fix.
            if "**" not in old and "**" in new_p:
                new_p = new_p.replace("**", "")
            # A fix, not a rewrite: a paragraph that grows or shrinks by more than a
            # quarter was rewritten, and that is not this pass's job.
            if not new_p or new_p == old or not (0.75 <= len(new_p) / max(1, len(old)) <= 1.25):
                continue
            new = self._apply_edit(text, old, new_p, keywords)
            if new is not None:
                text, counts["grammar"] = new, counts["grammar"] + 1
        return text

    _LONG_SENTENCE_WORDS = 25

    @classmethod
    def _sentences_of(cls, block: str) -> list[str]:
        """The sentences of a block, line by line - a bolded question and its answer on
        the next line are two sentences, not one."""
        return [s.strip() for line in block.split("\n")
                for s in re.split(r"(?<=[.!?])\s+", line.strip()) if s.strip()]

    @classmethod
    def _long_sentences(cls, block: str) -> int:
        return sum(1 for s in cls._sentences_of(block)
                   if len(s.split()) > cls._LONG_SENTENCE_WORDS)

    def _editor_sentences(self, text: str, keywords, counts: dict) -> str:
        """Split the long sentences, one sentence at a time.

        Measured against the client's own human-written article on the same topic -
        low on ZeroGPT where ours scored 98.6% AI - the gap was not vocabulary but
        length: its sentences averaged 10.5 words, 2 of 83 over 25; ours averaged 22,
        23 of 57 over 25. Asked in the brief for mostly short sentences, the draft still
        came back long, so long sentences are found by counting. Each goes back on its
        own and only it is replaced: handed whole paragraphs to split, the model dropped
        FAQ questions, echoed its "[1]" numbering into the text, repeated one line three
        times and turned a list into "First... Next... Then...".
        """
        for _ in range(2):
            longs = []
            for block in re.split(r"\n\s*\n", text):
                if block.strip().startswith("#"):
                    continue
                for s in self._sentences_of(block):
                    if len(s.split()) > self._LONG_SENTENCE_WORDS and s not in longs:
                        longs.append(s)
            before = counts["split"]
            for i in range(0, min(len(longs), 40), 8):
                text = self._split_batch(text, longs[i:i + 8], keywords, counts)
            if counts["split"] == before:
                break
        return text

    _ABBREV_END = re.compile(r"(?:\b[A-Za-z]\.|\b(?:e\.g|i\.e|etc|vs|approx|[ap]\.m|Mr|Mrs|Ms|Dr|St|No))\.?$")

    def _break_long_paragraphs(self, text: str, counts: dict) -> str:
        """Prose paragraphs of more than three sentences, broken at sentence ends into
        paragraphs of two or three. No word changes - only where the blank lines go.

        The client's human-written article ran 2.1 sentences to a paragraph; asked for
        two or three, ours shipped paragraphs of seven and eight, because every whole-
        article rewrite (the humaniser, a length pass) merges short paragraphs back
        together. Only line breaks move, so this is done by rule, last.

        A paragraph written one sentence per line renders as one paragraph, so those
        lines are joined first - a production draft came back that way from the
        humaniser, four "paragraphs" of four one-line sentences each."""
        def plain(ln: str) -> bool:
            s = ln.strip()
            return bool(s) and not s.startswith(("#", "-", "*", ">", "|", "+")) \
                and not re.match(r"\d+[.)]\s", s)

        joined: list[str] = []
        for line in text.split("\n"):
            if joined and plain(line) and plain(joined[-1]):
                joined[-1] = f"{joined[-1].rstrip()} {line.strip()}"
            else:
                joined.append(line)
        out = []
        for line in joined:
            s = line.strip()
            if not s or s.startswith(("#", "-", "*", ">", "|", "+")) or re.match(r"\d+[.)]\s", s):
                out.append(line)
                continue
            parts, cur = [], ""
            for piece in re.split(r"(?<=[.!?])\s+(?=[\"'“(A-Z0-9])", s):
                cur = f"{cur} {piece}".strip() if cur else piece
                # "U.S." or "e.g." is not a sentence end.
                if not self._ABBREV_END.search(cur):
                    parts.append(cur)
                    cur = ""
            if cur:
                parts.append(cur)
            if len(parts) <= 3:
                out.append(line)
                continue
            groups, i = [], 0
            while i < len(parts):
                left = len(parts) - i
                size = 2 if left in (2, 4) else 3
                groups.append(" ".join(parts[i:i + size]))
                i += size
            out.append("\n\n".join(groups))
            counts["paragraph"] = counts.get("paragraph", 0) + 1
        return "\n".join(out)

    def _split_batch(self, text: str, longs: list[str], keywords, counts: dict) -> str:
        data = self._editor_json(
            # No keyword list here: told to "keep these phrases present", the model wrote
            # them INTO its splits ("damage demolition and excavation services later").
            # A keyword the sentence already held is protected by _apply_edit.
            "Each numbered sentence is too long for a web page read on a phone. Rewrite "
            "it as two or three sentences, each making one point: most under 15 words, "
            "none over 25. Split where it joins two points - at a semicolon, a 'which' or "
            "'while', a second clause after a comma. Every new sentence is complete and "
            "reads naturally on its own; where chopping a clause off would leave a "
            "fragment, restructure it instead. Keep every fact, the order and the wording "
            "where you can; add nothing and repeat nothing. Cut only connecting words the "
            "split leaves idle. Add no markdown: a leading '- ' or **label** the sentence "
            "already has stays at its start, and nothing else gets one.\nReturn JSON: {\"splits\": [{\"n\": int, \"text\": str}]} with one "
            "entry per sentence, the text without its number.",
            "\n".join(f"{n}. {s}" for n, s in enumerate(longs, 1)),
            max_tokens=4000)
        for sp in data.get("splits") or []:
            if not isinstance(sp, dict):
                continue
            try:
                old = longs[int(sp.get("n")) - 1]
            except (TypeError, ValueError, IndexError):
                continue
            new_s = re.sub(r"^\[?\d+[\].]\s+", "", " ".join(str(sp.get("text") or "").split()))
            if "**" not in old and "**" in new_s:
                new_s = new_s.replace("**", "")
            # Markup the sentence did not have is not part of splitting it: told to keep
            # a leading "- ", the model put one on every piece, mid-paragraph.
            lead = re.match(r"[-*]\s+", old)
            new_s = re.sub(r"(?:^|(?<=[.!?]))\s*[-*]\s+(?=\S)", " ", new_s).strip()
            new_s = (lead.group(0) if lead else "") + new_s
            # A split, not a rewrite: the words stay, give or take the joins; and it
            # counts only if it left fewer long sentences than it found.
            if not new_s or not (0.7 <= len(new_s) / max(1, len(old)) <= 1.2) \
                    or self._long_sentences(new_s) >= self._long_sentences(old):
                continue
            new = self._apply_edit(text, old, new_s, keywords)
            if new is not None:
                text, counts["split"] = new, counts["split"] + 1
        return text

    @staticmethod
    def _missing_keywords(text: str, keywords: list) -> list[str]:
        """Keywords not in the text, compared the way a search engine would: case- and
        hyphen-insensitive, so "tear-down" and "tear‑down" are one word."""
        def norm(s: str) -> str:
            s = (s or "").lower().replace("‑", "-").replace("‐", "-")
            return re.sub(r"\s+", " ", s)
        body = norm(text)
        return [k for k in keywords if norm(str(k)).strip() and norm(str(k)).strip() not in body]

    def _work_in_keywords(self, text: str, keywords: list) -> str:
        """Add each missing keyword once, where it fits; leave everything else alone.

        One pass, and only for what is missing. The result is kept only if it now holds
        more of the keywords and has not lost length - a revision that drops a section to
        fit a phrase in is worse than the phrase missing."""
        missing = self._missing_keywords(text, keywords)
        if not missing or len(text) < 400:
            return text
        try:
            from app.agents.base import llm
            resp = llm([
                {"role": "system", "content":
                    "You edit a finished article. Work each phrase below into it exactly as "
                    "written, once, inside a sentence where it genuinely belongs - usually by "
                    "adjusting a sentence that already talks about that thing. The sentence "
                    "around it must stay grammatical: adjust its articles and verbs to fit "
                    "the phrase (never 'a seasoned residential demolition contractors'). No "
                    "bold, italics or quotes around it - it is ordinary prose. Never add a "
                    "sentence whose only job is to hold the phrase, a list of keywords, or a "
                    "new section. Change nothing else: same headings, order, facts and length "
                    "give or take a sentence. Return the whole article in markdown and "
                    "nothing else."},
                {"role": "user", "content":
                    "PHRASES TO WORK IN:\n" + "\n".join(f"- {k}" for k in missing)
                    + f"\n\nARTICLE:\n{text}"},
            ], None, 0.3, max_tokens=7000)
            revised = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"keyword pass skipped: {e}")
            return text
        revised = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", revised).strip()
        still = self._missing_keywords(revised, keywords)
        if len(revised) < len(text) * 0.92 or len(still) >= len(missing):
            log.info(f"keyword pass not kept ({len(still)} still missing, "
                     f"{len(revised)} vs {len(text)} chars)")
            return text
        log.info(f"keyword pass: worked in {len(missing) - len(still)} of {len(missing)}")
        return revised

    @staticmethod
    def _strip_rule_lines(text: str) -> str:
        """No horizontal rules. A rule between every section is a generator's habit,
        not a publisher's: told not to, the model still put eleven into one article,
        and a rewrite put them back into a draft that had none. Headings already divide
        the page."""
        if not text:
            return text
        text = re.sub(r"(?m)^[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*(?:\n|$)", "", text)
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    @staticmethod
    def _strip_em_dashes(text: str) -> str:
        """Remove the em/en dash CHARACTER deterministically - it is the clearest AI tell.
        A numeric range keeps a hyphen (2020-2021); everywhere else the dash was standing
        in for a comma or a full stop, so that is what it becomes. Cleans up the doubled
        punctuation that a blind swap would leave behind."""
        if not text:
            return text
        # Look-alike hyphens become the plain one. A model writes "tear‑down" with a
        # NON-BREAKING hyphen (U+2011) - 33 of them in one article - and that is not the
        # same text as the keyword "tear-down": search, copy-paste and every keyword check
        # read it as a different word.
        text = text.replace("‑", "-").replace("‐", "-").replace("­", "")
        if "—" not in text and "–" not in text:
            return text
        # numeric range: 2020—2021, 10–20  -> hyphen
        text = re.sub(r"(?<=\d)\s*[—–]\s*(?=\d)", "-", text)
        # a list set off by a PAIR of dashes -> brackets. Turned into commas it ran into
        # the sentence around it: "point solutions, copy generators, SEO tools, each with
        # its own login" reads as one list that never ends.
        text = re.sub(r"\s*[—–]\s*([^—–.!?\n]*,[^—–.!?\n]*?)\s*[—–]\s*", r" (\1) ", text)
        # A pair around a phrase with no comma in it is an aside - commas, not colons.
        # Left to the single-dash rule below, "Each detail - from permits to budget -
        # acts" became "Each detail: from permits to budget: acts".
        text = re.sub(r"\s*[—–]\s*([^—–.!?\n,]{2,}?)\s*[—–]\s*", r", \1, ", text)
        # a dash already sitting next to sentence punctuation: drop it, keep the mark
        text = re.sub(r"\s*[—–]\s*([.,;:!?])", r"\1", text)
        text = re.sub(r"([.,;:!?])\s*[—–]\s*", r"\1 ", text)
        # A single dash that opens an explanation or a list is a colon, not a comma. As a
        # comma it broke the sentence: "into real departments, marketing, sales, and soon
        # HR" reads as a list of four things, one of them "real departments". Only a dash
        # before a joining word ("fast - but costly") is a comma.
        text = re.sub(
            r"\s*[—–]\s*(?=(?:but|and|or|so|yet|which|while|because|though|although|"
            r"whereas|then)\b)", ", ", text, flags=re.I)
        text = re.sub(r"\s*[—–]\s*", ": ", text)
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
        # The same test on the DRAFT side. Counted from every capitalised word, three
        # sentences opening "Proper ..." read as a name misspelt from the client's
        # "Property", and each was "corrected" into "Property cleanup". Sentence-initial
        # capitals are grammar and title-case headings are style; and a word the draft
        # also writes in lowercase is vocabulary, not a name.
        names = Counter()
        for line in text.split("\n"):
            s = line.strip()
            if s.startswith("#") or re.fullmatch(r"\*\*[^*]+\*\*:?", s):
                continue
            for m in re.finditer(r"\b[A-Z][A-Za-z]{4,}\b", line):
                before = line[:m.start()].rstrip().rstrip("*_\"'“(")
                if before and before[-1] not in ".!?:":
                    names[m.group(0)] += 1
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for word, n in names.items():
            low = word.lower()
            if n < 2 or low in seen or low in ref or re.search(rf"\b{low}\b", text):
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
                       target_words: int | None = None, sources: str | None = None,
                       keywords: list | None = None) -> dict | None:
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
        scored_final = final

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

        # Keywords the founder named, checked by counting rather than trusted to the
        # brief. Asked for five secondary keywords, a draft used four; the missing one is
        # worked in here, before the style and dash passes so its sentence is cleaned too.
        if keywords:
            final = self._work_in_keywords(final, keywords)
            # A second pass only for what the first left out - measured, one pass placed
            # three of four and the fourth shipped missing.
            if self._missing_keywords(final, keywords):
                final = self._work_in_keywords(final, keywords)
            final = self._unbold_keywords(final, keywords)
            report["final"] = final
        report["keywords_missing"] = self._missing_keywords(final, keywords or [])

        # An editor's last read, as exact edits rather than a rewrite: claims about any
        # company that the sources do not hold, grammar, and keyword sentences that read
        # bolted on. Measured on a client article: it gave the client "a multidisciplinary
        # team of civil engineers and geotechnical technicians" found nowhere on their
        # site, and the claims critic never saw it - it only judges copy for our own brand.
        final = self._editor_pass(final, src or "", keywords)
        report["keywords_missing"] = self._missing_keywords(final, keywords or [])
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
        final = self._strip_rule_lines(self._strip_em_dashes(final))
        report["final"] = final
        # Expansion and style edits can change the detector result. Never attach
        # a passing score for an earlier draft to different delivered text.
        if final != scored_final:
            measurement = self._quality.measure_final(final)
            report.update(measurement)
            report["passed"] = bool(measurement["ai_target_met"]
                                    and report.get("humanise_rounds") and not report.get("error"))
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
            "social_post": ("someone who knows the field posting in their own feed - plain "
                            "words, specific, no guru voice, no motivational wrap-up"),
        }.get(destination, "natural and human")
        try:
            from app.agents.base import llm
            resp = llm(
                [{"role": "system", "content":
                    f"Rewrite each piece to read like {tone}. Keep the meaning, the offer and "
                    "any real facts EXACTLY. Contractions, short sentences, no corporate voice, "
                    "no 'I hope this email finds you well', no 'I wanted to reach out'. Do NOT "
                    "invent names, numbers, companies or results.\n"
                    "Keep each piece about the same length, its line breaks, any links and "
                    "hashtags, and its language and script - a Hindi piece stays Hindi.\n"
                    "No em dashes or en dashes.\n"
                    "Vary the pieces - if every one opens the same way it reads generated, which "
                    "is the whole problem you are solving. No two pieces may start with the same "
                    "words.\n"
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

    #: "Not an ad", "useful for founders", "teach" - the founder asking for posts that are
    #: not about us. That outranks the announcement brief, whose first rule is to open
    #: with our news: told "mostly useful for founders, not ads about us" for a launch
    #: week, all three posts opened "Early-access launch is live: Zavorik...".
    _NOT_ABOUT_US_RE = re.compile(
        r"\bnot (?:an? )?(?:ads?|adverts?|advertisements?|pitch\w*|promo\w*|sales\w*)\b"
        r"|\bnot about us\b|\buseful for\b|\bvalue[- ]first\b|\beducational\b"
        r"|\bteach\w*\b|\blessons?\b",
        re.I)

    @classmethod
    def brief_rules_out_announcement(cls, text: str) -> bool:
        return bool(cls._NOT_ABOUT_US_RE.search(text or ""))

    #: How to get the product is the other thing a post invents. A waitlist on a product
    #: with open sign-up sends every reader who acts on the post to something that does
    #: not exist. Kept only when our own sources mention one.
    _WAITLIST_RE = re.compile(r"\bwait[\s-]?list\b", re.I)

    @staticmethod
    def _drop_sentences(text: str, needles: list[str]) -> tuple[str, list[str]]:
        """Remove every sentence containing one of `needles`; keep paragraph breaks."""
        removed: list[str] = []
        paras: list[str] = []
        for para in (text or "").split("\n"):
            keep = []
            for sent in re.split(r"(?<=[.!?])\s+", para):
                if sent.strip() and any(n and n in sent for n in needles):
                    removed.append(sent.strip())
                else:
                    keep.append(sent)
            paras.append(" ".join(keep).rstrip())
        out = re.sub(r"\n{3,}", "\n\n", "\n".join(paras)).strip()
        return out, removed

    def drop_invented_specifics(self, posts: list) -> list[dict]:
        """Cut the sentences carrying a number or a waitlist our sources do not have.

        Reporting them was not enough. "In our early-access cohort, the AI organisation
        boosted lead generation by 35% in the first month" reached the founder's preview
        with nothing said about it - a customer result for customers that do not exist.
        A figure that is not on file is not a draft decision; it goes, and the founder is
        told exactly what went. The narrower LLM claim check still runs after this.
        """
        sources = f"{self.claim_sources()}\n{getattr(self, '_task', '') or ''}"
        allow_waitlist = bool(self._WAITLIST_RE.search(sources))
        report: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict) or not str(p.get("copy") or "").strip():
                continue
            copy = str(p["copy"])
            needles = [c.split(": ", 1)[1] for c in unsourced_claims(copy, sources)
                       if ": " in c]
            if not allow_waitlist:
                needles += [m.group(0) for m in self._WAITLIST_RE.finditer(copy)]
            if not needles:
                continue
            new, removed = self._drop_sentences(copy, needles)
            if removed and new:
                p["copy"] = new
                report.append({"platform": p.get("platform"), "removed": removed})
        return report

    @classmethod
    def dedupe_within_platform(cls, posts: list) -> list:
        """A sentence already used in an earlier post for the same platform is cut.

        Three LinkedIn posts in one set all closed on the same tagline. Across platforms
        a repeat is the point - one idea adapted per feed - so it is only checked within
        one platform's posts.
        """
        seen: dict[str, set[str]] = {}
        for p in posts or []:
            if not isinstance(p, dict) or not p.get("copy"):
                continue
            plat = cls.canonical_social_platform(str(p.get("platform") or ""))
            used = seen.setdefault(plat, set())
            keys = {}
            for sent in re.split(r"(?<=[.!?])\s+|\n", str(p["copy"])):
                key = re.sub(r"[^a-z0-9]+", " ", sent.lower()).strip()
                if len(key) >= 12:
                    keys[key] = sent.strip()
            repeats = [s for k, s in keys.items() if k in used]
            if repeats:
                new, _ = cls._drop_sentences(str(p["copy"]), repeats)
                if new:
                    p["copy"] = new
            used.update(keys)
        return posts

    #: Posts per humanise call. A batch of ten LinkedIn posts is ~18k characters and
    #: overruns the rewrite's token budget; the count check then keeps every original,
    #: so nothing gets humanised at all. Small batches keep each call well inside it.
    _SOCIAL_HUMANISE_BATCH = 3

    def humanize_social(self, posts: list) -> list:
        """The human-touch pass for social captions, which never had one.

        Blog posts, emails and LinkedIn DMs all went through a humaniser; the posts that
        go out on the company's own feed - the copy most people actually see - went out
        as the first draft. Only `copy` is rewritten; platform, hashtags and CTA are left
        alone. A failed or mismatched rewrite keeps the originals (see _humanize_items).
        """
        rows = [p for p in (posts or [])
                if isinstance(p, dict) and str(p.get("copy") or "").strip()]
        step = self._SOCIAL_HUMANISE_BATCH
        for i in range(0, len(rows), step):
            chunk = rows[i:i + step]
            out = self._humanize_items([str(p["copy"]) for p in chunk],
                                       destination="social_post")
            for p, text in zip(chunk, out):
                p["copy"] = text
        return self.strip_social_dashes(posts)

    @classmethod
    def strip_social_dashes(cls, posts: list) -> list:
        """No em or en dash ships in a caption. Deterministic, so it runs last - after
        every rewrite that could put one back."""
        for p in posts or []:
            if isinstance(p, dict) and p.get("copy"):
                p["copy"] = cls.plain_social(cls._strip_em_dashes(str(p["copy"])))
        return posts

    def _humanize_publish(self, title: str, full_text: str, *, destination: str = "blog",
                          target_words: int | None = None, sources: str | None = None,
                          keywords: list | None = None) -> dict | None:
        """The gate, plus a published .md of the result. For prose deliverables (blog,
        landing page, case study, proposal) that the user should get as a document.

        The report carries the MEASURED word count so the agent states a counted number
        instead of inventing a plausible one.
        """
        report = self._humanize_text(
            full_text, destination=destination, target_words=target_words, sources=sources,
            keywords=keywords)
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

    # ── asking the designer for a picture ──────────────────────────────────────
    #
    # THIS BELONGS TO WHAT IS BEING MADE, NOT TO A JOB TITLE. It lived on the social media
    # manager, so a post written by the content writer - which is where a founder's "tell
    # people what we do" actually lands - could not have a picture at all. Both writers
    # produce things that get posted; both can ask.

    @staticmethod
    def _norm_platform(name) -> str:
        return ContentBaseAgent.canonical_social_platform(name)

    def _remaining_image_count(self) -> int:
        from app.agents.brief_checks import wholly_text_only
        from app.agents.marketing.director import requested_image_count, requested_post_count
        from app.agents.marketing.social_preview import platforms_named_in

        task = getattr(self, "_task", "") or ""
        if wholly_text_only(task):
            return 0
        total = max(1, requested_post_count(task), len(platforms_named_in(task)),
                    len(getattr(self, "_posts_this_turn", None) or []))
        allowed = requested_image_count(task, total)
        return max(0, allowed - getattr(self, "_images_requested_this_turn", 0))

    def _request_image(self, args: dict):
        """Ask the creative designer for one image, with nothing summarised in between.

        The designer is reached as an agent, not as a plan: same company, same brand, its
        own creative director and QA loop intact. What changes is who asks - the person
        who wrote the post, holding the exact words, rather than a decomposition three
        restatements away from them.
        """
        headline = (args.get("headline") or "").strip()
        if not headline:
            return self._err("request_image", "give me the exact words for the image")
        # AS MANY PICTURES AS THE FOUNDER ASKED FOR, NOT ONE PER POST. The director counts
        # "3 posts, 1 with an image" when it briefs the team - but asked straight to the
        # social manager there is no director, and this made a second image for a post
        # the founder wanted text-only. Same count, read the same way, on this path too.
        made = getattr(self, "_images_requested_this_turn", 0)
        if self._remaining_image_count() == 0:
            return self._err(
                "request_image",
                "No more images are requested in this set. Respect the founder's "
                "text-only or image-count brief. Instagram copy without media remains "
                "a draft and cannot be published as a feed post.")
        try:
            from app.agents.registry import agent_for
            from app.repositories.agent_repository import AgentRepository
            row = next((a for a in (AgentRepository().get_all_by_company(self.company_id) or [])
                        if (a.get("role") or "").strip().lower() == "creative_designer"), None)
        except Exception as e:
            log.warning(f"request_image: could not read the roster: {e}")
            row = None
        if not row:
            # NAMED, NOT SILENT. A post that quietly comes back without its picture is
            # the failure this whole path exists to remove.
            return self._err(
                "request_image",
                "This company has no creative designer on the roster, so there is nobody "
                "to make the image. Say that plainly - do not return the post as though "
                "the picture were coming.")

        designer = agent_for(self.company_id, row)
        # SEEN, NOT JUST DONE. The designer runs inside this call rather than as its own
        # delegation, so the team panel showed the writer "generating image" and never the
        # designer doing it - the founder asked where Jordan was. Announced by name.
        try:
            self._emit_orch(event="activity",
                            message=f"{row.get('name') or 'Designer'} (creative designer): "
                                    f"designing the image for "
                                    f"{self.node.get('name') or 'the writer'}'s post")
        except Exception:
            pass
        designer._task = self._task or f"image for a {args.get('platform') or 'social'} post"
        # Same job, so anything the designer records lands where the rest of the team reads
        # it - this is a handoff like any other, just one specialist to another.
        designer._job = getattr(self, "_job", None)
        platform = (args.get("platform") or "linkedin").strip()
        post_copy = (args.get("post_copy") or "").strip()
        if not post_copy:
            post_copy = next((str(p.get("copy") or "").strip()
                              for p in (getattr(self, "_posts_this_turn", None) or [])
                              if isinstance(p, dict) and not p.get("asset_id")
                              and self._norm_platform(p.get("platform")) ==
                              self._norm_platform(platform)), "")
        brief = {
            "headline": headline,
            "content": post_copy[:1500] or headline,
            "subline": (args.get("subline") or "").strip(),
            "platform": platform,
            "footer": (self._company_website() or "").replace("https://", "").rstrip("/"),
            "request": (args.get("request") or "").strip(),
            "style_from": (args.get("style_from") or "").strip(),
        }
        # TWICE, BECAUSE THE DESIGNER REFUSES ONCE ON PURPOSE. Its copy judge bounces a
        # headline it reads as generic and hands back the brand's own sentences to write
        # from - then renders on the next call whatever comes back. Called once from here,
        # that deliberate first refusal looked like a failure and the post lost its image.
        result = None
        try:
            for _ in (1, 2):
                out = designer._design_creative(brief)
                result = out[0] if isinstance(out, tuple) and out else out
                if isinstance(result, dict) and result.get("success"):
                    break
        except Exception as exc:
            log.warning(f"request_image: designer failed: {exc}")
            result = {"error": "The designer could not finish the image"}
        if not isinstance(result, dict) or not result.get("success") or result.get("qa_pass") is not True:
            failure = result if isinstance(result, dict) else {}
            why = str(failure.get("error") or failure.get("why")
                      or failure.get("qa_issues")
                      or "the image did not pass design QA")[:200]
            # THE IMAGE FAILED, NOT THE POST. Told only why, the writer treated a missing
            # picture as a missing post: asked for three posts, one with an image, it
            # returned two text-only posts and called that the campaign. A rejected image
            # stays unattached - a bad picture must never ride out on a post - but the
            # post it was for is still owed.
            return self._err(
                "request_image",
                f"{why}. The post this image was for is still part of what was asked: keep "
                "it in the set, mark it as waiting for its image, and say in one line that "
                "the image did not pass review and can be redone.")

        asset_id = result.get("asset_id")
        if not asset_id:
            return self._err("request_image", "the designer returned no image asset id")
        self._images_requested_this_turn = made + 1
        self._record_asset_from_designer(asset_id, platform)
        # The id, in the job file, as a fact. Whoever schedules or reuses this picture
        # later - another specialist this turn, or a follow-up message - needs the real id
        # rather than the knowledge that some image exists.
        job = getattr(self, "_job", None)
        if job is not None and asset_id:
            job.deliver(
                f"{row.get('name') or 'Creative designer'} (creative designer), "
                f"for {self.node.get('name') or 'the writer'}",
                f"image for the {brief['platform']} post: {headline}",
                [f"image asset {asset_id}"],
            )
        return (
            {"success": True, "asset_id": asset_id,
             "art_direction": result.get("art_direction"),
             "url": f"/api/v1/assets/{asset_id}/file",
             "instruction": (
                 "The image exists and is stored. Attach this asset_id to the post it was "
                 "made for - it belongs to that post and to no other. Say what the image "
                 "shows; do not claim it was published. The id is for the attach step "
                 "only: never write it, or the image URL, into the post copy or your "
                 "reply - the picture is shown with the post.")},
            {"type": "asset_generated", "asset_id": asset_id, "agent": self.ROLE})

    def _record_asset_from_designer(self, asset_id, platform: str) -> None:
        """Carry the asset into this run's own generated list, so the reply can show it."""
        if not asset_id:
            return
        # Created on first use, the way the base recorder does it. Appending to an
        # attribute that only the designer ever initialises raised AttributeError here,
        # which the except below swallowed - so the image existed and the reply could
        # not show it.
        if not hasattr(self, "_generated_assets"):
            self._generated_assets = []
        try:
            self._generated_assets.append({
                "asset_id": asset_id,
                "platform": (platform or "").strip().lower(),
                "prompt": "image for a social post",
                "url": f"/api/v1/assets/{asset_id}/file",
            })
        except Exception as e:
            log.debug(f"request_image: could not record the asset locally: {e}")
            return
        self._attach_to_written_posts(asset_id, platform)

    def _attach_to_written_posts(self, asset_id: str, platform: str) -> None:
        """Give this image to a post already written this turn that has none.

        _store_drafts pairs posts with the images made SO FAR, which is only half the
        problem: the model may write the post first and ask for the picture second, and
        in the live run it did - the post was written fifty seconds before the image was
        requested, so the pairing ran against an empty list.

        Same rule from the other end: this platform's post first, then any post still
        without a picture. Never a post that already has one - two images for one post is
        how a founder ends up publishing the wrong picture.
        """
        want = self._norm_platform(platform)

        def claim(rows: list) -> dict | None:
            for p in rows or []:
                if not isinstance(p, dict) or p.get("asset_id"):
                    continue
                if want not in ("", "general", "social") and \
                        self._norm_platform(p.get("platform")) != want:
                    continue
                p["asset_id"] = asset_id
                return p
            return None

        posts = getattr(self, "_posts_this_turn", None)
        preview = getattr(self, "_preview_this_turn", None)
        if not posts and not preview:
            return
        # Both, because posts_for_founder copies into fresh dicts - patching only the
        # post would leave the card the founder actually sees without its picture.
        attached_post = claim(posts)
        claim(preview)
        if attached_post:
            row_id = (getattr(self, "_draft_row_ids", None) or {}).get(id(attached_post))
            if row_id:
                try:
                    from app.db.client import supabase
                    supabase.table("marketing_calendar_items").update(
                        {"metadata": {"asset_id": asset_id}}).eq(
                        "company_id", self.company_id).eq("id", row_id).execute()
                except Exception as e:
                    log.warning(f"could not attach image to saved draft {row_id}: {e}")
            log.info(f"attached {asset_id[:8]} to a post written earlier this turn")

