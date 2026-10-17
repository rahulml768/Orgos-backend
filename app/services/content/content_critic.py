"""Is this worth reading? - the question nothing in this product asked.

Every content check that existed answers one of two other questions:

  SAFE?      unsourced_claims, fabricated_proof, unsourced_billing - is anything in here
             a lie the client gets sued for.
  HUMAN?     ai_likeness, craft_signals - does it read like a bot wrote it.

Measured against both, this passes clean:

    "AI is transforming how businesses work. And it's happening fast. Companies that
     embrace it will stay ahead of the competition. Those that don't? They'll fall
     behind..."

unsourced_claims CLEAN, fabricated_proof CLEAN, contractions "natural", and long enough
to clear MarketingTick's floor - so it publishes. It is also worth nothing to anybody.

THE TRAP THIS AVOIDS
--------------------
content_quality's own docstring records the product already falling into it:

    "that composite is meaningless: it grades exactly what `humanize` is prompted to
     move, so it collapsed to 8/100 on a draft ZeroGPT scored 70.5% AI."

A score improves whatever a rewriter is pointed at. So a "score it, rewrite, score again"
loop is a machine for finding the scorer's blind spots - point it at hooks and contractions
and you get a punchy, contraction-rich, equally empty post scoring 9.

Everything measured here is therefore chosen to be UNFAKEABLE WITHOUT NEW INFORMATION. You
cannot raise these by writing better; you can only raise them by knowing something:

  SPECIFICS     numbers, names and dates in the copy that are also in the sources. Adjust
                the prose all you like - the count does not move.
  EARNED        is there a line here that could only be written by having DONE or OBSERVED
                something - a thing that happened, a number somebody measured, a decision
                and its consequence? Or could a stranger have typed all of it from an
                armchair? This is the hardest signal to game, because passing it requires
                having done the work; no amount of craft substitutes.

                This started life as a substitution test - "swap the company name for a
                competitor's; is it still true?" - and calibration showed that was the wrong
                question. Read literally it is "yes" for any well-told generic lesson, so it
                marked down earned engineering write-ups for not being advertisements, and
                thirteen of twenty strong drafts scored at vacuous levels. What separates
                "we shipped a scheduler and it sent the same mail 48 times a day for 16 days"
                from "companies that embrace AI will stay ahead" is not whose name is on it.
                It is that somebody lived the first one.
  EXAMPLE       one concrete instance, not a category. "A team of 12 in two timezones" is
                an example; "hybrid teams" is a category.
  DISAGREEMENT  could an informed person argue with this? A sentence nobody would dispute
                carries no information. "AI is transforming business" has no opposition and
                therefore no content.

The verdict asks the model to QUOTE the span carrying each one. A rating can be inflated;
a quote either exists in the text or it does not, and a fabricated quote is checkable
against the copy - which this does, and discards.

No vocabulary lists. There is no set of banned words here and there deliberately never will
be: a fixed list of platitudes is a list a writer routes around while writing exactly the
same emptiness, and it goes stale the week it is written. Every signal is structural
(counts, traceability, position) or a judgement with its evidence attached.
"""

from __future__ import annotations

import json
import re

from app.core.logger import get_logger

log = get_logger(__name__)

#: Below this a piece should not go out unattended. NOT a guess - calibrated against the real
#: drafts in this product, see `scripts/calibrate_content_critic.py`. Kept as a module
#: constant so re-calibration is one edit and every caller moves together.
#:
#: Measured over 20 vacuous / 20 strong / the real drafts: vacuous topped out at 4.0 and
#: strong bottomed at 7.0, so any floor in (4.0, 7.0] classifies both populations perfectly.
#: Set at the top of that band rather than the middle, for two reasons:
#:
#:   * the errors are not symmetric. A held post costs one human review; a published empty
#:     one spends an audience's attention, which is the thing the whole pipeline exists to
#:     earn. When a range is equally defensible, the conservative end is the right end.
#:   * at 6.0 one real draft published unattended - a "Feature Launch" post the critic itself
#:     described as having "no concrete example" and an "opening that announces a topic". A
#:     floor that lets through copy its own findings criticise is a floor set too low.
PUBLISH_FLOOR = 7.0

#: Copy shorter than this cannot carry a specific, an example AND a view - scoring it is
#: measuring noise. Reported as unscorable rather than as bad: an editorial brief is not a
#: failed post, it is a post nobody has written yet.
MIN_SCORABLE_CHARS = 120

_NUM = re.compile(r"\b\d[\d,]*(?:\.\d+)?%?\b")
#: A capitalised run that is not sentence-initial - a name, product or place as written.
#: Structural, not a list: what counts is that it is a proper noun, not which one.
_ENTITY = re.compile(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-zA-Z0-9]+(?:\s+[A-Z][a-zA-Z0-9]+){0,3})\b",
                     re.MULTILINE)
_DATE = re.compile(
    r"\b(?:\d{4}|Q[1-4]|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\b")
_SENT = re.compile(r"(?<=[.!?])\s+")


#: What each dimension can contribute, and therefore how hard each is to fake. Substitution
#: is worth the most because passing it requires knowing something only this company knows;
#: the hook is worth the least because it is the one a rewriter genuinely can improve on its
#: own. Named here rather than inline so the weights are reviewable in one place - and so a
#: calibration run can print per-dimension credit instead of one opaque number.
WEIGHTS = {
    "earned": 3.5,
    "example": 2.0,
    "disputable": 2.0,
    "hook": 1.0,
    "specifics": 0.5,
}
_BASE_SCORE = 1.0


class Critique:
    """A score with its reasons, the spans they came from, and the per-dimension credit."""

    __slots__ = ("score", "scorable", "signals", "findings", "fix", "dimensions", "removes")

    def __init__(self, score: float, *, scorable: bool = True,
                 signals: dict | None = None, findings: list[str] | None = None,
                 fix: str = "", dimensions: dict | None = None,
                 removes: list[str] | None = None) -> None:
        self.score = round(float(score), 1)
        self.scorable = scorable
        self.signals = signals or {}
        self.findings = findings or []
        self.fix = fix
        #: The spans of the copy that state as fact what our sources do not contain - each
        #: one checked to be in the text. The only fix for these is taking them out, which
        #: needs no new information, so the rewrite loop must not wait for any.
        self.removes = removes or []
        #: {dimension: (awarded, max)}. Without this an overlap between populations tells you
        #: only THAT the critic cannot separate them, never WHICH signal is weak - and the
        #: temptation is then to move the floor instead of fixing the signal.
        self.dimensions = dimensions or {}

    @property
    def publishable(self) -> bool:
        return self.scorable and self.score >= PUBLISH_FLOOR

    def as_dict(self) -> dict:
        return {"score": self.score, "scorable": self.scorable,
                "publishable": self.publishable, "signals": self.signals,
                "dimensions": {k: {"got": g, "max": m}
                               for k, (g, m) in self.dimensions.items()},
                "findings": self.findings, "fix": self.fix, "removes": self.removes}

    def __repr__(self) -> str:
        return (f"<Critique {self.score}/10 "
                f"{'publishable' if self.publishable else 'held'}>")


#: Traces of a company that has customers: a result somebody measured, someone who used
#: the thing, a story about it going well or badly.
_CUSTOMER_PROOF_RE = re.compile(
    r"\b(case stud(?:y|ies)|testimonial|our customers?|our clients?|a client\b|a customer\b"
    r"|users? (?:told|said|reported)|churn|retention|revenue|MRR|ARR|pilot"
    r"|onboarded|deployed for|results? for)\b",
    re.IGNORECASE,
)


def _proof_available_line(sources: str) -> str:
    """Tell the judge what kind of proof this company can honestly have.

    The rubric's best question - could a stranger have written this from an armchair? -
    stays right for a company with no customers. The FIX it proposes does not. Measured on
    Zavorik's own homepage copy, pre-launch, five rounds running: "Add a concrete result
    from a real client, e.g. 'Reduced busy-work by 45% for a retail client in the first
    month'". There is no retail client. That leaves the writer two moves - invent one, or
    stay at 4.5 forever - and it took the first, producing "cut recruitment time by []
    weeks for a fast-growing startup".

    The acceptance gate in `refine` now rejects that rewrite, which stops the lie but not
    the waste: the loop still spends its rounds chasing proof that cannot exist.

    So the judge is told which proof is on the table. Not "this company is pre-launch" -
    nobody set a flag saying so, and inferring it would be a guess - but the thing we can
    actually check: whether anything in the sources is a customer, a case study or a
    measured result. If nothing is, asking for one is asking for a fabrication.

    What it asks for instead is still specificity, and still unfakeable: what the product
    does step by step, what is genuinely live versus not yet, what it refuses to do. A
    pre-launch company that says "Marketing and HR are live; Sales is built but not
    shipped, and you are not charged for it" has said something no competitor could copy
    and no stranger could invent - which is the whole test.
    """
    if _CUSTOMER_PROOF_RE.search(sources or ""):
        return ""
    return (
        "PROOF AVAILABLE: nothing in the sources is a customer, a case study or a measured "
        "result, so this company cannot honestly show one yet. Do NOT make "
        "one_sentence_fix a request for a client result, a named customer, a percentage "
        "improvement or a case study - that fix can only be satisfied by inventing it, and "
        "the writer has already done exactly that once.\n"
        "Judge earned_detail and concrete_example against the specifics this company DOES "
        "have: exactly what the product does step by step, what is genuinely live versus "
        "still coming, what it deliberately refuses to do, the honest limits it states. "
        "Those are just as unfakeable - a stranger cannot invent them either - so hold the "
        "same bar, and point the fix at whichever of them is missing.\n\n"
    )


class ContentCritic:
    """Scores whether a piece says anything. Deterministic first, model second."""

    def review(self, copy: str, *, sources: str = "", company_name: str = "",
               channel: str = "", use_llm: bool = True) -> Critique:
        text = (copy or "").strip()
        if len(text) < MIN_SCORABLE_CHARS:
            return Critique(0.0, scorable=False,
                            findings=[f"only {len(text)} characters - nothing to judge yet"],
                            fix="Write the copy. This is a brief, not a post.")

        signals = self.structural_signals(text, sources=sources, company_name=company_name)

        # The cheap half can already settle the obvious cases. A piece with no number, no
        # name, no date and no mention of the company cannot be carrying a view - spending a
        # model call to be told so is waste, and this is the shape most vacuous copy has.
        #
        # Counted RAW, not traceable-to-sources. Traceability is a different question and a
        # much weaker signal here: `sources` is whatever the caller could assemble - often a
        # one-line company profile - so a post full of real, specific numbers scores zero
        # traceable ones simply because our own source string is thin. Gating on that told a
        # genuinely specific post "no number, name or date anywhere in it", which was not
        # merely a wrong score but a false statement about the text.
        # There was a structural short-circuit here - "no digit, no proper noun, no mention
        # of us, therefore 2/10, no model call needed". It was wrong twice, narrowed twice,
        # and then removed, because the premise does not hold: prose can be specific, earned
        # and arguable with neither a digit nor a proper noun in it.
        #
        #   "We measured whether a post is SAFE four different ways and whether it is WORTH
        #    READING zero ways."
        #
        # No digit. No proper noun. A real observation somebody had to do the work to make.
        # Structure cannot separate that from "AI is transforming business", and the
        # calibration run proved it: the gate scored five substantive drafts as empty, which
        # is exactly what made the populations overlap and would have been read as "the floor
        # is too high". A cheap wrong verdict is worse than a paid right one, so the cheap
        # half now only ever CONTRIBUTES to the score - it never returns one on its own.
        if not use_llm:
            return Critique(self._structural_score(signals), signals=signals,
                            findings=["structural signals only - no judgement pass"])

        verdict = self._judge(text, sources=sources, company_name=company_name,
                             channel=channel)
        if verdict is None:
            # A judge that could not run is not a pass. Fall back to the structural score
            # and say so, rather than reporting a confidence we do not have.
            return Critique(self._structural_score(signals), signals=signals,
                            findings=["judgement pass unavailable - structural score only"],
                            fix="Re-run the critic before publishing unattended.")
        return self._combine(text, signals, verdict)

    # ── The half that cannot be written around ────────────────────────────────

    def structural_signals(self, text: str, *, sources: str = "",
                           company_name: str = "") -> dict:
        """Counts, not opinions. These do not move when the prose is polished."""
        words = re.findall(r"\b\w+\b", text)
        src = (sources or "").lower()
        src_nums = set(_NUM.findall((sources or "").replace(",", "")))

        nums = set(_NUM.findall(text.replace(",", "")))
        entities = {e.strip() for e in _ENTITY.findall(text) if len(e.strip()) > 2}
        dates = set(_DATE.findall(text))

        # Traceable = in the copy AND in what we can vouch for. An untraceable number is
        # either a fabrication (the safety checks' business) or unverifiable - neither is a
        # reason to call the piece well-informed.
        traceable = (
            len([n for n in nums if n.strip("%") in src_nums])
            + len([e for e in entities if e.lower() in src])
            + len([d for d in dates if d.lower() in src])
        )
        first = (_SENT.split(text)[0] or "").strip()
        return {
            "words": len(words),
            "numbers": len(nums),
            "entities": len(entities),
            "dates": len(dates),
            # Raw count - is there ANY specific in here at all. This is the emptiness gate.
            "specifics": len(nums) + len(entities) + len(dates),
            # And separately: how many of them we can point at in our own material. A bonus,
            # never the gate - `sources` is often a single profile line, and a thin source
            # string must not make a specific post look like an empty one.
            "traceable_specifics": traceable,
            "specifics_per_100w": round(
                (len(nums) + len(entities) + len(dates)) / max(len(words) / 100.0, 0.01), 1),
            "names_the_company": bool(
                company_name and company_name.strip()
                and company_name.strip().lower() in text.lower()),
            "hook_words": len(re.findall(r"\b\w+\b", first)),
            "hook_carries_a_specific": bool(_NUM.search(first) or _DATE.search(first)
                                            or _ENTITY.search(first)),
        }

    @staticmethod
    def _structural_score(s: dict) -> float:
        """A floor-and-ceiling score from counts alone, for when the judge cannot run.

        Deliberately caps below the publish floor: counts can show that a piece is empty,
        but they cannot show that it is good. Passing on structure alone would let a post
        stuffed with traceable numbers and no point publish itself.
        """
        score = 2.0
        score += min(3.0, s["traceable_specifics"] * 1.0)
        score += 1.0 if s["names_the_company"] else 0.0
        score += 0.5 if s["hook_carries_a_specific"] else 0.0
        return min(score, PUBLISH_FLOOR - 0.5)

    # ── The half that needs judgement, with its evidence attached ─────────────

    _SYSTEM = (
        "You are a demanding content editor judging whether a marketing post says anything. "
        "You are NOT judging grammar, tone, polish or how human it sounds - something else "
        "already does that, and a piece can be beautifully written and still worthless.\n\n"
        "Judge four things, and for each one QUOTE the exact span from the post that carries "
        "it. If you cannot quote a span, the answer is that it is not there - do not "
        "paraphrase, do not infer, do not be generous. An empty quote is a valid answer and "
        "is more useful than a charitable one.\n\n"
        "Quote AT MOST 12 WORDS per span, copied verbatim from the start of the relevant "
        "sentence. Twelve words is enough to locate it; a long quote costs the budget this "
        "answer needs to be complete JSON.\n\n"
        "1. earned_detail (quote): something in this post that the author could only write "
        "by HAVING DONE OR OBSERVED SOMETHING - a thing that happened, a number they "
        "measured, a decision they made and its consequence, what a customer actually said. "
        "The test is whether a stranger with no access to this work could have written the "
        "line from an armchair. If they could, it is not earned. This is the most important "
        "of the four and the hardest to fake: passing it requires having done the work, not "
        "writing better.\n"
        "   IT MUST BE OURS. A detail only counts as earned when WHAT WE CAN VOUCH FOR "
        "contains it. \"A founder told me yesterday...\" or \"a mid-size company cut this to "
        "10 days\" reads as lived experience and is the easiest thing to invent: if the "
        "sources do not hold that person, that event or that number, it is not earned - it "
        "is invented, and it goes in `invented` below instead.\n"
        "   Note: it does NOT have to mention the company by name. \"We shipped a scheduler "
        "and it sent the same email 48 times a day for 16 days\" is earned - somebody lived "
        "it. \"Companies that embrace AI will stay ahead\" is not - anybody could type it "
        "having done nothing.\n"
        "2. concrete_example (quote): one specific instance - a named situation, a real "
        "number in context, a particular person or team. A CATEGORY is not an example: an "
        "example names the particular case.\n"
        "3. disputable_claim (quote): a claim an informed person in this industry could "
        "argue with. A sentence nobody would dispute carries no information.\n"
        "4. hook (quote + bool earns_attention): does the opening give a reason to read the "
        "next line, beyond announcing a topic?\n\n"
        "5. invented (list of quotes): every span that presents as REAL something WHAT WE "
        "CAN VOUCH FOR does not contain - a customer, a founder or a company and what "
        "happened to them, something someone said, an event, a result, a number, a time "
        "saved. A situation plainly offered as the reader's own or as a hypothetical is "
        "not invented; a story told as fact is. Empty list when there is none.\n\n"
        "Then: one_sentence_fix - the single most valuable thing that would make this worth "
        "reading. Name the specific missing INFORMATION, not a style change or a kind of "
        "fact.\n\n"
        "Return ONLY JSON: {\"earned_detail\": str, \"concrete_example\": str, "
        "\"disputable_claim\": str, \"hook\": str, \"hook_earns_attention\": bool, "
        "\"invented\": [str], \"one_sentence_fix\": str}"
    )

    def _judge(self, text: str, *, sources: str, company_name: str,
               channel: str) -> dict | None:
        try:
            # WALKS THE CHAIN. This called _llm_call directly and returned None on any
            # failure; the caller reads None as "no opinion" and publishes. So when the
            # one provider it asked was rate-limited, the check that decides whether a
            # post is publishable simply stopped having views - silently, on the same
            # turn that shipped a post with two invented figures in it.
            from app.agents.ceo.agent import _llm_call_resilient

            user = (
                f"COMPANY: {company_name or 'unknown'}\n"
                f"CHANNEL: {channel or 'social'}\n"
                f"WHAT WE CAN VOUCH FOR (sources):\n{(sources or '(none given)')[:2000]}\n\n"
                f"{_proof_available_line(sources)}"
                f"THE POST:\n{text[:4000]}\n\nJudge it."
            )
            resp = _llm_call_resilient(
                grok_fast=True,
                messages=[{"role": "system", "content": self._SYSTEM},
                          {"role": "user", "content": user}],
                # Room for a model that thinks aloud before the JSON: at 900 the answer was
                # cut off mid-quote (finish_reason=length) and the post went unjudged.
                temperature=0.1, max_tokens=1500,
            )
            raw = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"content critic judgement failed: {e}")
            return None
        return _loads(raw)

    # ── Putting it together ───────────────────────────────────────────────────

    def _combine(self, text: str, signals: dict, v: dict) -> Critique:
        low = text.lower()

        def quoted(key: str) -> str:
            """A quote only counts if it is actually in the post.

            The judge is asked for spans precisely so its claims are checkable, and a model
            under pressure to find something will occasionally produce a plausible sentence
            that is not there. An unverifiable quote is treated as no quote.
            """
            q = str(v.get(key) or "").strip().strip('"').strip()
            if len(q) < 12:
                return ""
            probe = re.sub(r"\s+", " ", q[:60]).lower()
            return q if probe in re.sub(r"\s+", " ", low) else ""

        example = quoted("concrete_example")
        disputable = quoted("disputable_claim")
        hook = quoted("hook")
        # Quote-backed, like the other three. It was a bare boolean - the model asserting
        # "a competitor could publish this" with nothing to check it against, on the single
        # heaviest dimension. Requiring the span makes the claim verifiable against the copy
        # AND made the question answerable: read literally, "would this still be true with a
        # competitor's name in it" is yes for any well-told generic lesson, so genuinely
        # earned posts were being marked down for not being advertisements.
        earned = quoted("earned_detail")
        hook_earns = bool(v.get("hook_earns_attention")) and bool(hook)

        # Weighted per WEIGHTS - see the note there on why `earned` dominates.
        dims = {
            "earned": (WEIGHTS["earned"] if earned else 0.0, WEIGHTS["earned"]),
            "example": (WEIGHTS["example"] if example else 0.0, WEIGHTS["example"]),
            "disputable": (WEIGHTS["disputable"] if disputable else 0.0,
                           WEIGHTS["disputable"]),
            "hook": (WEIGHTS["hook"] if hook_earns else 0.0, WEIGHTS["hook"]),
            "specifics": (min(WEIGHTS["specifics"], signals["traceable_specifics"] * 0.25),
                          WEIGHTS["specifics"]),
        }
        score = _BASE_SCORE + sum(got for got, _ in dims.values())

        findings: list[str] = []
        if not earned:
            findings.append("nothing here required having done the work - a stranger could "
                            "have written all of it from an armchair")
        if not example:
            findings.append("no concrete example - only categories")
        if not disputable:
            findings.append("nothing here anyone could disagree with, so it says nothing")
        if not hook_earns:
            findings.append("the opening announces a topic instead of earning the next line")
        if signals["traceable_specifics"] == 0:
            findings.append("no number, name or date that traces back to our own sources")

        fix = str(v.get("one_sentence_fix") or "").strip()
        # INVENTED OUTRANKS EVERYTHING ELSE. `earned` is the heaviest dimension, and asked
        # to earn it a writer with no customers on file wrote one - "a startup founder told
        # me yesterday they spent 12 hours" - which scored as lived detail. A post that
        # states as fact what we cannot vouch for is not publishable however well it reads,
        # and the only fix is to take it out.
        raw_inv = v.get("invented")
        invented: list[str] = []
        for q in (raw_inv if isinstance(raw_inv, list) else []):
            q = str(q or "").strip().strip('"').strip()
            if len(q) >= 12 and re.sub(r"\s+", " ", q[:60]).lower() in re.sub(r"\s+", " ", low):
                invented.append(q[:160])
        if invented:
            score = min(score, PUBLISH_FLOOR - 1.5)
            findings.insert(0, "states as fact what our sources do not contain: "
                            + " | ".join(f'"{q}"' for q in invented[:3]))
            fix = ("Remove every invented story, customer, person, event and number ("
                   + "; ".join(f'"{q[:60]}"' for q in invented[:3])
                   + "). Keep the point, told as the reader's own situation or from what "
                   "the sources actually say.")
        return Critique(min(score, 10.0), signals=signals, findings=findings,
                        dimensions=dims, fix=fix, removes=invented)


def _loads(raw: str) -> dict | None:
    """Parse the judge's JSON, tolerating a fence around it or a truncated tail.

    Truncation is the failure that actually happened: asked for four verbatim quotes, the
    model spent the whole token budget on them and stopped mid-string, so the response had
    no closing brace and every verdict came back as "judgement unavailable" - which the
    critic then reported as a structural-only score. Shortening the quotes fixes the cause;
    this handles the remainder, because a verdict missing its last field is still three
    usable answers and discarding it wastes the call.
    """
    if not raw:
        return None
    body = raw
    if "```" in body:
        parts = body.split("```")
        body = next((p for p in parts if "{" in p), body)
        body = re.sub(r"^\s*json\s*", "", body, flags=re.IGNORECASE)
    start = body.find("{")
    if start == -1:
        return None
    end = body.rfind("}")
    if end > start:
        try:
            out = json.loads(body[start:end + 1])
            if isinstance(out, dict):
                return out
        except json.JSONDecodeError:
            pass          # fall through to the repair

    # Salvage: keep the complete `"key": value,` pairs and close the object. Only pairs that
    # already terminated are kept, so a half-written quote is dropped rather than guessed at.
    fragment = body[start:]
    pairs = re.findall(
        r'"(\w+)"\s*:\s*(?:"((?:[^"\\]|\\.)*)"|(true|false|null|-?\d+(?:\.\d+)?))\s*(?=[,}]|$)',
        fragment)
    if not pairs:
        log.warning("content critic verdict unparseable and unsalvageable")
        return None
    out: dict = {}
    for key, text, literal in pairs:
        if literal:
            out[key] = {"true": True, "false": False, "null": None}.get(literal,
                                                                       _num(literal))
        else:
            out[key] = text.encode().decode("unicode_escape", errors="replace")
    log.info(f"content critic verdict salvaged from a truncated response "
             f"({len(out)} field(s))")
    return out


def _num(token: str):
    try:
        return float(token) if "." in token else int(token)
    except ValueError:
        return token
