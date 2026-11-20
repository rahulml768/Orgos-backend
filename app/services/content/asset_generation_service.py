"""
Asset Generation & Storage Service.

Handles:
- AI image generation (Hugging Face FLUX / Stable Diffusion, or Gemini Imagen 3 fallback)
- Asset storage on disk (storage/assets/{company_id}/)
- Database tracking (creative_assets table) for reuse
- Memory integration so agents can recall past visuals

Generated assets are stored both as files and tracked in DB with metadata
(prompt, style, platform, dimensions) so they can be searched and reused.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx

from app.core.config import (
    GEMINI_API_KEY, HF_TOKEN, IMAGE_PROVIDER, HF_IMAGE_MODEL,
    RECRAFT_API_KEY, RECRAFT_STYLE,
    ZEROG_API_KEY, ZEROG_BASE_URL, ZEROG_VIDEO_MODEL, ZEROG_IMAGE_MODEL,
)
from app.core.logger import get_logger

log = get_logger(__name__)

_STORAGE_ROOT = Path(__file__).resolve().parents[2] / "storage" / "assets"
_IMAGEN_URL = "https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict"
_GEMINI_IMAGE_URL_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
# The released model first: measured on this key, the same prompt took 17.6s on
# gemini-3.1-flash-image and 61.7s on its -preview twin, and preview models are the ones
# that answer 503 "overloaded" under load. Preview stays in the chain as a fallback.
GEMINI_IMAGE_MODEL = os.getenv("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image")
# Tried in order. Google renames and retires these (the Imagen :predict models closed to
# new keys without notice), so a 404 on one moves to the next instead of failing the
# creative. The newest Flash image model leads: best text-in-image of the set, at Flash
# prices; 2.5 stays last as the long-standing one.
_GEMINI_IMAGE_MODELS = tuple(dict.fromkeys(m for m in (
    GEMINI_IMAGE_MODEL, "gemini-3.1-flash-image", "gemini-3.1-flash-image-preview",
    "gemini-2.5-flash-image") if m))
_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
# Veo, newest and cheapest first. Same 404-then-next rule as the image models.
_VEO_MODELS = tuple(dict.fromkeys(m for m in (
    os.getenv("VEO_MODEL", "").strip(), "veo-3.1-fast-generate-preview",
    "veo-3.1-generate-preview", "veo-3.0-fast-generate-001", "veo-3.0-generate-001") if m))
# auto: Veo when a Gemini key is set (the account the founder funds), 0G otherwise; the
# other one is the fallback. "gemini" / "zerog" pin one with no fallback.
VIDEO_PROVIDER = os.getenv("VIDEO_PROVIDER", "auto").strip().lower()
_VEO_SEEN: dict = {"at": 0.0, "models": None}


def veo_models() -> tuple:
    """The Veo models this Gemini key can start, as the API lists them, kept for an hour.

    Listing is free; generating is not, and a clip is approved before it is made. A key whose
    project has no video lists none, so the question is answered before the founder is asked,
    not after they said yes. An hour, so turning video on in AI Studio is picked up without a
    restart. A listing that fails says nothing either way: the names are tried as before.
    """
    if not GEMINI_API_KEY:
        return ()
    now = time.time()
    if _VEO_SEEN["models"] is not None and now - _VEO_SEEN["at"] < 3600:
        return _VEO_SEEN["models"]
    names: list[str] = []
    try:
        token = None
        with httpx.Client(timeout=15) as client:
            for _ in range(5):
                r = client.get(f"{_GEMINI_API_BASE}/models",
                               params={"pageSize": 1000, **({"pageToken": token} if token else {})},
                               headers={"x-goog-api-key": GEMINI_API_KEY})
                if r.status_code != 200:
                    return _VEO_MODELS
                page = r.json()
                names += [str(m.get("name") or "").split("/")[-1] for m in page.get("models") or []
                          if "predictLongRunning" in (m.get("supportedGenerationMethods") or [])]
                token = page.get("nextPageToken")
                if not token:
                    break
    except Exception as e:
        log.warning(f"could not list the Gemini key's video models: {e}")
        return _VEO_MODELS
    found = tuple(m for m in _VEO_MODELS if m in names)
    if not found:
        log.info("this Gemini key lists no Veo model - video goes to the next provider or none")
    _VEO_SEEN.update(at=now, models=found)
    return found
# Gemini only accepts this fixed set of ratios; anything else (1.91:1, say) is rejected,
# so snap to the closest supported one rather than silently getting a square back.
_GEMINI_RATIOS = {
    "1:1": 1.0, "2:3": 0.667, "3:2": 1.5, "3:4": 0.75, "4:3": 1.333,
    "4:5": 0.8, "5:4": 1.25, "9:16": 0.563, "16:9": 1.778, "21:9": 2.333,
}


def _gemini_aspect(aspect_ratio: str) -> str:
    try:
        w, h = (float(p) for p in str(aspect_ratio).split(":"))
        target = w / h
    except Exception:
        return "1:1"
    return min(_GEMINI_RATIOS, key=lambda r: abs(_GEMINI_RATIOS[r] - target))
_RECRAFT_URL = "https://external.api.recraft.ai/v1/images/generations"
# Recraft only accepts sizes from a fixed list - pick the one closest to each ratio.
_RECRAFT_SIZES = {
    "1:1": "1024x1024",
    "16:9": "1820x1024",
    "9:16": "1024x1820",
    "4:5": "1024x1280",
    "3:4": "1024x1365",
}


class AssetGenerationService:
    """Generate, store, and retrieve visual assets."""

    def __init__(self):
        from app.db.client import supabase
        self._db = supabase

    # ── Image Generation (Gemini Imagen 3) ────────────────────────────────────

    def generate_image(
        self,
        company_id: str,
        *,
        prompt: str,
        platform: str = "general",
        style: str = "minimal",
        dimensions: str = "1080x1080",
        aspect_ratio: str | None = None,
        agent_role: str = "",
        department_id: str | None = None,
        tags: list[str] | None = None,
        context: str = "",
        text_in_image: str | None = None,
        reference_image_path: str | None = None,
    ) -> dict:
        """Generate an image and store it.

        Provider order (IMAGE_PROVIDER=auto): Recraft V3 if RECRAFT_API_KEY is set (the
        quality tier), else Hugging Face, else Gemini Imagen.
        """
        # `dimensions` was only ever stored as metadata - the shape actually generated
        # came from `aspect_ratio`, which most callers never passed. So a slide asking
        # for 1920x1080 quietly came back as a 1:1 square. Read the ratio the caller
        # clearly meant.
        if aspect_ratio is None:
            aspect_ratio = self._pixels_to_aspect(dimensions)

        provider = self._resolve_image_provider()
        self._last_image_error = None
        if not provider:
            return {
                "success": False,
                "error": (
                    "No image provider configured. Set RECRAFT_API_KEY (best quality - "
                    "recraft.ai), or HF_TOKEN (free tier at "
                    "huggingface.co/settings/tokens), or GEMINI_API_KEY in .env"
                ),
            }

        full_prompt = self._build_image_prompt(prompt, style, platform, context,
                                               text_in_image)

        ref_bytes = self._read_image_bytes(reference_image_path)
        if reference_image_path and not ref_bytes:
            return {
                "success": False,
                "error": f"Reference image not readable: {reference_image_path}",
            }

        # Each provider falls back down the chain, never up: dropping from Recraft to the
        # free 4-step model is a visible quality cliff, so it only happens if Recraft
        # actually failed - never as a silent default.
        image_bytes = None
        tried: list[str] = []
        # Set on every path: only the text-only chain set it, so an image drawn from a reference
        # raised UnboundLocalError at the return and the whole plan step failed with it.
        drawn_by = ""
        if ref_bytes:
            # Style-lock / mockup / cutout MUST use the reference. A text-only fallback
            # would ignore the source file and invent a cousin of it.
            image_bytes = self._call_gemini_image(
                full_prompt, aspect_ratio, reference_bytes=ref_bytes)
            drawn_by = "gemini" if image_bytes else ""
            if not image_bytes and RECRAFT_API_KEY:
                image_bytes = self._call_recraft_image_to_image(
                    full_prompt, ref_bytes, aspect_ratio, style)
                drawn_by = "recraft" if image_bytes else ""
            if not image_bytes:
                detail = getattr(self, "_last_image_error", None) or (
                    "Could not generate from the reference image"
                )
                return {"success": False, "error": detail}
        else:
            # ONE CHAIN, NOT FOUR. Each provider carried its own hand-written list of what
            # to try after it, and every list was missing something: the Gemini branch fell
            # through to Hugging Face and never reached 0G, so on an account holding a
            # working, paid 0G key a creative failed with a DNS error from a service that
            # no longer serves image models at all. Naming the order in one place means a
            # provider added later is reachable from everywhere, rather than from whichever
            # branches someone remembered to edit.
            attempt = {
                "recraft": lambda p, r: self._call_recraft(p, r, style),
                # generateContent first: the Imagen :predict models are closed to new keys.
                "gemini": lambda p, r: (self._call_gemini_image(p, r)
                                        or self._call_imagen(p, r)),
                "zerog": self._call_zerog_image,
                "huggingface": self._call_huggingface,
            }
            drawn_by = ""
            have = {"recraft": RECRAFT_API_KEY, "gemini": GEMINI_API_KEY,
                    "zerog": ZEROG_API_KEY, "huggingface": HF_TOKEN}
            chain = [provider] + ([p for p in self._PROVIDER_ORDER
                                   if p != provider and have.get(p)]
                                  if IMAGE_PROVIDER == "auto" else [])
            # EVERY PROVIDER'S REASON, NOT THE LAST ONE'S. Only the final rung's error
            # came back, so a Gemini refusal (wrong key, unfunded project, retired model)
            # reached the founder as "the image service is unreachable" - Hugging Face's
            # DNS failure, from the bottom of the chain.
            for name in chain:
                self._last_image_error = None
                image_bytes = attempt[name](full_prompt, aspect_ratio)
                if image_bytes:
                    drawn_by = name
                    if name != chain[0]:
                        log.info(f"image drawn by {name} after {chain[0]} declined")
                    break
                why = getattr(self, "_last_image_error", None) or "produced no image"
                tried.append(f"{name}: {why}")
                log.warning(f"image provider {name} produced nothing: {why}")

        if not image_bytes:
            detail = ("; ".join(tried)
                      or getattr(self, "_last_image_error", None) or "Image generation failed")
            return {"success": False, "error": detail[:600]}

        asset_id = str(uuid.uuid4())
        file_path = self._store_image(company_id, asset_id, image_bytes)

        record = self._save_to_db(
            asset_id=asset_id,
            company_id=company_id,
            asset_type="image",
            prompt=prompt,
            full_prompt=full_prompt,
            platform=platform,
            style=style,
            dimensions=dimensions,
            file_path=str(file_path),
            agent_role=agent_role,
            department_id=department_id,
            tags=tags or [],
        )

        return {
            "success": True,
            "asset_id": asset_id,
            # Which engine actually answered, not which one was asked first.
            "provider": drawn_by,
            "file_path": str(file_path),
            "relative_path": f"storage/assets/{company_id}/{asset_id}.png",
            "prompt": prompt,
            "platform": platform,
            "style": style,
            "dimensions": dimensions,
            "reusable": True,
            "db_record": record,
        }

    def generate_video_brief(
        self,
        company_id: str,
        *,
        concept: str,
        platform: str,
        duration: str,
        shots: list[dict],
        thumbnail_prompt: str = "",
        agent_role: str = "",
        department_id: str | None = None,
        tags: list[str] | None = None,
    ) -> dict:
        """Generate a video brief with optional thumbnail image.

        Stores the brief as JSON + generates a thumbnail if prompt provided.
        """
        asset_id = str(uuid.uuid4())
        base = _STORAGE_ROOT / company_id
        base.mkdir(parents=True, exist_ok=True)

        brief_data = {
            "concept": concept,
            "platform": platform,
            "duration": duration,
            "shots": shots,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        brief_path = base / f"{asset_id}_brief.json"
        brief_path.write_text(json.dumps(brief_data, indent=2, ensure_ascii=False), encoding="utf-8")

        thumbnail_result = None
        if thumbnail_prompt:
            thumbnail_result = self.generate_image(
                company_id,
                prompt=thumbnail_prompt,
                platform=platform,
                style="bold",
                dimensions="1920x1080",
                aspect_ratio="16:9",
                agent_role=agent_role,
                department_id=department_id,
                tags=["thumbnail", "video"] + (tags or []),
                context=f"Thumbnail for video: {concept}",
            )

        record = self._save_to_db(
            asset_id=asset_id,
            company_id=company_id,
            asset_type="video_brief",
            prompt=concept,
            full_prompt=json.dumps(brief_data)[:500],
            platform=platform,
            style="",
            dimensions="",
            file_path=str(brief_path),
            agent_role=agent_role,
            department_id=department_id,
            tags=["video", "brief"] + (tags or []),
        )

        return {
            "success": True,
            "asset_id": asset_id,
            "brief_path": str(brief_path),
            "thumbnail": thumbnail_result,
            "platform": platform,
            "duration": duration,
            "shots_count": len(shots),
            "reusable": True,
            "db_record": record,
        }

    # ── Asset Retrieval (for reuse) ───────────────────────────────────────────

    def find_assets(
        self,
        company_id: str,
        *,
        query: str = "",
        platform: str = "",
        asset_type: str = "",
        tags: list[str] | None = None,
        limit: int = 10,
    ) -> list[dict]:
        """Search existing assets by platform, type, tags, or text query."""
        try:
            q = self._db.table("creative_assets").select("*").eq("company_id", company_id)

            if platform:
                q = q.eq("platform", platform.lower())
            if asset_type:
                q = q.eq("asset_type", asset_type)
            if query:
                q = q.ilike("prompt", f"%{query}%")

            q = q.order("created_at", desc=True).limit(limit)
            result = q.execute()
            rows = result.data or []

            if tags:
                rows = [r for r in rows if any(t in (r.get("tags") or []) for t in tags)]

            return rows
        except Exception as e:
            log.warning(f"find_assets failed: {e}")
            return []

    def get_asset(self, asset_id: str) -> dict | None:
        """Retrieve a single asset by ID."""
        try:
            result = self._db.table("creative_assets").select("*").eq("id", asset_id).maybe_single().execute()
            return result.data if result else None
        except Exception as e:
            log.warning(f"get_asset failed: {e}")
            return None

    def get_recent_assets(self, company_id: str, limit: int = 5) -> list[dict]:
        """Get most recently generated assets for a company."""
        try:
            result = (
                self._db.table("creative_assets")
                .select("*")
                .eq("company_id", company_id)
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
            return result.data or []
        except Exception as e:
            log.warning(f"get_recent_assets failed: {e}")
            return []

    # ── Internal ──────────────────────────────────────────────────────────────

    #: Best first. The single place this order is written down - both the choice of a
    #: primary and the fallback chain read it, so they can no longer disagree.
    #: Recraft is the quality tier. Gemini outranks 0G because 0G, asked for a token,
    #: twice engraved a letter nobody asked for - a habit that costs nothing on an
    #: abstract backdrop and ruins a product still. Hugging Face is last because its free
    #: inference no longer serves image models at all (410 deprecated).
    # Gemini first: the key the founder funds, and the Nano Banana models match Recraft
    # for social creatives. Recraft stays as the next rung when Gemini declines.
    _PROVIDER_ORDER = ("gemini", "recraft", "zerog", "huggingface")


    @staticmethod
    def _resolve_image_provider() -> str | None:
        if IMAGE_PROVIDER == "recraft":
            return "recraft" if RECRAFT_API_KEY else None
        if IMAGE_PROVIDER == "huggingface":
            return "huggingface" if HF_TOKEN else None
        if IMAGE_PROVIDER == "gemini":
            return "gemini" if GEMINI_API_KEY else None
        if IMAGE_PROVIDER == "zerog":
            return "zerog" if ZEROG_API_KEY else None
        if IMAGE_PROVIDER != "auto":
            return None
        have = {"recraft": RECRAFT_API_KEY, "gemini": GEMINI_API_KEY,
                "zerog": ZEROG_API_KEY, "huggingface": HF_TOKEN}
        for name in AssetGenerationService._PROVIDER_ORDER:
            if have.get(name):
                return name
        return None

    @staticmethod
    def _recraft_style(style: str) -> str:
        """Map an agent's free-text style onto one of Recraft's four style families."""
        s = (style or "").lower()
        if any(k in s for k in ("photo", "realistic", "photograph", "lifestyle")):
            return "realistic_image"
        if any(k in s for k in ("vector", "logo", "flat", "line art")):
            return "vector_illustration"
        if "icon" in s:
            return "icon"
        # Decks, social graphics, brand visuals - what this product actually makes.
        return RECRAFT_STYLE or "digital_illustration"

    def _call_recraft(
        self, prompt: str, aspect_ratio: str = "1:1", style: str = "",
    ) -> bytes | None:
        """Recraft V3 - design-grade images with legible text."""
        if not RECRAFT_API_KEY:
            self._last_image_error = "RECRAFT_API_KEY not set in .env"
            return None
        payload = {
            "prompt": prompt[:1000],
            "model": "recraftv3",
            "style": self._recraft_style(style),
            "size": _RECRAFT_SIZES.get(aspect_ratio, "1024x1024"),
        }
        try:
            with httpx.Client(timeout=180) as client:
                resp = client.post(
                    _RECRAFT_URL,
                    headers={"Authorization": f"Bearer {RECRAFT_API_KEY}"},
                    json=payload,
                )
                if resp.status_code >= 400:
                    self._last_image_error = f"Recraft {resp.status_code}: {resp.text[:180]}"
                    log.error(self._last_image_error)
                    return None
                data = (resp.json().get("data") or [])
                if not data:
                    self._last_image_error = "Recraft returned no image"
                    return None
                # Recraft hands back a URL, not bytes - fetch it so the asset is stored
                # locally like every other provider's (their URLs expire).
                img = client.get(data[0]["url"])
                img.raise_for_status()
                self._last_image_error = None
                return img.content
        except Exception as e:
            self._last_image_error = f"Recraft request failed: {e}"
            log.error(self._last_image_error)
            return None

    def _call_recraft_image_to_image(
        self,
        prompt: str,
        reference_bytes: bytes,
        aspect_ratio: str = "1:1",
        style: str = "",
    ) -> bytes | None:
        """Recraft image-to-image — keep the source composition, restyle / relight it."""
        if not RECRAFT_API_KEY:
            return None
        url = "https://external.api.recraft.ai/v1/images/imageToImage"
        try:
            with httpx.Client(timeout=180) as client:
                resp = client.post(
                    url,
                    headers={"Authorization": f"Bearer {RECRAFT_API_KEY}"},
                    data={
                        "prompt": prompt[:1000],
                        "strength": "0.45",
                        "style": self._recraft_style(style),
                        "size": _RECRAFT_SIZES.get(aspect_ratio, "1024x1024"),
                    },
                    files={"file": ("source.png", reference_bytes, "image/png")},
                )
                if resp.status_code >= 400:
                    self._last_image_error = (
                        f"Recraft imageToImage {resp.status_code}: {resp.text[:180]}"
                    )
                    log.warning(self._last_image_error)
                    return None
                data = (resp.json().get("data") or [])
                if not data or not data[0].get("url"):
                    self._last_image_error = "Recraft imageToImage returned no image"
                    return None
                img = client.get(data[0]["url"])
                img.raise_for_status()
                return img.content
        except Exception as e:
            self._last_image_error = f"Recraft imageToImage failed: {e}"
            log.warning(self._last_image_error)
            return None

    def _call_recraft_remove_background(self, image_bytes: bytes) -> bytes | None:
        if not RECRAFT_API_KEY:
            return None
        url = "https://external.api.recraft.ai/v1/images/removeBackground"
        try:
            with httpx.Client(timeout=180) as client:
                resp = client.post(
                    url,
                    headers={"Authorization": f"Bearer {RECRAFT_API_KEY}"},
                    files={"file": ("source.png", image_bytes, "image/png")},
                )
                if resp.status_code >= 400:
                    self._last_image_error = (
                        f"Recraft removeBackground {resp.status_code}: {resp.text[:180]}"
                    )
                    log.warning(self._last_image_error)
                    return None
                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype.startswith("image/"):
                    return resp.content
                data = (resp.json().get("data") or resp.json() or {})
                url_out = None
                if isinstance(data, list) and data:
                    url_out = data[0].get("url")
                elif isinstance(data, dict):
                    url_out = data.get("url") or (data.get("image") or {}).get("url")
                if not url_out:
                    self._last_image_error = "Recraft removeBackground returned no image"
                    return None
                img = client.get(url_out)
                img.raise_for_status()
                return img.content
        except Exception as e:
            self._last_image_error = f"Recraft removeBackground failed: {e}"
            log.warning(self._last_image_error)
            return None

    @staticmethod
    def _pixels_to_aspect(dimensions: str) -> str:
        """"1920x1080" → "16:9". Falls back to square on anything unparseable."""
        try:
            w, h = (int(v) for v in str(dimensions).lower().split("x", 1))
            if w <= 0 or h <= 0:
                return "1:1"
        except (ValueError, AttributeError):
            return "1:1"
        ratio = w / h
        closest = min(
            (("1:1", 1.0), ("16:9", 16 / 9), ("9:16", 9 / 16),
             ("4:5", 0.8), ("3:4", 0.75)),
            key=lambda pair: abs(pair[1] - ratio),
        )
        return closest[0]

    @staticmethod
    def _aspect_to_pixels(aspect_ratio: str) -> tuple[int, int]:
        mapping = {
            "1:1": (1024, 1024),
            "16:9": (1344, 768),
            "9:16": (768, 1344),
            "4:5": (896, 1120),
            "3:4": (896, 1152),
        }
        return mapping.get(aspect_ratio, (1024, 1024))

    def _call_huggingface(self, prompt: str, aspect_ratio: str = "1:1") -> bytes | None:
        """Hugging Face Inference API - free monthly credits on HF account."""
        err, image = self._call_huggingface_detailed(prompt, aspect_ratio)
        self._last_image_error = err
        return image

    def _call_huggingface_detailed(
        self, prompt: str, aspect_ratio: str = "1:1",
    ) -> tuple[str | None, bytes | None]:
        """Returns (error_message, image_bytes)."""
        if not HF_TOKEN:
            return "HF_TOKEN not set in .env", None
        model = HF_IMAGE_MODEL or "black-forest-labs/FLUX.1-schnell"
        width, height = self._aspect_to_pixels(aspect_ratio)
        headers = {"Authorization": f"Bearer {HF_TOKEN}"}
        payload = {
            "inputs": prompt,
            "parameters": {
                "width": width,
                "height": height,
                "num_inference_steps": 4 if "schnell" in model.lower() else 28,
            },
        }
        endpoints = [
            f"https://router.huggingface.co/hf-inference/models/{model}",
            f"https://api-inference.huggingface.co/models/{model}",
        ]
        last_err = "Hugging Face image request failed"
        for url in endpoints:
            try:
                with httpx.Client(timeout=120) as client:
                    resp = client.post(url, headers=headers, json=payload)
                if resp.status_code == 503:
                    log.info(f"HF model loading ({model}), retrying once…")
                    time.sleep(12)
                    with httpx.Client(timeout=120) as client:
                        resp = client.post(url, headers=headers, json=payload)
                if resp.status_code >= 400:
                    body = resp.text[:300]
                    log.warning(f"HF image error {resp.status_code} ({url}): {body}")
                    if resp.status_code == 402:
                        last_err = (
                            "Hugging Face inference credits exhausted. Add a payment method at "
                            "huggingface.co/settings/billing and buy credits, or set "
                            "IMAGE_PROVIDER=gemini with a valid GEMINI_API_KEY (Google AI Studio)."
                        )
                    elif resp.status_code in (401, 403):
                        last_err = (
                            "Hugging Face token rejected. Create a new token at "
                            "huggingface.co/settings/tokens with 'Make calls to Inference Providers' "
                            "enabled, then update HF_TOKEN in .env."
                        )
                    else:
                        last_err = f"Hugging Face error {resp.status_code}: {body[:160]}"
                    continue
                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype.startswith("image/"):
                    return None, resp.content
                if resp.content[:4] in (b"\x89PNG", b"\xff\xd8\xff"):
                    return None, resp.content
                last_err = f"Hugging Face returned unexpected response ({ctype or 'unknown'})"
                log.warning(f"HF unexpected response type {ctype}: {resp.text[:200]}")
            except Exception as e:
                last_err = f"Hugging Face request failed: {e}"
                log.warning(f"HF image request failed ({url}): {e}")
        return last_err, None

    def _build_image_prompt(self, prompt: str, style: str, platform: str, context: str,
                            text_in_image: str | None = None) -> str:
        """Enhance the prompt with style guidance, and settle the question of TEXT.

        This function used to end every prompt with "Render only the ad's own copy as
        text - never draw platform names, technical labels, watermarks, or logos of the ad
        network." Both halves misfired, and they misfired together.

        The first half assumes there IS copy. Asked for an image with no text at all, the
        model is told to render "the ad's own copy" and has none, so it writes some:
        measured on this account, a clean product render came back stamped FUTURE ARCHIVED.
        PERFORMANCE UNBOUND. / Introducing the Chronos Module - a headline nobody wrote for
        a product that does not exist. Post that and you have announced a fictional launch.

        The second half names the very things it forbids, next to "Composed for linkedin
        placement" - and the render came back with the LinkedIn logo in the corner. Naming
        the wrong thing makes it louder; the same lesson the copy prompts learned.

        So the caller now decides, and the prompt says one thing or the other with no
        hedging: exact words to set, or no words at all.
        """
        parts = [prompt.strip()]
        if style and style != "general":
            style_hints = {
                "minimal": "Clean, minimal design with lots of whitespace. Simple geometry.",
                "bold": "Bold colors, strong typography, high contrast. Eye-catching.",
                "corporate": "Professional, clean, trustworthy. Blue/gray tones. Subtle gradients.",
                "playful": "Fun, colorful, energetic. Rounded shapes, bright palette.",
                "dark": "Dark background, moody lighting, dramatic shadows.",
                "gradient": "Beautiful gradient backgrounds, modern and sleek.",
                "photo-realistic": "Photorealistic, high quality, detailed textures.",
                "illustrated": "Hand-drawn illustration style, artistic, unique.",
                "flat-vector": "Flat vector art, clean lines, solid colors.",
                "3d-render": "3D rendered, modern, volumetric lighting.",
            }
            parts.append(style_hints.get(style, f"Style: {style}"))
        if context:
            parts.append(context)
        wanted = (text_in_image or "").strip()
        if wanted:
            parts.append(
                f"Typography: set exactly this text and nothing else - \"{wanted}\". "
                f"No other words, no invented tagline, no product name that is not in that "
                f"line, no watermark."
            )
        else:
            # Stated positively and completely. "Prefer no text" left room, and the model
            # used it.
            parts.append(
                "This image contains NO text of any kind: no headline, no tagline, no "
                "caption, no product name, no letters, no numbers, no signage, no logo, no "
                "watermark. Every device and object in it is unbranded: no maker's mark on "
                "a laptop lid, phone, cup or clothing. Composition only."
            )
        parts.append("High quality, professional.")
        return " ".join(parts)

    #: 0G returns square sizes only; pick the nearest listed one to the ratio asked for.
    _ZEROG_SIZES = {"1:1": "1024x1024", "16:9": "1024x1024", "9:16": "1024x1024",
                    "4:5": "1024x1024", "1.91:1": "1024x1024"}

    def _call_zerog_image(self, prompt: str, aspect_ratio: str = "1:1") -> bytes | None:
        """Generate via the 0G router's text-to-image model (OpenAI Images API, base64).

        Cheap and quick - measured at 11-16s and $0.0088 an image on this account. Its one
        known habit: asked for a coin or a token it will engrave a letter on it whatever
        the prompt says, which is why Gemini stays ahead of it in `auto`.
        """
        if not ZEROG_API_KEY:
            return None
        try:
            # 180s here sat on the async chat loop. The founder timeout could not
            # fire until this returned, so a hung generate looked like a 90s
            # "timeout" that actually ran 150s+ with an empty bubble.
            with httpx.Client(timeout=20) as client:
                r = client.post(
                    f"{ZEROG_BASE_URL}/images/generations",
                    headers={"Authorization": f"Bearer {ZEROG_API_KEY}",
                             "Content-Type": "application/json"},
                    json={"model": ZEROG_IMAGE_MODEL, "prompt": prompt, "n": 1,
                          "size": self._ZEROG_SIZES.get(aspect_ratio, "1024x1024"),
                          "response_format": "b64_json"},
                )
            if r.status_code != 200:
                log.warning(f"0G image failed ({r.status_code}): {r.text[:200]}")
                return None
            data = (r.json().get("data") or [])
            if not data:
                return None
            b64 = data[0].get("b64_json")
            return base64.b64decode(b64) if b64 else None
        except Exception as e:
            log.error(f"0G image generation failed: {e}")
            return None

    def _call_gemini_image(
        self,
        prompt: str,
        aspect_ratio: str = "1:1",
        reference_bytes: bytes | list | None = None,
        image_size: str = "",
        models: tuple | None = None,
    ) -> bytes | None:
        """Generate via Gemini's image model (generateContent, inline image parts).

        The Imagen `:predict` models are closed to new API keys, so this is the path
        that actually works with an AI Studio key. When `reference_bytes` is set the
        source image is sent as an inline part so the model can restyle / mockup /
        cut out rather than inventing a new scene from text alone.
        """
        key = GEMINI_API_KEY or ""
        if not key:
            self._last_image_error = "GEMINI_API_KEY is not set on the server"
            return None

        ratio = _gemini_aspect(aspect_ratio)
        parts: list[dict] = []
        # One reference or several: a designed canvas is briefed with the brand's own site,
        # its logo and the section it is drawing from, all at once.
        refs = (reference_bytes if isinstance(reference_bytes, list)
                else [reference_bytes] if reference_bytes else [])
        for ref in refs:
            if not ref:
                continue
            mime = "image/jpeg" if ref[:3] == b"\xff\xd8\xff" else "image/png"
            parts.append({
                "inlineData": {
                    "mimeType": mime,
                    "data": base64.b64encode(ref).decode("ascii"),
                },
            })
        parts.append({"text": prompt})
        image_config: dict = {"aspectRatio": ratio}
        if image_size:
            image_config["imageSize"] = image_size

        no_image = ""
        try:
            with httpx.Client(timeout=120) as client:
                # BUSY IS NOT BROKEN. A 503 ("model overloaded") or 429 is Gemini saying
                # "not this second", and on a server with no second provider it was the end
                # of the image - the founder asked for a post with a picture and got one
                # marked "asset pending". The other image model is tried next, and the
                # whole list once more after a short pause, before giving up.
                for attempt in range(2):
                    for model in (models or _GEMINI_IMAGE_MODELS):
                        resp = client.post(
                            f"{_GEMINI_IMAGE_URL_BASE}/{model}:generateContent",
                            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                            json={
                                "contents": [{"parts": parts}],
                                "generationConfig": {"imageConfig": image_config},
                            },
                        )
                        if resp.status_code == 200:
                            # A 200 WITH NO PICTURE IS A MISS, NOT AN ANSWER. Image models now
                            # and then reply in words only; the next model usually draws it. A
                            # safety block is the exception - every model would refuse it.
                            image, no_image = self._gemini_image_of(resp)
                            if image:
                                return image
                            log.warning(f"Gemini image model {model} drew nothing: {no_image}")
                            if any(w in no_image.upper() for w in ("SAFETY", "PROHIBITED", "BLOCK")):
                                break
                            continue
                        if resp.status_code not in (404, 429, 500, 503):
                            break
                        log.warning(f"Gemini image model {model} answered "
                                    f"{resp.status_code} - trying the next")
                    if resp.status_code not in (429, 500, 503) or attempt:
                        break
                    time.sleep(4)

            # A model that drew nothing says more than a retired one's 404 after it.
            if resp.status_code >= 400 and not no_image:
                detail = resp.text[:200]
                log.error(f"Gemini image API error {resp.status_code}: {detail}")
                self._last_image_error = f"Gemini image generation failed ({resp.status_code}): {detail}"
                return None

            self._last_image_error = ("Gemini image model returned no image"
                                      + (f" ({no_image})" if no_image else ""))
            return None

        except Exception as e:
            log.error(f"Gemini image generation failed: {e}")
            self._last_image_error = f"Gemini image generation failed: {e}"
            return None

    @staticmethod
    def _gemini_image_of(resp) -> tuple[bytes | None, str]:
        """The picture in a generateContent reply, or why there is none: the finish or block
        reason and whatever the model said instead. "May have been blocked" was a guess."""
        try:
            body = resp.json() or {}
        except Exception:
            return None, "unreadable reply"
        cand = (body.get("candidates") or [{}])[0] or {}
        got = (cand.get("content") or {}).get("parts") or []
        for part in got:
            data = (part.get("inlineData") or {}).get("data")
            if data:
                return base64.b64decode(data), ""
        why = str(cand.get("finishReason") or (body.get("promptFeedback") or {}).get("blockReason") or "")
        said = " ".join(str(p.get("text") or "") for p in got).strip()[:160]
        return None, (f"{why}: {said}" if why and said else why or said or "no reason given")

    def _call_imagen(self, prompt: str, aspect_ratio: str = "1:1") -> bytes | None:
        """Call Gemini Imagen 3 API and return raw image bytes."""
        key = GEMINI_API_KEY or ""
        url = f"{_IMAGEN_URL}?key={key}" if key.startswith("AIza") else _IMAGEN_URL
        headers: dict = {"Content-Type": "application/json"}
        if not key.startswith("AIza"):
            headers["Authorization"] = f"Bearer {key}"

        payload = {
            "instances": [{"prompt": prompt}],
            "parameters": {
                "sampleCount": 1,
                "aspectRatio": aspect_ratio,
                "safetyFilterLevel": "block_few",
            },
        }

        try:
            with httpx.Client(timeout=90) as client:
                resp = client.post(url, headers=headers, json=payload)

            if resp.status_code >= 400:
                log.error(f"Imagen API error {resp.status_code}: {resp.text[:300]}")
                return None

            data = resp.json()
            predictions = data.get("predictions") or []
            if not predictions:
                log.warning("Imagen returned no predictions")
                return None

            b64_image = predictions[0].get("bytesBase64Encoded")
            if not b64_image:
                log.warning("Imagen returned no image bytes")
                return None

            return base64.b64decode(b64_image)

        except Exception as e:
            log.error(f"Imagen generation failed: {e}")
            return None

    # ── Brand capture + composite ─────────────────────────────────────────────

    #: Where a site usually keeps its mark, in the order worth trying.
    _LOGO_HINTS = ("apple-touch-icon", "icon", "shortcut icon", "mask-icon")

    def fetch_brand_from_site(self, company_id: str, url: str) -> dict:
        """Pull a real logo and a real palette off a website and keep them.

        Colours come from the stylesheet rather than from looking at the page, because the
        stylesheet is where a brand states them: the hexes it repeats ARE the palette. Greys
        are dropped - every site is full of them and none of them is anybody's brand colour.
        """
        url = (url or "").strip().rstrip("/")
        if not url.startswith("http"):
            url = "https://" + url
        out: dict = {"success": False, "site": url}
        try:
            with httpx.Client(timeout=45, follow_redirects=True,
                              headers={"User-Agent": "Mozilla/5.0"}) as client:
                page = client.get(url)
                if page.status_code != 200:
                    return {**out, "error": f"site returned {page.status_code}"}
                html = page.text

                # ── the mark ──
                logo_url = None
                for m in re.finditer(r'<link[^>]+>', html, re.I):
                    tag = m.group(0)
                    rel = (re.search(r'rel=["\']([^"\']+)', tag, re.I) or [None, ""])[1].lower()
                    href = (re.search(r'href=["\']([^"\']+)', tag, re.I) or [None, ""])[1]
                    if href and any(h in rel for h in self._LOGO_HINTS):
                        logo_url = href if href.startswith("http") else url + "/" + href.lstrip("/")
                        if "apple-touch" in rel or "180" in href:
                            break
                if not logo_url:
                    og = re.search(r'property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
                                   html, re.I)
                    if og:
                        logo_url = og.group(1)
                logo_path = None
                # THE FOUNDER'S LOGO IS NOT RE-READ. They uploaded it because the site's
                # was wrong, and this runs again every few weeks; writing the site's mark
                # over theirs would undo the upload with nobody told.
                from app.services.company.brand_logo_service import restore_founder_logo
                founder_logo = restore_founder_logo(company_id)
                if founder_logo:
                    logo_path, logo_url = founder_logo, None
                if logo_url:
                    r = client.get(logo_url)
                    if r.status_code == 200 and r.content and len(r.content) > 500:
                        base = _STORAGE_ROOT / company_id / "brand"
                        base.mkdir(parents=True, exist_ok=True)
                        logo_path = base / "logo.png"
                        logo_path.write_bytes(r.content)

                # ── the palette ──
                css_urls = [h if h.startswith("http") else url + "/" + h.lstrip("/")
                            for h in re.findall(r'<link[^>]+href=["\']([^"\']+\.css)', html, re.I)]
                css = ""
                for c in css_urls[:3]:
                    try:
                        rr = client.get(c)
                        if rr.status_code == 200:
                            css += rr.text
                    except Exception:
                        continue
        except Exception as e:
            return {**out, "error": f"could not read the site: {e}"}

        palette = self._palette_from_css(css)
        # One browser launch answers both: the page's words, and the colour it is
        # actually painted. The stylesheet cannot answer the second - a brand ground is
        # usually low-saturation on purpose and _palette_from_css drops it as grey.
        rendered = self._render_once(url)
        rendered_html = rendered.get("html") or ""
        voice = (self._copy_from_page(rendered_html)
                 or self._copy_from_page(html))
        # READ, NOT INTERPRETED. Their vocabulary and their published numbers were both
        # sitting in the page this function already had in hand.
        terms = self._terms_from_page(rendered_html) or self._terms_from_page(html)
        facts = self._facts_from_page(rendered_html) or self._facts_from_page(html)
        surface = self._surface_colours(rendered.get("surface") or {})
        # Ordered against the ground now that there is one - see _rank_accents.
        palette = self._rank_accents(palette, surface.get("ground") or "") or palette
        # THE MARK IS THE BRAND'S OWN STATEMENT OF COLOUR. The stylesheet ranking keeps
        # only hues near the leading one, to drop success-green and error-red - and on a
        # brand whose mark is violet, coral and amber it dropped two of its three colours,
        # so every render came out a single purple. What the logo is painted in is not a
        # state colour by definition, so those lead and bypass the hue filter.
        from_logo = self._palette_from_logo(logo_path) if logo_path else []
        if from_logo:
            palette = from_logo + [h for h in palette
                                   if not any(self._close_hex(h, l) for l in from_logo)]

        if not (logo_path or palette or surface.get("ground")):
            return {**out, "error": "found neither a logo nor a palette on that site"}
        return {
            "success": True, "site": url,
            "logo_path": str(logo_path) if logo_path else None,
            "logo_source": logo_url,
            "palette": palette,
            "ground": surface.get("ground") or "",
            "ink": surface.get("ink") or "",
            "font": surface.get("font") or "",
            "voice": voice,
            "terms": terms,
            "facts": facts,
            "instruction": (
                "These came off the site itself, not from a guess. Use this palette in "
                "every generated background for this company, and composite the logo file "
                "rather than asking a model to draw it."),
        }

    @staticmethod
    def _rank_accents(palette: list, ground: str) -> list:
        """Usable accents for this ground, strongest first, state colours dropped.

        Returns the palette untouched when there is no ground to judge against - a guess
        about which colour is a state colour is worse than the frequency order, because
        it is applied with confidence.
        """
        import colorsys

        def rgb(h):
            h = (h or "").strip().lstrip("#")
            if len(h) != 6:
                return None
            try:
                return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
            except ValueError:
                return None

        def lum(c):
            def ch(v):
                v /= 255
                return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
            return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])

        g = rgb(ground)
        if not g:
            return palette
        gl = lum(g)

        usable = []
        for hexv in palette:
            c = rgb(hexv)
            if not c:
                continue
            cl = lum(c)
            contrast = (max(cl, gl) + 0.05) / (min(cl, gl) + 0.05)
            if contrast < 2.0:
                continue
            hue = colorsys.rgb_to_hsv(*(v / 255 for v in c))[0] * 360
            usable.append((hexv, hue))
        if not usable:
            return palette

        lead_hue = usable[0][1]

        def near(h):
            d = abs(h - lead_hue) % 360
            return min(d, 360 - d) <= 45

        return [h for h, hue in usable if near(hue)]

    @staticmethod
    def _rank_accents(palette: list, ground: str) -> list:
        """Usable accents for this ground, strongest first, state colours dropped.

        Returns the palette untouched when there is no ground to judge against - a guess
        about which colour is a state colour is worse than the frequency order, because
        it is applied with confidence.
        """
        import colorsys

        def rgb(h):
            h = (h or "").strip().lstrip("#")
            if len(h) != 6:
                return None
            try:
                return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
            except ValueError:
                return None

        def lum(c):
            def ch(v):
                v /= 255
                return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
            return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])

        g = rgb(ground)
        if not g:
            return palette
        gl = lum(g)

        usable = []
        for hexv in palette:
            c = rgb(hexv)
            if not c:
                continue
            cl = lum(c)
            contrast = (max(cl, gl) + 0.05) / (min(cl, gl) + 0.05)
            if contrast < 2.0:
                continue
            hue = colorsys.rgb_to_hsv(*(v / 255 for v in c))[0] * 360
            usable.append((hexv, hue))
        if not usable:
            return palette

        lead_hue = usable[0][1]

        def near(h):
            d = abs(h - lead_hue) % 360
            return min(d, 360 - d) <= 45

        return [h for h, hue in usable if near(hue)]

    @staticmethod
    def _render_once(url: str) -> dict:
        """The page after its scripts run: html and painted colours, one launch."""
        from app.core.page_render import render_page
        return render_page(url, surface=True) or {}

    @staticmethod
    def _surface_colours(surface: dict) -> dict:
        """The ground, the ink and the face, as the browser reports them.

        The ground is the first background that is actually opaque - a page's outermost
        elements are usually rgba(0,0,0,0), and taking that would say a cream site is
        transparent. The ink is the text colour used most, which on every real page is
        body copy.
        """
        def to_hex(css: str) -> str:
            import re as _re
            m = _re.match(r"rgba?\(([^)]+)\)", str(css or "").strip())
            if not m:
                return ""
            parts = [p.strip() for p in m.group(1).replace("/", ",").split(",")]
            try:
                r, g, b = (int(float(p)) for p in parts[:3])
            except Exception:
                return ""
            if len(parts) > 3:
                try:
                    if float(parts[3]) < 0.5:
                        return ""
                except Exception:
                    pass
            return "#%02x%02x%02x" % (max(0, min(255, r)), max(0, min(255, g)),
                                      max(0, min(255, b)))

        if not surface:
            return {}
        ground = ""
        for candidate in ([surface.get("body"), surface.get("root")]
                          + list(surface.get("bg") or [])):
            ground = to_hex(candidate)
            if ground:
                break
        ink = ""
        for candidate in (surface.get("fg") or []):
            ink = to_hex(candidate)
            if ink:
                break
        fonts = [f for f in (surface.get("font") or [])
                 if f and f.lower() not in ("sans-serif", "serif", "monospace",
                                            "system-ui", "inherit")]
        return {"ground": ground, "ink": ink, "font": fonts[0] if fonts else ""}

    @staticmethod
    def _copy_from_rendered(url: str) -> list[str]:
        """The page's words as a visitor sees them, after its JavaScript has run.

        Goes through the one shared browser fetch rather than launching its own. This had
        a second copy of the same chromium launch, and the crawler - the read every
        onboarding depends on - had none at all, which is the wrong way round for a
        duplicate to be distributed.

        Empty list when no browser is installed, so the HTTP parse below still answers,
        just far more thinly: a modern product site ships a shell and draws the rest.
        """
        from app.core.page_render import render_page_html

        html = render_page_html(url)
        return AssetGenerationService._copy_from_page(html) if html else []


    @staticmethod
    def _terms_from_page(html: str) -> list[str]:
        """The company's own short vocabulary: nav, capability names, section titles.

        A brand's nouns are short - "Deploy Studio", "MCP Protocol", "iNFT Asset
        Standard" - and `_copy_from_page` cannot see them, because it starts at eighteen
        characters and only reads h1, h2 and p. On a real page that removes the whole
        vocabulary while keeping the prose about it, which is how a system ends up
        knowing what a company sounds like and not what it makes.
        """
        if not html:
            return []
        body = re.sub(r"<(script|style|svg)[^>]*>.*?</\1>", " ", html,
                      flags=re.S | re.I)
        found: list[str] = []
        for tag in ("a", "h3", "h4", "li", "span"):
            for m in re.finditer(rf"<{tag}[^>]*>(.*?)</{tag}>", body, re.S | re.I):
                text = re.sub(r"<[^>]+>", " ", m.group(1))
                text = re.sub(r"\s+", " ", text).strip()
                # Long enough to be a name, short enough not to be a sentence, and it has
                # to contain a letter - a bare "2024" or "->" is not vocabulary.
                if 2 <= len(text) <= 34 and re.search(r"[A-Za-z]", text) \
                        and not text.lower().startswith("http"):
                    found.append(text)
        seen: set[str] = set()
        out: list[str] = []
        for term in found:
            key = term.lower()
            if key not in seen:
                seen.add(key)
                out.append(term)
        return out[:40]

    @staticmethod
    def _facts_from_page(html: str) -> list[dict]:
        """Numbers this company publishes about itself, each with the words beside it.

        Their page says "7 Live Agents" and "170+ Total Calls". Nothing read them, so a
        post naming a count could only get it from whoever wrote the headline - which is
        how a card went out saying seven when the real number had moved to six. A figure
        read off their own page is a fact with a source and a date; a figure written into
        a headline weeks ago is neither.

        Their numbered flow arrives through the same reader - "1 Deploy", "2 Mint iNFT",
        "3 Route" - because on the page it has the same shape. It is a sequence, not a
        statistic, and the labels say which is which.
        """
        if not html:
            return []
        body = re.sub(r"<(script|style|svg)[^>]*>.*?</\1>", " ", html,
                      flags=re.S | re.I)
        flat = re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", "\n", body))
        lines = [ln.strip() for ln in flat.split("\n") if ln.strip()]
        out: list[dict] = []
        for i, line in enumerate(lines[:-1]):
            if not re.fullmatch(r"[0-9][0-9,.]*\s*[+%kKmM]?", line):
                continue
            label = lines[i + 1]
            if 2 <= len(label) <= 40 and re.search(r"[A-Za-z]", label):
                out.append({"value": line, "label": label})
        return out[:12]

    @staticmethod
    def _copy_from_page(html: str) -> list[str]:
        """The sentences a company uses about itself, in the order the page puts them.

        A brand is not only a mark and three hexes. What a founder recognises as theirs is
        largely the nouns they chose for their own product, and those are the first thing a
        model drops when it does not have them in front of it.
        """
        if not html:
            return []
        body = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
        found: list[str] = []
        meta = re.search(
            r"""name=['"]description['"][^>]*content=['"]([^'"]{20,300})""", html, re.I)
        if meta:
            found.append(meta.group(1).strip())
        for tag in ("h1", "h2", "p"):
            for m in re.finditer(rf"<{tag}[^>]*>(.*?)</{tag}>", body, re.S | re.I):
                text = re.sub(r"<[^>]+>", " ", m.group(1))
                text = re.sub(r"\s+", " ", text).strip()
                if 18 <= len(text) <= 260:
                    found.append(text)
                if len(found) >= 14:
                    break
        seen: set[str] = set()
        out: list[str] = []
        for line in found:
            key = line.lower()[:60]
            if key not in seen:
                seen.add(key)
                out.append(line)
        return out[:10]

    @staticmethod
    def _close_hex(a: str, b: str, tol: int = 48) -> bool:
        try:
            ra = [int(a.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
            rb = [int(b.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
        except (ValueError, IndexError):
            return False
        return sum(abs(x - y) for x, y in zip(ra, rb)) <= tol

    @staticmethod
    def _palette_from_logo(logo_path) -> list[str]:
        """The chromatic colours a logo is painted in, most-used first.

        Neutrals are left out (backgrounds, outlines, anti-aliasing), as are colours
        covering too little of the mark to be deliberate. Never raises: a logo that is
        not a raster image (SVG, ICO) gives nothing, and the stylesheet palette stands.
        """
        try:
            import colorsys
            from PIL import Image
            with Image.open(logo_path) as im:
                im = im.convert("RGBA")
                im.thumbnail((160, 160))
                px = [p[:3] for p in im.getdata() if p[3] > 200]
        except Exception:
            return []
        buckets: dict = {}
        for r, g, b in px:
            _, sat, val = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if sat < 0.35 or val < 0.25:
                continue
            key = (r // 24, g // 24, b // 24)
            n, sr, sg, sb = buckets.get(key, (0, 0, 0, 0))
            buckets[key] = (n + 1, sr + r, sg + g, sb + b)
        total = len(px) or 1
        out: list[str] = []
        for n, sr, sg, sb in sorted(buckets.values(), reverse=True):
            if n / total < 0.03:
                break
            hexv = "#{:02x}{:02x}{:02x}".format(sr // n, sg // n, sb // n)
            if not any(AssetGenerationService._close_hex(hexv, o, 90) for o in out):
                out.append(hexv)
        return out[:4]

    @staticmethod
    def _palette_from_css(css: str) -> list[str]:
        """The brand colours a stylesheet actually repeats, strongest first.

        Greyscale is excluded on purpose. Every stylesheet is mostly greys - borders,
        shadows, text - and taking the most frequent hex would return #404040 for every
        company on the internet.
        """
        if not css:
            return []
        from collections import Counter
        counts = Counter(h.lower() for h in re.findall(r"#([0-9a-fA-F]{6})\b", css))
        scored: list[tuple[float, int, str]] = []
        for hexv, n in counts.items():
            r, g, b = (int(hexv[i:i + 2], 16) for i in (0, 2, 4))
            hi, lo = max(r, g, b), min(r, g, b)
            sat = 0 if hi == 0 else (hi - lo) / hi
            if sat < 0.18:
                continue
            scored.append((sat, n, "#" + hexv))
        scored.sort(key=lambda t: (t[1], t[0]), reverse=True)
        return [c for _, _, c in scored[:6]]

    def compose_branded_image(
        self,
        company_id: str,
        *,
        background_path: str | None = None,
        size: tuple[int, int] = (1200, 628),
        palette: list[str] | None = None,
        ground: str = "gradient",
        layout: str = "announcement",
        logo_path: str | None = None,
        kicker: str = "",
        headline: str = "",
        subline: str = "",
        accent_hex: str = "#ffffff",
        ground_hex: str = "",
        ink_hex: str = "",
        agent_role: str = "",
        department_id: str | None = None,
    ) -> dict:
        """Place the real logo and real type over a background - built, or supplied.

        ONE OF TWO COMPOSERS, AND THE SECOND CHOICE. render_art_direction does the same
        job as a web page and wins whenever chromium is available, because CSS can do
        things PIL cannot - a rule that sits tight under a word, a screenshot clipped into
        a device. This one needs no browser, which is why it is kept: it is what runs when
        the renderer is not installed.

        The choice is made in CreativeDesigner._before_dispatch, not here. A post written
        in chat goes through the renderer; do not test a change here and conclude the chat
        path is fixed - that mistake cost an afternoon.

        `background_path` is now optional, and that is the point. Given nothing, this draws
        a ground from the brand's own hexes in about a fifth of a second for nothing, and
        the result looks like a company's post rather than a picture a model made up. A
        generated background is still accepted for the cases that genuinely need imagery;
        it is simply no longer the only way to get a graphic.
        """
        try:
            from PIL import Image
            from app.services.content.brand_canvas import make_ground
            from app.services.content.brand_layouts import compose as place, LAYOUTS
        except Exception as e:
            return {"success": False, "error": f"imaging unavailable: {e}"}

        if background_path:
            try:
                canvas = Image.open(background_path).convert("RGBA")
            except Exception as e:
                return {"success": False, "error": f"background unreadable: {e}"}
        else:
            canvas = make_ground(size, palette or [], style=ground,
                                 ground=ground_hex)

        W, H = canvas.size
        logo_img = None
        if logo_path:
            try:
                logo_img = Image.open(logo_path).convert("RGBA")
                lw = int(W * 0.10)
                logo_img = logo_img.resize(
                    (lw, max(1, int(logo_img.height * lw / logo_img.width))), Image.LANCZOS)
            except Exception as e:
                log.warning(f"logo could not be composited: {e}")

        canvas = place(
            canvas,
            layout=layout if layout in LAYOUTS else "announcement",
            logo=logo_img, kicker=kicker, headline=headline, subline=subline,
            accent_hex=accent_hex,
            ink_hex=ink_hex,
            ground_hex=ground_hex,
        )

        asset_id = str(uuid.uuid4())
        base = _STORAGE_ROOT / company_id
        base.mkdir(parents=True, exist_ok=True)
        out_path = base / f"{asset_id}.png"
        canvas.convert("RGB").save(out_path, quality=95)

        self._save_to_db(
            asset_id=asset_id, company_id=company_id, asset_type="image",
            prompt=(headline or "")[:500], full_prompt=f"branded composite / {layout}",
            platform="general", style=f"branded-{layout}", dimensions=f"{W}x{H}",
            file_path=str(out_path), agent_role=agent_role,
            department_id=department_id, tags=["branded", "composite", layout],
        )
        return {"success": True, "asset_id": asset_id, "file_path": str(out_path),
                "width": W, "height": H, "logo_used": bool(logo_img),
                "layout": layout, "generated_background": bool(background_path)}

    #: The canvas every art direction was drawn against. Its pixel values - margins,
    #: type sizes, the 760 constant in the headline fit - only mean what they were meant
    #: to mean at this width, so the page is laid out here and scaled afterwards.
    _DESIGN_WIDTH = 1200

    def render_art_direction(
        self,
        company_id: str,
        *,
        direction: str = "editorial",
        width: int = 1200,
        height: int = 628,
        palette: list[str] | None = None,
        logo_path: str | None = None,
        screenshot_path: str | None = None,
        kicker: str = "",
        headline: str = "",
        subline: str = "",
        footer: str = "",
        eyebrow: str = "",
        composition_params: dict | None = None,
        photo_treatment: object | None = None,
        platform: str = "general",
        backdrop_asset_id: str = "",
        ground_hex: str = "",
        ink_hex: str = "",
        typeface: str = "",
        agent_role: str = "",
        department_id: str | None = None,
    ) -> dict:
        """Build a creative as a web page and photograph it.

        ONE OF TWO COMPOSERS, AND THE ONE THAT USUALLY RUNS. compose_branded_image does
        the same job with PIL and takes over only when chromium is unavailable. Everything
        a post gets in chat comes through here, because _before_dispatch sends
        design_creative this way whenever the renderer is up and a logo is on file.

        This is the path that stopped the output reading as generated. The PIL composer
        placed a mark and some words correctly and could go no further; a rule that sits
        tight under a word, a number bleeding off the frame, a screenshot clipped into a
        device - each is a line of CSS and a paragraph of geometry, and choosing the
        geometry every time is how five different layouts ended up feeling like one.
        """
        from app.services.content.art_directions import build, DIRECTIONS
        from app.services.content.html_render import render_html, renderer_available

        if not renderer_available():
            # request_image calls design_creative directly, so _before_dispatch never
            # reroutes to the PIL composer. Live: chromium missing, this returned
            # error, Quinn logged "picture not made", and the founder got a blank
            # CSS wash. The comment below this used to claim compose_branded_image
            # still works; it did not, because nothing called it.
            return self.compose_branded_image(
                company_id,
                background_path=screenshot_path or None,
                size=(width, height),
                palette=palette,
                logo_path=logo_path,
                kicker=kicker,
                headline=headline,
                subline=subline,
                ground_hex=ground_hex,
                ink_hex=ink_hex,
                agent_role=agent_role,
                department_id=department_id,
            )

        direction = direction if direction in DIRECTIONS else "editorial"

        # ONE RULER FOR EVERY PLATFORM. Every measurement in art_directions is an
        # absolute pixel value tuned against a 1200-wide canvas, and the viewport is
        # whatever the platform asks for - so the same margin was 6% of a LinkedIn card
        # and 4.5% of an X one, and the type covered 14.3% of the frame on LinkedIn and
        # 8% on X. Laying out at the design width and letting the browser scale the
        # result keeps the proportions the values were written for, at any aspect ratio,
        # without touching eighty-three of them.
        design_w = self._DESIGN_WIDTH
        design_h = max(1, round(design_w * height / max(width, 1)))
        # Same output pixels as before: the platform size at 2x.
        shot_scale = (width * 2) / design_w

        html = build(
            direction, width=design_w, height=design_h, palette=palette or [],
            logo_path=logo_path, screenshot_path=screenshot_path,
            kicker=kicker, headline=headline, subline=subline,
            footer=footer, eyebrow=eyebrow,
            composition_params=composition_params,
            photo_treatment=photo_treatment,
            ground=ground_hex, ink=ink_hex, typeface=typeface,
        )
        asset_id = str(uuid.uuid4())
        base = _STORAGE_ROOT / company_id
        out_path = base / f"{asset_id}.png"
        shot = render_html(html, out_path, width=design_w, height=design_h,
                           scale=shot_scale)
        if not shot.get("success"):
            return shot

        self._save_to_db(
            asset_id=asset_id, company_id=company_id, asset_type="image",
            prompt=(headline or "")[:500], full_prompt=f"art direction / {direction}",
            # THE PLATFORM IT WAS MADE FOR, not a constant. Recorded as "general", an
            # image made for an X post was indistinguishable from one made for LinkedIn -
            # so pairing each post with its own image had nothing to match on, and one
            # graphic was shown twice under two different captions.
            platform=(platform or "general").strip().lower() or "general",
            style=f"direction-{direction}",
            dimensions=f"{shot['width']}x{shot['height']}", file_path=str(out_path),
            agent_role=agent_role, department_id=department_id,
            # THE CLEAN LAYER THIS WAS BUILT ON. A finished creative carries a composited
            # logo and real type, so it can never be a style reference - handed one, the
            # generator paints the mark INTO the next picture. The backdrop underneath it
            # is the usable layer, and this is the only record of which one it was.
            tags=(["branded", "art-direction", direction]
                  + ([f"backdrop:{backdrop_asset_id}"] if backdrop_asset_id else [])),
        )
        return {"success": True, "asset_id": asset_id, "file_path": str(out_path),
                "direction": direction, "width": shot["width"], "height": shot["height"],
                "logo_used": bool(logo_path), "screenshot_used": bool(screenshot_path)}

    #: Read off the live page rather than guessed at. A selector invented from a
    #: description misses, and a miss costs a browser launch; the page is already open
    #: when the first shot is taken, so it says what it actually contains.
    _SECTIONS_JS = """
    () => {
      const flat = (s) => (s || "")
        .replaceAll(String.fromCharCode(10), " ")
        .replaceAll(String.fromCharCode(9), " ")
        .split(" ").filter((x) => x.length).join(" ").slice(0, 70);
      const cssPath = (el) => {
        if (el.id) return "#" + CSS.escape(el.id);
        const parts = [];
        let node = el;
        while (node && node.nodeType === 1 && parts.length < 5) {
          if (node.id) { parts.unshift("#" + CSS.escape(node.id)); break; }
          const tag = node.tagName.toLowerCase();
          if (tag === "html" || tag === "body") break;
          const sibs = Array.prototype.slice
            .call(node.parentNode ? node.parentNode.children : [])
            .filter((s) => s.tagName === node.tagName);
          const idx = sibs.indexOf(node) + 1;
          parts.unshift(sibs.length > 1 ? tag + ":nth-of-type(" + idx + ")" : tag);
          node = node.parentElement;
        }
        return parts.join(" > ");
      };
      const vw = document.documentElement.clientWidth;
      const seen = new Set();
      const out = [];
      document.querySelectorAll("section, article, main > div, [id]").forEach((el) => {
        const r = el.getBoundingClientRect();
        const h = el.scrollHeight || r.height;
        if (r.width < vw * 0.3 || h < 140 || h > 2400) return;
        const head = el.querySelector("h1, h2, h3");
        const label = flat((head && head.textContent) || el.getAttribute("aria-label"));
        if (!label || seen.has(label)) return;
        seen.add(label);
        out.push({ label: label, selector: cssPath(el) });
      });
      return out.slice(0, 10);
    }
    """

    def _shootable_sections(self, page) -> list[dict]:
        """What else on this page is worth a picture. Never fatal - it is a menu, not the shot."""
        try:
            return [s for s in (page.evaluate(self._SECTIONS_JS) or []) if s.get("selector")]
        except Exception as e:
            log.debug(f"section scan failed: {e}")
            return []


    def capture_site(self, url: str, out_path: str | Path, *,
                     width: int = 1440, height: int = 1180,
                     selector: str | None = None) -> dict:
        """Photograph a live page - the product's own UI, for a creative to sit beside.

        A real screenshot is the single change that makes a post read as a company's rather
        than a template's, and the browser that renders the creative can take one, so this
        costs nothing extra. The viewport is deliberately taller than a laptop's: shot at
        1440x900 the page came back 1.6:1 and the device frame it sits in is nearer 1.2:1,
        so filling the frame cropped the page and fitting it left a third of the frame
        empty. Matching the shape at capture time removes the choice. `networkidle` is deliberately not used: a page holding a wallet
        or socket connection never goes idle and the wait times out on a page that has in
        fact finished drawing.
        """
        try:
            from app.core.page_render import browser
            out = Path(out_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            with browser() as b:
                page = b.new_page(viewport={"width": width, "height": height},
                                  device_scale_factor=2)
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                # Long enough for the page's OWN data to arrive, not just its markup.
                # Shot after five seconds, an app whose counters load over the network came
                # back with spinners where the numbers should be - a screenshot of a
                # product mid-load is worse than no screenshot, because it says the product
                # is slow.
                page.wait_for_timeout(11000)
                # A site is not one picture. Shooting the viewport of the home page
                # was the only capture this had, so every product post came back with the
                # same image and the supply looked exhausted after one. A page carries a
                # leaderboard, a stats row, a single card, a pricing table - each a true
                # picture of the product and a different frame. Given a selector the shot
                # is that element; otherwise the viewport, plus a list of what else could
                # have been shot, so the next post need not repeat this one.
                target = page
                if selector:
                    el = page.query_selector(selector)
                    if el is None:
                        return {"success": False,
                                "error": f"nothing on the page matches {selector}. "
                                         "Capture it without a selector first - the "
                                         "result lists the sections that do exist."}
                    el.scroll_into_view_if_needed()
                    page.wait_for_timeout(700)
                    target = el
                target.screenshot(path=str(out))
                sections = self._shootable_sections(page)
            return {"success": True, "file_path": str(out),
                    "bytes": out.stat().st_size, "selector": selector,
                    "sections": sections}
        except Exception as e:
            log.warning(f"site capture failed for {url}: {e}")
            return {"success": False, "error": f"could not capture {url}: {e}"}

    # ── Video Generation (0G router, OpenAI Video API) ────────────────────────

    #: Poll ceiling. A 5s clip measured ~130s end to end; a 15s one is longer, and a job
    #: that has not finished by this point has gone wrong rather than gone slow.
    _VIDEO_POLL_SECONDS = 420
    _VIDEO_POLL_EVERY = 10

    def video_available(self) -> bool:
        """Whether a video can be generated at all. Cheap enough to ask before promising."""
        return bool(self._video_order())

    @staticmethod
    def _video_order() -> list[str]:
        # A Gemini key is not Veo: a project without video answers 404 to every Veo name, and
        # the founder was asked to approve a clip that could never be made.
        have = {"gemini": bool(veo_models()), "zerog": bool(ZEROG_API_KEY)}
        if VIDEO_PROVIDER in have:
            return [VIDEO_PROVIDER] if have[VIDEO_PROVIDER] else []
        return [p for p in ("gemini", "zerog") if have[p]]

    @staticmethod
    def _veo_aspect(platform: str, size: str) -> str:
        """Veo takes 16:9 or 9:16 only. Vertical where the feed is vertical."""
        low = f"{platform} {size}".lower()
        vertical = ("instagram", "reel", "story", "stories", "tiktok", "short", "9:16",
                    "vertical")
        return "9:16" if any(w in low for w in vertical) else "16:9"

    def _veo_video(self, prompt: str, seconds: int, aspect: str,
                   ref_bytes: bytes | None) -> tuple[bytes | None, dict, str]:
        """One clip from Veo on the Gemini API: start the job, poll it, download it.

        Returns (video bytes or None, meta, error). Veo 3.1 takes 4, 6 or 8 seconds and
        3.0 only 8, so the asked length is snapped rather than refused.
        """
        key = GEMINI_API_KEY or ""
        headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
        instance: dict = {"prompt": prompt.strip()}
        if ref_bytes:
            mime = "image/jpeg" if ref_bytes[:3] == b"\xff\xd8\xff" else "image/png"
            instance["image"] = {"bytesBase64Encoded": base64.b64encode(ref_bytes).decode(),
                                 "mimeType": mime}
        last = "no Veo model is available to this key"
        try:
            with httpx.Client(timeout=120, follow_redirects=True) as client:
                for model in _VEO_MODELS:
                    dur = 8 if "veo-3.0" in model else (4 if seconds <= 4 else 6 if seconds <= 6 else 8)
                    r = client.post(
                        f"{_GEMINI_API_BASE}/models/{model}:predictLongRunning",
                        headers=headers,
                        json={"instances": [instance],
                              "parameters": {"aspectRatio": aspect, "durationSeconds": dur}},
                    )
                    if r.status_code == 404:
                        last = f"{model} not available (404)"
                        log.warning(f"Veo model {model} not available - trying the next")
                        continue
                    if r.status_code >= 400:
                        return None, {"model": model}, f"Veo refused ({r.status_code}): {r.text[:200]}"
                    name = (r.json() or {}).get("name")
                    if not name:
                        return None, {"model": model}, f"Veo returned no job: {r.text[:200]}"

                    # Asynchronous with no callback, like 0G: wait for it.
                    waited, op = 0, {}
                    while waited < self._VIDEO_POLL_SECONDS:
                        time.sleep(self._VIDEO_POLL_EVERY)
                        waited += self._VIDEO_POLL_EVERY
                        p = client.get(f"{_GEMINI_API_BASE}/{name}", headers=headers)
                        if p.status_code == 200:
                            op = p.json() or {}
                            if op.get("done"):
                                break
                    meta = {"model": model, "seconds": dur}
                    if not op.get("done"):
                        return None, meta, f"Veo did not finish after {waited}s"
                    if op.get("error"):
                        return None, meta, f"Veo failed: {str(op['error'])[:200]}"
                    samples = (((op.get("response") or {}).get("generateVideoResponse") or {})
                               .get("generatedSamples") or [])
                    uri = ((samples[0] if samples else {}).get("video") or {}).get("uri")
                    if not uri:
                        return None, meta, ("Veo returned no video - the prompt was probably "
                                            "filtered by its safety check")
                    c = client.get(uri, headers={"x-goog-api-key": key})
                    if c.status_code != 200 or not c.content:
                        return None, meta, f"Veo video could not be downloaded ({c.status_code})"
                    return c.content, meta, ""
        except Exception as e:
            log.error(f"Veo generation failed: {e}")
            return None, {}, f"Veo generation failed: {e}"
        return None, {}, last

    def generate_video(
        self,
        company_id: str,
        *,
        prompt: str,
        seconds: int = 5,
        size: str = "720p",
        platform: str = "general",
        agent_role: str = "",
        department_id: str | None = None,
        tags: list[str] | None = None,
        reference_image_path: str | None = None,
    ) -> dict:
        """Generate a short video and store it beside the images.

        `reference_image_path` becomes the first frame, so a clip can continue the still
        that was already approved instead of inventing a second look for the same post.

        Returns the same shape as `generate_image` so callers do not need a second code
        path: success, asset_id, file_path, plus what it cost.
        """
        order = self._video_order()
        if not order:
            return {
                "success": False,
                "error": ("No video provider configured. Set GEMINI_API_KEY (Veo) or "
                          "ZEROG_API_KEY in .env."),
            }
        seconds = max(1, min(int(seconds or 5), 15))
        ref_bytes = self._read_image_bytes(reference_image_path)
        video_bytes, meta, errors, model_used = None, {}, [], ZEROG_VIDEO_MODEL
        for prov in order:
            if prov == "gemini":
                video_bytes, meta, err = self._veo_video(
                    prompt, seconds, self._veo_aspect(platform, size), ref_bytes)
            else:
                video_bytes, meta, err = self._zerog_video(prompt, seconds, size, ref_bytes)
            if video_bytes:
                model_used = meta.get("model") or model_used
                seconds = int(meta.get("seconds") or seconds)
                break
            errors.append(f"{prov}: {err}")
            log.warning(f"video provider {prov} produced nothing: {err}")
        if not video_bytes:
            return {"success": False, "error": "; ".join(errors)[:400]}
        return self._store_video(company_id, video_bytes, prompt=prompt, seconds=seconds,
                                 size=size, platform=platform, agent_role=agent_role,
                                 department_id=department_id, tags=tags,
                                 model=model_used, usage=(meta or {}).get("usage"))

    def _zerog_video(self, prompt: str, seconds: int, size: str,
                     ref_bytes: bytes | None) -> tuple[bytes | None, dict, str]:
        """One clip from 0G. Returns (video bytes or None, meta, error)."""
        headers = {"Authorization": f"Bearer {ZEROG_API_KEY}",
                   "Content-Type": "application/json"}
        body: dict = {"model": ZEROG_VIDEO_MODEL, "prompt": prompt.strip(),
                      "seconds": seconds, "size": size}
        if ref_bytes:
            try:
                raw = ref_bytes
                # An OBJECT, not a string. The router rejects a bare data URI with
                # "cannot unmarshal string into ... input_reference of type struct
                # { ImageURL string }" - found the first time this ran for real.
                body["input_reference"] = {
                    "image_url": "data:image/png;base64," + base64.b64encode(raw).decode()
                }
            except Exception as e:
                log.warning(f"video reference image unusable, going text-only: {e}")

        try:
            with httpx.Client(timeout=120) as client:
                r = client.post(f"{ZEROG_BASE_URL}/videos", headers=headers, json=body)
                if r.status_code != 200:
                    return None, {}, f"video request refused ({r.status_code}): {r.text[:200]}"
                job = r.json()
                job_id = job.get("id")
                if not job_id:
                    return None, {}, f"no job id in response: {str(job)[:200]}"

                # The job is asynchronous and there is no callback, so this waits.
                waited, status, meta = 0, job.get("status"), {}
                while waited < self._VIDEO_POLL_SECONDS and status not in (
                        "completed", "succeeded", "failed", "error"):
                    time.sleep(self._VIDEO_POLL_EVERY)
                    waited += self._VIDEO_POLL_EVERY
                    p = client.get(f"{ZEROG_BASE_URL}/videos/{job_id}", headers=headers)
                    if p.status_code != 200:
                        continue
                    meta = p.json()
                    status = meta.get("status")
                if status not in ("completed", "succeeded"):
                    return None, {}, f"video did not finish (status={status} after {waited}s)"

                c = client.get(f"{ZEROG_BASE_URL}/videos/{job_id}/content", headers=headers)
                if c.status_code != 200 or not c.content:
                    return None, {}, f"video finished but could not be downloaded ({c.status_code})"
                video_bytes = c.content
        except Exception as e:
            log.error(f"video generation failed: {e}")
            return None, {}, f"video generation failed: {e}"
        return video_bytes, {"model": ZEROG_VIDEO_MODEL, "usage": (meta or {}).get("usage")}, ""

    #: How far into a clip the poster may be looked for. Beyond this the clip is long and
    #: a third of the first 200 frames is still well into the shot.
    POSTER_SCAN_FRAMES = 201

    @classmethod
    def _poster_frame(cls, file_path):
        """The frame a third of the way into the clip, holding ONE frame at a time.

        This used to collect up to 201 decoded frames in a list to index into it: at
        720p that is ~550 MB, at 1080x1920 over a gigabyte, on an instance with 512 MB - a
        restart every time a video was made. Counting first and decoding again to the one
        frame wanted costs a second pass and almost no memory.
        """
        import imageio.v3 as _iio
        total = 0
        for total, _ in enumerate(_iio.imiter(str(file_path)), start=1):
            if total >= cls.POSTER_SCAN_FRAMES:
                break
        if not total:
            return None
        wanted = total // 3
        for i, frame in enumerate(_iio.imiter(str(file_path))):
            if i == wanted:
                return frame
        return None

    def _store_video(self, company_id: str, video_bytes: bytes, *, prompt: str,
                     seconds: int, size: str, platform: str, agent_role: str,
                     department_id: str | None, tags: list[str] | None, model: str,
                     usage=None) -> dict:
        """Write the clip, pull a poster frame, record it - whichever provider drew it."""
        asset_id = str(uuid.uuid4())
        base = _STORAGE_ROOT / company_id
        base.mkdir(parents=True, exist_ok=True)
        file_path = base / f"{asset_id}.mp4"
        file_path.write_bytes(video_bytes)
        log.info(f"Video stored: {file_path} ({len(video_bytes)} bytes, {seconds}s)")

        # EVERY VIDEO NEEDS A STILL. Without one there is nothing to show in chat, nothing
        # for a feed to use as a poster, and nothing the founder can look at before
        # spending a minute watching - so a generated clip arrived as a filename and
        # effectively could not be reviewed. The frame is taken a third of the way in
        # rather than at zero: the first frame of a push-in is the widest and dullest shot
        # in the clip, and on an image-to-video render it is just the reference still again.
        poster_path = None
        try:
            frame = self._poster_frame(file_path)
            if frame is not None:
                import imageio as _imageio
                poster_path = base / f"{asset_id}-poster.png"
                _imageio.imwrite(str(poster_path), frame)
        except Exception as e:
            log.warning(f"video poster could not be extracted: {e}")

        record = self._save_to_db(
            asset_id=asset_id, company_id=company_id, asset_type="video",
            prompt=prompt, full_prompt=prompt, platform=platform, style="video",
            dimensions=f"{size} / {seconds}s", file_path=str(file_path),
            agent_role=agent_role, department_id=department_id,
            tags=(tags or []) + ["video"],
        )
        return {
            "success": True,
            "asset_id": asset_id,
            "file_path": str(file_path),
            "poster_path": str(poster_path) if poster_path else None,
            "seconds": seconds,
            "size": size,
            "bytes": len(video_bytes),
            "model": model,
            "db_row": bool(record),
            # Carried so a caller can say what it cost rather than guessing.
            "usage": usage,
        }

    # ── Adapt / cutout / path helpers ─────────────────────────────────────────

    @staticmethod
    def _read_image_bytes(path: str | None) -> bytes | None:
        if not path:
            return None
        p = Path(path)
        if not p.is_file():
            return None
        try:
            return p.read_bytes()
        except Exception:
            return None

    def resolve_asset_file(self, rec: dict | None) -> Path | None:
        """Find the real file for a creative_assets row. Paths are stored both
        absolute and relative depending on when the asset was written."""
        if not rec:
            return None
        rel = rec.get("file_path") or ""
        if not rel:
            return None
        p = Path(rel)
        if p.is_file():
            return p
        backend_root = Path(__file__).resolve().parents[3]
        for cand in (backend_root / rel, Path(__file__).resolve().parents[2] / rel):
            if cand.is_file():
                return cand
        return None

    def get_company_asset(self, company_id: str, asset_id: str) -> dict | None:
        rec = self.get_asset(asset_id)
        if rec and rec.get("company_id") == company_id:
            return rec
        # get_asset is id-only; if the row exists for another company, refuse.
        if rec and rec.get("company_id") != company_id:
            return None
        try:
            result = (
                self._db.table("creative_assets").select("*")
                .eq("company_id", company_id).eq("id", asset_id)
                .limit(1).execute()
            )
            return (result.data or [None])[0]
        except Exception as e:
            log.warning(f"get_company_asset failed: {e}")
            return None

    def persist_image_bytes(
        self,
        company_id: str,
        image_bytes: bytes,
        *,
        prompt: str,
        platform: str,
        style: str,
        dimensions: str,
        agent_role: str = "",
        department_id: str | None = None,
        tags: list[str] | None = None,
    ) -> dict:
        asset_id = str(uuid.uuid4())
        file_path = self._store_image(company_id, asset_id, image_bytes)
        record = self._save_to_db(
            asset_id=asset_id,
            company_id=company_id,
            asset_type="image",
            prompt=prompt,
            full_prompt=prompt,
            platform=platform,
            style=style,
            dimensions=dimensions,
            file_path=str(file_path),
            agent_role=agent_role,
            department_id=department_id,
            tags=tags or [],
        )
        return {
            "success": True,
            "asset_id": asset_id,
            "file_path": str(file_path),
            "relative_path": f"storage/assets/{company_id}/{asset_id}.png",
            "platform": platform,
            "dimensions": dimensions,
            "db_record": record,
        }

    def adapt_existing_image(
        self,
        company_id: str,
        source_path: str,
        *,
        platform: str,
        dimensions: str,
        agent_role: str = "",
        department_id: str | None = None,
        source_asset_id: str = "",
    ) -> dict:
        """Deterministic Magic Resize — fit to the platform's pixels. No model.

        Default is contain+pad (Canva-style). Cover-crop is opt-in for photos
        with no designed type, because cropping a headline is how the last
        Playwright frames arrived sliced.
        """
        from app.services.content.image_adapt import adapt_image_bytes, parse_wxh

        parsed = parse_wxh(dimensions)
        if not parsed:
            return {"success": False, "error": f"unreadable dimensions: {dimensions}"}
        src = self._read_image_bytes(source_path)
        if not src:
            return {"success": False, "error": f"source image not readable: {source_path}"}
        try:
            out = adapt_image_bytes(src, parsed[0], parsed[1], mode="contain")
        except Exception as e:
            return {"success": False, "error": f"resize failed: {e}"}
        saved = self.persist_image_bytes(
            company_id, out,
            prompt=f"Adapted from {source_asset_id[:8] or 'source'} for {platform}",
            platform=platform, style="adapted", dimensions=dimensions,
            agent_role=agent_role, department_id=department_id,
            tags=["adapted", platform, source_asset_id[:8]] if source_asset_id else ["adapted", platform],
        )
        if source_asset_id:
            self.increment_reuse(source_asset_id)
        return saved

    def remove_background(
        self,
        company_id: str,
        source_path: str,
        *,
        studio_hex: str = "#F4F1EA",
        agent_role: str = "",
        department_id: str | None = None,
        source_asset_id: str = "",
        platform: str = "general",
    ) -> dict:
        """Cut the subject out and drop it on a clean studio ground."""
        from app.services.content.image_adapt import composite_on_studio, parse_wxh

        src = self._read_image_bytes(source_path)
        if not src:
            return {"success": False, "error": f"source image not readable: {source_path}"}

        cut = self._call_recraft_remove_background(src)
        if not cut:
            prompt = (
                "Remove the background completely. Keep the subject pixel-perfect and "
                "unchanged. Place it on a seamless studio backdrop, even lighting, no "
                "props, no text, no watermark, no other brands."
            )
            cut = self._call_gemini_image(
                prompt, "1:1", reference_bytes=src)
        if not cut:
            detail = getattr(self, "_last_image_error", None) or (
                "Background removal failed — Recraft and Gemini both returned nothing"
            )
            return {"success": False, "error": detail}

        try:
            finished = composite_on_studio(cut, studio_hex)
        except Exception:
            finished = cut

        dims = "1080x1080"
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(finished))
            dims = f"{im.width}x{im.height}"
        except Exception:
            parsed = parse_wxh("1080x1080")
            if parsed:
                dims = "1080x1080"

        saved = self.persist_image_bytes(
            company_id, finished,
            prompt=f"Product cutout on studio {studio_hex}",
            platform=platform, style="product-shot", dimensions=dims,
            agent_role=agent_role, department_id=department_id,
            tags=["cutout", "product_shot", source_asset_id[:8]] if source_asset_id else ["cutout", "product_shot"],
        )
        if source_asset_id:
            self.increment_reuse(source_asset_id)
        return saved

    def _store_image(self, company_id: str, asset_id: str, image_bytes: bytes) -> Path:
        """Store image bytes to disk and return file path."""
        base = _STORAGE_ROOT / company_id
        base.mkdir(parents=True, exist_ok=True)
        file_path = base / f"{asset_id}.png"
        file_path.write_bytes(image_bytes)
        log.info(f"Asset stored: {file_path} ({len(image_bytes)} bytes)")
        return file_path

    def _save_to_db(
        self,
        *,
        asset_id: str,
        company_id: str,
        asset_type: str,
        prompt: str,
        full_prompt: str,
        platform: str,
        style: str,
        dimensions: str,
        file_path: str,
        agent_role: str,
        department_id: str | None,
        tags: list[str],
    ) -> dict | None:
        """Persist asset metadata to the creative_assets table."""
        try:
            row = {
                "id": asset_id,
                "company_id": company_id,
                "asset_type": asset_type,
                "prompt": prompt[:500],
                "full_prompt": full_prompt[:1000],
                "platform": platform.lower(),
                "style": style,
                "dimensions": dimensions,
                "file_path": file_path,
                "agent_role": agent_role,
                "department_id": department_id,
                "tags": tags,
                "reuse_count": 0,
            }
            result = self._db.table("creative_assets").insert(row).execute()
            return result.data[0] if result.data else None
        except Exception as e:
            log.warning(f"Failed to save asset to DB: {e}")
            return None

    def increment_reuse(self, asset_id: str) -> None:
        """Increment the reuse counter when an asset is reused."""
        try:
            self._db.rpc("increment_asset_reuse", {"asset_id_param": asset_id}).execute()
        except Exception as e:
            log.warning(f"increment_reuse failed: {e}")
