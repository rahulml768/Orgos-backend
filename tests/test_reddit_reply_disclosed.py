"""A Reddit reply the founder posts from their own account helps first, and names our company only as
theirs: never as a stranger's recommendation. A thread that takes no replies is passed on, and the card
says what the draft was written from. Pure and mocked: no Reddit, no model, no database."""

import pytest

from app.agents.marketing.social import reddit as rd
from app.agents.marketing.social.reddit import RedditSpecialist

THREAD = "https://www.reddit.com/r/agency/comments/abc123/how_do_you_update_clients/"
NAMES = ["Work Desk"]


@pytest.mark.parametrize("reply,faults", [
    ("I use Work Desk for that. It keeps approvals in one place.", 2),
    ("Give clients one place to check. With a tool like Work Desk they can log in any time.", 1),
    ("Give clients one place to check, and send a short weekly note. I built Work Desk for exactly this.", 0),
    ("Give clients one place to check, and send a short weekly note.", 0),
])
def test_a_reply_that_names_us_says_we_make_it_and_helps_first(reply, faults):
    assert len(rd.reply_faults(reply, NAMES)) == faults


def agent(monkeypatch, drafts):
    a = RedditSpecialist.__new__(RedditSpecialist)
    a.company_id, a.node, a._task = "co", {"name": "Riley", "role": "reddit_specialist"}, f"answer {THREAD}"
    a._company_name = lambda: "Work Desk"
    a._company_records = lambda: "Work Desk keeps client tasks, chat and approvals in one place."
    a._memory = None
    prompts, cards = [], []
    drafts = iter(drafts)
    a._llm_json_ctx = lambda prompt, **k: prompts.append((prompt, k)) or next(drafts)
    a._request_approval = lambda args: cards.append(args["summary"]) or ({"approval_id": "a1"},
                                                                         {"type": "approval_requested"})
    monkeypatch.setattr("app.services.content.social_research_service.reddit_thread",
                        lambda url, top_comments=6: {"success": False})
    return a, prompts, cards


def test_a_pitch_posing_as_a_users_tip_is_written_again_with_the_fault_named(monkeypatch):
    a, prompts, cards = agent(monkeypatch, [
        {"fits": True, "why": "w", "reply": "I use Work Desk for that."},
        {"fits": True, "why": "w", "reply": "Give clients one place to check progress, and keep a short weekly "
                                            "note for decisions. I built Work Desk to do the first part."}])
    result, _ = a._draft_reply({"thread_url": THREAD, "thread_title": "How do you update clients?"})
    assert "YOUR LAST DRAFT WAS TURNED DOWN" in prompts[1][0] and "neutral user" in prompts[1][0]
    assert all(k["critique_copy"] is False for _, k in prompts)
    assert result["reply"].startswith("Give clients one place") and "I built Work Desk" in result["reply"]
    assert "says you make it" in cards[0] and "self-promotion" in cards[0]
    assert "the thread itself was not read" in cards[0]


def test_twice_wrong_the_help_stays_and_our_part_goes(monkeypatch):
    bad = {"fits": True, "why": "w", "reply": "Use a shared board for each client. A tool like Work Desk helps."}
    a, prompts, cards = agent(monkeypatch, [bad, bad])
    result, _ = a._draft_reply({"thread_url": THREAD, "thread_title": "How do you update clients?"})
    assert result["reply"] == "Use a shared board for each client."
    assert "It does not mention the company." in cards[0]


POST = ("We run a six-person studio with about eight retainer clients. Every client wants a status email "
        "daily and we lose an hour a day writing them. Top reply so far: use a shared doc and update it on "
        "Fridays. How do you all handle this without annoying clients?")


def test_the_thread_text_the_founder_pasted_is_the_thread_read(monkeypatch):
    a, prompts, cards = agent(monkeypatch, [{"fits": True, "why": "w", "reply": "Send one weekly summary."}])
    a._task = f"Draft a reply to this thread {THREAD}\n{POST}"
    a._draft_reply({"thread_url": THREAD, "thread_title": "How do you update clients?"})   # text left out
    assert "WHAT THE FOUNDER COPIED FROM THE THREAD" in prompts[0][0] and "six-person studio" in prompts[0][0]
    assert "Written from the thread text you pasted." in cards[0]
    # Passed in the call, it is the same.
    a, prompts, cards = agent(monkeypatch, [{"fits": True, "why": "w", "reply": "Send one weekly summary."}])
    a._task = f"Draft a reply to this thread {THREAD}\n{POST}"
    a._draft_reply({"thread_url": THREAD, "thread_title": "How do you update clients?", "thread_text": POST})
    assert "Written from the thread text you pasted." in cards[0]


def test_a_thread_that_takes_no_replies_is_passed_on_and_one_that_was_read_is_answered_from_it(monkeypatch):
    a, prompts, cards = agent(monkeypatch, [])
    monkeypatch.setattr("app.services.content.social_research_service.reddit_thread",
                        lambda url, top_comments=6: {"success": True, "archived": True, "body": "b"})
    result, _ = a._draft_reply({"thread_url": THREAD, "thread_title": "Old one"})
    assert result["drafted"] is False and "archived" in result["why_not"] and not prompts

    a, prompts, cards = agent(monkeypatch, [{"fits": True, "why": "w", "reply": "Send one weekly summary."}])
    monkeypatch.setattr("app.services.content.social_research_service.reddit_thread",
                        lambda url, top_comments=6: {"success": True, "body": "We have six clients and drown in emails.",
                                                     "top_comments": [{"text": "Use a shared doc."}]})
    a._draft_reply({"thread_url": THREAD, "thread_title": "How do you update clients?"})
    assert "We have six clients and drown in emails." in prompts[0][0]
    assert "WHAT OTHERS HAVE ALREADY ANSWERED" in prompts[0][0] and "Use a shared doc." in prompts[0][0]
    assert "r/agency" in prompts[0][0]                         # the subreddit, read off the link
    assert "Written from the thread and the replies already in it." in cards[0]
