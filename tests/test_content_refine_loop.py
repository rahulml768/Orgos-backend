"""The rewrite loop, and the guard that stops it becoming the loop that already failed here.

content_quality's docstring records the failure this must not repeat: a metric and an
optimiser pointed at the same signal, so "the score went from 70 to 8" while ZeroGPT still
read the output as 70.5% AI. Nothing improved except the number.

`refine` is a scorer with a rewriter attached, which is that shape exactly - so the tests
that matter are the ones about when it STOPS:

  * a piece scores badly because there was nothing to say. Asking for a prettier version of
    the same nothing cannot help, so each round goes and LEARNS the missing thing first.
  * if a rewrite does not raise the score it added no information, and every further round
    is pure gradient ascent on the critic's blind spots. Stop.
  * no evidence, no rewrite. Rewriting with nothing new is the laundering this prevents.
  * keep the BEST version, not the last. A rewrite can be worse.
"""

from __future__ import annotations

import pytest

from app.agents.marketing.content_base import ContentBaseAgent


class _Agent(ContentBaseAgent):
    """Only the four seams `refine` touches. Building a real agent would drag in the LLM,
    the repositories and the search client, none of which this behaviour depends on."""

    ROLE = "test"

    def __init__(self, scores, *, evidence="a real number: 851 rows over 16 days",
                 rewrite="rewritten copy that is long enough to be judged properly"):
        self._scores = list(scores)
        self._evidence = evidence
        self._rewrite = rewrite
        self.critiqued: list[str] = []
        self.searched: list[str] = []
        self.rewrote: list[dict] = []

    def critique(self, copy, *, sources="", channel=""):
        self.critiqued.append(copy)
        score = self._scores[min(len(self.critiqued) - 1, len(self._scores) - 1)]
        return {"score": score, "scorable": True, "publishable": score >= 6.0,
                "findings": ["no concrete example"] if score < 6.0 else [],
                "fix": "say how long the migration actually took us" if score < 6.0 else ""}

    def _evidence_for(self, gap, *, topic=""):
        self.searched.append(gap)
        return self._evidence

    def _rewrite_with(self, copy, *, gap, evidence, channel):
        self.rewrote.append({"copy": copy, "gap": gap, "evidence": evidence})
        return self._rewrite


ORIGINAL = "A post that says very little but is long enough for the critic to score it."


# ── It goes through research, not just rewriting ──────────────────────────────

def test_the_loop_learns_before_it_writes():
    """The whole design. A piece scores badly because there was nothing to say - asking the
    same model to say the same nothing more beautifully produces the same score."""
    a = _Agent([3.0, 8.0])
    out = a.refine(ORIGINAL, topic="scheduler bug")

    assert a.searched, "rewrote without going to look for the missing information first"
    assert a.searched[0] == "say how long the migration actually took us", (
        "searched for something other than the gap the critic named")
    assert a.rewrote[0]["evidence"], "rewrote without handing the evidence over"
    assert out["copy"] == a._rewrite and out["improved"]


def test_no_evidence_means_no_rewrite():
    """Rewriting with nothing new is exactly the laundering this exists to prevent."""
    a = _Agent([3.0, 9.0], evidence="")
    out = a.refine(ORIGINAL)

    assert a.rewrote == [], "rewrote with no new information to add"
    assert out["copy"] == ORIGINAL
    assert out["rounds"][-1]["stopped"] == "no evidence found for the gap"


def test_a_critic_with_no_specific_gap_does_not_trigger_a_blind_rewrite(monkeypatch):
    a = _Agent([3.0])
    monkeypatch.setattr(_Agent, "critique", lambda self, c, **kw: {
        "score": 3.0, "scorable": True, "publishable": False,
        "findings": ["weak"], "fix": ""})
    out = a.refine(ORIGINAL)
    assert a.rewrote == []
    assert "no specific gap" in out["rounds"][-1]["stopped"]


# ── The guard that separates this from the loop that failed ──────────────────

def test_it_stops_when_the_score_stops_improving():
    """A rewrite that does not raise the score added no information. Every further round is
    gradient ascent on whatever the critic cannot see - which is how ai_likeness went from
    70 to 8 while the output stayed just as robotic."""
    a = _Agent([3.0, 3.0, 9.0])          # would reach 9.0 if it were allowed to keep going
    out = a.refine(ORIGINAL, rounds=5)

    assert len(a.rewrote) == 1, f"kept rewriting after the score stalled ({len(a.rewrote)}x)"
    assert "did not improve" in out["rounds"][-1]["stopped"]
    assert not out["improved"]


def test_rounds_are_bounded_even_while_improving():
    a = _Agent([2.0, 3.0, 4.0, 5.0, 5.5])
    out = a.refine(ORIGINAL, rounds=2)
    assert len(a.rewrote) == 2
    assert not out["critique"]["publishable"]
    assert out["improved"], "improved but reported otherwise"


def test_it_stops_as_soon_as_it_is_publishable():
    a = _Agent([3.0, 7.0, 9.0])
    a.refine(ORIGINAL, rounds=5)
    assert len(a.rewrote) == 1, "kept spending after the piece was already good enough"


# ── Best, not last ───────────────────────────────────────────────────────────

def test_it_keeps_the_best_version_not_the_last():
    """A rewrite can be worse. Shipping the last one because it was last is superstition."""
    a = _Agent([3.0, 8.0, 4.0], rewrite="the good rewrite, comfortably long enough to score")
    out = a.refine(ORIGINAL, rounds=3)
    assert out["copy"] == "the good rewrite, comfortably long enough to score"
    assert out["critique"]["score"] == 8.0


# ── Cheap paths stay cheap ───────────────────────────────────────────────────

def test_copy_that_is_already_good_costs_nothing():
    a = _Agent([8.0])
    out = a.refine(ORIGINAL)
    assert a.searched == [] and a.rewrote == []
    assert out["copy"] == ORIGINAL and not out["improved"]


def test_a_brief_is_not_sent_round_the_loop(monkeypatch):
    """It is not a bad post, it is an unwritten one - and a rewrite loop would only make the
    brief prettier while the actual missing step stays missing."""
    a = _Agent([0.0])
    monkeypatch.setattr(_Agent, "critique", lambda self, c, **kw: {
        "score": 0.0, "scorable": False, "publishable": False,
        "findings": ["only 48 characters"], "fix": "Write the copy."})
    out = a.refine("Eye-catching visual, highlight efficiency benefit")
    assert a.rewrote == [], "sent a brief round a rewrite loop"
    assert out["copy"] == "Eye-catching visual, highlight efficiency benefit"


# ── It is auditable ──────────────────────────────────────────────────────────

def test_the_trail_records_every_round_with_its_gap():
    """An approval that has to be answered by a person should be able to say what was tried."""
    a = _Agent([2.0, 4.0, 5.0])
    out = a.refine(ORIGINAL, rounds=2)
    rounds = out["rounds"]
    assert [r["round"] for r in rounds] == [0, 1, 2]
    assert rounds[0]["score"] == 2.0 and rounds[-1]["score"] == 5.0
    assert all("gap" in r for r in rounds[1:]), "no record of what each round went after"


def test_every_content_agent_has_the_loop():
    """Fifteen agents inherit this base; a loop on one of them would improve a fraction."""
    assert callable(getattr(ContentBaseAgent, "refine", None))
    assert ContentBaseAgent.REFINE_ROUNDS >= 1


# ── Claims the sources do not contain come OUT - and that needs no evidence ──

class _Inventing(_Agent):
    """Critic says the post states unsupported facts; there is nothing to search for."""

    def __init__(self, cleaned, **kw):
        super().__init__([4.0, 7.0], evidence="", **kw)
        self._cleaned = cleaned
        self.removed: list[list[str]] = []

    def critique(self, copy, *, sources="", channel=""):
        self.critiqued.append(copy)
        bad = "never takes a vacation" in copy
        return {"score": 4.0 if bad else 7.0, "scorable": True, "publishable": not bad,
                "findings": ["states as fact what our sources do not contain"] if bad else [],
                "fix": "Remove every invented claim" if bad else "",
                "removes": ["never takes a vacation"] if bad else []}

    def _rewrite_without(self, copy, spans, *, sources, channel):
        self.removed.append(list(spans))
        return self._cleaned


INVENTED = "Meet a team that never takes a vacation and scales instantly. We staff your company."


def test_an_invented_claim_is_taken_out_even_when_there_is_nothing_to_search_for():
    """The case that shipped: the post was made up from nothing, so the search for evidence
    came back empty, the loop stopped, and the draft the critic had called unpublishable went
    on to the founder unchanged."""
    agent = _Inventing("We staff your company with AI specialists you direct through Alex.")
    out = agent.refine(INVENTED, sources="Agentra staffs a company with AI specialists.")
    assert agent.searched == []                      # nothing was looked up: nothing was needed
    assert agent.removed == [["never takes a vacation"]]
    assert out["copy"].startswith("We staff your company") and out["improved"] is True


def test_a_rewrite_that_kept_the_claim_is_not_shipped():
    agent = _Inventing("")                           # _rewrite_without refuses a copy that kept it
    out = agent.refine(INVENTED, sources="x")
    assert out["copy"] == INVENTED and out["improved"] is False
