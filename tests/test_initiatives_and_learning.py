"""Alex can now hold what the company is in the middle of, and learn from being told no.

Two gaps that turn out to be the same gap - the review had no memory of anything except
today.

The review compared the company against its CURRENT state: what is dated soon, what moved
outside, what was produced lately. All real, and all of it a snapshot. Nothing said "we are
three weeks into launching this, the deck still doesn't exist and the demo is Friday",
which is exactly what a chief of staff carries between conversations. Without a state the
company is supposed to be REACHING, the pass could only ever react - predicting a problem
needs something to predict against.

The second gap: nothing recorded what Alex himself proposed, or what the founder answered.
Memory keeps what was DISCUSSED, so an idea turned down on Monday came back on Tuesday in
the same words. Storing the conversation is not learning; learning needs the outcome
attached to the thing that caused it.
"""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.agents.ceo.agent import _HANDLER_TOOLS, _iso_date, build_system_prompt
from app.repositories.initiative_repository import _days_until
from app.services.workflow import playbook_text
from app.services.company.proactive_service import (
    SAFE_TOOLS, STALE_STEP_DAYS, _REVIEW_PROMPT, _days_since,
)

#: Handler names, not the menu: SAFE_TOOLS allowlists handlers, and several of these are
#: now reached through a tool family (`remember(suggestion)` rather than
#: record_suggestion). What the model is offered changed; what may run did not.
_TOOL_NAMES = {t["function"]["name"] for t in _HANDLER_TOOLS}


def _prompt(**kw) -> str:
    return build_system_prompt(company={"name": "Z"}, connected_integrations=[],
                               departments=[], **kw)


def _initiative_block(prompt: str) -> str:
    """Just the initiatives section. Asserting against the whole prompt would pass on
    words that happen to appear in the standing instructions - "Research" does."""
    start = prompt.index("WHAT WE'RE IN THE MIDDLE OF")
    return prompt[start:prompt.index("\n\n", start)]


# ── The initiative is the reference point ────────────────────────────────────

def test_the_review_reads_initiatives_before_anything_else():
    """Order is the point, not decoration. Every other block describes today; this one
    says what today is supposed to be leading to, and the model reads top-down."""
    import inspect
    from app.services.company.proactive_service import ProactiveService
    src = inspect.getsource(ProactiveService._signals)

    assert "_initiatives" in src
    assert src.index("_initiatives") < src.index("_horizon"), \
        "the state to measure against has to arrive before the things being measured"


def test_a_stalled_step_is_counted_not_described():
    """"Has this been untouched for eleven days" is arithmetic. Asked of a model it comes
    back plausible; asked of Python it comes back correct."""
    today = date(2026, 8, 7)
    assert _days_since("2026-07-27T10:00:00+00:00", today) == 11
    assert _days_since(datetime(2026, 8, 7, tzinfo=timezone.utc).isoformat(), today) == 0


def test_an_unreadable_timestamp_is_unknown_rather_than_fresh():
    """Zero would read as "moved today" - a false reassurance about the one step most
    worth looking at."""
    assert _days_since(None, date.today()) is None
    assert _days_since("not a date", date.today()) is None


def test_a_week_is_long_enough_to_be_a_stall():
    """Shorter and an ordinary quiet weekend looks like a crisis."""
    assert 5 <= STALE_STEP_DAYS <= 10


def test_a_passed_target_reads_differently_from_an_approaching_one():
    """Six days before a demo and four days after it need opposite responses; a single
    `is_overdue` flag would flatten both into the same nudge."""
    today = date.today()
    assert _days_until((today + timedelta(days=6)).isoformat()) == 6
    assert _days_until((today - timedelta(days=4)).isoformat()) == -4
    assert _days_until(None) is None
    assert _days_until("next quarter") is None


def test_a_target_date_that_will_not_parse_is_dropped_not_stored():
    """The one field the review does arithmetic on. "next quarter" in a date column is
    either a write error or a silent zero that reads as today."""
    assert _iso_date("2026-08-14") == "2026-08-14"
    assert _iso_date("2026-08-14T09:00:00Z") == "2026-08-14"
    assert _iso_date("next quarter") is None
    assert _iso_date(None) is None


def test_the_snapshot_shows_what_is_left_not_what_is_finished():
    out = _prompt(initiatives=[{
        "id": "i1", "name": "Launch Zavorik", "days_left": 7,
        "done_count": 1, "step_count": 3,
        "steps": [{"id": "s1", "title": "Research", "status": "done"},
                  {"id": "s2", "title": "Investor deck", "status": "pending"},
                  {"id": "s3", "title": "Legal", "status": "blocked",
                   "blocked_reason": "waiting on counsel"}],
    }])
    block = _initiative_block(out)
    assert "Investor deck" in block and "waiting on counsel" in block
    # A done step is progress, not something to act on - listing it spends the founder's
    # attention on the one item that needs none.
    assert "Research" not in block
    assert "1/3 done" in block


def test_a_blocked_step_is_visually_distinct_from_a_pending_one():
    """They look identical in a list and need opposite responses: one needs chasing
    someone else, the other needs starting."""
    out = _prompt(initiatives=[{
        "id": "i1", "name": "X", "done_count": 0, "step_count": 2,
        "steps": [{"id": "a", "title": "Aye", "status": "pending"},
                  {"id": "b", "title": "Bee", "status": "blocked", "blocked_reason": "legal"}],
    }])
    block = _initiative_block(out)
    assert "⛔ [b]" in block and "· [a]" in block


def test_step_ids_are_in_the_snapshot_so_they_can_be_updated():
    """update_initiative needs an id, and a model that cannot see one will invent one."""
    out = _prompt(initiatives=[{
        "id": "i1", "name": "X", "done_count": 0, "step_count": 1,
        "steps": [{"id": "step-abc", "title": "Deck", "status": "pending"}]}])
    assert "step-abc" in out


def test_no_initiative_means_no_block_at_all():
    """An empty heading is a line of noise on every single turn."""
    assert "WHAT WE'RE IN THE MIDDLE OF" not in _prompt(initiatives=[])


# ── Learning needs the outcome, not the conversation ─────────────────────────

def test_a_refusal_is_matched_on_the_idea_not_on_the_sentence():
    """Rewording an idea must not walk it past a founder who already said no to it."""
    a = playbook_text.skeleton("Run paid ads on LinkedIn from 12 Aug with a $2,000 budget")
    b = playbook_text.skeleton("Run paid ads on LinkedIn from 3 Sept with a $5,000 budget")
    assert playbook_text.is_same_shape(a, b), \
        "same proposal, different numbers - the dates and amounts are the moving parts"


def test_two_genuinely_different_proposals_are_not_confused():
    a = playbook_text.skeleton("Run paid ads on LinkedIn")
    b = playbook_text.skeleton("Talk to five churned customers about why they left")
    assert not playbook_text.is_same_shape(a, b)


def test_silence_is_a_separate_outcome_from_refusal():
    """A founder who never saw a suggestion has not turned it down. Collapsing the two
    would teach Alex to stop raising anything that arrived on a busy day."""
    import inspect
    from app.repositories.suggestion_repository import SuggestionRepository
    src = inspect.getsource(SuggestionRepository.age_out_unanswered)

    assert '"outcome": "ignored"' in src
    assert "rejected" not in src.split('"""')[2], \
        "ageing out must never write a rejection"


def test_ageing_out_is_time_based_rather_than_judged():
    """Asking a model what a founder's silence MEANT produces a confident answer to a
    question with no evidence behind it. Elapsed time is the only honest signal."""
    import inspect
    from app.repositories.suggestion_repository import SuggestionRepository
    src = inspect.getsource(SuggestionRepository.age_out_unanswered)
    assert "STALE_AFTER_DAYS" in src and ".lt(" in src


def test_a_refusal_stops_counting_eventually():
    """A no from four months ago was about a company that no longer exists. Held forever,
    Alex would get quieter every month until he proposed nothing."""
    from app.repositories.suggestion_repository import MEMORY_WINDOW_DAYS, STALE_AFTER_DAYS
    assert 30 <= MEMORY_WINDOW_DAYS <= 120
    assert 2 <= STALE_AFTER_DAYS <= 7, "must clear a weekend, must not become history"


def test_their_reason_is_carried_not_just_the_verdict():
    """"Not now, we're pre-revenue" says what would CHANGE the answer. A bare rejected
    flag only teaches Alex to stay quiet."""
    out = _prompt(refused_suggestions=[
        {"suggestion": "Run paid ads", "outcome_note": "not now, we're pre-revenue"}])
    assert "ALREADY TURNED DOWN" in out.upper()
    assert "pre-revenue" in out
    assert "CHANGE" in out


def test_the_review_is_told_what_they_already_refused():
    import inspect
    from app.services.company.proactive_service import ProactiveService
    src = inspect.getsource(ProactiveService._signals)
    assert "_already_refused" in src


def test_every_thing_asked_of_the_founder_gets_recorded():
    """The digest's "Needs you" items ARE the suggestions. If they are not recorded there,
    the loop has no evidence and nothing is ever learned from a rejection."""
    assert "record_suggestion" in _REVIEW_PROMPT
    # Case-insensitive: the heading was renamed "Needs you" → "What needs you" so that it
    # names its own subject, and the rule it governs did not change at all.
    assert "needs you" in _REVIEW_PROMPT.lower()


def test_recording_a_suggestion_refuses_a_repeat_at_the_point_of_writing():
    """The prompt is a request; this is the record. A model that skimmed past the
    already-refused block still gets stopped, and gets told why they said no."""
    import inspect
    from app.agents.ceo.agent import CeoAgent
    src = inspect.getsource(CeoAgent._record_suggestion)
    assert "already_refused" in src and "their_reason" in src


def test_where_a_suggestion_came_from_is_derived_not_asked_for():
    """A `source` argument would be filled with whatever sounded right. The restricted
    toolset is the fact that actually distinguishes an unattended pass."""
    import inspect
    from app.agents.ceo.agent import CeoAgent
    src = inspect.getsource(CeoAgent._record_suggestion)
    assert '_tools_override' in src
    assert '"proactive"' in src


def test_reflection_finally_sees_how_its_own_suggestions_landed():
    """Reflection could read the company's memory forever and learn nothing about Alex's
    own judgement, because what he proposed and how it was answered lived nowhere."""
    import inspect
    from app.services.memory.reflection_service import ReflectionService
    src = inspect.getsource(ReflectionService._gather)
    assert "SuggestionRepository" in src
    assert "TURNED DOWN" in src and "TAKEN UP" in src


# ── What the unattended pass may and may not do with all this ────────────────

def test_the_pass_may_move_a_step_but_not_declare_a_new_initiative():
    """Recording that known work progressed is bookkeeping. Declaring the company is now
    embarked on something is the founder's call - and an invented one would sit at the top
    of every future review as a commitment nobody made."""
    assert "update_initiative" in SAFE_TOOLS
    assert "start_initiative" not in SAFE_TOOLS


def test_the_pass_may_record_a_suggestion_but_not_resolve_one():
    """Nobody is in the room, so there is no answer to record. A pass that could mark its
    own proposals accepted would manufacture its own evidence of being right."""
    assert "record_suggestion" in SAFE_TOOLS
    assert "resolve_suggestion" not in SAFE_TOOLS


def test_none_of_the_new_tools_can_reach_outside_the_company():
    """Every one of them writes a row and reaches nobody - which is why they are safe to
    hand an unattended pass at all."""
    import inspect
    from app.agents.ceo.agent import CeoAgent
    for name in ("_start_initiative", "_update_initiative",
                 "_record_suggestion", "_resolve_suggestion"):
        src = inspect.getsource(getattr(CeoAgent, name))
        assert "_send_now" not in src and "integration_action" not in src


def test_the_new_tools_all_exist():
    """SAFE_TOOLS names that don't resolve are worse than missing tools: the prompt asks
    for something the model cannot call, and it fills the gap by inventing the answer."""
    assert SAFE_TOOLS <= _TOOL_NAMES
    for n in ("start_initiative", "update_initiative",
              "record_suggestion", "resolve_suggestion"):
        assert n in _TOOL_NAMES


@pytest.mark.parametrize("tool,required", [
    ("start_initiative", ["name"]),
    ("record_suggestion", ["suggestion"]),
    ("resolve_suggestion", ["suggestion_id", "outcome"]),
])
def test_the_tools_demand_the_fields_that_make_them_meaningful(tool, required):
    spec = next(t["function"] for t in _HANDLER_TOOLS if t["function"]["name"] == tool)
    assert spec["parameters"].get("required") == required


def test_an_initiative_cannot_be_started_twice_under_the_same_name():
    """Two records would split the steps between them, and the review would read one
    half-finished effort as two barely-started ones."""
    import inspect
    from app.agents.ceo.agent import CeoAgent
    src = inspect.getsource(CeoAgent._start_initiative)
    assert "find_by_name" in src and "already" in src


def test_there_is_a_ceiling_on_how_much_is_tracked_at_once():
    """A founder tracking eight things is tracking nothing, and each extra one dilutes
    every review that reads against them."""
    from app.repositories.initiative_repository import MAX_ACTIVE
    assert 2 <= MAX_ACTIVE <= 6
