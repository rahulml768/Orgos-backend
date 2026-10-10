"""Export an ordered deck of this company's generated PNG slides as a local PDF."""

from __future__ import annotations

import io
import json
import re
import uuid
from pathlib import Path

from PIL import Image


ASSET_ROOT = Path(__file__).resolve().parents[2] / "storage" / "assets"
_SLIDE = re.compile(r"slide[_-]?(\d+)", re.I)
_COMPONENT = re.compile(r"[A-Za-z0-9_-]{1,128}")
_PDF_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,120}\.pdf", re.I)
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", re.I)


def export_presentation_pdf(
    company_id: str,
    assets: list[dict],
    *,
    title: str,
    filename: str = "presentation.pdf",
    department_id: str | None = None,
    expected_slides: int | None = None,
    pptx_bytes: bytes | None = None,
    source: str = "local_generated_slide_images",
) -> dict:
    """Publish a real PDF and a normal deliverable manifest, or raise before publishing.

    `pptx_bytes`, when given, is the editable PowerPoint of the same slides; it is
    published beside the PDF under the same name with a .pptx extension.

    Asset paths and URLs supplied by a model are never read. UUID asset IDs select
    canonical PNG files inside the resolved company folder. Every requested slide
    must exist and decode; no missing slide is silently omitted.
    """
    deck_source = source  # `source` is reused below for each opened slide image
    if not _COMPONENT.fullmatch(company_id or ""):
        raise ValueError("Invalid company ID for presentation export")
    if (not _PDF_NAME.fullmatch(filename or "") or ".." in filename
            or _RESERVED.fullmatch(filename.split(".", 1)[0])):
        raise ValueError("PDF filename must be a safe basename ending in .pdf")
    if not assets:
        raise ValueError("No generated slide assets are available")

    root = ASSET_ROOT.resolve()
    company_assets = (root / company_id).resolve()
    if company_assets != root / company_id:
        raise ValueError("Presentation assets must stay in this company's folder")

    slides: dict[int, tuple[str, Path, str]] = {}
    seen_ids: set[str] = set()
    for asset in assets:
        match = _SLIDE.fullmatch(str(asset.get("platform") or ""))
        if not match or int(match.group(1)) < 1:
            raise ValueError("Every presentation asset must have a numbered slide platform")
        number = int(match.group(1))
        try:
            asset_id = str(uuid.UUID(str(asset.get("asset_id") or "")))
        except (ValueError, AttributeError) as exc:
            raise ValueError("Invalid slide asset ID") from exc
        if number in slides or asset_id in seen_ids:
            raise ValueError("Presentation slide numbers and asset IDs must be unique")
        seen_ids.add(asset_id)
        path = (company_assets / f"{asset_id}.png").resolve()
        if path.parent != company_assets or not path.is_file():
            raise ValueError(f"Slide {number} PNG is unavailable in this company's folder")
        slides[number] = (asset_id, path, str(asset.get("prompt") or "").strip())

    count = len(slides)
    if expected_slides is not None and count != expected_slides:
        raise ValueError(f"Expected {expected_slides} slides; only {count} are available")
    if sorted(slides) != list(range(1, count + 1)):
        raise ValueError("Presentation slide numbers must run consecutively from 1")

    images = []
    try:
        for number in sorted(slides):
            with Image.open(slides[number][1]) as source:
                if source.format != "PNG":
                    raise ValueError(f"Slide {number} is not a PNG image")
                source.load()
                rgba = source.convert("RGBA")
                try:
                    image = Image.new("RGB", source.size, "white")
                    image.paste(rgba, mask=rgba.getchannel("A"))
                    images.append(image)
                finally:
                    rgba.close()
        buffer = io.BytesIO()
        images[0].save(buffer, format="PDF", save_all=True,
                       append_images=images[1:], resolution=150.0, title=title)
        pdf_bytes = buffer.getvalue()
    finally:
        for image in images:
            image.close()

    # Lazy import keeps the agents package's report-schema import cycle out of
    # startup. Use the existing report storage/file metadata conventions.
    from app.services.analytics import research_deliverable_service as reports

    reports_root = reports._STORAGE_ROOT.resolve()
    company_reports = (reports_root / company_id).resolve()
    if company_reports != reports_root / company_id:
        raise ValueError("Presentation output must stay in this company's folder")
    report_id = str(uuid.uuid4())
    base = (company_reports / report_id).resolve()
    if base.parent != company_reports:
        raise ValueError("Invalid presentation output path")
    base.mkdir(parents=True, exist_ok=False)
    target = base / filename
    target.write_bytes(pdf_bytes)
    file = reports.ResearchDeliverableService()._file_entry(target, "pdf", filename)
    # The checker reads native text artifacts; a raster PDF has no extractable
    # text. Keep the actual supplied slide captions beside it, without claiming
    # they are an OCR transcript or a substitute for the PDF itself.
    files = [file]
    if pptx_bytes:
        pptx_name = f"{Path(filename).stem}.pptx"
        (base / pptx_name).write_bytes(pptx_bytes)
        files.append(reports.ResearchDeliverableService()._file_entry(
            base / pptx_name, "pptx", pptx_name))
    captions_name = f"{Path(filename).stem}-slide-captions.md"
    captions_path = base / captions_name
    caption_lines = [f"# {title} - slide captions", "",
                     f"Local PDF: {filename} ({count} generated slides).", "",
                     "These captions record the supplied slide headlines or image-generation "
                     "prompts. They are not a transcript of text in the slide images."]
    for number in sorted(slides):
        caption_lines.extend(["", f"## Slide {number}", "", slides[number][2], "",
                              f"[Open slide image](/api/v1/assets/{slides[number][0]}/file)"])
    captions_path.write_text("\n".join(caption_lines) + "\n", encoding="utf-8")
    captions = reports.ResearchDeliverableService()._file_entry(
        captions_path, "markdown", captions_name,
    )
    manifest = {
        "report_id": report_id, "title": title, "report_type": "presentation",
        "department_id": department_id, "files": [*files, captions], "slide_count": count,
        "source": deck_source,
        "slides": [{"number": n, "asset_id": slides[n][0], "caption": slides[n][2]}
                   for n in sorted(slides)],
        "summary_points": [f"Slide {n}: {slides[n][2]}" for n in sorted(slides)
                           if slides[n][2]],
    }
    (base / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
