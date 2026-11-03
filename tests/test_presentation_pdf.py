"""Native presentation PDFs contain actual ordered tenant-owned slides; Morgan typesets them."""

import json
import uuid
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader

from app.services.content import presentation_pdf as mod


@pytest.fixture
def storage(tmp_path, monkeypatch):
    from app.services.analytics import research_deliverable_service as reports

    assets = tmp_path / "storage" / "assets"
    research = tmp_path / "storage" / "research"
    monkeypatch.setattr(mod, "ASSET_ROOT", assets)
    monkeypatch.setattr(reports, "_STORAGE_ROOT", research)
    return assets, research


def slide(storage, company, number, color="navy"):
    asset_id = str(uuid.uuid4())
    path = storage[0] / company / f"{asset_id}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    with Image.new("RGB", (320, 180), color) as image:
        image.save(path)
    return {"asset_id": asset_id, "platform": f"slide_{number:02d}",
            "prompt": f"Company-specific headline {number}"}


def export(storage, assets, **kwargs):
    return mod.export_presentation_pdf("company-a", assets, title="Marketing Plan",
                                       filename="marketing_plan.pdf", **kwargs)


def test_real_pdf_has_ten_pages_and_readable_manifest(storage):
    assets = [slide(storage, "company-a", n) for n in range(1, 11)]
    manifest = export(storage, list(reversed(assets)), expected_slides=10,
                      department_id="marketing")
    file = manifest["files"][0]
    path = Path(file["path"])
    assert path.name == "marketing_plan.pdf"
    assert path.parent.parent == storage[1] / "company-a"
    assert path.read_bytes().startswith(b"%PDF-")
    assert file["size_bytes"] == path.stat().st_size > 0
    assert len(PdfReader(path).pages) == manifest["slide_count"] == 10
    assert [s["number"] for s in manifest["slides"]] == list(range(1, 11))
    assert manifest["source"] == "local_generated_slide_images"
    assert json.loads((path.parent / "manifest.json").read_text()) == manifest
    from app.services.analytics.research_deliverable_service import ResearchDeliverableService
    readable = ResearchDeliverableService().read("company-a", manifest["report_id"])
    assert "## Slide 10" in readable["content"]
    assert "Company-specific headline 10" in readable["content"]


def test_pdf_orders_actual_image_content_by_slide_number(storage):
    first = slide(storage, "company-a", 1, "red")
    second = slide(storage, "company-a", 2, "lime")
    manifest = export(storage, [second, first], expected_slides=2)
    pages = PdfReader(manifest["files"][0]["path"]).pages
    red = pages[0].images[0].image.getpixel((100, 100))
    green = pages[1].images[0].image.getpixel((100, 100))
    assert red[0] > 240 and red[1] < 15
    assert green[1] > 240 and green[0] < 15


@pytest.mark.parametrize("count", [0, 1, 9])
def test_unavailable_or_incomplete_deck_never_publishes_pdf(storage, count):
    assets = [slide(storage, "company-a", n) for n in range(1, count + 1)]
    with pytest.raises(ValueError):
        export(storage, assets, expected_slides=10)
    assert not storage[1].exists()


def test_missing_asset_fails_before_publishing(storage):
    asset = slide(storage, "company-a", 1)
    (storage[0] / "company-a" / f"{asset['asset_id']}.png").unlink()
    with pytest.raises(ValueError, match="unavailable"):
        export(storage, [asset])
    assert not storage[1].exists()


def test_cross_company_asset_path_and_url_are_never_used(storage):
    foreign = slide(storage, "company-b", 1)
    foreign["file_path"] = str(storage[0] / "company-b" / f"{foreign['asset_id']}.png")
    foreign["url"] = f"/api/v1/assets/{foreign['asset_id']}/file"
    with pytest.raises(ValueError, match="company's folder"):
        export(storage, [foreign])
    assert not storage[1].exists()


@pytest.mark.parametrize("filename", ["../leak.pdf", "other\\leak.pdf", "C:leak.pdf",
                                       "marketing.pdf.exe", "CON.pdf", "..pdf"])
def test_unsafe_pdf_filename_rejected(storage, filename):
    asset = slide(storage, "company-a", 1)
    with pytest.raises(ValueError, match="safe basename"):
        mod.export_presentation_pdf("company-a", [asset], title="Deck", filename=filename)
    assert not storage[1].exists()


@pytest.mark.parametrize("company", ["../company-b", "C:\\company-b", "", "/other"])
def test_company_traversal_is_rejected(storage, company):
    with pytest.raises(ValueError, match="company ID"):
        mod.export_presentation_pdf(company, [], title="Deck")
    assert not storage[1].exists()


@pytest.mark.parametrize("field,value", [("asset_id", "../foreign"),
                                         ("platform", "slide_00"),
                                         ("platform", "not_a_slide")])
def test_invalid_asset_identity_or_platform_rejected(storage, field, value):
    asset = slide(storage, "company-a", 1)
    asset[field] = value
    with pytest.raises(ValueError):
        export(storage, [asset])
    assert not storage[1].exists()


def test_duplicate_or_gapped_slide_numbers_rejected(storage):
    first = slide(storage, "company-a", 1)
    with pytest.raises(ValueError, match="unique"):
        export(storage, [first, first])
    third = slide(storage, "company-a", 3)
    with pytest.raises(ValueError, match="consecutively"):
        export(storage, [first, third])
    assert not storage[1].exists()


def test_corrupt_png_never_publishes(storage):
    asset = slide(storage, "company-a", 1)
    path = storage[0] / "company-a" / f"{asset['asset_id']}.png"
    path.write_bytes(b"not a PNG")
    with pytest.raises(Exception):
        export(storage, [asset])
    assert not storage[1].exists()


def symlink(link, target, *, directory=False):
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError as exc:
        pytest.skip(f"Host does not permit symlinks: {exc}")


def test_slide_symlink_cannot_escape_company(storage):
    foreign = slide(storage, "company-b", 1)
    company_root = storage[0] / "company-a"
    company_root.mkdir()
    symlink(company_root / f"{foreign['asset_id']}.png",
            storage[0] / "company-b" / f"{foreign['asset_id']}.png")
    with pytest.raises(ValueError, match="company's folder"):
        export(storage, [foreign])
    assert not storage[1].exists()


def test_company_output_symlink_cannot_escape_tenant(storage):
    asset = slide(storage, "company-a", 1)
    target = storage[1] / "company-b"
    target.mkdir(parents=True)
    symlink(storage[1] / "company-a", target, directory=True)
    with pytest.raises(ValueError, match="output must stay"):
        export(storage, [asset])
    assert list(target.iterdir()) == []


def test_company_asset_directory_symlink_cannot_read_sibling_tenant(storage):
    foreign = slide(storage, "company-b", 1)
    symlink(storage[0] / "company-a", storage[0] / "company-b", directory=True)
    with pytest.raises(ValueError, match="assets must stay"):
        export(storage, [foreign])
    assert not storage[1].exists()




def test_editable_pptx_is_published_in_the_same_report(storage):
    assets = [slide(storage, "company-a", n) for n in range(1, 3)]
    manifest = export(storage, assets, expected_slides=2, pptx=b"PK fake deck",
                      source="layout_rendered_slides")
    names = [f["name"] for f in manifest["files"]]
    assert names == ["marketing_plan.pdf", "marketing_plan-slide-captions.md",
                     "marketing_plan.pptx"]
    pptx = Path(manifest["files"][2]["path"])
    assert pptx.read_bytes() == b"PK fake deck" and manifest["files"][2]["format"] == "pptx"
    assert pptx.parent == Path(manifest["files"][0]["path"]).parent
    assert manifest["source"] == "layout_rendered_slides"
    captions = Path(manifest["files"][1]["path"]).read_text(encoding="utf-8")
    assert "editable text" in captions and "image-generation" not in captions


@pytest.mark.parametrize("name", ["../leak.pptx", "CON.pptx", "deck.pptx.exe"])
def test_unsafe_pptx_filename_rejected(storage, name):
    with pytest.raises(ValueError, match="PPTX filename"):
        export(storage, [slide(storage, "company-a", 1)], pptx=b"x", pptx_filename=name)
    assert not storage[1].exists()


# ── Morgan ────────────────────────────────────────────────────────────────────

_JUDGE = "Each numbered line below will be printed on a slide"


def _site(names=(), *, logo=False):
    """What deck_pictures would read off a site: pictures called `names`, maybe a logo."""
    from app.services.content.deck_pictures import Picture

    def pic(pid, name, colour):
        return Picture(pid, name, "page image", 400, 400, Image.new("RGBA", (400, 400), colour))

    return {"logo": pic("logo", "logo", "#5b3cf5") if logo else None,
            "pictures": [pic(f"p{i}", name, "#fe6a3d") for i, name in enumerate(names, start=1)]}


def _morgan(storage, monkeypatch, plans, *, connected=False, judge=None, site=None,
            records=None, asks_language="", rewrites=None):
    """Morgan with a scripted planner and the real renderer, PNG store, PDF and PPTX.

    `judge(numbered_lines) -> verdict` answers the grounding pass; by default it returns
    no verdicts, which keeps every line. `site` is what the company's website yields in
    pictures; by default nothing, and no test reads a real site. `records` is what the
    team's records hold; by default they cannot be read, and no test reads a real database."""
    from app.agents.marketing.content_base import ContentBaseAgent
    from app.agents.marketing.presentation_specialist import PresentationSpecialist
    from app.services.content import asset_generation_service as generation
    from app.services.content import brand_canvas, slide_deck

    agent = object.__new__(PresentationSpecialist)
    agent.company_id = "company-a"
    agent.node = {"department_id": "marketing", "role": "presentation_specialist"}
    agent._artifacts = []
    agent._external_presentations = []
    prompts, saved = [], []

    agent.evidence_seen = []
    agent.judged = []

    def planner(instruction, **kwargs):
        if instruction.startswith(_JUDGE):
            agent.judged.append((instruction, kwargs.get("evidence") or ""))
            return (judge or (lambda _: {"lines": []}))(instruction.split("LINES:\n", 1)[1])
        prompts.append(instruction)
        agent.evidence_seen.append(kwargs.get("evidence") or "")
        return plans[min(len(prompts), len(plans)) - 1]

    monkeypatch.setattr(ContentBaseAgent, "run", lambda *args: {"output": "Grounded outline"})
    monkeypatch.setattr(agent, "_llm_json_ctx", planner)
    monkeypatch.setattr(agent, "_extra_llm_context", lambda *_: "")
    monkeypatch.setattr(agent, "provider_connected", lambda _: connected)
    monkeypatch.setattr(generation, "_STORAGE_ROOT", storage[0])
    monkeypatch.setattr(brand_canvas, "font_file", lambda *args, **kwargs: None)
    monkeypatch.setattr(slide_deck, "theme_for", lambda _: slide_deck.make_theme([], "Inter"))
    from app.services.content import deck_pictures
    monkeypatch.setattr(deck_pictures, "site_pictures", lambda _: site or _site())
    from app.services.company import team_activity as activity

    def read_records(company_id, days=7):
        if records is None:
            raise RuntimeError("no records in this test")
        return records

    monkeypatch.setattr(activity, "team_activity", read_records)
    # two small questions outside the plan: which language, and which lines drifted from it
    agent.language_asked, agent.language_pass = [], []

    def small(instruction, *a, **k):
        if instruction.startswith("These numbered lines are the text of a slide deck"):
            agent.language_pass.append(instruction)
            return {"rewrites": rewrites(instruction) if callable(rewrites) else (rewrites or [])}
        agent.language_asked.append(instruction)
        return {"names_a_language_for_the_deck": bool(asks_language), "language": asks_language,
                "profile_language": "English"}

    monkeypatch.setattr(agent, "llm_json", small)
    monkeypatch.setattr(generation.AssetGenerationService, "__init__", lambda self: None)
    monkeypatch.setattr(generation.AssetGenerationService, "_save_to_db",
                        lambda self, **kw: saved.append(kw))
    monkeypatch.setattr(generation.AssetGenerationService, "generate_image",
                        lambda *a, **k: pytest.fail("slides are typeset, not drawn"))
    return agent, prompts, saved


def _plan(n, layout="bullets"):
    slides = [{"layout": "title", "headline": "Agentra marketing plan",
               "subtitle": "Who buys first and how we reach them"}]
    slides += [{"layout": layout, "headline": f"Point {k}",
                "points": [f"Alex routes request {k} to the right team",
                           "The founder approves before anything goes out"]}
               for k in range(2, n)]
    slides.append({"layout": "closing", "headline": "This week",
                   "points": ["Approve the first posts"]})
    return {"title": "Agentra Marketing Plan", "slides": slides[:n]}


def test_morgan_delivers_typeset_slides_pdf_and_editable_pptx(storage, monkeypatch):
    from pptx import Presentation

    agent, prompts, saved = _morgan(storage, monkeypatch, [_plan(10)])
    result = agent.run("Create Marketing Plan: 10 slides, local PDF named marketing_plan.pdf.")
    assert len(prompts) == 1                            # nothing to correct
    assert result["pdf_export"]["success"] is True
    assert result["pdf_export"]["slide_count"] == 10
    assert result["pdf_export"]["source"] == "layout_rendered_slides"
    pdf, captions, pptx = (Path(f["path"]) for f in result["files"])
    assert len(PdfReader(pdf).pages) == 10
    deck = Presentation(str(pptx))
    assert len(deck.slides) == 10
    words = " ".join(sh.text_frame.text for sh in deck.slides[1].shapes if sh.has_text_frame)
    assert "Alex routes request 2 to the right team" in words      # real, editable text
    assert "Alex routes request 2" in captions.read_text(encoding="utf-8")
    pngs = list((storage[0] / "company-a").glob("*.png"))
    assert len(pngs) == 10
    with Image.open(pngs[0]) as first:
        assert first.size == (1920, 1080)
    assert [a["platform"] for a in result["assets"]] == [f"slide_{n:02d}" for n in range(1, 11)]
    assert {a["layout"] for a in result["assets"]} == {"title", "bullets", "closing"}
    assert [kw["platform"] for kw in saved] == [f"slide_{n:02d}" for n in range(1, 11)]
    assert "marketing_plan.pptx" in result["output"] and "editable PowerPoint" in result["output"]
    assert "Google Slides" not in result["output"]
    from app.agents.ceo.delegation_result import _harvest_artifacts
    assert [h["name"] for h in _harvest_artifacts(result)] == [
        "marketing_plan.pdf", "marketing_plan-slide-captions.md", "marketing_plan.pptx"]


def test_planner_offers_every_layout_and_the_fact_rules(storage, monkeypatch):
    from app.services.content.slide_deck import LAYOUTS, PICTURE_LAYOUTS

    agent, prompts, _ = _morgan(storage, monkeypatch, [_plan(4)])
    agent.run("4 slides on our launch")
    assert "Include exactly 4 slides" in prompts[0]
    assert all(f"- {name}:" in prompts[0] for name in LAYOUTS if name not in PICTURE_LAYOUTS)
    assert "never for variety" in prompts[0]
    assert "Do not invent pricing tiers or metrics" in prompts[0]
    assert "#1A1F36" not in prompts[0] and "visual_prompt" not in prompts[0]


@pytest.mark.parametrize("first", ["short", "broken_layouts"])
def test_a_plan_that_cannot_be_drawn_is_sent_back_with_its_problems(storage, monkeypatch, first):
    bad = _plan(6) if first == "short" else {"title": "Plan", "slides": [
        {**s, "layout": "stats", "stats": []} if s["layout"] == "bullets" else s
        for s in _plan(10)["slides"]]}
    agent, prompts, _ = _morgan(storage, monkeypatch, [bad, _plan(10)])
    result = agent.run("10 slides marketing plan")
    assert len(prompts) == 2
    expected = ("it needs exactly 10" if first == "short"
                else "a stats slide needs at least 2 numbers")
    assert expected in prompts[1]
    assert "change the slide's layout instead of making the content up" in prompts[1]
    assert result["pdf_export"]["slide_count"] == 10


def test_unfixed_slide_is_drawn_from_its_own_words_never_an_empty_card(storage, monkeypatch):
    plan = {"title": "Plan", "slides": [
        {"layout": "title", "headline": "Launch"},
        {"layout": "stats", "headline": "Where we are",
         "stats": [{"value": "31", "label": "companies found"}]},
        {"layout": "timeline", "headline": "Next", "steps": ["Approve posts"]},
        {"layout": "closing", "headline": "Ask", "points": ["Approve"]}]}
    agent, prompts, _ = _morgan(storage, monkeypatch, [plan, plan])
    agent.run("4 slides")
    layouts = [a["layout"] for a in agent._generated_assets]
    assert layouts == ["title", "bullets", "bullets", "closing"]
    assert "31 companies found" in agent._generated_assets[1]["prompt"]


def test_team_records_read_in_the_run_reach_the_slide_planner(storage, monkeypatch):
    """A deck about what the teams did is written from their records, not a web search."""
    from app.agents.marketing.content_base import ContentBaseAgent

    record = {"as_of": "Sunday 11 October 2026",
              "departments": {"Sales": {"emails_sent": [{"to": "Missive", "status": "sent"}]}}}
    agent, prompts, _ = _morgan(storage, monkeypatch, [_plan(4)], records=record)
    assert "team_activity" in [t["function"]["name"] if "function" in t else t.get("name")
                               for t in agent._extra_tools()]

    def loop(self, task, context=""):
        result, action = self._execute_extra("team_activity", {})
        assert result["record"] == record and action["type"] == "team_activity_fetched"
        return {"output": "Outline from the records"}

    monkeypatch.setattr(ContentBaseAgent, "run", loop)
    agent.run("4 slides: what Sales did this week")
    assert "THE COMPANY'S OWN RECORDS" in agent.evidence_seen[0]
    assert "Missive" in agent.evidence_seen[0]
    assert "Today is " in prompts[0]


def test_records_that_cannot_be_read_are_not_claimed_and_the_deck_is_still_made(storage, monkeypatch):
    agent, _, _ = _morgan(storage, monkeypatch, [_plan(4)])
    result = agent.run("4 slides on our positioning")
    assert "THE COMPANY'S OWN RECORDS" not in agent.evidence_seen[0]
    assert result["pdf_export"]["slide_count"] == 4


def test_the_records_are_read_for_the_planner_even_when_the_loop_never_opened_them(storage, monkeypatch):
    """Asked what happened this week, the loop recalled memory and never looked."""
    record = {"departments": {"Sales": {"email_counts": {"emails_sent": 7}, "to": "PeopleHum"}}}
    agent, _, _ = _morgan(storage, monkeypatch, [_plan(4)], records=record)
    agent.run("4 slides: is hafte kya hua")
    assert "THE COMPANY'S OWN RECORDS" in agent.evidence_seen[0]
    assert "PeopleHum" in agent.evidence_seen[0]
    assert "PeopleHum" in agent.judged[0][1]


def test_the_reply_is_the_deck_that_was_built_and_the_build_is_recorded_as_work(storage, monkeypatch):
    from app.agents.marketing.content_base import ContentBaseAgent

    agent, prompts, _ = _morgan(storage, monkeypatch, [_plan(4)], site=_site([], logo=True))
    monkeypatch.setattr(ContentBaseAgent, "run", lambda *args: {
        "output": "I need the team's names and this week's activity before I can make the deck.",
        "tools_used": ["recall - Search company memory"], "changed_something": False})
    result = agent.run("4 slides on our launch")
    assert "I need the team's names" not in result["output"]
    assert result["output"].startswith(
        "Built **Agentra Marketing Plan**: 4 slides, set in the company's own colours and "
        "typeface, with its logo.\n1. Agentra marketing plan\n2. Point 2")
    assert "[Open presentation.pdf]" in result["output"]
    # the same reply is carried by a plan's thread, where no preview sits under it
    assert "scroll down" not in result["output"]
    assert result["tools_used"][0] == "recall - Search company memory"
    assert result["tools_used"][1].startswith("build_slide_deck - laid out 4 slides")
    assert result["changed_something"] is True
    # the loop's words still reach the planner, as the unverified outline they are
    assert "I need the team's names" in prompts[0]
    assert "is not a request for a deck in it" in prompts[0]


def test_when_no_deck_is_built_the_loops_own_reply_stands(storage, monkeypatch):
    plan = {"title": "Incomplete", "slides": [{"num": 1, "headline": "Empty title only"}]}
    agent, _, _ = _morgan(storage, monkeypatch, [plan])
    result = agent.run("1 slide")
    assert result["output"].startswith("Grounded outline")
    assert not any("build_slide_deck" in t for t in result.get("tools_used") or [])
    assert not result.get("changed_something")


def test_lines_nothing_on_record_supports_are_left_off_and_named(storage, monkeypatch):
    plan = {"title": "Review", "slides": [
        {"layout": "title", "headline": "Weekly review", "subtitle": "For SMBs everywhere"},
        {"layout": "bullets", "headline": "Sales this week",
         "points": ["Emailed PeopleHum and Missive", "Researched 45 prospects, 12 qualified",
                    "Ask: approve the pending posts"]},
        {"layout": "stats", "headline": "Counts",
         "stats": [{"value": "7", "label": "emails sent"}, {"value": "8", "label": "deals at risk"}]},
        {"layout": "closing", "headline": "Next", "points": ["Approve the posts"]}]}

    def judge(numbered):
        verdicts = []
        for line in numbered.splitlines():
            if not line[:1].isdigit():                 # the slide's headline, for context
                continue
            n, text = line.split(". ", 1)
            invented = any(w in text for w in ("SMBs", "45 prospects", "deals at risk"))
            verdicts.append({"n": int(n), "from": "nowhere" if invented else "records"})
        return {"lines": verdicts}

    agent, _, _ = _morgan(storage, monkeypatch, [plan], judge=judge)
    result = agent.run("4 slides on this week")
    captions = " ".join(a["prompt"] for a in result["assets"])
    for invented in ("SMBs", "45 prospects", "deals at risk"):
        assert invented not in captions
    assert "Emailed PeopleHum and Missive" in captions and "7 emails sent" in captions
    assert [a["layout"] for a in result["assets"]] == ["title", "bullets", "bullets", "closing"]
    assert result["left_off_slides"] == ["For SMBs everywhere",
                                         "Researched 45 prospects, 12 qualified", "8 deals at risk"]
    assert "nothing on record supports them" in result["output"]
    assert result["pdf_export"]["slide_count"] == 4


def test_the_judge_reads_the_same_records_the_planner_wrote_from(storage, monkeypatch):
    from app.agents.marketing.content_base import ContentBaseAgent

    agent, _, _ = _morgan(storage, monkeypatch, [_plan(4)],
                          records={"departments": {"Sales": {"to": "Missive"}}})

    def loop(self, task, context=""):
        self._execute_extra("team_activity", {})
        return {"output": "Outline"}

    monkeypatch.setattr(ContentBaseAgent, "run", loop)
    result = agent.run("4 slides: what Sales did")
    instruction, evidence = agent.judged[0]
    assert evidence == agent.evidence_seen[0] and "Missive" in evidence
    assert "records|task|proposal|label|nowhere" in instruction
    assert 'ON THE SLIDE "Point 2":\n2. Alex routes request 2 to the right team' in instruction
    assert len(agent.judged) == 2                     # an empty answer is asked again
    assert not result.get("left_off_slides")          # still none: every line kept


def _picture_plan(picture_id="p1"):
    return {"title": "Review", "slides": [
        {"layout": "title", "headline": "Weekly review", "subtitle": "What the teams did"},
        {"layout": "picture", "headline": "Alex takes the instruction", "picture": picture_id,
         "points": ["Alex routes each request", "The founder approves"]},
        {"layout": "gallery", "headline": "The Sales team", "items": [
            {"picture": "p2", "name": "Dana", "detail": "Sales director"},
            {"picture": "p3", "name": "Casey", "detail": "Writes the first email"}]},
        {"layout": "chart", "headline": "Outreach", "bars": [
            {"label": "Emails sent", "value": "7"}, {"label": "Bounced", "value": "1"}]},
        {"layout": "closing", "headline": "Next", "points": ["Approve the posts"]}]}


def test_the_companys_own_pictures_and_logo_are_placed_in_the_deck(storage, monkeypatch):
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    site = _site(["alex", "sales dana", "sales casey"], logo=True)
    agent, prompts, _ = _morgan(storage, monkeypatch, [_picture_plan()], site=site)
    result = agent.run("5 slides: weekly review")
    assert 'p1: "alex"' in prompts[0] and 'p3: "sales casey"' in prompts[0]
    assert "- picture:" in prompts[0] and "- gallery:" in prompts[0]
    assert [a["layout"] for a in result["assets"]] == ["title", "picture", "gallery", "chart",
                                                       "closing"]
    deck = Presentation(result["files"][2]["path"])
    placed = [sum(sh.shape_type == MSO_SHAPE_TYPE.PICTURE for sh in sl.shapes)
              for sl in deck.slides]
    # the mark on the title and in each footer; one picture; two faces; none on the close
    assert placed == [1, 2, 3, 1, 0]
    assert "Dana: Sales director" in result["assets"][2]["prompt"]
    assert "Emails sent: 7" in result["assets"][3]["prompt"]


def test_a_site_without_pictures_gets_a_typeset_deck_and_no_picture_layouts(storage, monkeypatch):
    agent, prompts, _ = _morgan(storage, monkeypatch, [_plan(4)])
    result = agent.run("4 slides on our launch")
    assert "- picture:" not in prompts[0] and "- gallery:" not in prompts[0]
    assert "PICTURES" not in prompts[0] and '"picture"' not in prompts[0]
    assert "- chart:" in prompts[0]                       # a chart needs no picture
    assert result["pdf_export"]["slide_count"] == 4


def test_a_picture_nobody_has_is_sent_back_then_set_as_points(storage, monkeypatch):
    site = _site(["alex", "sales dana", "sales casey"])
    bad = _picture_plan("p9")
    agent, prompts, _ = _morgan(storage, monkeypatch, [bad, bad], site=site)
    result = agent.run("5 slides: weekly review")
    assert "picture 'p9' is not one of the listed picture ids" in prompts[1]
    assert [a["layout"] for a in result["assets"]][1] == "bullets"
    assert "Alex routes each request" in result["assets"][1]["prompt"]


def test_a_picture_the_planner_said_belongs_is_placed_or_the_plan_goes_back(storage, monkeypatch):
    site = _site(["alex", "sales dana", "sales casey"])
    said = {"pictures": [{"id": "p1", "shows": "Alex, the chief of staff", "use": "picture"},
                         {"id": "p2", "shows": "Dana", "use": "none"},
                         {"id": "p8", "shows": "not a listed picture", "use": "picture"}]}
    forgot = {**_plan(5), **said}                      # says p1 belongs, places nothing
    agent, prompts, _ = _morgan(storage, monkeypatch, [forgot, {**_picture_plan(), **said}],
                                site=site)
    result = agent.run("5 slides: weekly review")
    assert "You said picture p1 (Alex, the chief of staff) belongs in this deck" in prompts[1]
    assert "picture p2" not in prompts[1] and "picture p8" not in prompts[1]
    assert "Decide the pictures first" in prompts[0]
    assert [a["layout"] for a in result["assets"]][1] == "picture"


def test_a_plan_cut_off_before_its_slides_is_asked_for_again(storage, monkeypatch):
    agent, prompts, _ = _morgan(storage, monkeypatch, [{}, _plan(4)])
    result = agent.run("4 slides on our launch")
    assert len(prompts) == 2 and prompts[0] == prompts[1]
    assert result["pdf_export"]["slide_count"] == 4


def test_the_org_chart_is_evidence_so_people_are_captioned_by_their_real_roles(storage, monkeypatch):
    from types import SimpleNamespace

    agent, _, _ = _morgan(storage, monkeypatch, [_plan(4)])
    agent._agents = SimpleNamespace(
        get_company=lambda _: {},
        get_department=lambda dept_id: {"name": "Sales"},
        get_all_by_company=lambda _: [
            {"department_id": "d1", "name": "Dana", "role": "sales_director",
             "field": "Revenue strategy"},
            {"department_id": "d1", "name": "Temp", "role": "helper", "is_temporary": True}])
    agent.run("4 slides: who is on the team")
    assert ("Sales: Dana - sales director - Revenue strategy") in agent.evidence_seen[0]
    assert "Temp" not in agent.evidence_seen[0]
    assert agent.judged[0][1] == agent.evidence_seen[0]        # the judge reads it too


def test_gallery_captions_and_chart_bars_are_judged_like_any_other_line(storage, monkeypatch):
    site = _site(["alex", "sales dana", "sales casey"])

    def judge(numbered):
        return {"lines": [{"n": int(line.split(". ", 1)[0]),
                           "from": "nowhere" if "Bounced" in line or "Casey" in line else "records"}
                          for line in numbered.splitlines() if line[:1].isdigit()]}

    agent, _, _ = _morgan(storage, monkeypatch, [_picture_plan()], site=site, judge=judge)
    result = agent.run("5 slides: weekly review")
    assert result["left_off_slides"] == ["Casey: Writes the first email", "Bounced: 1"]
    # one face is not a gallery and one bar is not a chart: both fall back to their words
    assert [a["layout"] for a in result["assets"]][2:4] == ["bullets", "bullets"]
    assert "Casey" not in result["assets"][2]["prompt"]


def test_headlines_alone_are_not_published_as_a_deck(storage, monkeypatch):
    plan = {"title": "Incomplete", "slides": [{"num": 1, "headline": "Empty title only"}]}
    agent, _, _ = _morgan(storage, monkeypatch, [plan])
    result = agent.run("1 slide")
    assert result["pdf_export"]["success"] is False
    assert not result.get("assets") and not result.get("files")
    assert not storage[1].exists()


def test_agent_missing_slides_has_no_pdf_success(storage):
    from app.agents.marketing.presentation_specialist import PresentationSpecialist

    agent = object.__new__(PresentationSpecialist)
    agent.company_id = "company-a"
    agent.node = {"department_id": "marketing", "role": "presentation_specialist"}
    agent._artifacts = []
    agent._generated_assets = [slide(storage, "company-a", 1)]
    agent._deck_title = "Marketing Plan"
    result = {"output": "One slide produced."}
    agent._export_local_pdf("10 slides named marketing_plan.pdf", result)
    assert result["pdf_export"]["success"] is False
    assert "10 slides" in result["pdf_export"]["error"]
    assert not result.get("files") and not result.get("artifacts")
    assert not storage[1].exists()


def test_a_picture_made_in_a_deck_run_never_takes_a_slide_number(monkeypatch):
    from app.agents.marketing.content_base import ContentBaseAgent
    from app.agents.marketing.presentation_specialist import PresentationSpecialist

    agent = object.__new__(PresentationSpecialist)
    seen = []
    monkeypatch.setattr(ContentBaseAgent, "_generate_image",
                        lambda self, args: (seen.append(args["platform"]) or ({}, {})))
    agent._generate_image({"concept": "Team photo", "platform": "slide_03"})
    agent._generate_image({"concept": "Diagram"})
    agent._generate_image({"concept": "Banner", "platform": "linkedin"})
    assert seen == ["deck_visual", "deck_visual", "linkedin"]


def test_deck_planning_uses_supplied_evidence_and_neutral_profile_without_brand_directives(monkeypatch):
    """Checks input boundaries, not the factual correctness of a model's response."""
    from types import SimpleNamespace
    from app.agents.marketing.presentation_specialist import PresentationSpecialist

    agent = object.__new__(PresentationSpecialist)
    agent.company_id = "company-a"
    agent.node = {"department_id": "marketing", "role": "presentation_specialist"}
    agent._task = "Create 1 slide using the supplied research. Do not invent prices."
    agent._presentation_context = (
        "SOURCE https://competitor.example/product: the competitor supports execution "
        "and multiple departments. Rollout next month is a proposal, not approved."
    )
    agent._agents = SimpleNamespace(get_company=lambda _: {
        "name": "Agentra", "website": "https://agentra.live",
        "description": "AI Organization OS for Marketing, Sales and Reporting.",
        "knowledge": "The site currently states free early access.",
    })
    misleading = "We ARE uniquely capable; all competitors lack execution; Growth costs $79."
    monkeypatch.setattr(agent, "_brand_profile_block", lambda: misleading)
    monkeypatch.setattr(agent, "_product_understanding_block",
                        lambda: pytest.fail("Writer product imperatives must not enter deck planning"))
    monkeypatch.setattr(agent, "_company_profile_line",
                        lambda: pytest.fail("Neutral profile is passed explicitly"))
    captured = []

    def model(instruction, evidence="", **kwargs):
        captured.append((instruction, evidence))
        return {"title": "Sourced comparison", "slides": [{
            "layout": "bullets", "headline": "Verified competitor scope",
            "points": ["Execution and multiple departments are supported, according to the source.",
                       "Proposed rollout timing awaits approval."],
        }]}

    monkeypatch.setattr(agent, "llm_json", model)
    from app.services.content import deck_pictures
    monkeypatch.setattr(deck_pictures, "site_pictures", lambda _: _site())
    from app.services.company import team_activity as activity
    monkeypatch.setattr(activity, "team_activity",
                        lambda company_id, days=7: {"as_of": "today", "missions": []})
    neutral = agent._extra_llm_context("slide comparison")
    assert "name: Agentra" in neutral and "free early access" in neutral
    assert misleading not in neutral
    title, slides = agent._plan_deck(agent._task, "Earlier generated draft with unsupported claims.")
    assert title == "Sourced comparison" and len(slides) == 1
    instruction, evidence = next(c for c in captured if "Plan a professional slide deck" in c[0])
    assert misleading not in instruction + evidence
    assert evidence.startswith(agent._presentation_context)
    assert evidence.index("THE COMPANY'S OWN RECORDS") < evidence.index("STORED WORKSPACE PROFILE")
    assert "supplied source evidence take precedence" in instruction
    assert "provided source evidence and retain their source URLs" in instruction
    assert "Do not infer that a competitor lacks departments" in instruction
    assert "Prices, plan names, integration counts, sign-ups" in instruction
    assert "as Proposed" in instruction
    assert "EARLIER GENERATED OUTLINE (unverified layout suggestion" in instruction


def test_alex_hands_a_built_deck_over_instead_of_retyping_it(storage, monkeypatch):
    """Under "show the deliverable verbatim" a finished deck came back as a retyped outline,
    as "will be ready", and as two bare file paths. A built deck gets a hand-off."""
    from app.agents.ceo.delegation_result import (
        _delegation_user_instruction, _harvest_artifacts, _harvest_assets)

    agent, _, _ = _morgan(storage, monkeypatch, [_plan(4)])
    result = agent.run("4 slides on our launch")
    said = _delegation_user_instruction(
        result=result, connect_suggestions=[], artifacts=_harvest_artifacts(result),
        generated_assets=_harvest_assets(result), specialist_name="Morgan",
        dept_name="Marketing")
    assert said.startswith("DECK HANDOFF. Morgan BUILT the deck - 4 slides")
    assert "the PDF and the editable PowerPoint file as file chips" in said
    assert "past tense" in said and "do NOT paste file paths or links" in said
    assert "VERBATIM" not in said

    # a Google Slides link alone, or a run that built nothing, is not a built deck
    link_only = [{"report_type": "presentation", "format": "slides", "external": True,
                  "url": "https://docs.google.com/presentation/d/x"}]
    for artifacts, assets in ((link_only, []), ([], [])):
        other = _delegation_user_instruction(
            result={"output": "Outline", "changed_something": True}, connect_suggestions=[],
            artifacts=artifacts, generated_assets=assets, specialist_name="Morgan",
            dept_name="Marketing")
        assert "DECK HANDOFF" not in other


def test_a_deck_in_the_language_the_request_was_typed_in_is_sent_back(storage, monkeypatch):
    hinglish = {**_plan(4), "language": {"company_material": "English", "deck": "Hinglish"}}
    english = {**_plan(4), "language": {"company_material": "English", "deck": "English"}}
    agent, prompts, _ = _morgan(storage, monkeypatch, [hinglish, english])
    result = agent.run("Agentra ka ek 4-slide deck bana do")
    assert len(agent.language_asked) == 1 and "Agentra ka ek 4-slide deck" in agent.language_asked[0]
    assert ("Write every slide in English: it is the language the company's own profile is "
            "written in, and the task names no other.") in prompts[0]
    assert len(prompts) == 2
    assert ("The slides are written in hinglish, but the company's own material is in english "
            "and the task names no other language: rewrite every slide in english.") in prompts[1]
    assert result["pdf_export"]["slide_count"] == 4


def test_a_language_the_task_names_is_supplied_to_the_planner_and_held_to(storage, monkeypatch):
    in_english = {**_plan(4), "language": {"company_material": "English", "deck": "English"}}
    in_hindi = {**_plan(4), "language": {"company_material": "English", "deck": "Hindi (Devanagari)"}}
    agent, prompts, _ = _morgan(storage, monkeypatch, [in_english, in_hindi], asks_language="Hindi")
    agent.run("Hindi mein 4-slide deck banao")
    assert "Write every slide in Hindi: the task asks for it." in prompts[0]
    assert "but the task asks for hindi: rewrite every slide in hindi." in prompts[1]


def test_language_issue_compares_only_what_it_was_told():
    from app.agents.marketing.presentation_specialist import PresentationSpecialist as Morgan

    same = {"language": {"company_material": "English", "deck": "english"}}
    assert Morgan._language_issue(same) == "" and Morgan._language_issue(same, "English") == ""
    assert Morgan._language_issue({"language": "English"}) == ""      # nothing to compare
    assert Morgan._language_issue({}) == "" and Morgan._language_issue({}, "Hindi", True) == ""
    # with no answer to the language question, the plan's own account of the company is used
    drifted = {"language": {"company_material": "English", "deck": "Hindi"}}
    assert "rewrite every slide in english" in Morgan._language_issue(drifted)


def test_a_correction_that_fixes_the_language_wins_even_if_it_trips_something_small(storage, monkeypatch):
    """Counted one-for-one, an English plan one point short lost to the Hindi plan it replaced."""
    hindi = {**_plan(4), "language": {"company_material": "English", "deck": "Hindi"}}
    english = {**_plan(4), "language": {"company_material": "English", "deck": "English"}}
    english["slides"] = [dict(s) for s in english["slides"]]
    english["slides"][1]["points"] = ["Only one point here"]          # a small new problem
    english["slides"][2]["points"] = ["And only one here"]            # ...and another
    agent, prompts, _ = _morgan(storage, monkeypatch, [hindi, english])
    result = agent.run("Agentra ka ek 4-slide deck bana do")
    assert len(prompts) == 2
    assert "Only one point here" in " ".join(a["prompt"] for a in result["assets"])


def test_lines_that_drift_from_the_decks_language_are_put_back_by_code(storage, monkeypatch):
    """The planner, told to write in English, kept two headlines lifted from a Hinglish ask."""
    plan = _plan(4)
    plan["slides"] = [dict(s) for s in plan["slides"]]
    plan["slides"][1]["headline"] = "Agentra kya hai?"
    plan["slides"][2]["headline"] = "Is hafte ka kaam"

    def rewrites(instruction):
        lines = [l for l in instruction.split("LINES:\n", 1)[1].splitlines()]
        fixed = {"Agentra kya hai?": "What is Agentra?", "Is hafte ka kaam": "This week's work"}
        return [{"n": int(l.split(". ", 1)[0]), "text": fixed[l.split(". ", 1)[1]]}
                for l in lines if l.split(". ", 1)[1] in fixed] + [{"n": 999, "text": "ignored"}]

    agent, _, _ = _morgan(storage, monkeypatch, [plan], rewrites=rewrites)
    result = agent.run("Agentra ka ek 4-slide deck bana do")
    assert "must be written in English" in agent.language_pass[0]
    said = result["output"]
    assert "2. What is Agentra?" in said and "3. This week's work" in said
    assert "kya hai" not in said and "hafte" not in said
    # the judge reads the corrected wording, under the corrected headline
    assert 'ON THE SLIDE "What is Agentra?"' in agent.judged[0][0]
    # values, names and lines already in the language are untouched
    assert "Alex routes request 2 to the right team" in result["assets"][1]["prompt"]
