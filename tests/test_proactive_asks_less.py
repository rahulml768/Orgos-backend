"""The review was asking permission for things it was already allowed to do.

A real morning digest, from a real workspace, put five items under *Needs you*. Reading
them back:

  "Confirmation on the SEO audit readiness"        - an audit is read-only research that
                                                     reaches nobody. It should have been RUN.
  "Agenda input for the product growth meeting"    - the agenda was a draft it could have
                                                     written and asked them to correct.
  "Approval for the job-post draft"                - publishing is outbound. Correct ask.
  "Partner details for tomorrow's meeting"         - usually on the calendar invite.
  "Location + comp band for the open requisition"  - a real gap, but the band is a market
                                                     rate it could look up and propose.

And the *Next* list carried the same requisition blocker twice, as two separate items, so
one missing answer was counted as two.

The cause was a caution written about TASKS - "a task nobody asked for sits on a real
person's list, so when you are not certain, propose it instead" - which is right, and which
the model generalised to every kind of action. Nothing in the prompt distinguished work
that lands on a PERSON from work that lands on NOBODY, and those have opposite defaults: a
task you were unsure about costs someone a chore, while research you were unsure about
costs a click to ignore and might have answered the question.

The result is a review that finds the right thing, works out exactly who should look at it,
then asks permission to do what it was already allowed to do. The answer comes back yes, a
day late, and the founder spent a decision to get there.
"""

import re

import pytest

from app.services.company.proactive_service import (
    MAX_DELEGATIONS_PER_RUN, SAFE_TOOLS, _REVIEW_PROMPT,
)


# ── the test that decides act-or-ask ─────────────────────────────────────────

def test_the_question_is_who_pays_not_how_confident_it_feels():
    """Confidence is the wrong axis: it is unmeasurable and it drifts. Who bears the cost
    of being wrong is a fact about the ACTION and gives the same answer every time."""
    assert "WHO PAYS IF THIS TURNS OUT TO BE UNWANTED" in _REVIEW_PROMPT
    assert "not how confident you feel" in _REVIEW_PROMPT


def test_all_three_answers_are_spelled_out_with_their_default():
    for who, default in (("NOBODY", "DO IT"), ("A PERSON", "PROPOSE it"),
                         ("THE COMPANY", "NEEDS THEM")):
        assert who in _REVIEW_PROMPT
        assert default in _REVIEW_PROMPT


def test_asking_to_do_free_work_is_named_as_the_failure_it_is():
    """"Shall I have someone run an audit?" is internal work wearing an approval's
    clothes. Running it costs nothing and returns information; asking costs a decision and
    returns none."""
    assert "wearing the third kind's clothes" in _REVIEW_PROMPT
    assert "was never a question" in _REVIEW_PROMPT


def test_the_task_caution_is_fenced_so_it_stops_leaking():
    """This is the actual bug. The caution is correct FOR TASKS and was being applied to
    research and drafts, where "I am not certain" is a reason to go find out."""
    assert "That caution is about TASKS specifically" in _REVIEW_PROMPT
    assert "Do not carry it across to work that lands on nobody" in _REVIEW_PROMPT
    assert "a reason to go and find out, not a reason to ask" in _REVIEW_PROMPT


def test_read_only_work_is_delegated_rather_than_asked_about():
    assert "Do not ask to delegate read-only work" in _REVIEW_PROMPT


def test_the_delegation_cap_is_a_ceiling_not_a_budget_to_underspend():
    """The cap was never what stopped it - the hesitation was. It asked about two audits
    instead of running one, so the limit sat unused while the founder got the questions."""
    assert "not a budget to underspend" in _REVIEW_PROMPT
    assert "two questions asked" in _REVIEW_PROMPT
    assert 0 < MAX_DELEGATIONS_PER_RUN <= 3, "the ceiling itself still stands"


def test_the_boundary_did_not_move():
    """Every word above makes the pass act MORE readily, which is only safe because what it
    can reach is unchanged. This is the line that must not have drifted."""
    for forbidden in ("prepare_tool_action", "start_workflow", "propose_workflow",
                      "schedule_event", "use_playbook", "resolve_open_question",
                      "start_initiative", "resolve_suggestion"):
        assert forbidden not in SAFE_TOOLS

    assert "they can research, write and record, and they cannot publish, send or spend" \
        in _REVIEW_PROMPT
    assert "delegate the DRAFT, never the delivery" in _REVIEW_PROMPT


# ── the asks that survive have to be worth the interruption ──────────────────

def test_it_must_look_before_it_asks():
    """An ask it could have answered is the most expensive kind - it spends their attention
    on something already within reach, and tells them it did not look."""
    assert "ANSWER IT YOURSELF BEFORE YOU ASK" in _REVIEW_PROMPT
    assert "most expensive kind" in _REVIEW_PROMPT
    assert "say that you looked" in _REVIEW_PROMPT


def test_a_pay_band_is_researched_and_proposed_rather_than_left_blank():
    """A blank question hands the work back. A proposed number turns it into a correction,
    which is a second of their time instead of a task on their list."""
    assert "market rate you can look up and PROPOSE" in _REVIEW_PROMPT


def test_one_blocker_is_one_ask():
    """The real digest listed "open requisition" and "empty candidate pipeline" as separate
    items. One missing answer, counted twice - and the "needs you" count is what the strip
    and the subject line both report."""
    assert "ONE BLOCKER IS ONE ASK" in _REVIEW_PROMPT


def test_there_is_a_ceiling_on_asks_at_all():
    """MAX_DELEGATIONS_PER_RUN caps how much it STARTS and nothing capped how much it
    ASKED, so the cheap path had no limit on it. Five decisions in a morning summary is a
    chore wearing a digest's clothes."""
    assert "THREE ASKS IS THE CEILING" in _REVIEW_PROMPT
    assert "forwarded your inbox" in _REVIEW_PROMPT


def test_the_rule_is_repeated_where_the_list_is_actually_written():
    """Guidance 40 lines above the section it governs is guidance the model has stopped
    attending to by the time it matters."""
    # Bounded at the next heading. Needs-you now comes BEFORE Next, so an open-ended slice
    # would happily pass on a rule that had drifted into the following section.
    needs_you = _REVIEW_PROMPT[_REVIEW_PROMPT.index("• *What needs you*"):
                               _REVIEW_PROMPT.index("• *What happens next*")]
    assert "WHO PAYS" in needs_you
    assert "Three is the ceiling" in needs_you
    assert "delete it and look into X" in needs_you


def test_an_empty_needs_you_is_framed_as_a_good_outcome():
    """If a quiet morning reads as a failed run, every run finds something to ask."""
    assert "omitting it is a good morning, not an empty one" in _REVIEW_PROMPT


# ── the two lists have to be two lists ───────────────────────────────────────

def test_next_and_needs_you_are_told_apart_explicitly():
    """The real digest printed the same five items under both headings. A founder who sees
    two sections over one list concludes the structure is decoration - which is worse than
    having had no structure, because it burns the reader's trust in the format itself."""
    assert "*What happens next* AND *What needs you* ARE NOT THE SAME LIST" in _REVIEW_PROMPT
    assert "one item printed twice" in _REVIEW_PROMPT


def test_each_list_is_defined_by_whose_action_it_describes():
    """Whose work is it - a fact about the line, checkable by reading it. "Is it important
    enough?" would be a judgement, and judgements drift."""
    assert "what YOU are going to do" in _REVIEW_PROMPT
    assert "what you need FROM them" in _REVIEW_PROMPT
    assert "Never a question" in _REVIEW_PROMPT


def test_there_is_a_test_for_a_line_being_in_the_wrong_list():
    """Movable without rewriting = wrong list. It works because a line written as YOUR move
    cannot be read as a request, and vice versa."""
    assert "moved between them without being rewritten" in _REVIEW_PROMPT


def test_a_blocked_move_stays_a_move_rather_than_becoming_a_question():
    """"Reese prepares the audit once you confirm" belongs in Next; the confirmation
    belongs in Needs you. That is one item in each list, not the same item twice."""
    assert "names what it waits for" in _REVIEW_PROMPT


# ── how each line has to read ────────────────────────────────────────────────

def test_an_ask_states_a_position_instead_of_handing_the_thinking_back():
    """A chief of staff arrives having thought about it. "Is the audit ready?" is the
    opposite of that - and an ask with no reason attached is usually one it could have
    just done."""
    assert "SAY WHAT YOU CONCLUDED, NOT 'ASK ME'" in _REVIEW_PROMPT
    assert "hands the thinking back" in _REVIEW_PROMPT
    assert "carries the REASON you stopped rather than proceeded" in _REVIEW_PROMPT


def test_every_line_has_to_say_why():
    """Without it a recommendation is a to-do copied off a dashboard - and there is nothing
    for the founder to disagree WITH, so "no" becomes their only response."""
    assert "EVERY LINE CARRIES ITS WHY" in _REVIEW_PROMPT
    assert "say no for a reason" in _REVIEW_PROMPT


def test_a_symptom_has_to_be_told_as_what_it_costs():
    """"Empty candidate pipeline" is a fact about a screen nobody is looking at."""
    assert "NAME THE IMPACT, NOT THE SYMPTOM" in _REVIEW_PROMPT
    assert "problem → consequence" in _REVIEW_PROMPT


def test_did_reports_findings_rather_than_tool_calls():
    """"Ran deep_research" is the run's own log leaking into a founder's inbox, and a tool
    name means nothing to them."""
    did = _REVIEW_PROMPT[_REVIEW_PROMPT.index("• *What I did*"):_REVIEW_PROMPT.index("• *What happens next*")]
    assert "what CHANGED because of what you ran, not which tools you called" in did
    assert "not proof you were busy" in did


def test_an_assumption_has_to_be_one_that_could_have_gone_the_other_way():
    """"I assumed you want the audit run today" is the obvious reading of a thing it just
    proposed. Listing it wastes the one section built for catching its own errors."""
    assert "A REAL ASSUMPTION COULD HAVE GONE THE OTHER WAY" in _REVIEW_PROMPT
    assert "would a reasonable founder have assumed the opposite" in _REVIEW_PROMPT.lower()
    assert "judgement call you MADE on their behalf" in _REVIEW_PROMPT


# ── length, on both sides ────────────────────────────────────────────────────

def test_the_plan_has_a_ceiling_as_well_as_the_asks():
    """Seven numbered moves and five asks was the real digest. Capping only the asks would
    have moved the pile rather than cut it."""
    assert "FOUR MOVES AT MOST" in _REVIEW_PROMPT
    assert "has been given none" in _REVIEW_PROMPT


def test_dropped_items_are_framed_as_deferred_not_lost():
    """The pass runs daily. Something genuinely worth raising will be found again tomorrow,
    which is what makes cutting it safe rather than negligent."""
    assert "tomorrow's pass, which will still find them" in _REVIEW_PROMPT


# ── "Alex handled it", not "Alex asked me" ───────────────────────────────────

def test_the_spine_is_can_i_do_this_myself():
    """One question, asked of every finding, that produces the behaviour on its own -
    where a list of cautions produced a list of questions."""
    assert "can I do this myself?" in _REVIEW_PROMPT
    assert "what is the MINIMUM I need from them" in _REVIEW_PROMPT


def test_it_is_applied_before_writing_rather_than_as_a_trim():
    """A digest assembled first and trimmed after keeps its shape - it stays a list of
    things noticed, with the handleable ones still sitting in it as questions."""
    assert "Run this before you write, not after" in _REVIEW_PROMPT
    assert "so what did you actually do?" in _REVIEW_PROMPT


def test_reversible_work_is_started_with_an_undo_rather_than_a_question():
    """The sharpest form of the whole idea: acting and offering the undo costs them
    nothing when you were right and one word when you were wrong, where asking costs a
    decision every time - including all the times the answer was obviously yes."""
    assert "ACT AND OFFER THE UNDO INSTEAD OF ASKING" in _REVIEW_PROMPT
    assert "one word if you were wrong" in _REVIEW_PROMPT


def test_the_undo_pattern_stops_at_the_company_boundary():
    """There is no undo on a sent email. The pattern is only safe because it is fenced to
    work that stays inside."""
    assert "never applies to anything that leaves the company" in _REVIEW_PROMPT


def test_a_blocker_arrives_with_the_plan_it_is_holding_up():
    """A bare request for a fact is homework. The same ask, with what is already ready and
    what runs the moment it lands, reads as a machine waiting on one input."""
    assert "A BLOCKER IS NOT A QUESTION, IT IS A STALLED PLAN" in _REVIEW_PROMPT
    assert "Never send a bare request for a fact" in _REVIEW_PROMPT


def test_the_plan_is_written_as_the_consequence_of_the_answer_arriving():
    assert "CONSEQUENCE of that answer arriving" in _REVIEW_PROMPT
    assert "feeling asked and feeling served" in _REVIEW_PROMPT


def test_the_sections_run_handled_then_blocked_then_what_follows():
    """The order is the argument. Ending on the plan reads as a machine waiting on one
    input; ending on the ask leaves the same facts reading as a list of chores."""
    order = [m.group(1) for m in re.finditer(r"• \*([^*]+)\*", _REVIEW_PROMPT)]
    assert order == ["What I did", "What needs you", "What happens next", "What I assumed"]
    assert "THE ORDER OF THESE PARTS IS THE ARGUMENT" in _REVIEW_PROMPT


def test_the_shape_is_prescribed_and_the_wording_is_not():
    """Every example above shows the difference between two KINDS of line. Copied as
    phrasing they would produce an identical email every morning, which stops being read
    on the third day however good the phrasing was."""
    assert "THE SHAPE IS FIXED, THE WORDS ARE YOURS" in _REVIEW_PROMPT
    assert "not to be reused" in _REVIEW_PROMPT
    assert "stops being read on the third day" in _REVIEW_PROMPT


# ── the renderers have to survive the prompt being tuned ─────────────────────

def test_the_headings_name_their_own_subject():
    """The rename does the work the prompt spends a paragraph on. "Next" is ambiguous -
    next what, done by whom - and that ambiguity is exactly what let it fill up with the
    founder's questions. "What happens next" cannot be read as a request, and "What needs
    you" cannot be read as a plan, so the split holds up without being policed."""
    order = [m.group(1) for m in re.finditer(r"• \*([^*]+)\*", _REVIEW_PROMPT)]
    assert order == ["What I did", "What needs you",
                     "What happens next", "What I assumed"]
    for name in order:
        assert name.lower().startswith("what"), f"{name} does not say whose it is"


def test_an_ask_carries_its_size_where_that_is_known():
    """"Approve the audit" makes them stop and work out what they are signing up for, and
    an unsized ask gets deferred rather than answered."""
    assert "Where you know the SIZE of what you are asking" in _REVIEW_PROMPT
    assert "gets deferred rather than answered" in _REVIEW_PROMPT


def test_the_size_is_never_invented():
    """A made-up "fifteen minutes" is worse than no figure: it is the kind of detail that
    is believed precisely because nobody would think to check it."""
    assert "Never invent the figure" in _REVIEW_PROMPT


@pytest.mark.parametrize("heading,tone", [
    ("What I did", "done"),
    ("What needs you", "action"),
    ("What happens next", "plan"),
    ("What I assumed", "caveat"),
])
def test_the_renamed_sections_still_render_in_their_own_tone(heading, tone):
    """The rename happened after the renderers were built. Exact matching would have made
    every section grey the moment the prompt was tuned - and nothing would have failed."""
    from app.services.social import digest_format
    assert digest_format._tone(heading) == tone


def test_digests_written_before_the_rename_still_render():
    """`daily_briefings` holds months of rows using the old headings, and the inbox shows
    them. A rename that quietly greyed out the archive would be a silent regression in the
    one place a founder goes to look back."""
    from app.services.social import digest_format
    for old, tone in (("Did", "done"), ("Needs you", "action"),
                      ("Next", "plan"), ("Assumed", "caveat")):
        assert digest_format._tone(old) == tone




@pytest.mark.parametrize("heading,tone", [
    ("Did", "done"),
    ("What I did", "done"),
    ("Needs you", "action"),
    ("What needs you", "action"),
    ("⚠ What needs you", "action"),
    ("What happens next", "plan"),
    ("3. Risks", "risk"),
    ("Something nobody styled", "note"),
])
def test_a_reworded_heading_keeps_its_tone(heading, tone):
    """These headings have already moved once. Exact matching would answer each future
    rewrite by silently dropping the section to grey - nothing fails, the founder just
    gets a duller page and nobody finds out why."""
    from app.services.social import digest_format
    assert digest_format._tone(heading) == tone
