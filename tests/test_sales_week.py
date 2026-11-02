"""What the standing work kept running into, put in front of the director (sales_week.py).

Measured on the real pipeline - nine accounts with no address, three first emails never
sent, nothing answered - the director read each teammate against their standing work, found
nobody quiet to follow up, no meeting to prepare and the count already done, and took no
mission 3 runs of 3. Shown what the standing work kept running into, she gave the week to
it 3 runs of 3. These cover what code counts; what she makes of it is checked live.
"""
from datetime import datetime, timezone

from app.services.departments.sales_week import brief, open_questions, pipeline_on_file

NOW = datetime(2026, 10, 6, 9, tzinfo=timezone.utc)


def lead(name, status="researched", state=None, reason=None, **more):
    work = {"state": state, "reason": reason} if state else None
    return {"id": name.lower(), "company_name": name, "status": status,
            "captured_at": "2026-10-05T09:00:00+00:00",
            "qualification": {"sales_work": work} if work else {}, **more}


LEADS = [
    lead("Hiver", state="contact_missing", reason="No usable public contact email found."),
    lead("Asana", state="contact_missing", reason="No usable public contact email found."),
    lead("Builder.ai", state="fit_deferred", reason="Buyer identity cannot be confirmed."),
    lead("Acme", state="outreach_blocked", reason="Delivery is not confirmed."),
    lead("Surfe", status="contacted", state="contacted", reason="First email delivered."),
    lead("Gone", state="contact_missing", reason="x", do_not_contact=True),
    lead("Agentra internal Sales delivery test", state="contact_missing", reason="x",
         source_detail="sales-direct-self-test:fixture"),
]


def test_what_the_standing_work_kept_running_into_is_counted_with_names_and_reasons():
    said = open_questions(LEADS, NOW)
    assert said == [
        "Who to write to was looked up at 2 account(s) and nothing usable was found: "
        "Hiver, Asana. Recorded: No usable public contact email found.",
        "1 first email(s) were chosen and never sent: Acme. Recorded: Delivery is not "
        "confirmed.",
        "1 account(s) the search found were set aside as a poor or unconfirmed fit: "
        "Builder.ai. Recorded: Buyer identity cannot be confirmed.",
        "1 contacted and not answered: Surfe.",
    ]
    # a lead nobody may contact, and the workspace's own test rows, are nobody's question
    assert not any("Gone" in s or "internal" in s for s in said)


def test_a_pipeline_with_nothing_stuck_raises_nothing():
    clear = [lead("Fine", status="meeting", state="meeting_booked", reason="Booked.")]
    assert open_questions(clear, NOW) == []
    assert "KEPT RUNNING INTO" not in pipeline_on_file(clear, NOW)


def test_the_questions_go_under_the_pipeline_the_director_and_every_step_read():
    text = pipeline_on_file(LEADS, NOW)
    assert text.startswith("THE PIPELINE AS IT STANDS")
    rows, stuck = text.split("\n\nWHAT THE STANDING WORK KEPT RUNNING INTO")
    assert "Hiver" in rows and "- Who to write to was looked up at 2 account(s)" in stuck


def test_nobody_is_given_nothing_without_the_questions_being_asked_of_their_remit():
    text = brief(4)
    assert 'Before you give anyone "nothing", ask whether one of those falls in their remit' in text
    assert text.index("what the standing work kept running into") < text.index("THEN take the mission")
