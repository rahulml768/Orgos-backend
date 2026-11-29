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


def _reads(features, rows):
    """A stand-in for the cheap reads: the company's feature list, then the per-post read."""
    asked = []

    def llm_json(instruction, evidence="", **k):
        asked.append(instruction)
        return {"features": features} if "names of this product's features" in instruction else {"posts": rows}
    return llm_json, asked


def test_a_post_naming_more_than_two_features_is_rewritten_with_the_list_in_front_of_it():
    w = Writer()
    w._FEATURE_CACHE = {}
    w.post_targets = lambda *a: {}
    w.claim_sources = lambda: "Our Co has Task Builder, Team Chat, Client Portals and Boards."
    stacked = "Our Co gives you Task Builder, Team Chat, Client Portals and Boards in one place."
    posts = [{"platform": "LinkedIn", "copy": stacked}, {"platform": "Twitter", "copy": "Task Builder plans the brief."}]
    sent = {}
    # Counted against the company's own list, by code: the same count every time.
    w.llm_json, asked = _reads(["Task Builder", "Team Chat", "Client Portals", "Boards"], [])

    def rewrite(instruction, evidence="", **kw):
        sent["evidence"], sent["writing"], sent["facts"] = instruction, kw.get("writing"), evidence
        return {"posts": [{"index": 0, "copy": "Task Builder turns the brief into a plan, and Client Portals keep the client in it."}]}
    w._llm_json_ctx = rewrite
    out = w._fix_set_faults(posts, "how Task Builder plans a brief", w.claim_sources())
    assert out[0]["copy"].startswith("Task Builder turns the brief") and out[1]["copy"] == "Task Builder plans the brief."
    # Only the post over two goes back, with its features listed and the topic's own first, to the copy model.
    assert "4 features: Task Builder, Team Chat, Client Portals, Boards." in sent["evidence"]
    assert "Task Builder first" in sent["evidence"] and "plans the brief" not in sent["evidence"] and sent["writing"] is True
    # In the instruction, which is never cut: as evidence the posts went after the whole company context and were.
    assert "Boards" not in sent["facts"]
    # A rewrite that adds a figure is not taken.
    w._llm_json_ctx = lambda *a, **k: {"posts": [{"index": 0, "copy": "Task Builder and Team Chat, used by 9,000 teams."}]}
    posts[0]["copy"] = stacked
    assert w._fix_set_faults(posts, "briefs", w.claim_sources())[0]["copy"] == stacked
    # The list is read once for the same material.
    assert sum("names of this product's features" in a for a in asked) == 1


def test_a_post_off_the_topic_far_too_short_or_putting_a_time_on_things_is_told_which_and_fixed():
    w = Writer()
    w._FEATURE_CACHE = {}
    w.post_targets = lambda *a: {"twitter": (200, 260), "linkedin": (700, 1300)}
    w.account_post_limits = lambda: {"twitter": 280, "linkedin": 3000}
    w.claim_sources = lambda: "Our Co turns a brief into subtasks. Client Portals show progress. Kanban Boards."
    long_li = "Our Co turns a brief into subtasks with owners and dates. " * 13
    full_tweet = "Our Co turns a brief into subtasks with owners and dates, so every kickoff starts on time. " * 3
    posts = [{"platform": "Twitter", "copy": "Keep clients informed. Client portals show progress."},
             {"platform": "LinkedIn", "copy": long_li},
             {"platform": "LinkedIn", "copy": long_li + "It eats up the first hour of every project."},
             {"platform": "LinkedIn", "copy": long_li + "Task Builder, Client Portals, a Kanban board and one workspace."},
             {"platform": "Twitter", "copy": full_tweet.strip(), "hashtags": "#AgencyOps #SaaS"}]
    w.llm_json, _ = _reads(["Task Builder", "Client Portals", "Kanban Boards", "Team Chat"], [
        {"index": 0, "on_topic": False}, {"index": 1, "on_topic": True},
        {"index": 2, "on_topic": True}, {"index": 3, "on_topic": True}, {"index": 4, "on_topic": True}])
    sent = {}

    def rewrite(instruction, evidence="", **kw):
        sent["instruction"] = instruction
        return {"posts": [{"index": 0, "copy": "A brief should not wait a morning. Our Co turns a brief into subtasks."},
                          {"index": 2, "copy": long_li + "It eats into the start of every project."},
                          # Written to length with a time no source gives: not taken.
                          {"index": 4, "copy": "You spent an hour on setup. Our Co turns a brief into subtasks."},
                          # Told to reach its length, a post filled itself with features: not taken.
                          {"index": 3, "copy": long_li + "Client Portals, Kanban Boards, Task Builder and Team Chat."}]}
    w._llm_json_ctx = rewrite
    out = w._fix_set_faults(posts, "turning a brief into subtasks", w.claim_sources())
    told = sent["instruction"]
    # Off the topic, far under the platform's aim, and a time no source gives are each named for that post.
    assert "not about the topic: turning a brief into subtasks" in told
    assert "characters and this platform aims for 200-260" in told and '"aim": "200-252"' in told
    # A tweet over 280 with its hashtags is cut by the copy model, aiming under the limit with room for its tags.
    assert "with its hashtags and the limit is 280" in told and '"aim": "200-234"' in told
    assert "not with another feature" in told and "Name no feature the post does not already name" in told
    assert 'It says \\"the first hour\\"' in told
    # "a Kanban board" is the company's "Kanban Boards"; "one workspace" is not a feature.
    assert "3 features: Task Builder, Client Portals, Kanban Boards." in told
    # The post with no fault is not sent.
    assert '"index": 1,' not in told and '"index": 2,' in told
    assert out[0]["copy"].startswith("A brief should not wait") and out[2]["copy"].endswith("start of every project.")
    assert out[1]["copy"] == long_li and out[3]["copy"].endswith("a Kanban board and one workspace.")
    assert out[4]["copy"] == full_tweet.strip()


def test_a_name_no_source_gives_and_a_line_said_twice_on_one_platform_are_sent_back():
    w = Writer()
    w._FEATURE_CACHE = {}
    w.post_targets = lambda *a: {}
    w.claim_sources = lambda: "Our Co turns a brief into subtasks. The founder: we explained it again in a chat app."
    li1 = "We explained every brief again in Chatterbox. Our Co turns a brief into subtasks, no credit card required to start."
    li2 = "Our Co turns a brief into subtasks for the whole team, with no credit card required to start today."
    tweet = "Our Co turns a brief into subtasks, no credit card required to start."
    posts = [{"platform": "LinkedIn", "copy": li1}, {"platform": "LinkedIn", "copy": li2}, {"platform": "Twitter", "copy": tweet}]
    w.llm_json, _ = _reads([], [
        {"index": 0, "on_topic": True, "names": ["Chatterbox", "Our Co"]},
        {"index": 1, "on_topic": True, "names": []}, {"index": 2, "on_topic": True, "names": []}])
    sent = {}
    w._llm_json_ctx = lambda instruction, evidence="", **kw: sent.setdefault("told", instruction) and {}
    w._fix_set_faults(posts, "turning a brief into subtasks", w.claim_sources())
    told = sent["told"]
    # The founder said "a chat app"; a real one's name is not ours to add. Our own name is.
    assert "It names Chatterbox, which no fact gives" in told and "Our Co, which" not in told
    # The second LinkedIn post repeats the first's sign-off; the tweet is on another platform and is not sent.
    assert 'repeats \\"no credit card required to start' in told and '"index": 2' not in told


def test_only_the_post_over_its_limit_is_rewritten_and_it_lands_back_in_its_own_place():
    w = Writer()
    w.account_post_limits = lambda: {"twitter": 280, "linkedin": 3000}
    w.strip_social_dashes = lambda posts: posts
    li = "A LinkedIn post that runs long enough to push the rest of the set past any cut. " * 30
    first, long_tweet = "Every brief stalls between apps. Task Builder plans it.", "x" * 300
    posts = [{"platform": "LinkedIn", "copy": li}, {"platform": "LinkedIn", "copy": li},
             {"platform": "Twitter", "copy": first, "post_number": 1},
             {"platform": "Twitter", "copy": long_tweet, "post_number": 2, "hashtags": "#Ops"}]
    w.enforce_post_limits(posts, w.account_post_limits())
    sent = {}

    def rewrite(instruction, evidence="", **kw):
        sent["told"] = instruction
        # The model also hands back the tweet it was not asked about; only the one sent is taken.
        return {"posts": [{"index": 2, "copy": "Rewritten first tweet."},
                          {"index": 3, "copy": "The second tweet, shorter.", "hashtags": ""}]}
    w._llm_json_ctx = rewrite
    out = w.rewrite_over_limit(posts, "briefs")
    # Sent alone, so it cannot fall off the end of a cut-down set.
    assert long_tweet in sent["told"] and first not in sent["told"] and li[:40] not in sent["told"]
    assert '"write_under": 252' in sent["told"]
    assert [p["copy"] for p in out[2:]] == [first, "The second tweet, shorter."]
    assert out[3]["post_number"] == 2 and out[3]["hashtags"] == "#Ops"


def test_a_time_spelled_out_is_found_unless_a_source_gives_it():
    from app.services.content.claim_checks import unsourced_time_amounts
    assert unsourced_time_amounts("It eats up the first hour. Then half a day goes.", "") == ["the first hour", "half a day"]
    assert unsourced_time_amounts("Saves you an hour.", "Saves you an hour a week.") == []
    assert unsourced_time_amounts("Three posts a week, every day.", "") == []


def test_a_scenario_with_a_client_in_it_is_not_an_invented_customer_but_a_told_result_still_is():
    from app.services.content.claim_checks import invented_in_rewrite
    before = "Manual setup slows your kickoff."
    # An agency's post says "a client" in every other line: read with any outcome word nearby, every rewrite
    # of one was thrown away.
    assert invented_in_rewrite(before, "A client brief lands, and Task Builder automatically lists the subtasks.", "") == []
    assert invented_in_rewrite(before, "When a client sends a brief, you get subtasks. Setup time drops, and work "
                                       "is automated.", "") == []
    assert invented_in_rewrite(before, "A client of ours cut setup time in half.", "")
    assert invented_in_rewrite(before, "We helped one agency reduce its kickoff to a day.", "")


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


def test_the_judge_and_its_fix_are_held_to_what_the_founder_asked_this_post_to_say(monkeypatch):
    # A post asked to announce one specific thing came back as the general pitch: the judge scored
    # craft only, and its fix traded the founder's point away. The ask is now scored first, and the
    # judge is told what it was even when no job file carries the request.
    from app.services.content import prose_model
    monkeypatch.setattr(prose_model, "COPY_PROVIDERS", ["gemini:strong"])
    monkeypatch.setenv("SOCIAL_JUDGE", "1")
    w = Writer()
    w._task = "One post saying our handle moved over from the old project to Our Co."
    told = {}

    def model(instruction, evidence="", **kw):
        if "head of content" in instruction:
            told["judge"] = instruction
            return {"posts": [{"index": 0, "best_opening": 0, "on_ask": 0, "score": 5.0,
                               "fix": "Say that the handle moved."}]}
        if "scored under the bar" in instruction:
            told["fix"] = instruction
            return {"posts": [{"index": 0, "copy": "Our handle moved over to Our Co."}]}
        return {}
    w._llm_json_ctx = model
    w._sharpen_set([{"platform": "Twitter", "copy": "Our Co builds subtasks from a brief."}],
                   "handle", "Our Co builds subtasks from a brief.")
    assert SocialCopyMixin._RUBRIC.startswith("on_ask")
    assert "average of the six" in told["judge"] and '"on_ask"' in told["judge"]
    for step in ("judge", "fix"):
        assert "WHAT THE FOUNDER ASKED FOR: One post saying our handle moved" in told[step]
    assert "never trade that point for the general company pitch" in told["fix"]
    # With a job file, llm_json already puts the request in front of the call - not said twice.
    w._job = object()
    assert w._founder_ask_block() == ""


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
