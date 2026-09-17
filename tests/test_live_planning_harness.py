from scripts.live_alex_planning_cases import assess, prompts


def test_focus_claim_without_provider_event_fails():
    assert not assess("focus_90", [{"reply": "Booked your focus time", "calls": []}], [])


def test_weekly_focus_is_not_satisfied_by_one_nonrecurring_event():
    assert not assess("weekly_focus", [], [{"verified": True, "minutes": 90,
                                           "starts_at": "2026-09-21T10:00:00+05:30"}])


def test_four_events_on_same_day_are_not_weekly_focus():
    assert not assess("weekly_focus", [], [{"verified": True, "minutes": 90,
                                           "starts_at": "2026-09-21T10:00:00+05:30"}] * 4)


def test_four_weekly_focus_occurrences_pass():
    dates = ["2026-09-21", "2026-09-28", "2026-10-05", "2026-10-12"]
    assert assess("weekly_focus", [], [{"verified": True, "minutes": 90,
                                       "starts_at": f"{day}T10:00:00+05:30"} for day in dates])


def test_reminder_without_readback_is_not_a_pass():
    call = {"handler": "personal_reminder", "result": {"item": {"config": {"repeat": "weekly"}}}}
    assert not assess("weekly_reminder", [{"calls": [call]}], [])
    call["persisted"] = True
    assert assess("weekly_reminder", [{"calls": [call]}], [])


def test_snooze_and_cancel_are_multiturn_cases_with_unique_title():
    steps = prompts("snooze_cancel", "AlexQA-test")
    assert len(steps) == 3 and all("AlexQA-test" in s for s in steps)
