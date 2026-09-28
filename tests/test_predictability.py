"""The predictability pass may reword a paragraph; it may not change what it claims."""

from app.agents.marketing.content_base import ContentBaseAgent
from app.services.content import ai_detector
from app.services.content.predictability import to_estimate


def agent():
    return ContentBaseAgent.__new__(ContentBaseAgent)


OLD = ("2. **Manage water runoff and erosion.** When you remove a structure, rain can "
       "wash loose dirt into the street. NCA Excavating grades the lot first.")


def test_rewrite_keeps_list_marker_and_bold_lead():
    new = ("**Manage water runoff and erosion.** Pull a structure and the rain finds the "
           "loose dirt fast. NCA Excavating grades the lot first.")
    out = agent()._paragraph_rewrite_ok(OLD, new, [], ["NCA Excavating"])
    assert out.startswith("2. **Manage water runoff and erosion.**")


def test_rewrite_that_adds_a_figure_drops_a_name_or_a_keyword_is_refused():
    a = agent()
    base = ("**Manage water runoff and erosion.** Rain can wash 30 tons of loose dirt into "
            "the street. NCA Excavating grades the lot first.")
    assert a._paragraph_rewrite_ok(OLD, base, [], []) is None            # new figure
    no_name = base.replace("30 tons of ", "").replace("NCA Excavating", "The crew")
    assert a._paragraph_rewrite_ok(OLD, no_name, [], ["NCA Excavating"]) is None
    old_kw = OLD.replace("loose dirt", "demolition site cleanup")
    assert a._paragraph_rewrite_ok(old_kw, no_name.replace("The crew", "NCA Excavating"),
                                   ["demolition site cleanup"], []) is None


def test_rewrite_may_not_add_headings_or_lose_the_bold_lead():
    a = agent()
    assert a._paragraph_rewrite_ok(OLD, "## New heading\n\n" + OLD[3:], [], []) is None
    assert a._paragraph_rewrite_ok(OLD, OLD.replace("**", ""), [], []) is None


def test_a_reply_about_the_task_or_a_different_text_is_refused():
    a = agent()
    old = ("The questions that separate residential demolition contractors from a truck "
           "and a promise are boring ones. Who pulls the permit? Who hauls the debris?")
    meta = ("I don't see the paragraph to rewrite. Paste it here and I'll rework it with "
            "the same facts and keywords intact, no problem at all.")
    assert a._paragraph_rewrite_ok(old, meta, [], []) is None
    other = ("Spring is a lovely season for planting tulips along the garden border, "
             "and the weather usually cooperates nicely in April and May.")
    assert a._paragraph_rewrite_ok(old, other, [], []) is None


def test_rewrites_the_meaning_read_rejects_or_does_not_vouch_for_are_dropped():
    a = agent()
    paras = ["Uncompacted ground sinks under a slab.", "Grade so water runs away.",
             "Sort the debris first."]
    chosen = {0: "Compacted ground sinks under a slab.", 1: "Pitch the ground so water "
              "runs off.", 2: "Sort debris before hauling."}
    a._editor_json = lambda *args, **kw: {"verdicts": [{"n": 1, "same": False},
                                                       {"n": 2, "same": True}]}
    assert a._meaning_changed(paras, chosen) == {0, 2}     # 2 got no verdict
    a._editor_json = lambda *args, **kw: {}
    assert a._meaning_changed(paras, chosen) == {0, 1, 2}  # the read failed


def test_a_failed_meaning_read_refuses_only_its_own_batch():
    a = agent()
    paras = [f"Paragraph {i} about the job." for i in range(13)]
    chosen = {i: f"Reworded paragraph {i} about the job." for i in range(13)}
    calls = []

    def read(system, pairs, **kw):
        calls.append(pairs)
        if "Paragraph 6 " in pairs:          # the second batch: 6..11
            return {}                        # ran out of tokens, no answer
        return {"verdicts": [{"n": n, "same": True} for n in range(1, 7)]}

    a._editor_json = read
    assert a._meaning_changed(paras, chosen) == set(range(6, 12))
    assert len(calls) == 3                   # 13 pairs read as 6 + 6 + 1


def test_em_dashes_are_taken_out_before_scoring():
    new = OLD.replace("When you remove", "Pull out") + " — every time."
    out = agent()._paragraph_rewrite_ok(OLD, new, [], [])
    assert out and "—" not in out


def test_estimate_mapping_matches_its_anchors():
    assert to_estimate(60) == 100 and to_estimate(300) == 0
    assert 60 <= to_estimate(104) <= 70       # the draft ZeroGPT scored 66.4%
    assert to_estimate(400) == 0 and to_estimate(20) == 100


def test_local_detector_needs_no_key(monkeypatch):
    monkeypatch.setattr(ai_detector, "AI_DETECTOR_PROVIDER", "local")
    monkeypatch.setattr(ai_detector, "AI_DETECTOR_API_KEY", None)
    assert ai_detector.detector_enabled()
    monkeypatch.setattr(ai_detector, "AI_DETECTOR_PROVIDER", "zerogpt")
    assert not ai_detector.detector_enabled()


def test_pass_is_off_unless_asked_for(monkeypatch):
    monkeypatch.delenv("PREDICTABILITY_PASS", raising=False)
    monkeypatch.setattr("app.core.config.AI_DETECTOR_PROVIDER", "")
    assert not ContentBaseAgent._predictability_enabled()
    monkeypatch.setattr("app.core.config.AI_DETECTOR_PROVIDER", "local")
    assert ContentBaseAgent._predictability_enabled()
