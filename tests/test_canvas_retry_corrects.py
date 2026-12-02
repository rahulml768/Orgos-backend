"""A canvas that fails review is corrected, not redrawn; and only what is false, broken or
off-brand keeps a picture off its post.

Measured on two live runs: every retry was a new picture with new faults of its own (it was
told to "keep everything else" without being shown the first version), and a stray second
logo inside a product mock-up weighed the same as a false number - so neither picture shipped.
"""
import base64
from io import BytesIO
from types import SimpleNamespace

from PIL import Image

import app.services.content.canvas_designer as cd
from app.agents.marketing.creative_designer import CreativeDesigner


def _png(fill):
    buf = BytesIO()
    Image.new("RGB", (40, 40), fill).save(buf, "PNG")
    return buf.getvalue()


def _reader(monkeypatch, verdict: str):
    monkeypatch.setattr("app.core.vision.describe_image", lambda b64, q, **k: verdict)
    return SimpleNamespace(_company_name=lambda: "Our Co",
                           _json_blob=CreativeDesigner._json_blob)


def _read(monkeypatch, tmp_path, finish: str, issues: str = "[]"):
    agent = _reader(monkeypatch,
                    '{"texts_seen": ["Plan less"], "misspelled_or_garbled": [], "bad_extra_text": [],'
                    ' "logo_ok": true, "logo_top_right": true, "colours_match": true,'
                    f' "finish": "{finish}", "issues": {issues}}}')
    img = tmp_path / "c.png"
    img.write_bytes(b"PNG")
    return cd._check(agent, str(img), ["Plan less"], "Plan less", palette=["#faf5f0"])


def test_a_detail_a_designer_would_tidy_does_not_keep_the_picture_off_its_post(monkeypatch, tmp_path):
    out = _read(monkeypatch, tmp_path, "small_flaw", '["a second logo in the sidebar"]')
    assert out["pass"] is True and out["severity"] == 0
    assert out["flaws"] == "a second logo in the sidebar"
    assert "a second logo in the sidebar" in out["notes"]


def test_a_frame_that_looks_broken_still_fails(monkeypatch, tmp_path):
    out = _read(monkeypatch, tmp_path, "unfinished", '["text runs over the button"]')
    assert out["pass"] is False and "text runs over the button" in out["issues"]


def test_filler_copy_in_a_mock_post_is_named_like_any_other_unapproved_words():
    # Live: a passed canvas carried a made-up post ("We're expanding our market reach!...") in
    # its mock-up - words spoken for the company that nobody approved.
    check = cd._CHECK.format(texts="- a", company="Our Co", website="ourco.example", palette="#fff",
                             site_note="")
    assert "ANY\n   sentence that is not one of the intended strings" in check
    assert "speaks for Our Co in words nobody approved" in check
    # Still one valid field: the rule sits inside bad_extra_text, ahead of the next key.
    assert check.count('"bad_extra_text"') == 1
    assert check.index("nobody approved") < check.index('"logo_ok"')


def test_the_frame_is_asked_to_be_full_and_layered_with_richness_from_shapes_not_words():
    # Founder, looking at passed canvases: "images are good but elements are not much". The draw
    # asked for "generous whitespace" and nothing asked for visual richness, so few words read as
    # few elements: one window on an empty ground.
    assert "never one lone window on an empty ground" in cd._BRIEF
    assert "never from more text" in cd._BRIEF
    draw = cd._DRAW.format(platform="linkedin", company="Our Co", layout="x", section_note="",
                           texts="- a", palette="#fff", website_rule="")
    assert "generous whitespace" not in draw
    assert "a full, layered frame" in draw and "wordless unless it carries one of the words" in draw


def test_the_reader_is_asked_for_the_finish_as_a_named_choice():
    check = cd._CHECK.format(texts="- a", company="Our Co", website="ourco.example", palette="#fff",
                             site_note="")
    assert '"finish": "ready"' in check and '"small_flaw"' in check and '"unfinished"' in check
    assert '"polished"' not in check


def _designing(monkeypatch, tmp_path, verdicts):
    import app.services.content.asset_generation_service as ags
    monkeypatch.setattr(ags, "_STORAGE_ROOT", tmp_path)
    monkeypatch.setattr("app.core.config.GEMINI_API_KEY", "key")
    logo = tmp_path / "logo.png"
    logo.write_bytes(_png((150, 95, 220)))
    site = _png((250, 245, 240))
    monkeypatch.setattr(cd, "site_section_labels", lambda agent: [])
    monkeypatch.setattr(cd, "_site_references", lambda agent, section: ([site], ""))
    monkeypatch.setattr(cd, "_taste", lambda company_id: "")
    monkeypatch.setattr(cd, "_fit_canvas", lambda path, platform: None)
    queue = iter(verdicts)
    monkeypatch.setattr(cd, "_check", lambda *a, **k: next(queue))
    calls, saved = [], []

    class Assets:
        def _call_gemini_image(self, prompt, aspect, reference_bytes=None, **k):
            calls.append((prompt, reference_bytes))
            return f"IMAGE{len(calls)}".encode()

        def _save_to_db(self, **k):
            saved.append(k)

    agent = SimpleNamespace(
        company_id="co", _assets=Assets(), _brand_logo_path=lambda: str(logo),
        _llm_json_ctx=lambda *a, **k: {"texts": ["Plan less"], "headline": "Plan less",
                                       "layout": "headline above the product"},
        _company_name=lambda: "Our Co", _company_website=lambda: "https://ourco.example")
    result = cd.design(agent, headline="Plan less", content="Plan less.", platform="linkedin")
    return result, calls, saved, site, logo.read_bytes()


def _verdict(passed, issues="", flaws=""):
    return {"pass": passed, "issues": issues, "flaws": flaws, "notes": flaws,
            "severity": 0 if passed else 1}


def test_the_retry_corrects_the_first_picture_and_keeps_the_better_one(monkeypatch, tmp_path):
    result, calls, saved, site, logo = _designing(monkeypatch, tmp_path, [
        _verdict(False, issues="garbled or claim-making text: 48 leads enriched",
                 flaws="a second logo in the sidebar"),
        _verdict(True)])
    assert len(calls) == 2
    fix_prompt, fix_refs = calls[1]
    assert fix_refs[0] == b"IMAGE1", "the picture being corrected goes in first"
    assert fix_refs[1:] == [site, logo], "the brand references still follow it"
    assert "48 leads enriched" in fix_prompt and "a second logo in the sidebar" in fix_prompt
    assert "Return the same graphic" in fix_prompt and "taken OUT, not repaired" in fix_prompt
    assert result["qa_pass"] is True and saved[0]["file_path"].endswith(f"{result['asset_id']}.png")


def test_a_correction_that_comes_back_worse_is_not_the_one_kept(monkeypatch, tmp_path):
    result, calls, _saved, _site, _logo = _designing(monkeypatch, tmp_path, [
        _verdict(True, flaws="a cramped margin"),
        _verdict(False, issues="headline missing or wrong: Plan less"),
        _verdict(False, issues="misspelled: Plan lest")])
    assert len(calls) == 3
    # Both corrections start from the first picture - the best one - not from the worse retry.
    assert calls[1][1][0] == calls[2][1][0] == b"IMAGE1"
    assert result["qa_pass"] is True and "a cramped margin" in result["qa_notes"]
    assert (tmp_path / "co" / f"{result['asset_id']}.png").read_bytes() == b"IMAGE1"


def test_a_second_correction_is_made_from_the_best_picture_when_the_first_did_not_land(
        monkeypatch, tmp_path):
    result, calls, _saved, _site, _logo = _designing(monkeypatch, tmp_path, [
        _verdict(False, issues="garbled or claim-making text: a made-up paragraph"),
        _verdict(False, issues="misspelled: One-tap approva"),
        _verdict(True)])
    assert len(calls) == 3
    # A tie keeps the earlier picture as the best, so the second correction starts from it.
    assert calls[2][1][0] == b"IMAGE1" and "One-tap approva" not in calls[2][0]
    assert result["qa_pass"] is True


def test_three_misses_stop_and_return_the_best_of_them(monkeypatch, tmp_path):
    result, calls, *_ = _designing(monkeypatch, tmp_path, [
        _verdict(False, issues="a; b"), _verdict(False, issues="a"),
        {"pass": False, "issues": "a; b; c", "flaws": "", "notes": "", "severity": 3}])
    assert len(calls) == cd._ATTEMPTS == 3
    assert result["qa_pass"] is False


def test_people_and_mock_copy_are_drawn_the_way_the_site_draws_them():
    draw = cd._DRAW.format(platform="linkedin", company="Our Co", layout="x", section_note="",
                           texts="- a", palette="#fff", website_rule="")
    assert "never a figure added to the scene" in draw and "never\n   a figure added" in cd._BRIEF
    assert "is drawn as wordless placeholder lines" in draw
    assert "nowhere in the frame is\nanother company's name, logo" in draw
    check = cd._CHECK.format(texts="- a", company="Our Co", website="ourco.example", palette="#fff",
                             site_note="")
    assert "partly\n   covered by another element" in check


def test_the_reader_is_shown_the_site_so_the_company_s_own_names_are_not_extras(monkeypatch, tmp_path):
    # The product's own coordinator, named on its own homepage, was the most common reason a
    # canvas was rejected: the reader saw only the picture and failed every name it read.
    seen = {}

    def reader(b64, question, **k):
        seen.update(question=question, references=k.get("references"))
        return ('{"texts_seen": ["Plan less", "Alex"], "misspelled_or_garbled": [], '
                '"bad_extra_text": [], "logo_ok": true, "logo_top_right": true, '
                '"colours_match": true, "finish": "ready", "issues": []}')
    monkeypatch.setattr("app.core.vision.describe_image", reader)
    agent = SimpleNamespace(_company_name=lambda: "Our Co", _json_blob=CreativeDesigner._json_blob)
    img = tmp_path / "c.png"
    img.write_bytes(b"PNG")
    out = cd._check(agent, str(img), ["Plan less"], "Plan less", site_refs=[_png((250, 245, 240))])
    assert out["pass"] is True
    assert len(seen["references"]) == 1, "the site goes to the reader, cut down"
    assert "A name or a label that the site itself shows is Our Co's own" in seen["question"]
    assert "A sentence or a web address follows the rules below" in seen["question"]
    # No site to show: no note pointing at images that are not there.
    cd._check(agent, str(img), ["Plan less"], "Plan less")
    assert not seen["references"] and "other images" not in seen["question"]


def test_the_vision_call_carries_the_reference_images_after_the_one_judged(monkeypatch):
    from app.core import vision
    sent = {}
    monkeypatch.setattr(vision, "gemini_is_resting", lambda: False)
    monkeypatch.setattr(vision, "_describe_gemini",
                        lambda messages, max_tokens: sent.update(m=messages) or "ok")
    picture, site = (base64.b64encode(_png(c)).decode() for c in ((1, 2, 3), (4, 5, 6)))
    assert vision.describe_image(picture, "judge it", references=[site]) == "ok"
    parts = sent["m"][0]["content"]
    assert [p["type"] for p in parts] == ["text", "image_url", "image_url"]
    assert picture in parts[1]["image_url"]["url"] and site in parts[2]["image_url"]["url"]


def test_a_correction_takes_unwanted_text_out_rather_than_respelling_it():
    fix = cd._FIX.format(platform="linkedin", company="Our Co", problems="- x", texts="- a",
                         palette="#fff", website_rule="")
    assert "taken OUT, not repaired" in fix
    assert "never rewritten, re-spelled or replaced with other words" in fix


def test_a_clean_first_picture_costs_one_call(monkeypatch, tmp_path):
    result, calls, *_ = _designing(monkeypatch, tmp_path, [_verdict(True)])
    assert len(calls) == 1 and result["qa_pass"] is True


def test_a_picture_nobody_could_read_is_drawn_again_not_corrected(monkeypatch, tmp_path):
    unread = {"pass": None, "issues": "could not read the image back"}
    result, calls, _saved, site, logo = _designing(monkeypatch, tmp_path, [unread, _verdict(True)])
    assert calls[1][1] == [site, logo]
    assert "senior brand designer" in calls[1][0]
    assert result["qa_pass"] is True
