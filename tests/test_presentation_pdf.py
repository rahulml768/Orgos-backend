"""Native presentation PDFs contain actual ordered tenant-owned slide images."""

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


def test_agent_postrun_pdf_is_harvested_without_claiming_google_export(storage, monkeypatch):
    from app.agents.marketing.content_base import ContentBaseAgent
    from app.agents.marketing.presentation_specialist import PresentationSpecialist
    from app.agents.ceo.delegation_result import _harvest_artifacts

    assets = [slide(storage, "company-a", n) for n in range(1, 11)]
    agent = object.__new__(PresentationSpecialist)
    agent.company_id = "company-a"
    agent.node = {"department_id": "marketing", "role": "presentation_specialist"}
    agent._artifacts = []
    monkeypatch.setattr(ContentBaseAgent, "run", lambda *args: {"output": "Actual slide copy"})
    monkeypatch.setattr(agent, "_ensure_slide_visuals",
                        lambda *args: setattr(agent, "_generated_assets", assets))
    result = agent.run("Marketing Plan: 10 slides. Local PDF named marketing_plan.pdf.")
    assert result["pdf_export"]["success"] is True
    assert result["pdf_export"]["slide_count"] == 10
    harvested = _harvest_artifacts(result)
    assert harvested[0]["name"] == "marketing_plan.pdf"
    assert result["files"][0]["url"] == harvested[0]["url"]
    assert "local PDF with 10 generated slides" in result["output"]
    assert "Google Slides" not in result["output"]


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


@pytest.mark.parametrize("initial_plan_count", [6, 10])
def test_requested_ten_slides_does_not_stop_after_three(storage, monkeypatch, initial_plan_count):
    from app.agents.marketing.presentation_specialist import PresentationSpecialist
    from app.services.content.asset_generation_service import AssetGenerationService

    agent = object.__new__(PresentationSpecialist)
    agent.company_id = "company-a"
    agent.node = {"department_id": "marketing", "role": "presentation_specialist"}
    agent._generated_assets = [slide(storage, "company-a", n) for n in range(1, 4)]
    agent._external_presentations = []
    agent._deck_title = "Marketing Plan"
    prompts = []
    plan = {"title": "Zavorik Marketing Plan", "slides": [
        {"num": n, "headline": f"Headline {n}", "visual_prompt": f"Slide-specific visual {n}",
         "bullets": [f"Verified company detail {n}", f"Requested content theme {n}"]}
        for n in range(1, 11)]}

    def planner(instruction, **kwargs):
        prompts.append(instruction)
        if len(prompts) == 1:
            return {**plan, "slides": plan["slides"][:initial_plan_count]}
        return plan

    def generate(_, company_id, **kwargs):
        number = int(kwargs["platform"].split("_")[1])
        return {"success": True, "asset_id": slide(storage, company_id, number)["asset_id"]}

    monkeypatch.setattr(agent, "_llm_json_ctx", planner)
    monkeypatch.setattr(agent, "provider_connected", lambda _: False)
    monkeypatch.setattr(AssetGenerationService, "generate_image", generate)
    agent._ensure_slide_visuals("Create 10 slides", "Company-specific copy")
    assert agent._slide_asset_count() == 10
    assert "Include exactly 10 slides" in prompts[0]
    assert len(prompts) == (2 if initial_plan_count == 6 else 1)


@pytest.mark.parametrize("provider_raises", [False, True])
def test_failed_provider_uses_actual_local_copy_for_ten_pngs_and_pdf(
        storage, monkeypatch, provider_raises):
    from app.agents.marketing.content_base import ContentBaseAgent
    from app.agents.marketing.presentation_specialist import PresentationSpecialist
    from app.services.content import asset_generation_service as generation
    from app.services.content import brand_canvas

    agent = object.__new__(PresentationSpecialist)
    agent.company_id = "company-a"
    agent.node = {"department_id": "marketing", "role": "presentation_specialist"}
    agent._artifacts = []
    plan = {"title": "Zavorik Marketing Plan", "slides": [
        {"num": n, "headline": f"Zavorik positioning point {n}",
         "bullets": [f"Alex routes the requested work to department {n}.",
                     "The founder reviews the returned work before critical actions."],
         "visual_prompt": "Company typography and a factual workflow diagram"}
        for n in range(1, 11)]}
    provider_calls, composed = [], []
    original = generation.AssetGenerationService.compose_branded_image

    def failed_provider(*args, **kwargs):
        provider_calls.append(kwargs)
        if provider_raises:
            raise RuntimeError("image provider is unavailable")
        return {"success": False, "error": "image provider is unavailable"}

    def compose(service, company_id, **kwargs):
        composed.append(kwargs)
        return original(service, company_id, **kwargs)

    monkeypatch.setattr(ContentBaseAgent, "run", lambda *args: {"output": "Grounded slide plan"})
    monkeypatch.setattr(agent, "_llm_json_ctx", lambda *args, **kwargs: plan)
    monkeypatch.setattr(agent, "provider_connected", lambda _: False)
    monkeypatch.setattr(generation, "_STORAGE_ROOT", storage[0])
    # Use the real local renderer and PNG/PDF writers without network or DB writes.
    monkeypatch.setattr(brand_canvas, "font_file", lambda *args, **kwargs: None)
    monkeypatch.setattr(generation.AssetGenerationService, "_save_to_db", lambda *args, **kwargs: None)
    monkeypatch.setattr(generation.AssetGenerationService, "generate_image", failed_provider)
    monkeypatch.setattr(generation.AssetGenerationService, "compose_branded_image", compose)

    result = agent.run("Create Marketing Plan: 10 slides, local PDF named marketing_plan.pdf.")
    assert len(provider_calls) == 1
    assert len(composed) == 10
    assert all(c["size"] == (1920, 1080) for c in composed)
    assert "Alex routes the requested work to department 10." in composed[-1]["subline"]
    assert all(a["source"] == a["provider"] == "local_composer" for a in result["assets"])
    assert result["pdf_export"]["success"] is True
    assert result["pdf_export"]["locally_composed_slides"] == 10
    assert len(PdfReader(result["files"][0]["path"]).pages) == 10
    assert len(list((storage[0] / "company-a").glob("*.png"))) == 10
    assert "locally composed typography" in result["output"]
    captions = Path(result["files"][1]["path"]).read_text(encoding="utf-8")
    assert "Alex routes the requested work to department 10." in captions


def test_empty_slide_body_cannot_be_presented_as_local_success(storage, monkeypatch):
    from app.agents.marketing.presentation_specialist import PresentationSpecialist
    from app.services.content.asset_generation_service import AssetGenerationService

    agent = object.__new__(PresentationSpecialist)
    agent.company_id = "company-a"
    agent.node = {"department_id": "marketing", "role": "presentation_specialist"}
    agent._generated_assets = []
    agent._external_presentations = []
    agent._deck_title = "Marketing Plan"
    agent._artifacts = []
    plan = {"title": "Incomplete", "slides": [{"num": 1, "headline": "Empty title only"}]}
    monkeypatch.setattr(agent, "_llm_json_ctx", lambda *args, **kwargs: plan)
    monkeypatch.setattr(agent, "provider_connected", lambda _: False)
    monkeypatch.setattr(AssetGenerationService, "generate_image",
                        lambda *args, **kwargs: pytest.fail("No finished copy to render"))
    monkeypatch.setattr(AssetGenerationService, "compose_branded_image",
                        lambda *args, **kwargs: pytest.fail("No finished copy to compose"))
    agent._ensure_slide_visuals("1 slide", "")
    result = {"output": ""}
    agent._export_local_pdf("1 slide", result)
    assert result["pdf_export"]["success"] is False
    assert not storage[0].exists() and not storage[1].exists()


def test_agent_tool_calls_do_not_retry_dead_image_provider(monkeypatch):
    from app.agents.marketing.content_base import ContentBaseAgent
    from app.agents.marketing.presentation_specialist import PresentationSpecialist

    agent = object.__new__(PresentationSpecialist)
    calls = []

    def failed(*args):
        calls.append(args)
        return {"error": "provider unavailable"}, {"type": "error"}

    monkeypatch.setattr(ContentBaseAgent, "_generate_image", failed)
    first, _ = agent._generate_image({"concept": "Actual company slide"})
    second, _ = agent._generate_image({"concept": "Next company slide"})
    assert len(calls) == 1
    assert "Do not retry image generation" in first["instruction"]
    assert "local composer" in second["instruction"]


def test_deck_planning_uses_supplied_evidence_and_neutral_profile_without_brand_directives(monkeypatch):
    """Checks input boundaries, not the factual correctness of a model's response."""
    from types import SimpleNamespace
    from app.agents.marketing.presentation_specialist import PresentationSpecialist
    from app.services.content.asset_generation_service import AssetGenerationService

    agent = object.__new__(PresentationSpecialist)
    agent.company_id = "company-a"
    agent.node = {"department_id": "marketing", "role": "presentation_specialist"}
    agent._task = "Create 1 slide using the supplied research. Do not invent prices."
    agent._generated_assets = []
    agent._external_presentations = []
    agent._deck_title = "Marketing Plan"
    agent._presentation_context = (
        "SOURCE https://competitor.example/product: the competitor supports execution "
        "and multiple departments. Rollout next month is a proposal, not approved."
    )
    agent._agents = SimpleNamespace(get_company=lambda _: {
        "name": "Zavorik", "website": "https://zavorik.com",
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
            "num": 1, "headline": "Verified competitor scope", "visual_prompt": "Plain typography",
            "bullets": ["Execution and multiple departments are supported, according to the source.",
                        "Proposed rollout timing awaits approval."],
        }]}

    monkeypatch.setattr(agent, "llm_json", model)
    monkeypatch.setattr(agent, "provider_connected", lambda _: False)
    monkeypatch.setattr(AssetGenerationService, "generate_image", lambda *args, **kwargs: {
        "success": True, "asset_id": str(uuid.uuid4()), "provider": "mock",
    })
    neutral = agent._extra_llm_context("slide comparison")
    assert "name: Zavorik" in neutral and "free early access" in neutral
    assert misleading not in neutral
    agent._ensure_slide_visuals(agent._task, "Earlier generated draft with unsupported claims.")
    instruction, evidence = captured[0]
    assert misleading not in instruction + evidence
    assert evidence.startswith(agent._presentation_context)
    assert "STORED WORKSPACE PROFILE" in evidence
    assert "supplied source evidence take precedence" in instruction
    assert "provided source evidence and retain their source URLs" in instruction
    assert "Do not infer that a competitor lacks departments" in instruction
    assert "Prices, plan names, integration counts, sign-ups" in instruction
    assert "as Proposed" in instruction
    assert "EARLIER GENERATED OUTLINE (unverified layout suggestion" in instruction
