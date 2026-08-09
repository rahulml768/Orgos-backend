"""An open rate nobody measured must not appear in a table.

Found while reviewing the email marketing manager after the routing work. Its performance
snapshot asked the model for KPI values and published them as "Email performance - last 30
days". Nothing pulled a figure from an email platform at any point; the prompt said "use
real metrics if available in memory", and memory is fuzzy recall, not a source of numbers.

Two things made it worse. `esp_connected` counted Gmail, which SENDS email and measures
nothing - so a workspace with no metrics source at all took the branch that fills numbers
in. And the instruction to leave values empty was only a request: whatever the model
returned went into the table regardless.

This is the same class as the invented case study and the fabricated segment. It is worse
than either in one respect: an open rate in a table with a benchmark beside it looks
measured, and it is the sort of thing a founder forwards to an investor.
"""

import pytest

from app.agents.marketing.email_marketing_manager import EmailMarketingManager


class Recorder(EmailMarketingManager):
    """The real tool with only its edges replaced - the logic under test is untouched."""

    def __init__(self, esp: bool, kpis: list[dict]):
        self._esp = esp
        self._kpis = kpis
        self.published: list[tuple] = []

    # Edges
    def provider_connected(self, provider):        # noqa: D102
        return self._esp and provider == "mailchimp"

    def _llm_json_ctx(self, *a, **k):              # noqa: D102
        return {"kpis": self._kpis, "top_performers": [], "next_actions": []}

    def _publish_table(self, title, columns, rows):  # noqa: D102
        self.published.append((title, columns, rows))

    def _sample(self, xs):                          # noqa: D102
        return xs

    def _auto_save(self, *a, **k):                  # noqa: D102
        return None

    def _file_instruction(self, what):              # noqa: D102
        return f"present the {what}"

    def _empty_llm(self, name):                     # noqa: D102
        return ({"success": False}, {"type": name})


INVENTED = [
    {"metric": "Open rate", "value": "42%", "benchmark": "21%", "trend": "up"},
    {"metric": "Click rate", "value": "6.1%", "benchmark": "2.6%", "trend": "up"},
]


def test_with_nothing_connected_every_value_is_blank():
    """The model returned 42%. Nothing measured it, so it does not reach the table."""
    agent = Recorder(esp=False, kpis=INVENTED)
    agent._email_performance_snapshot({})
    _, _, rows = agent.published[0]
    assert [r[1] for r in rows] == ["", ""]
    # The metric names and benchmarks are still useful - it is the results that are absent.
    assert [r[0] for r in rows] == ["Open rate", "Click rate"]
    assert [r[2] for r in rows] == ["21%", "2.6%"]


def test_the_table_says_what_it_is():
    """A column of blanks under "Email performance" reads as broken. It is not broken -
    there is simply nothing measuring it, and the title should say so."""
    agent = Recorder(esp=False, kpis=INVENTED)
    agent._email_performance_snapshot({})
    title = agent.published[0][0]
    assert "performance" not in title.lower() or "track" in title.lower()
    assert "nothing connected" in title.lower()


def test_the_reply_must_not_present_it_as_results():
    agent = Recorder(esp=False, kpis=INVENTED)
    result, _ = agent._email_performance_snapshot({})
    assert "not results" in result["instruction"].lower()


def test_gmail_alone_is_not_a_metrics_source():
    """Gmail sends email. It does not report campaign opens or clicks."""
    agent = Recorder(esp=False, kpis=INVENTED)
    assert agent.provider_connected("gmail") is False
    result, _ = agent._email_performance_snapshot({})
    assert result["esp_connected"] is False


def test_a_real_platform_still_reports_real_numbers():
    """The other half - narrowing this must not blank out a workspace that IS measured."""
    agent = Recorder(esp=True, kpis=INVENTED)
    result, _ = agent._email_performance_snapshot({})
    _, _, rows = agent.published[0]
    assert [r[1] for r in rows] == ["42%", "6.1%"]
    assert result["esp_connected"] is True


def test_no_kpis_at_all_is_still_an_empty_result():
    agent = Recorder(esp=False, kpis=[])
    result, _ = agent._email_performance_snapshot({})
    assert result["success"] is False
