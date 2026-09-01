"""A stuck step is only interesting because of what is standing behind it.

Steps had an ORDER and nothing else, and order is not dependency: it says the deck is
listed after the research, not that the deck cannot start until the research is done - and
only the second carries consequence forward. So a step could sit blocked for eight days and
the review would faithfully report one stuck item, while what was actually true is that
everything behind it had stopped and a dated thing at the end of the chain was no longer
reachable.

The finding lives at an intersection - something with a date, waiting on something that has
stopped - and that intersection is invisible in any per-item view of the same rows. Which
is how a founder can be staring at a complete status board and still be surprised.

All of it is arithmetic, deliberately. Asked "is the investor meeting at risk?", a model
answers confidently either way and nothing distinguishes a right answer from a wrong one.
A graph walk returns the chain it walked, and a chain can be checked - which is the whole
reason this is a dependency graph rather than another number the model produces.
"""

from datetime import date, timedelta

import pytest

from app.services.workflow import initiative_graph as g
from app.services.company.proactive_service import _days_since

TODAY = date(2026, 8, 7)


def _step(sid, title, *, after=(), status="pending", due=None, moved=None, init="Launch"):
    return {
        "id": sid, "title": title, "status": status,
        "depends_on": list(after),
        "due_date": due, "effective_due": due,
        "updated_at": (moved or TODAY).isoformat() + "T00:00:00+00:00",
        "initiative_name": init,
    }


#: The founder's own example: the investor meeting cannot happen without a demo, the demo
#: needs the landing page, and the landing page needs the site.
def _chain(**over):
    site = _step("site", "Website", **over.get("site", {}))
    landing = _step("landing", "Landing page", after=["site"], **over.get("landing", {}))
    demo = _step("demo", "Demo", after=["landing"], **over.get("demo", {}))
    meeting = _step("meeting", "Investor meeting", after=["demo"],
                    **{"due": (TODAY + timedelta(days=10)).isoformat(),
                       **over.get("meeting", {})})
    return [site, landing, demo, meeting]


# ── walking the graph ────────────────────────────────────────────────────────

def test_a_stuck_step_knows_everything_it_holds_up():
    ids = [s["id"] for s in g.downstream(_chain(), "landing")]
    assert ids == ["demo", "meeting"], "must reach past the immediate next step"


def test_a_step_at_the_end_holds_up_nothing():
    assert g.downstream(_chain(), "meeting") == []


def test_the_chain_is_shown_so_the_reasoning_can_be_checked():
    """A conclusion a founder cannot audit is asking to be taken on faith, which is the
    one thing this module exists to avoid."""
    route = [s["title"] for s in g.chain_to(_chain(), "site", "meeting")]
    assert route == ["Landing page", "Demo", "Investor meeting"]


def test_two_steps_waiting_on_each_other_do_not_hang_the_review():
    """An honest slip while wiring dependencies must not take out the morning pass. A
    depth-first walk would loop here forever."""
    steps = [_step("a", "Aye", after=["b"]), _step("b", "Bee", after=["a"])]
    assert [s["id"] for s in g.downstream(steps, "a")] == ["b"]
    assert g.chain_to(steps, "a", "nonexistent") == []


def test_a_dependency_pointing_at_nothing_is_ignored_rather_than_fatal():
    """Ids are stored in an array with no foreign key, so a dangling one is possible and
    must cost nothing."""
    steps = [_step("a", "Aye", after=["deleted-step"])]
    assert g.downstream(steps, "a") == []
    assert g.at_risk(steps, TODAY, _days_since) == []


def test_the_chain_stops_before_everything_depends_on_everything():
    """Past a certain depth the finding degrades into "the work is connected", which tells
    a founder nothing they can act on."""
    long = [_step("s0", "s0")]
    for i in range(1, 15):
        long.append(_step(f"s{i}", f"s{i}", after=[f"s{i-1}"]))
    assert len(g.downstream(long, "s0")) == g.MAX_CHAIN


def test_dependencies_may_cross_initiatives():
    """The chain a founder cares about - site → landing page → demo → investor meeting -
    rarely respects the boundaries the work was filed under."""
    steps = [
        _step("site", "Website", init="Rebuild", status="blocked"),
        _step("meeting", "Investor meeting", after=["site"], init="Fundraise",
              due=(TODAY + timedelta(days=5)).isoformat()),
    ]
    found = g.at_risk(steps, TODAY, _days_since)
    assert len(found) == 1
    assert found[0]["at_risk"]["initiative_name"] == "Fundraise"


# ── what actually counts as a risk ───────────────────────────────────────────

def test_the_founders_example_produces_the_finding_they_wanted():
    """Landing page blocked eight days → the investor meeting is at risk."""
    steps = _chain(landing={"status": "blocked",
                            "moved": TODAY - timedelta(days=8)})
    found = g.at_risk(steps, TODAY, _days_since)

    assert len(found) == 1
    assert found[0]["cause"]["title"] == "Landing page"
    assert found[0]["at_risk"]["title"] == "Investor meeting"
    assert found[0]["days_to_due"] == 10


def test_a_step_that_quietly_stopped_counts_as_much_as_a_flagged_one():
    """Steps go quiet far more often than they get flagged - someone who stopped working
    on a thing rarely stops to record that they did. Waiting for a `blocked` marker would
    miss most of what actually stalls."""
    steps = _chain(landing={"moved": TODAY - timedelta(days=g.STALL_DAYS + 1)})
    found = g.at_risk(steps, TODAY, _days_since)

    assert len(found) == 1
    assert found[0]["cause_idle_days"] == g.STALL_DAYS + 1


def test_a_step_touched_yesterday_is_not_a_risk():
    """Everything in a company is a day or two behind something. That is not news."""
    assert g.at_risk(_chain(landing={"moved": TODAY - timedelta(days=1)}),
                     TODAY, _days_since) == []


def test_a_stuck_step_with_nothing_dated_behind_it_is_not_a_finding():
    """It is just a stuck step, and the initiative block already says so. Only the
    intersection with a DATE is worth a warning."""
    steps = [_step("site", "Website", status="blocked"),
             _step("landing", "Landing page", after=["site"])]
    assert g.at_risk(steps, TODAY, _days_since) == []


def test_a_dated_thing_with_a_clear_run_up_is_not_a_finding():
    """Merely being scheduled is not a risk - that was already in the horizon."""
    assert g.at_risk(_chain(), TODAY, _days_since) == []


def test_work_already_finished_is_not_put_at_risk():
    steps = _chain(landing={"status": "blocked", "moved": TODAY - timedelta(days=9)},
                   meeting={"status": "done",
                            "due": (TODAY + timedelta(days=10)).isoformat()})
    assert g.at_risk(steps, TODAY, _days_since) == []


def test_a_done_step_never_blocks_anything():
    """It cannot be the cause of a delay, however long ago it was last touched."""
    steps = _chain(landing={"status": "done", "moved": TODAY - timedelta(days=90)})
    assert g.at_risk(steps, TODAY, _days_since) == []


def test_a_step_with_no_date_inherits_its_initiatives_finish_line():
    """Without this, an initiative whose steps carry no individual dates has nothing for a
    stall to threaten, and the graph goes silent on exactly the efforts nobody has
    scheduled in detail."""
    steps = [
        _step("site", "Website", status="blocked"),
        dict(_step("launch", "Ship it", after=["site"]),
             effective_due=(TODAY + timedelta(days=4)).isoformat()),
    ]
    found = g.at_risk(steps, TODAY, _days_since)
    assert len(found) == 1 and found[0]["days_to_due"] == 4


def test_one_cause_reports_the_nearest_thing_it_threatens():
    """A single delay behind five dated things should read as one finding, not as five
    restatements of the same delay."""
    steps = [
        _step("site", "Website", status="blocked"),
        _step("a", "Aye", after=["site"], due=(TODAY + timedelta(days=9)).isoformat()),
        _step("b", "Bee", after=["site"], due=(TODAY + timedelta(days=2)).isoformat()),
        _step("c", "Cee", after=["site"], due=(TODAY + timedelta(days=20)).isoformat()),
    ]
    found = g.at_risk(steps, TODAY, _days_since)
    assert len(found) == 1
    assert found[0]["at_risk"]["title"] == "Bee", "the nearest date is the actionable one"
    assert found[0]["furthest"]["at_risk"]["title"] == "Cee", \
        "…and the furthest is usually the one they actually care about"


def test_both_ends_of_a_chain_are_reported_not_just_the_nearest():
    """They answer different questions. Nobody loses sleep over a demo page; they lose
    sleep over the investor meeting behind it. But the demo page is the deadline that
    breaks first, so reporting only one of them always hides something."""
    steps = _chain(landing={"status": "blocked", "moved": TODAY - timedelta(days=8)},
                   demo={"due": (TODAY + timedelta(days=4)).isoformat()})
    f = g.at_risk(steps, TODAY, _days_since)[0]

    assert f["at_risk"]["title"] == "Demo" and f["days_to_due"] == 4
    assert f["furthest"]["at_risk"]["title"] == "Investor meeting"
    assert f["furthest"]["days_to_due"] == 10


def test_a_single_threatened_thing_is_not_reported_twice():
    """With one dated item behind a cause, both ends are the same row - printing it as
    "and behind it" would read as a second, separate consequence."""
    steps = _chain(landing={"status": "blocked", "moved": TODAY - timedelta(days=8)})
    assert g.at_risk(steps, TODAY, _days_since)[0]["furthest"] is None


def test_the_soonest_risk_comes_first():
    """The nearest date is where acting today still changes the outcome."""
    steps = [
        _step("x", "Ex", status="blocked"),
        _step("far", "Far", after=["x"], due=(TODAY + timedelta(days=12)).isoformat()),
        _step("y", "Why", status="blocked"),
        _step("near", "Near", after=["y"], due=(TODAY + timedelta(days=3)).isoformat()),
    ]
    assert [f["at_risk"]["title"] for f in g.at_risk(steps, TODAY, _days_since)] \
        == ["Near", "Far"]


def test_an_already_passed_date_still_reports_as_a_risk():
    """An overdue thing behind a stalled step is more urgent than an approaching one, not
    less - and a positive-days-only filter would drop exactly those."""
    steps = _chain(landing={"status": "blocked"},
                   meeting={"due": (TODAY - timedelta(days=3)).isoformat()})
    found = g.at_risk(steps, TODAY, _days_since)
    assert len(found) == 1 and found[0]["days_to_due"] == -3


# ── the rolling ladder ───────────────────────────────────────────────────────

def _items(*offsets):
    return [{"due": (TODAY + timedelta(days=d)).isoformat(), "label": f"d{d}"}
            for d in offsets]


def test_dated_work_is_grouped_rather_than_listed_flat():
    """Sorted is not planned. A flat run of deadlines leaves "so what do I do today" for
    the reader to work out, which is the exact work they wanted done for them."""
    rungs = dict(g.ladder(_items(-2, 0, 1, 4, 11, 40), TODAY))
    assert [r["label"] for r in rungs["OVERDUE"]] == ["d-2"]
    assert [r["label"] for r in rungs["TODAY"]] == ["d0"]
    assert [r["label"] for r in rungs["TOMORROW"]] == ["d1"]
    assert [r["label"] for r in rungs["THIS WEEK"]] == ["d4"]
    assert [r["label"] for r in rungs["NEXT WEEK"]] == ["d11"]
    assert [r["label"] for r in rungs["LATER"]] == ["d40"]


def test_the_rungs_come_back_in_time_order():
    """The order IS the plan - what today makes possible, what that unblocks tomorrow."""
    assert [name for name, _ in g.ladder(_items(40, -1, 3, 0), TODAY)] \
        == ["OVERDUE", "TODAY", "THIS WEEK", "LATER"]


def test_an_empty_rung_is_not_shown():
    """An empty heading is a line of noise in a digest read on a phone."""
    assert [name for name, _ in g.ladder(_items(0), TODAY)] == ["TODAY"]


def test_a_far_off_milestone_is_kept_rather_than_dropped():
    """It is not actionable today, and it is precisely what the near-term items should be
    read against."""
    assert dict(g.ladder(_items(90), TODAY))["LATER"]


def test_items_with_no_usable_date_are_left_out():
    assert g.ladder([{"due": None, "label": "x"},
                     {"due": "someday", "label": "y"}], TODAY) == []


# ── how it reaches the review ────────────────────────────────────────────────

def test_the_review_is_given_the_risks_and_the_ladder():
    import inspect
    from app.services.company.proactive_service import ProactiveService
    src = inspect.getsource(ProactiveService._signals)
    assert "_at_risk" in src and "_plan_ladder" in src


def test_risk_arrives_before_the_flat_horizon():
    """The computed finding should be read before the raw list of dates it was computed
    from, or the model re-derives it by eye and gets it wrong."""
    import inspect
    from app.services.company.proactive_service import ProactiveService
    src = inspect.getsource(ProactiveService._signals)
    assert src.index("_at_risk") < src.index("_horizon")


def test_the_model_is_told_not_to_re_argue_a_computed_risk():
    """It is handed the risk and asked what to DO - never whether it is real. A model
    invited to second-guess arithmetic will eventually talk itself out of a true finding."""
    import inspect
    from app.services.company.proactive_service import ProactiveService
    src = inspect.getsource(ProactiveService._at_risk)
    assert "not inferred" in src and "do not re-argue" in src


def test_the_fix_is_aimed_at_the_cause_not_the_thing_at_risk():
    """The date at the end cannot move until the step in front of it does."""
    import inspect
    from app.services.company.proactive_service import ProactiveService
    assert "on the CAUSE" in inspect.getsource(ProactiveService._at_risk)


def test_a_dependency_is_named_by_title_because_ids_do_not_exist_yet():
    """At the moment someone describes an effort, nothing in it has an id. Requiring one
    would mean no dependency could ever be declared up front - the only moment anybody
    actually knows the shape of the work."""
    from app.repositories.initiative_repository import _after_list
    assert _after_list({"title": "Demo", "after": ["Landing page"]}) == ["Landing page"]
    assert _after_list({"title": "Demo", "depends_on": "Landing page"}) == ["Landing page"]
    assert _after_list("just a title") == []


def test_the_tool_warns_that_sequence_is_not_dependency():
    """A false edge manufactures a risk that does not exist, which is worse than a missing
    one: it spends the founder's attention on a delay that was never real."""
    from app.agents.ceo.agent import _HANDLER_TOOLS
    spec = next(t["function"] for t in _HANDLER_TOOLS
                if t["function"]["name"] == "start_initiative")
    assert "CANNOT START" in spec["description"]
    assert "not dependent" in spec["description"]


@pytest.mark.parametrize("field", ["due_date", "after"])
def test_dependencies_and_dates_can_be_added_after_the_fact(field):
    """Nobody knows the whole shape on day one; the edge that matters usually becomes
    clear later."""
    from app.agents.ceo.agent import _HANDLER_TOOLS
    spec = next(t["function"] for t in _HANDLER_TOOLS
                if t["function"]["name"] == "update_initiative")
    assert field in spec["parameters"]["properties"]
