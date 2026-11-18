"""Write, check, and auto-prompt only on failure: few calls for a good draft, bounded
calls for a bad one, and the lesson kept for next time. Offline throughout."""

from types import SimpleNamespace

from app.services.content import draft_loop, invariants
from app.services.content.draft_loop import Check

CLEAN = Check()
BAD = Check(blocking=('Keyword missing: "lot preparation services"',))


class Calls:
    def __init__(self, drafts, checks, plans=(), revisions=()):
        self.drafts, self.checks = iter(drafts), iter(checks)
        self.plans, self.revisions = iter(plans), iter(revisions)
        self.log = []

    def write(self, extra):
        self.log.append(("write", extra))
        return next(self.drafts)

    def check(self, text):
        self.log.append(("check", text))
        return next(self.checks)

    def improve(self, text, check):
        self.log.append(("improve", check.blocking))
        return next(self.plans)

    def revise(self, prompt, text):
        self.log.append(("revise", prompt))
        return next(self.revisions)

    def run(self, **kw):
        return draft_loop.run(write=self.write, check=self.check, improve=self.improve,
                              revise=self.revise, **kw)


def kinds(calls):
    return [k for k, _ in calls.log]


def test_a_good_draft_costs_one_write_and_one_check():
    c = Calls(["Good draft."], [CLEAN])
    result = c.run()
    assert result.text == "Good draft." and result.rounds == 0
    assert kinds(c) == ["write", "check"]


def test_a_failing_draft_gets_an_improved_prompt_and_an_edit():
    c = Calls(["Draft."], [BAD, CLEAN],
              plans=[{"mode": "edit", "prompt": "Work in the keyword in the second section.",
                      "lesson": "List every keyword before writing."}],
              revisions=["Draft with the keyword."])
    result = c.run()
    assert result.text == "Draft with the keyword." and result.check.clean
    assert result.rounds == 1 and result.lesson == "List every keyword before writing."
    assert kinds(c) == ["write", "check", "improve", "revise", "check"]
    assert ("improve", BAD.blocking) in c.log               # the coach saw the failures


def test_redraft_mode_writes_again_with_the_improved_prompt():
    c = Calls(["Thin draft.", "Full draft."], [BAD, CLEAN],
              plans=[{"mode": "redraft", "prompt": "Six sections, 1500 words.", "lesson": ""}])
    result = c.run()
    assert result.text == "Full draft."
    assert c.log[2:4] == [("improve", BAD.blocking), ("write", "Six sections, 1500 words.")]


def test_a_worse_attempt_never_replaces_a_better_one_and_rounds_are_bounded():
    worse = Check(blocking=("a", "b", "c"))
    c = Calls(["Draft."], [BAD, worse, worse],
              plans=[{"mode": "edit", "prompt": "p1"}, {"mode": "edit", "prompt": "p2"}],
              revisions=["Worse one.", "Worse two."])
    result = c.run(max_rounds=2)
    assert result.text == "Draft." and result.rounds == 2
    assert result.prompts == ("p1", "p2")


def test_an_unusable_edit_is_skipped():
    c = Calls(["Draft."], [BAD, CLEAN],
              plans=[{"mode": "edit", "prompt": "p1"}, {"mode": "edit", "prompt": "p2"}],
              revisions=["", "Fixed draft."])
    result = c.run()
    assert result.text == "Fixed draft." and result.rounds == 2


def test_an_audit_that_could_not_run_is_not_something_to_fix():
    c = Calls(["Draft."], [Check(audit="unavailable")])
    result = c.run()
    assert result.rounds == 0 and kinds(c) == ["write", "check"]
    assert not result.check.clean


def test_an_invented_name_is_found():
    text = "Catherine S. Jesse runs the crew at NCA Excavating in Winchester."
    known = "NCA Excavating serves Winchester, VA. Led by Nathan, owner."
    assert invariants.unknown_names(text, known) == ["Catherine", "Jesse"]


# ── The writer's simple pipeline, end to end with every model call stubbed ──

def _writer(monkeypatch, drafts, audits, coach, revision):
    from app.agents.marketing.content_writer import ContentWriter
    w = ContentWriter.__new__(ContentWriter)
    w.company_id, w._task = "co", "Write the blog."
    w.node = {"name": "Blake", "role": "content_writer", "department_id": None}
    w._job = SimpleNamespace(request="Write the blog.", earlier_requests=[])
    saved, calls = [], []
    w._memory = SimpleNamespace(
        search_by_type=lambda *a, **k: [{"content": "Name the service area once."}],
        save=lambda **k: saved.append(k["content"]))
    w._files = SimpleNamespace(write_doc=lambda *a, **k: {})
    w._keep = lambda m: m
    w._quality = SimpleNamespace(
        grammar_check=lambda t: {"status": "verified", "corrected": t, "issues": 0},
        measure_final=lambda t: {"ai_score_after": None, "ai_score_verified": False,
                                 "ai_score_source": "heuristic", "user_note": "n"})
    drafts, audits = iter(drafts), iter(audits)
    monkeypatch.setattr(w, "_draft_article",
                        lambda *a, **k: calls.append(("write", k.get("extra", ""), a[0]))
                        or next(drafts))
    # The audit and the coach both read on the editor's chain; the coach is told apart by its brief.
    monkeypatch.setattr(w, "_editorial_json",
                        lambda system, *a, **k: (calls.append(("coach",)) or coach) if system == w._COACH
                        else (calls.append(("audit",)) or next(audits)))
    monkeypatch.setattr(w, "_revise_copy",
                        lambda prompt, *a: calls.append(("revise", prompt)) or revision)
    # The sense check is its own read, tested in test_ai_detection_fixes.
    monkeypatch.setattr(w, "_unclear_sentences", lambda text: [])
    return w, saved, calls


BODY = ("Plan the work before the machines arrive, and ask the building office what the "
        "tear-down needs. Mark the utilities, sort the debris and grade the ground so water "
        "runs away from the pad.\n\n## Frequently Asked Questions\n\n### Do I need a permit?"
        "\n\nAsk the local building office before any work starts.")


def test_simple_pipeline_fixes_a_failing_draft_and_saves_the_lesson(monkeypatch):
    bad = "# Tear-downs\n\n" + BODY + "\n\nCatherine S. Jesse runs the crew."
    good = "# Tear-downs\n\n" + BODY.replace("Plan the work", "Plan the site preparation "
                                             "for construction work")
    w, saved, calls = _writer(
        monkeypatch, [bad], [{"issues": []}, {"issues": []}],
        {"mode": "edit", "prompt": "Remove the invented name; use the keyword once.",
         "lesson": "Never name a person the sources do not name."},
        good)
    article, title, report = w._simple_article(
        "Tear-downs", "BRIEF", "MATERIAL: NCA Excavating, Winchester.", 150,
        ["site preparation for construction"], None, "Write the blog.")
    assert article == good and title == "Tear-downs"
    assert report["passed"] is True and report["editorial_status"] == "reviewed"
    assert report["prompt_rounds"] == 1
    assert saved == ["Never name a person the sources do not name."]
    assert [c[0] for c in calls] == ["write", "audit", "coach", "revise", "audit"]
    assert "Name the service area once." in calls[0][2]      # an earlier lesson, applied


def test_passive_voice_and_thin_keyword_use_are_sent_back(monkeypatch):
    passive = ("The permit is pulled by the owner. The lines are marked by the locator. "
               "The debris is hauled by the crew. The slab is broken by the excavator. "
               "The ground is graded by the operator. Site cleanup matters to every owner.")
    w, _, _ = _writer(monkeypatch, [], [{"issues": []}], {}, "")
    check = w._check_copy(passive, request="Write the blog.", sources="", keywords=[],
                          floor=None, keyword_min={"site cleanup": 3})
    assert any(b.startswith("Passive voice in 5 of 6") for b in check.blocking)
    assert any('"site cleanup" is used 1 time' in b for b in check.blocking)


def test_simple_pipeline_good_draft_costs_two_calls(monkeypatch):
    good = "# Tear-downs\n\n" + BODY
    w, saved, calls = _writer(monkeypatch, [good], [{"issues": []}], {}, "")
    _, _, report = w._simple_article("Tear-downs", "BRIEF", "MATERIAL", 150, [], None,
                                     "Write the blog.")
    assert [c[0] for c in calls] == ["write", "audit"] and report["passed"] is True
    assert saved == []


def test_the_founders_headline_is_set_in_code_whatever_the_writer_wrote():
    from app.agents.marketing.content_writer import ContentWriter
    w = ContentWriter.__new__(ContentWriter)
    topic = "What Do Homeowners Often Overlook Before Starting a Tear-Down Project?"
    request = f"6. Topic - {topic}"
    assert ContentWriter._headline_locked(topic, request)
    rewritten = "# What Do Homeowners Overlook Before Hiring Demolition Services?\n\nBody."
    body, title = w._normalize_draft(rewritten, topic, locked=True)
    assert body.startswith(f"# {topic}\n") and title == topic
    assert not ContentWriter._headline_locked("Tear-downs", "Write about tear-downs")


def test_an_audit_quote_not_in_the_article_is_discarded(monkeypatch):
    good = "# Tear-downs\n\n" + BODY
    w, _, _ = _writer(monkeypatch, [good], [{"issues": [
        {"type": "client_claim", "quote": "offers 24-hour service", "why": "not on site"}]}],
        {}, "")
    status, issues = w._audit_copy(good, "Write the blog.", "MATERIAL")
    assert status == "reviewed" and issues == []
