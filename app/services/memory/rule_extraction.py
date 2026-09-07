"""Turning "not like that" into something the next draft can obey.

A rejection with feedback is the most valuable thing a founder ever gives this product.
They looked at a real piece of work, decided it was wrong, and said why. That is a rule
about how they want things done, arriving for free.

WHAT WAS BEING STORED INSTEAD, measured on this workspace:

    "Rejected inbound_reply 'Reply to rushil.sehgal@nucleoanalytics.com: Re: Invitation:
     Quick discussion @ Fri 14 Aug 2026 12pm - 1pm (IST) (Rahul Mitta': Hand-edited test
     content from 15 Aug - not Alex output, must not send.. Revise future work to address
     this feedback."

That is a log line, and it was going into the system prompt on every single turn as
though it were guidance. It names one recipient, quotes one subject, and ends in an
instruction that means nothing on its own. Ten of these teach nothing and cost context on
every request; worse, they read as rules, so a model tries to honour them - and what it
can honour from that sentence is "be careful with rushil.sehgal", which nobody meant.

WHAT A RULE HAS TO BE, and each of these is checked rather than hoped for:

    general      it must apply to work this founder has not seen yet. A rule that names
                 a person or an address is a note about one thing that already happened.
    short        it competes for room with everything else in the prompt.
    theirs       extracted only from what they actually wrote. A rejection with no
                 feedback says "no" and does not say why, and inventing the why is how a
                 model ends up following a rule the founder never gave.

MOST REJECTIONS YIELD NOTHING, and that is the correct outcome. "Wrong date" is about one
draft. Returning null is the common answer and the honest one - a store of five real rules
beats forty that were nearly true.
"""

from __future__ import annotations

from app.core.logger import get_logger

log = get_logger(__name__)

#: A rule longer than this is a paragraph, and a paragraph in a system prompt is where
#: specifics hide. The useful ones are one sentence.
MAX_RULE_CHARS = 180

#: Feedback shorter than this has not said anything to generalise from. "no", "nope",
#: "not this" are rejections, not reasons.
MIN_FEEDBACK_CHARS = 12

_SYSTEM = (
    "A business owner rejected a piece of work their assistant produced, and said why. "
    "Your job is to write the STANDING RULE their words imply - one sentence the "
    "assistant should follow from now on - or to say there isn't one.\n\n"

    "RETURN null FAR MORE OFTEN THAN NOT. Most feedback is about the specific thing: a "
    "wrong date, a name misspelled, the wrong attachment. Those teach nothing about the "
    "next piece of work and must not become rules. A rule is only there when the owner "
    "said something that would change how a DIFFERENT piece of work should be done.\n\n"

    "THE RULE MAY NOT NAME ANYBODY. No person, no email address, no company, no subject "
    "line, no date. If the useful part of the feedback cannot survive without naming "
    "somebody, it was about that one thing - return null.\n\n"

    "WRITE IT AS AN INSTRUCTION, in the owner's own terms, in one sentence. Not 'the "
    "owner dislikes X' - 'do not X'. Do not soften it, do not explain it, do not add "
    "anything they did not say.\n\n"

    "Examples of what becomes a rule:\n"
    "  'this claims we ship in 2 days, we never said that' -> 'Never state a delivery "
    "time that is not written on our own site.'\n"
    "  'way too long, nobody reads five paragraphs' -> 'Keep replies to a few sentences.'\n"
    "Examples of what does NOT:\n"
    "  'wrong date' · 'she spells it Sara' · 'send this tomorrow instead' · 'test run'\n\n"

    'Return ONLY JSON: {"rule": string|null, "why": string}'
)


def _names_somebody(rule: str) -> bool:
    """Does this rule only make sense about one person or thing?

    Structural, not a vocabulary: an address, a quoted subject, or a date makes a
    sentence about one occasion rather than about how work should be done. Checked here
    as well as asked for in the prompt, because a model told not to do something still
    sometimes does.
    """
    low = rule.lower()
    if "@" in rule or "http" in low:
        return True
    if any(q in rule for q in ("'", '"', "«")):
        # A quoted fragment is almost always the subject line it came from.
        return True
    digits = sum(c.isdigit() for c in rule)
    return digits >= 4          # a date, a time, a reference number


def extract_rule(feedback: str, *, what: str = "a piece of work") -> str | None:
    """The standing rule this feedback implies, or None.

    None is the common answer. It is returned for anything the model declines to
    generalise, anything too short to have said why, anything that comes back naming
    somebody, and any failure at all - a rule that cannot be checked is worse than no
    rule, because it shapes everything written afterwards and nobody will connect the two.
    """
    text = (feedback or "").strip()
    if len(text) < MIN_FEEDBACK_CHARS:
        return None

    from app.agents.ceo.agent import _use_primary_provider, _llm_call
    from app.services.content.content_critic import _loads

    try:
        resp = _llm_call(
            _use_primary_provider(), grok_fast=True,
            messages=[{"role": "system", "content": _SYSTEM},
                      {"role": "user",
                       "content": f"They rejected {what}. They wrote:\n{text[:1200]}"}],
            temperature=0, max_tokens=200, reasoning_effort="low",
        )
        parsed = _loads((resp.choices[0].message.content or "").strip())
    except Exception as e:
        log.warning(f"rule extraction failed: {e}")
        return None

    if not isinstance(parsed, dict):
        return None
    rule = (parsed.get("rule") or "").strip()
    if not rule or rule.lower() in ("null", "none"):
        return None
    if len(rule) > MAX_RULE_CHARS:
        log.info(f"rule too long to be a rule: {rule[:60]}...")
        return None
    if _names_somebody(rule):
        log.info(f"rule names something specific, dropping: {rule[:80]}")
        return None
    return rule
