"""A Reddit draft keeps common advice and loses any figure the company does not have on record."""

from app.agents.marketing.social.reddit import _without_unsourced

REPLY = ("Start with people you already know and ask for honest feedback.\n\n"
         "Track which outreach gets answers and double down on it. "
         "[Our AI sent a sequence to 200 prospects, achieving a 12% open rate.]")


def test_a_made_up_result_is_left_out_and_the_advice_stays():
    out = _without_unsourced(REPLY, "AI employees for marketing, sales and reporting.")
    assert "12%" not in out
    assert "people you already know" in out and "double down" in out


def test_a_figure_on_record_stays():
    assert _without_unsourced(REPLY, "Our open rate was 12% last month.") == REPLY


def test_a_quoted_question_is_drafted_without_asking_for_a_link(monkeypatch):
    from app.agents.marketing.social.reddit import RedditSpecialist
    r = RedditSpecialist.__new__(RedditSpecialist)
    seen = {}

    def draft(args):
        seen.update(args)
        return {"drafted": True, "reply": "Start with people you know."}, {"type": "reddit_reply"}

    r._draft_reply = draft
    r._result = lambda output, actions, delegations: {"output": output, "actions": actions}
    out = r.run("Draft a reply on r/SaaS to “how did you get your first customers without a marketer?”")
    assert seen["thread_url"] == "" and seen["subreddit"] == "r/SaaS"
    assert seen["thread_title"].startswith("how did you get your first customers")
    assert "Start with people you know." in out["output"] and "nothing is posted" in out["output"]
