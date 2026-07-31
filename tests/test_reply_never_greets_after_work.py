"""After work has run, the reply must never be a greeting."""

from app.agents.reply_fallback import fallback_reply_from_actions as reply


def test_a_delegation_that_produced_files_but_no_prose_names_them():
    """Five specialists finished and the founder was answered "Hey! How can I help you
    today?" - which reads as the request never having been heard, and sends them to ask
    again for work already done."""
    out = reply([{
        "type": "department_delegated", "department": "Marketing", "agent": "Taylor",
        "deliverable": "",
        "files": [{"name": "ga4-report.html"}, {"name": "semrush-competitor-dossier.html"},
                  {"name": "seo-executive-report.html"}],
    }])
    assert out
    assert "Taylor finished this" in out
    assert "ga4-report.html" in out and "semrush-competitor-dossier.html" in out
    assert "how can i help" not in out.lower()


def test_a_delegation_with_neither_prose_nor_files_admits_it():
    out = reply([{"type": "department_delegated", "department": "Marketing", "agent": "Taylor",
                  "deliverable": ""}])
    assert "nothing came back" in out
    assert "failure on my side" in out          # not reported as an empty result


def test_a_real_deliverable_is_still_preferred_over_the_fallback():
    out = reply([{
        "type": "department_delegated", "agent": "Taylor",
        "deliverable": "Here are your GA4 numbers for the last 30 days: users 110, "
                       "sessions 152, pageviews 505, engagement 29.6%.",
        "files": [{"name": "ga4-report.html"}],
    }])
    assert out.startswith("Here are your GA4 numbers")


def test_bookkeeping_actions_alone_still_yield_nothing():
    """A saved preference or a memory lookup is not work - the greeting is right there."""
    assert reply([{"type": "memory_saved"}, {"type": "preference_stored"}]) == ""
    assert reply([]) == ""


def test_several_specialists_are_all_credited():
    out = reply([
        {"type": "department_delegated", "agent": "Noa", "deliverable": "", "files": []},
        {"type": "site_audit", "agent": "Reese", "files": [{"name": "seo.html"}]},
    ])
    assert "Noa" in out and "Reese" in out


def test_a_bare_period_after_a_window_question_is_read_as_the_answer():
    """The gate that stops "30 days" being re-classified as a fresh chat turn - which is
    where Alex wanders off and answers with a greeting instead of the report."""
    from app.agents.intent_router import _is_window_answer, _is_window_ask

    question = ("Which window would you like for the report - last 30 days, 90 days, "
                "12 months, or a custom date range?")
    assert _is_window_ask(question)
    for answer in ("30 days", "last 7 days", "90 days", "custom", "12 months", "7"):
        assert _is_window_answer(answer), answer
    # A fresh request is not an answer, however it starts.
    assert not _is_window_answer(
        "give me GA and GSC report on my website and an seo audit for nucleoanalytics.com "
        "and a competitor dossier for semrush")
