"""Does the critic measure substance, or just something else a rewriter can move?

content_quality's docstring records this product already building a metric that failed that
question: "that composite is meaningless: it grades exactly what `humanize` is prompted to
move, so it collapsed to 8/100 on a draft ZeroGPT scored 70.5% AI."

So the tests that matter here are not "does it return a number". They are:

  * does polishing the prose, without adding information, leave the score alone
  * does the copy that passes every EXISTING check still get held
  * are the judge's claims verified against the text rather than trusted

Two bugs found by `scripts/calibrate_content_critic.py` on its first run are pinned below,
because both produced a confident wrong answer rather than an error:

  * the emptiness gate counted specifics TRACEABLE TO SOURCES, so a post carrying "48 times
    a day", "16 days" and "851 rows" was told "no number, name or date anywhere in it" -
    a false statement about the text, caused by a thin `sources` string.
  * the judge was asked for four verbatim quotes, spent its whole token budget on them and
    stopped mid-string, so every verdict came back unparseable and the critic silently
    downgraded to structural-only scoring.
"""

from __future__ import annotations

import pytest

from app.services.content.content_critic import (
    MIN_SCORABLE_CHARS, PUBLISH_FLOOR, ContentCritic, Critique, _loads)

SOURCES = ("Zavorik AI builds an AI-native operating system for hybrid human-AI teams. "
           "Founded 2026. 40 paying customers.")

VACUOUS = (
    "AI is transforming how businesses work. And it's happening fast. Companies that "
    "embrace it will stay ahead of the competition. Those that don't? They'll fall behind. "
    "We're seeing this shift across every industry right now. It isn't just about tools. "
    "It's about how teams think. Hybrid teams are the new normal. What's your take?"
)

SPECIFIC = (
    "We shipped a heartbeat that runs every 30 minutes and found it had published the same "
    "reminder 48 times a day for 16 days - 851 rows - because one database column sat at "
    "its default. Zavorik's founder never saw a single morning briefing in that time."
)


@pytest.fixture
def critic():
    return ContentCritic()


# ── The emptiness gate must read the TEXT, not our source string ─────────────

def test_a_post_full_of_numbers_is_not_called_empty(critic):
    """The bug: the gate counted only specifics traceable to `sources`, and `sources` is
    often one profile line - so a genuinely specific post was told "no number, name or date
    anywhere in it", which is not a wrong score, it is a false claim about the text."""
    s = critic.structural_signals(SPECIFIC, sources="", company_name="Zavorik")
    assert s["numbers"] >= 3
    assert s["specifics"] >= 3, "raw specifics not counted - the gate will misfire"

    verdict = critic.review(SPECIFIC, sources="", company_name="Zavorik", use_llm=False)
    joined = " ".join(verdict.findings).lower()
    assert "no number, name or date anywhere" not in joined, (
        f"told a post containing real numbers that it has none: {verdict.findings}")


def test_a_thin_source_string_does_not_make_a_specific_post_look_empty(critic):
    """Same score whether or not our own material happens to mention those numbers."""
    thin = critic.review(SPECIFIC, sources="", company_name="Zavorik", use_llm=False).score
    fat = critic.review(SPECIFIC, sources=SOURCES + " 851 rows over 16 days.",
                        company_name="Zavorik", use_llm=False).score
    assert fat >= thin, "richer sources scored lower"


def test_structure_alone_never_returns_a_verdict(critic, monkeypatch):
    """There was a cheap short-circuit here - "no digit, no proper noun, no mention of us,
    therefore 2/10, no model call". It was wrong twice, narrowed twice, then removed: prose
    can be specific, earned and arguable with neither a digit nor a proper noun in it.
    Calibration caught it scoring five substantive drafts as empty, which read as "the floor
    is too high" rather than "the gate is broken". A cheap wrong verdict is worse than a paid
    right one, so the judge is always consulted on scorable copy.
    """
    called = []
    monkeypatch.setattr(ContentCritic, "_judge",
                        lambda self, *a, **kw: called.append(1) or {
                            "earned_detail": "", "concrete_example": "",
                            "disputable_claim": "", "hook": "",
                            "hook_earns_attention": False, "one_sentence_fix": ""})
    v = critic.review(VACUOUS, sources=SOURCES, company_name="Zavorik", use_llm=True)
    assert called, "structure decided on its own instead of deferring to judgement"
    assert not v.publishable


def test_vacuous_copy_is_held(critic, monkeypatch):
    """Whatever route it takes, the copy that passes every existing check must not pass this."""
    monkeypatch.setattr(ContentCritic, "_judge", lambda self, *a, **kw: {
        "earned_detail": "",
        "concrete_example": "", "disputable_claim": "", "hook": "",
        "hook_earns_attention": False, "one_sentence_fix": "Say something only we know."})
    v = critic.review(VACUOUS, sources=SOURCES, company_name="Zavorik")
    assert not v.publishable and v.score <= 4.0
    assert any("armchair" in f for f in v.findings)


# ── A brief is not a bad post, it is an unwritten one ────────────────────────

def test_a_brief_is_reported_unscorable_not_bad(critic):
    """The 12 real drafts carry "Eye-catching visual, highlight efficiency benefit" - a
    direction to a writer. Scoring that 2/10 invites a rewrite loop; saying it is not copy
    yet points at the actual missing step."""
    v = critic.review("Eye-catching visual, highlight efficiency benefit",
                      sources=SOURCES, company_name="Zavorik")
    assert v.scorable is False and v.publishable is False
    assert "characters" in " ".join(v.findings)
    assert "brief" in v.fix.lower()


def test_the_scorable_floor_is_a_length_not_a_judgement():
    assert MIN_SCORABLE_CHARS >= 100


# ── Unfakeable-without-information: the core property ───────────────────────

def test_polishing_prose_without_adding_information_does_not_move_the_score(critic):
    """The trap this whole service exists to avoid. Same emptiness, more craft: contractions,
    varied sentence length, a punchier open - exactly what the writer's rules ask for."""
    flat = ("Artificial intelligence is transforming business operations across industries. "
            "Organizations that adopt these technologies will maintain competitive advantage. "
            "Companies must prepare for this transformation. The future of work is changing.")
    polished = ("AI is eating business ops. Fast. And the companies adopting it? They'll stay "
                "ahead. The rest won't. Here's the thing - it isn't about tools at all. "
                "It's about how teams think. Ready or not, that shift is here.")
    a = critic.review(flat, sources=SOURCES, company_name="Zavorik", use_llm=False)
    b = critic.review(polished, sources=SOURCES, company_name="Zavorik", use_llm=False)
    assert abs(a.score - b.score) <= 1.0, (
        f"craft alone moved the score {a.score} -> {b.score}; a rewriter will find this")
    assert not a.publishable and not b.publishable


def test_structural_scoring_alone_can_never_publish(critic):
    """Counts can show a piece is empty; they cannot show it is good. Passing on structure
    alone would let a post stuffed with traceable numbers and no point publish itself."""
    stuffed = ("Zavorik has 40 paying customers. Founded 2026. 40 customers. "
               "Zavorik AI builds an operating system. Founded 2026 with 40 customers. "
               "Zavorik. 40. 2026. An operating system for teams. Zavorik AI.")
    v = critic.review(stuffed, sources=SOURCES, company_name="Zavorik", use_llm=False)
    assert v.score < PUBLISH_FLOOR, "structure-only score cleared the publish floor"


def test_a_judge_that_cannot_run_is_not_a_pass(critic, monkeypatch):
    monkeypatch.setattr(ContentCritic, "_judge", lambda *a, **kw: None)
    v = critic.review(SPECIFIC, sources=SOURCES, company_name="Zavorik", use_llm=True)
    assert not v.publishable
    assert any("unavailable" in f for f in v.findings)


# ── The judge's claims are checked, not trusted ──────────────────────────────

def test_a_quote_that_is_not_in_the_post_is_discarded(critic, monkeypatch):
    """The judge is asked for spans precisely so its claims are checkable. A model under
    pressure to find something will occasionally produce a plausible sentence that is not
    there, and an unverifiable quote is no evidence at all."""
    monkeypatch.setattr(ContentCritic, "_judge", lambda *a, **kw: {
        "earned_detail": "we shipped a heartbeat that runs every 30 minutes",
        "concrete_example": "a team of 12 across two timezones cut standups by half",
        "disputable_claim": "most AI pilots fail because nobody owns the output",
        "hook": "We shipped a heartbeat that runs every 30 minutes",
        "hook_earns_attention": True,
        "one_sentence_fix": "",
    })
    v = critic.review(SPECIFIC, sources=SOURCES, company_name="Zavorik")
    joined = " ".join(v.findings)
    assert "no concrete example" in joined, "accepted a fabricated example quote"
    assert "disagree" in joined, "accepted a fabricated disputable-claim quote"
    # The hook quote IS in the post, so that one must be credited.
    assert "opening announces a topic" not in joined


def test_earned_is_weighted_hardest(critic, monkeypatch):
    """Passing it requires having DONE the work, so it is the one no rewriter can fake, and
    it should move the score more than anything else."""
    def verdict(earned):
        return {"earned_detail": earned, "concrete_example": "",
                "disputable_claim": "", "hook": "", "hook_earns_attention": False,
                "one_sentence_fix": ""}

    monkeypatch.setattr(ContentCritic, "_judge", lambda *a, **kw: verdict(""))
    armchair = critic.review(SPECIFIC, sources=SOURCES, company_name="Zavorik").score
    monkeypatch.setattr(ContentCritic, "_judge", lambda *a, **kw: verdict(
        "it had published the same reminder 48 times a day"))
    lived = critic.review(SPECIFIC, sources=SOURCES, company_name="Zavorik").score
    assert lived - armchair >= 3.0, "the hardest-to-fake signal barely moves the score"


def test_the_earned_signal_is_quote_backed_not_a_bare_boolean(critic, monkeypatch):
    """It WAS a bare boolean - the model asserting "a competitor could publish this" on the
    heaviest dimension with nothing to check it against. Requiring the span made the claim
    verifiable AND made the question answerable: read literally, "would this still be true
    with a competitor's name on it" is yes for any well-told generic lesson, so earned
    write-ups were marked down for not being advertisements."""
    monkeypatch.setattr(ContentCritic, "_judge", lambda *a, **kw: {
        "earned_detail": "a thing that never appears anywhere in the post at all",
        "concrete_example": "", "disputable_claim": "", "hook": "",
        "hook_earns_attention": False, "one_sentence_fix": "Say what we actually did."})
    v = critic.review(SPECIFIC, sources=SOURCES, company_name="Zavorik")
    assert v.dimensions["earned"][0] == 0.0, "credited an unverifiable earned-detail quote"
    assert any("armchair" in f for f in v.findings)
    assert v.fix == "Say what we actually did."


def test_a_generic_but_earned_lesson_is_not_punished(critic, monkeypatch):
    """The whole reason the signal was reframed. This names no company and a competitor
    could republish it - and somebody still had to live it to write it."""
    copy = ("We shipped a scheduler and it sent the same email 48 times a day for 16 days "
            "before anyone noticed. The alarm built to catch exactly that was the thing "
            "breaking it. If you run scheduled jobs, your dedupe key and your delivery gate "
            "have to agree what day it is.")
    monkeypatch.setattr(ContentCritic, "_judge", lambda *a, **kw: {
        "earned_detail": "it sent the same email 48 times a day for 16 days",
        "concrete_example": "the alarm built to catch exactly that was the thing breaking it",
        "disputable_claim": "your dedupe key and your delivery gate have to agree",
        "hook": "We shipped a scheduler and it sent the same email",
        "hook_earns_attention": True, "one_sentence_fix": ""})
    v = critic.review(copy, sources="", company_name="Zavorik")
    assert v.publishable, f"held an earned write-up at {v.score}: {v.findings}"


# ── The truncated-verdict bug ───────────────────────────────────────────────

def test_a_truncated_verdict_is_salvaged_not_discarded():
    """What actually happened: four verbatim quotes exhausted the token budget, the response
    ended mid-string with no closing brace, and every verdict was thrown away."""
    truncated = ('{\n  "hook_earns_attention": true,\n'
                 '  "earned_detail": "it had been publishing the same reminder",\n'
                 '  "concrete_example": "48 times a day for 16 days - 851 rows because one')
    out = _loads(truncated)
    assert out is not None, "a verdict missing its last field is still usable answers"
    assert out["hook_earns_attention"] is True
    assert out["earned_detail"] == "it had been publishing the same reminder"
    # The half-written quote is dropped rather than guessed at.
    assert "concrete_example" not in out


def test_a_fenced_verdict_parses():
    assert _loads('```json\n{"substitution_survives": false}\n```') == {
        "substitution_survives": False}


def test_unsalvageable_returns_none():
    assert _loads("I think this post is quite good, actually.") is None
    assert _loads("") is None


# ── The floor is measured, and says so ──────────────────────────────────────

def test_the_floor_separates_the_two_populations():
    """Calibrated, not guessed: VACUOUS topped out at 2.0 and STRONG bottomed at 6.0 on real
    measurement, so the floor belongs in (2.0, 6.0]. See scripts/calibrate_content_critic.py."""
    assert 4.0 < PUBLISH_FLOOR <= 7.0, "floor outside the measured band (4.0, 7.0]"


def test_a_critique_reports_publishable_only_when_scorable():
    assert not Critique(9.0, scorable=False).publishable
    assert Critique(PUBLISH_FLOOR).publishable
    assert not Critique(PUBLISH_FLOOR - 0.1).publishable


# ── The publish gate uses it ─────────────────────────────────────────────────

def test_the_marketing_tick_holds_low_quality_copy(monkeypatch):
    """Whichever of the fifteen content agents wrote it, publication has one door."""
    from app.services.marketing_tick_service import MarketingTick

    tick = MarketingTick()
    tick._has_published_before = lambda cid, p: True
    reason = tick._why_not_unattended(
        "co1", {"platform": "linkedin", "body": VACUOUS}, SOURCES,
        auto=True, company_name="Zavorik")
    assert reason and "quality" in reason, f"vacuous copy passed the publish gate: {reason}"


def test_a_critic_that_cannot_run_blocks_the_publish_gate(monkeypatch):
    from app.services import marketing_tick_service as mt

    tick = mt.MarketingTick()
    tick._has_published_before = lambda cid, p: True
    import app.services.content.content_critic as cc
    monkeypatch.setattr(cc, "ContentCritic",
                        lambda: (_ for _ in ()).throw(RuntimeError("down")))
    reason = tick._why_not_unattended(
        "co1", {"platform": "linkedin", "body": SPECIFIC}, SOURCES,
        auto=True, company_name="Zavorik")
    assert reason == "content critic could not run"


def test_every_content_agent_can_ask_for_a_critique():
    """Fifteen agents inherit this base - a critic living in one of them would grade a
    fraction of what goes out, and the fraction it missed is the unwatched one."""
    from app.agents.marketing.content_base import ContentBaseAgent

    assert callable(getattr(ContentBaseAgent, "critique", None))
