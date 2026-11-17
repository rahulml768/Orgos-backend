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


def test_a_rewrite_is_laid_over_the_post_and_keeps_what_it_did_not_return():
    original = [{"platform": "Instagram", "post_number": 1, "copy": "Old.", "hashtags": "#Run", "format_hint": "carousel"}]
    out = Writer.merge_rewrite(original, [{"platform": "Instagram", "copy": "New.", "hashtags": ""}], ["Instagram"])
    assert out == [{"platform": "Instagram", "post_number": 1, "copy": "New.", "hashtags": "#Run", "format_hint": "carousel"}]


def test_every_post_is_numbered_within_its_platform():
    posts = Writer.fill_post_fields([{"platform": "X", "copy": "a"}, {"platform": "X", "copy": "b", "format": "text-only"},
                                     {"platform": "LinkedIn", "copy": "c", "post_number": 4}])
    assert [p["post_number"] for p in posts] == [1, 2, 4] and posts[1]["format_hint"] == "text-only"


def test_the_set_edit_keeps_fixes_and_drops_an_edit_that_adds_a_fact(monkeypatch):
    from app.services.content import prose_model
    monkeypatch.setattr(prose_model, "COPY_PROVIDERS", ["gemini:strong"])
    w = Writer()
    w.claim_sources = lambda: "Our Co builds subtasks from a brief. Starter is $24 a month."
    posts = [{"platform": "LinkedIn", "copy": "Our Co takes that brief, builds subtasks."},
             {"platform": "Twitter", "copy": "Our Co builds subtasks from a brief."}]
    asked = {}

    def editor(instruction, evidence="", **kw):
        if asked:   # the editor's call; the judge's calls after it are tested on their own
            return {}
        asked.update(kw)
        return {"posts": [{"index": 0, "copy": "Our Co takes that brief and builds the subtasks."},
                          {"index": 1, "copy": "Our Co builds subtasks from a brief, and 3,000 teams use it."}]}
    w._llm_json_ctx = editor
    out = w.edit_social_set(posts, "briefs")
    assert out[0]["copy"] == "Our Co takes that brief and builds the subtasks."
    # A count no source gives is a new claim, so that edit is not taken.
    assert out[1]["copy"] == "Our Co builds subtasks from a brief."
    assert asked["writing"] is True and asked["critique_copy"] is False
    assert posts[0]["copy"] == "Our Co takes that brief, builds subtasks."   # the caller's list is not changed in place


def test_a_post_naming_more_than_two_features_is_rewritten_with_the_list_in_front_of_it():
    w = Writer()
    w.claim_sources = lambda: "Our Co has Task Builder, Team Chat, Client Portals and Boards."
    stacked = "Our Co gives you Task Builder, Team Chat, Client Portals and Boards in one place."
    posts = [{"platform": "LinkedIn", "copy": stacked}, {"platform": "Twitter", "copy": "Task Builder plans the brief."}]
    sent = {}
    w.llm_json = lambda instruction, evidence="", **k: {"posts": [
        {"index": 0, "features": ["Task Builder", "Team Chat", "Client Portals", "Boards"]},
        {"index": 1, "features": ["Task Builder"]}]}

    def rewrite(instruction, evidence="", **kw):
        sent["evidence"], sent["writing"], sent["facts"] = instruction, kw.get("writing"), evidence
        return {"posts": [{"index": 0, "copy": "Task Builder turns the brief into a plan, and Client Portals keep the client in it."}]}
    w._llm_json_ctx = rewrite
    out = w._two_features_at_most(posts, "briefs", w.claim_sources())
    assert out[0]["copy"].startswith("Task Builder turns the brief") and out[1]["copy"] == "Task Builder plans the brief."
    # Only the post over two goes back, with its features listed, to the copy model.
    assert '"Boards"' in sent["evidence"] and "plans the brief" not in sent["evidence"] and sent["writing"] is True
    # In the instruction, which is never cut: as evidence the posts went after the whole company context and were.
    assert "Boards" not in sent["facts"]
    # A rewrite that adds a figure is not taken.
    w._llm_json_ctx = lambda *a, **k: {"posts": [{"index": 0, "copy": "Task Builder and Team Chat, used by 9,000 teams."}]}
    posts[0]["copy"] = stacked
    assert w._two_features_at_most(posts, "briefs", w.claim_sources())[0]["copy"] == stacked


def test_a_rewrite_of_the_second_tweet_lands_on_the_second_tweet():
    original = [{"platform": "Twitter", "copy": "First tweet."}, {"platform": "Twitter", "copy": "Second, flagged."}]
    out = Writer.merge_rewrite(original, [{"platform": "Twitter", "copy": "Second, fixed."}], ["Twitter"], [1])
    assert [p["copy"] for p in out] == ["First tweet.", "Second, fixed."]


def test_the_first_draft_goes_to_the_draft_model_and_the_rewrites_to_the_copy_model(monkeypatch):
    from app.agents.base import EmployeeAgent
    from app.services.content import prose_model
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.node = {"role": "content_writer"}
    used = []
    monkeypatch.setattr(prose_model, "COPY_PROVIDERS", ["gemini:light"])
    monkeypatch.setattr(prose_model, "DRAFT_PROVIDERS", ["gemini:strong"])
    monkeypatch.setattr(prose_model, "prose_complete", lambda msgs, **k: used.append(k["providers"]) or "{}")
    agent.llm_json("Draft the posts.", writing="draft")
    agent.llm_json("Lengthen this post.", writing=True)
    assert used == [["gemini:strong"], ["gemini:light"]]
    # With no draft model set, the draft is written on the copy model.
    monkeypatch.setattr(prose_model, "DRAFT_PROVIDERS", [])
    agent.llm_json("Draft the posts.", writing="draft")
    assert used[-1] == ["gemini:light"]


def test_the_critic_judges_against_what_the_company_has_said_not_one_line():
    from app.agents.marketing.copy_critique import CopyCritiqueMixin

    class Critic(CopyCritiqueMixin):
        def claim_sources(self):
            return "READ OFF OUR OWN SITE: No credit card required. You review the tasks before they are final."
    c = Critic()
    seen = {}
    c.refine = lambda text, **k: seen.update(k) or {"copy": text}
    c.improve_before_showing("No credit card required to start, and you review every task first.", channel="Twitter")
    assert "No credit card required" in seen["sources"] and seen["channel"] == "Twitter"


def test_the_judge_picks_an_opening_and_sends_a_low_scorer_back_with_one_fix(monkeypatch):
    from app.services.content import prose_model
    monkeypatch.setattr(prose_model, "COPY_PROVIDERS", ["gemini:strong"])
    monkeypatch.setenv("SOCIAL_JUDGE", "1")
    w = Writer()
    sources = "Our Co builds subtasks from a brief. Starter is $24 a month."
    posts = [{"platform": "LinkedIn", "copy": "Here is our tool. Our Co builds subtasks from a brief."},
             {"platform": "Twitter", "copy": "Our Co builds subtasks from a brief."}]
    calls = []

    def model(instruction, evidence="", **kw):
        calls.append(kw.get("writing"))
        if "three different opening lines" in instruction:
            return {"posts": [{"index": 0, "hooks": ["Your brief should start the work, not more admin.",
                                                     "9,000 agencies stopped typing tasks by hand.", "Plain."]},
                              {"index": 1, "hooks": ["Used by 9,000 teams."]}]}
        if "head of content" in instruction:
            return {"posts": [{"index": 0, "best_opening": 1, "score": 9.0, "fix": ""},
                              {"index": 1, "best_opening": 1, "score": 6.0, "fix": "Say what it saves the reader."}]}
        return {"posts": [{"index": 1, "copy": "Our Co builds subtasks from a brief, so kickoff starts sooner."}]}
    w._llm_json_ctx = model
    out = w._sharpen_set(posts, "briefs", sources)
    assert out[0]["copy"] == "Your brief should start the work, not more admin. Our Co builds subtasks from a brief."
    # An opening carrying a figure no source gives is not taken; the low scorer gets its one fix.
    assert out[1]["copy"] == "Our Co builds subtasks from a brief, so kickoff starts sooner."
    assert calls == [True, "judge", True]


def test_a_critic_told_to_leave_claims_alone_does_not_rewrite_them_out():
    from app.agents.marketing.copy_critique import CopyCritiqueMixin

    class Critic(CopyCritiqueMixin):
        pass
    c = Critic()
    c.critique = lambda text, **k: {"score": 5.0, "scorable": True, "publishable": False,
                                    "fix": "Remove the claim.", "removes": ["made-up line"]}
    c._rewrite_without = lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not rewrite"))
    out = c.refine("A post with a made-up line.", claims=False)
    assert out["copy"] == "A post with a made-up line." and "claim check" in out["rounds"][-1]["stopped"]


def test_without_a_copy_model_the_judge_does_not_run(monkeypatch):
    from app.services.content import prose_model
    monkeypatch.setattr(prose_model, "COPY_PROVIDERS", [])
    w = Writer()
    w._llm_json_ctx = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no judge without a copy model"))
    posts = [{"platform": "Twitter", "copy": "Our Co builds subtasks from a brief."}]
    assert w._sharpen_set(posts, "briefs", "") == posts


def test_the_judge_stays_off_until_it_is_switched_on_and_the_set_edit_needs_a_copy_model(monkeypatch):
    from app.services.content import prose_model
    w = Writer()
    w._llm_json_ctx = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model call expected"))
    posts = [{"platform": "Twitter", "copy": "Our Co builds subtasks from a brief."}]
    monkeypatch.setattr(prose_model, "COPY_PROVIDERS", ["gemini:strong"])
    monkeypatch.delenv("SOCIAL_JUDGE", raising=False)
    assert w._sharpen_set(posts, "briefs", "") == posts
    monkeypatch.setattr(prose_model, "COPY_PROVIDERS", [])
    assert w.edit_social_set(posts, "briefs") == posts
