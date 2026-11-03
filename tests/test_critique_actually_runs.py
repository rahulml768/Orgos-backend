"""The critic was built, tested, and never asked.

`ContentBaseAgent.refine` - write, critique, find the missing fact, rewrite, re-score -
had a full test file and NO caller anywhere in the product. The critic it wraps did run,
but only at the unattended publish gate in MarketingTick, which decides whether a queued
post may go out on its own. Copy handed to the founder in chat was judged by nothing.

So the one path a person actually reads was the one path with no quality floor on it, and
a post the founder called unreadable arrived with nothing having flagged it. The tests all
passed the whole time, because they called `refine` directly - which is exactly what
production never did.

These tests are therefore mostly about WIRING. A quality loop nobody invokes is not a
quality loop.
"""

import pytest

from app.agents.marketing.content_base import ContentBaseAgent


class _Agent(ContentBaseAgent):
    """Only the seams `improve_before_showing` touches - a real agent would drag in the
    LLM, the DB and the search stack, none of which this is about."""

    def __init__(self, *, verdicts, rewrite="REWRITTEN", evidence="a fact from our docs"):
        self._verdicts = list(verdicts)
        self._rewrite = rewrite
        self._evidence = evidence
        self.critiqued = []
        self.rewrites = 0

    def critique(self, copy, *, sources="", channel=""):
        self.critiqued.append((copy, channel))
        return self._verdicts.pop(0) if self._verdicts else self._verdicts_last

    def _evidence_for(self, gap, *, topic=""):
        return self._evidence

    def _rewrite_with(self, copy, *, gap, evidence, channel):
        self.rewrites += 1
        return self._rewrite


def _bad(fix="say what it does"):
    return {"score": 3.0, "scorable": True, "publishable": False,
            "findings": ["could be any company"], "fix": fix}


def _good(score=8.0):
    return {"score": score, "scorable": True, "publishable": True,
            "findings": [], "fix": ""}


def test_weak_copy_comes_back_improved():
    a = _Agent(verdicts=[_bad(), _good()])
    assert a.improve_before_showing("generic post", channel="instagram") == "REWRITTEN"
    assert a.rewrites == 1


def test_copy_that_already_passes_is_left_alone():
    """The loop must not churn work that was fine - a rewrite that adds nothing is how
    copy gets worse, not better."""
    a = _Agent(verdicts=[_good()])
    assert a.improve_before_showing("a genuinely specific post") == "a genuinely specific post"
    assert a.rewrites == 0


def test_the_channel_reaches_the_critic():
    """An Instagram caption and a LinkedIn post are not judged the same way."""
    a = _Agent(verdicts=[_good()])
    a.improve_before_showing("copy", channel="instagram")
    assert a.critiqued[0][1] == "instagram"


def test_a_critic_that_cannot_run_never_costs_the_deliverable():
    class _Broken(_Agent):
        def critique(self, copy, *, sources="", channel=""):
            raise RuntimeError("critic down")

    assert _Broken(verdicts=[]).improve_before_showing("the post") == "the post"


@pytest.mark.parametrize("copy", ["", "   ", None])
def test_nothing_written_is_not_bad_writing(copy):
    a = _Agent(verdicts=[_good()])
    assert a.improve_before_showing(copy) == copy
    assert a.critiqued == []


def test_the_result_is_never_worse_than_what_came_in():
    """`refine` returns the BEST version seen, not the last. A rewrite that scores lower
    is discarded."""
    a = _Agent(verdicts=[_bad(), {"score": 1.0, "scorable": True, "publishable": False,
                                  "findings": ["worse"], "fix": "x"}])
    assert a.improve_before_showing("original copy") == "original copy"


# ── Wiring: the part that was actually missing ──────────────────────────────────
#
# Wired at ONE seam - `_llm_json_ctx`, which every content tool already calls - not at
# each tool. Fifteen agents inherit this base across marketing and sales, with over a
# hundred of those call sites between them. Three were wired by hand first, which is the
# exact mistake `critique`'s own docstring warns about: a critic living in a few of them
# grades a fraction of what goes out, and the fraction it misses is the fraction nobody
# is watching.


class _Ctx(_Agent):
    """A stand-in for the one call every content tool makes."""

    def __init__(self, payload, **kw):
        super().__init__(**kw)
        self.payload = payload

    def llm_json(self, instruction, evidence="", max_tokens=2400):
        return self.payload

    def _company_profile_line(self):
        return "we are ACME"

    def _sender_identity(self):
        return ""

    def _extra_llm_context(self, q):
        return ""

    _dept_id = None
    _agent_id = None


def _ctx(payload, verdicts):
    a = _Ctx(payload, verdicts=verdicts)
    a.company_id = "co-1"
    a._memory = type("M", (), {"search": lambda *a, **k: [],
                               "get_department_memory": lambda *a, **k: [],
                               "get_agent_memory": lambda *a, **k: []})()
    a._task = ""
    return a


LONG = "A post that says very little about anything at all, generically."


def test_every_content_tool_gets_the_critic_through_the_shared_call():
    """Not Quinn's tool, not Blake's - the call all of them make."""
    a = _ctx({"posts": [{"platform": "instagram", "copy": LONG}]},
             [_bad(), _good()])
    out = a._llm_json_ctx("write posts")
    assert out["posts"][0]["copy"] == "REWRITTEN"


def test_a_community_reply_is_copy_the_founder_reads():
    """Quinn's community_reply field is `reply`, not `copy`. Missing it from the
    critic keys left every drafted comment going to the founder unjudged."""
    a = _ctx({"reply": LONG, "platform": "linkedin"}, [_bad(), _good()])
    out = a._llm_json_ctx("draft a reply")
    assert out["reply"] == "REWRITTEN"


def test_copy_is_found_however_deeply_it_is_nested():
    """posts[].copy, emails[].body, a bare headline - every tool shapes it differently."""
    a = _ctx({"emails": [{"body": LONG}]}, [_bad(), _good()])
    assert a._llm_json_ctx("write emails")["emails"][0]["body"] == "REWRITTEN"


def test_labels_and_internal_fields_are_not_writing():
    """Putting a status or an owner through a writing critic would be nonsense - and
    every field critiqued is an LLM call that buys nothing."""
    a = _ctx({"summary": LONG, "status": LONG, "owner": LONG, "platform": LONG},
             [_bad(), _good()])
    a._llm_json_ctx("plan")
    assert a.critiqued == []


def test_a_short_value_is_a_label_not_a_piece_of_writing():
    a = _ctx({"copy": "Book a demo"}, [_bad(), _good()])
    assert a._llm_json_ctx("cta")["copy"] == "Book a demo"
    assert a.critiqued == []


def test_the_number_of_critic_calls_per_tool_call_is_bounded():
    """A twelve-slot posting queue must not become twelve critic loops."""
    a = _ctx({"queue": [{"copy": LONG + str(i)} for i in range(12)]},
             [_good()] * 40)
    a._llm_json_ctx("build the queue")
    assert len(a.critiqued) <= ContentBaseAgent._COPY_MAX_FIELDS


def test_the_channel_beside_the_copy_reaches_the_critic():
    a = _ctx({"posts": [{"platform": "instagram", "copy": LONG}]}, [_good()])
    a._llm_json_ctx("write posts")
    assert a.critiqued[0][1] == "instagram"


def test_work_for_someone_elses_brand_is_not_judged_against_ours():
    """The critic asks whether the copy could only have been written by US. That is the
    wrong question for a page commissioned for another company's site."""
    a = _ctx({"headline": LONG}, [_bad(), _good()])
    a._llm_json_ctx("write their page", include_company_context=False)
    assert a.critiqued == []


def test_a_tool_can_opt_out():
    a = _ctx({"copy": LONG}, [_bad(), _good()])
    a._llm_json_ctx("not prose", critique_copy=False)
    assert a.critiqued == []


def test_the_loop_has_a_caller_at_all():
    """The regression that started this: `refine` existed, passed its tests, and was
    called from nowhere. If this ever fails again, the critic is decorative."""
    import inspect
    from app.agents.marketing.copy_critique import CopyCritiqueMixin

    src = inspect.getsource(ContentBaseAgent) + inspect.getsource(CopyCritiqueMixin)
    assert "self.refine(" in src
    assert "_improve_copy_fields(" in inspect.getsource(ContentBaseAgent._llm_json_ctx)


# ── The loop must not buy specificity with lies ─────────────────────────────────
#
# Found by running this live for a pre-launch company. The critic's fix was "Add a
# concrete outcome, e.g., a client who cut campaign setup time by 50%" and the writer
# obliged: "Agentra's AI Department-as-a-Service cut recruitment time by [] weeks for a
# fast-growing startup". An invented customer, and a blank where the number should be.
# It scored 10/10, because the scorer asks whether copy is SPECIFIC, not whether it is
# TRUE - so wiring the critic in without this gate made the copy worse, not better.

from app.services.content.claim_checks import invented_in_rewrite

HONEST = "SMBs spend months recruiting and managing separate experts."


def test_the_rewrite_that_actually_shipped_is_rejected():
    bad = ("SMBs spend months recruiting. Agentra cut recruitment time by [] weeks for a "
           "fast-growing startup, letting them deploy a full AI team in minutes.")
    flags = invented_in_rewrite(HONEST, bad, "we staff companies with AI employees")
    assert any("placeholder" in f for f in flags)
    assert any("invented customer" in f for f in flags)


@pytest.mark.parametrize("bad", [
    "Agentra saved a leading SMB 40 hours a month.",
    "One client cut their campaign setup time in half.",
    "We helped several startups reduce hiring time.",
])
def test_an_unnamed_customer_is_still_an_invented_customer(bad):
    """`fabricated_proof` catches NAMED entities. The anonymous version is the easier lie
    to write and reads just as convincingly."""
    assert invented_in_rewrite(HONEST, bad, "")


@pytest.mark.parametrize("bad", [
    "Deploy in [] minutes.", "Cut costs by [X]%.", "Saves you ___ hours.",
    "Reduced onboarding by X weeks.",
])
def test_a_blank_left_where_a_fact_belonged_is_rejected(bad):
    """A rewrite that leaves a gap for a number is admitting it made the claim up - the
    same defect as an email signed '[Your Name]'."""
    assert invented_in_rewrite(HONEST, bad, "")


@pytest.mark.parametrize("ok", [
    "Agentra deploys a full AI team in minutes.",
    "See [our docs](https://agentra.live/docs) for the full list.",
    "Marketing and HR are live; Sales and Finance are coming soon.",
])
def test_honest_specific_copy_passes(ok):
    """The gate must not block the loop from doing its job - copy that gets sharper
    without claiming anything new is exactly what refine is for."""
    assert invented_in_rewrite(HONEST, ok, "") == []


def test_what_the_original_already_said_is_not_held_against_the_rewrite():
    """Judged as a DIFFERENCE. Otherwise the gate would demand the original be perfect
    before any improvement was allowed."""
    already = "One client cut setup time in half."
    assert invented_in_rewrite(already, already + " And it is fast.", "") == []


def test_a_claim_the_sources_support_is_not_an_invention():
    ok = "One client cut setup time in half."
    assert invented_in_rewrite(HONEST, ok, "case study: one client cut setup time in half") == []


def test_the_gate_is_wired_into_the_loop():
    import inspect

    from app.agents.marketing import content_base
    assert "invented_in_rewrite" in inspect.getsource(content_base.ContentBaseAgent.refine)


# ── The critic must not ask for proof this company cannot have ──────────────────
#
# The rubric's best question - could a stranger have written this from an armchair? - is
# right for anyone. The FIX it proposed was not. Five rounds running on Agentra's own
# pre-launch homepage: "Add a concrete result from a real client, e.g. 'Reduced busy-work
# by 45% for a retail client in the first month'". There is no retail client. That leaves
# the writer two moves - invent one, or sit at 4.5 forever - and it took the first.

from app.services.content.content_critic import _proof_available_line

PRE_LAUNCH = ("Agentra. Software that staffs your company with AI employees. Marketing and "
              "HR are live; Sales is built but not shipped and you are not charged for it. "
              "Everything is free during early access. Plans and prices are not set yet.")


def test_a_company_with_no_customers_is_told_not_to_ask_for_one():
    line = _proof_available_line(PRE_LAUNCH)
    assert "Do NOT" in line
    assert "case study" in line


@pytest.mark.parametrize("sources", [
    "Case study: Acme cut onboarding from 3 weeks to 4 days.",
    "Our customers report faster campaign setup.",
    "ARR grew to 40k this quarter.",
    "One client deployed for their support team in a week.",
])
def test_a_company_that_has_proof_is_left_alone(sources):
    """The demand for real results is the rubric working. It must keep working wherever
    the results exist."""
    assert _proof_available_line(sources) == ""


def test_it_still_asks_for_specifics_just_the_ones_that_exist():
    """Not a softer bar - a different one. 'Marketing and HR are live, Sales is not and
    you are not charged for it' is something no competitor could copy and no stranger
    could invent, which is the whole test."""
    line = _proof_available_line(PRE_LAUNCH)
    assert "hold the same bar" in line
    assert "live versus" in line


def test_nothing_known_is_treated_as_nothing_to_vouch_for():
    """Fails toward honesty: with no sources at all we cannot vouch for a customer
    result, so the critic must not send the writer looking for one."""
    assert _proof_available_line("") != ""


def test_it_is_wired_into_the_judge():
    import inspect

    from app.services.content.content_critic import ContentCritic
    assert "_proof_available_line" in inspect.getsource(ContentCritic._judge)
