"""A canvas that fails review is corrected, not redrawn; and only what is false, broken or
off-brand keeps a picture off its post.

Measured on two live runs: every retry was a new picture with new faults of its own (it was
told to "keep everything else" without being shown the first version), and a stray second
logo inside a product mock-up weighed the same as a false number - so neither picture shipped.
"""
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
    check = cd._CHECK.format(texts="- a", company="Our Co", website="ourco.example", palette="#fff")
    assert "ANY\n   sentence that is not one of the intended strings" in check
    assert "speaks for Our Co in words nobody approved" in check
    # Still one valid field: the rule sits inside bad_extra_text, ahead of the next key.
    assert check.count('"bad_extra_text"') == 1
    assert check.index("nobody approved") < check.index('"logo_ok"')


def test_the_reader_is_asked_for_the_finish_as_a_named_choice():
    check = cd._CHECK.format(texts="- a", company="Our Co", website="ourco.example", palette="#fff")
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
    assert "Return the same graphic" in fix_prompt and "never\nnew words" in fix_prompt
    assert result["qa_pass"] is True and saved[0]["file_path"].endswith(f"{result['asset_id']}.png")


def test_a_correction_that_comes_back_worse_is_not_the_one_kept(monkeypatch, tmp_path):
    result, calls, _saved, _site, _logo = _designing(monkeypatch, tmp_path, [
        _verdict(True, flaws="a cramped margin"),
        _verdict(False, issues="headline missing or wrong: Plan less")])
    assert len(calls) == 2
    assert result["qa_pass"] is True and "a cramped margin" in result["qa_notes"]
    assert (tmp_path / "co" / f"{result['asset_id']}.png").read_bytes() == b"IMAGE1"


def test_a_clean_first_picture_costs_one_call(monkeypatch, tmp_path):
    result, calls, *_ = _designing(monkeypatch, tmp_path, [_verdict(True)])
    assert len(calls) == 1 and result["qa_pass"] is True


def test_a_picture_nobody_could_read_is_drawn_again_not_corrected(monkeypatch, tmp_path):
    unread = {"pass": None, "issues": "could not read the image back"}
    result, calls, _saved, site, logo = _designing(monkeypatch, tmp_path, [unread, _verdict(True)])
    assert calls[1][1] == [site, logo]
    assert "senior brand designer" in calls[1][0]
    assert result["qa_pass"] is True
