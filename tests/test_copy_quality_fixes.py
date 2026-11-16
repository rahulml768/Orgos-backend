"""Posts that read as finished, offers that are still running, and copy written on the copy model."""

from datetime import date
from types import SimpleNamespace

from app.agents.marketing.social_copy import SocialCopyMixin
from app.services.content.claim_checks import ended_offers


class Writer(SocialCopyMixin):
    def _company_website(self):
        return "https://our.example"


def test_an_offer_whose_date_has_passed_is_found_and_one_still_running_is_not():
    today = date(2026, 11, 16)
    assert ended_offers("Get an extra 15% off when you check out before 5 October.", today) == ["before 5 October."]
    assert ended_offers("Sale ends Oct 5th, 2026.", today) == ["ends Oct 5th, 2026"]
    assert ended_offers("Offer ends 30 November.", today) == []
    # No year and long gone: next year's date, as "until 5 January" means in November.
    assert ended_offers("Valid until 5 January.", today) == []
    # A date that is not the end of anything is not an offer.
    assert ended_offers("Founded on 5 October 2019.", today) == []


def test_an_ended_offer_is_cut_from_the_post(monkeypatch):
    w = Writer()
    w.claim_sources = lambda: "15% off before 5 October. Free shipping."
    w._task = ""
    post = {"platform": "Twitter", "copy": "New pair for your first run. Get 15% off if you check out before 5 October."}
    import app.services.content.claim_checks as checks
    monkeypatch.setattr(checks, "ended_offers", lambda text, today=None: ended_offers(text, date(2026, 11, 16)))
    report = w.drop_invented_specifics([post])
    assert post["copy"] == "New pair for your first run."
    assert report and "before 5 October" in report[0]["removed"][0]


def test_a_post_cut_to_fit_never_ends_mid_phrase():
    copy = ("Projects stall before they start. Our Co builds subtasks, assigns owners, and sets due dates in "
            "seconds, right where your team chats and shares files with every client you work with all year.")
    post = {"platform": "Twitter", "copy": copy, "hashtags": "#WorkManagement #SaaS"}
    Writer.fit_to_limit([post], {"twitter": 150})
    out = post["copy"]
    assert len(out) + len(post["hashtags"]) + 2 <= 150
    assert out.endswith(".") and out.split()[-1].strip(".").lower() not in Writer._DANGLING
    assert out == "Projects stall before they start. Our Co builds subtasks, assigns owners, and sets due dates in seconds."


def test_a_removed_link_takes_the_word_that_pointed_at_it():
    w = Writer()
    posts = w.ground_social_urls([
        {"platform": "LinkedIn", "copy": "What are you working on? Read more on", "cta": "Start now at https://made-up.example/trial."},
        {"platform": "Twitter", "copy": "Sign up at https://app.our.example/signup today.", "cta": ""}])
    assert posts[0]["cta"] == "Start now."
    # Nothing was removed from this one, so a question ending in "on" keeps it.
    assert posts[0]["copy"] == "What are you working on? Read more on"
    # The company's own app host is its own: pointed at the home page, not dropped.
    assert posts[1]["copy"] == "Sign up at https://our.example today."


def test_a_capability_no_source_gives_is_a_claim():
    w = Writer()
    w.claim_sources = lambda: "Our Co builds subtasks, due dates and owners from a brief."
    seen = {}

    def judge(prompt, *a, **k):
        seen["prompt"] = prompt
        return {"claims": [
            {"quote": "re-plans every date when the scope changes", "about": "us", "kind": "capability",
             "why": "no source says it re-plans"},
            {"quote": "builds subtasks in seconds", "about": "us", "kind": "other", "why": "rephrased"}]}
    w.llm_json = judge
    found = w.unsourced_claims("Our Co builds subtasks in seconds and re-plans every date when the scope changes.")
    assert found == ['"re-plans every date when the scope changes" - no source says it re-plans']
    assert '"capability"' in seen["prompt"]


def test_writing_calls_go_to_the_copy_model_and_the_rest_do_not(monkeypatch):
    from app.agents.base import EmployeeAgent
    from app.services.content import prose_model
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.node = {"role": "content_writer", "name": "Blake"}
    routed = []
    monkeypatch.setattr(prose_model, "COPY_PROVIDERS", ["gemini:gemini-4-hydrogen", "cerebras"])
    monkeypatch.setattr(prose_model, "prose_complete",
                        lambda msgs, **k: routed.append(("copy", k["providers"], k["reasoning_effort"])) or '{"copy": "A"}')
    monkeypatch.setattr("app.agents.base.llm", lambda *a, **k: routed.append(("normal",)) or SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))]))
    assert agent.llm_json("Write a post.", writing=True) == {"copy": "A"}
    assert agent.llm_json("Check this post.") == {"ok": True}
    assert routed == [("copy", ["gemini:gemini-4-hydrogen", "cerebras"], "low"), ("normal",)]
    # With no copy model set, the writing call takes the normal routing too.
    monkeypatch.setattr(prose_model, "COPY_PROVIDERS", [])
    agent.llm_json("Write a post.", writing=True)
    assert routed[-1] == ("normal",)


def test_a_named_model_in_a_chain_reaches_the_call(monkeypatch):
    import app.agents.ceo.agent as agent
    from app.services.content import prose_model
    calls = []

    def llm_call(_sync, provider_override=None, **kw):
        calls.append((provider_override, kw.get("model_override"), kw.get("reasoning_effort")))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Copy."),
                                                        finish_reason="stop")])
    monkeypatch.setattr(agent, "_llm_call", llm_call)
    assert prose_model.prose_complete([{"role": "user", "content": "Write."}], reasoning_effort="low",
                                      providers=["gemini:gemini-4-hydrogen"]) == "Copy."
    assert calls == [("gemini", "gemini-4-hydrogen", "low")]


def test_a_gemini_4_model_gets_room_to_think_before_it_answers(monkeypatch):
    import app.agents.ceo.agent as agent
    sent = {}

    class Completions:
        def create(self, **kw):
            sent.update(kw)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))], usage=None)
    monkeypatch.setattr(agent, "get_gemini", lambda: SimpleNamespace(chat=SimpleNamespace(completions=Completions())))
    agent._llm_call(True, "gemini-4-hydrogen", provider_override="gemini",
                    messages=[{"role": "user", "content": "hi"}], temperature=0.3, max_tokens=500,
                    reasoning_effort="low")
    assert sent["model"] == "gemini-4-hydrogen" and sent["max_tokens"] == 8000
    assert sent["reasoning_effort"] == "low" and sent["timeout"] == 120
