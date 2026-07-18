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
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx

from app.core.config import (
    GEMINI_API_KEY, HF_TOKEN, IMAGE_PROVIDER, HF_IMAGE_MODEL,
    RECRAFT_API_KEY, RECRAFT_STYLE,
)
from app.core.logger import get_logger

log = get_logger(__name__)

_STORAGE_ROOT = Path(__file__).resolve().parents[2] / "storage" / "assets"
_IMAGEN_URL = "https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict"
_GEMINI_IMAGE_URL_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_IMAGE_MODEL = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")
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
# Recraft only accepts sizes from a fixed list — pick the one closest to each ratio.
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
    ) -> dict:
        """Generate an image and store it.

        Provider order (IMAGE_PROVIDER=auto): Recraft V3 if RECRAFT_API_KEY is set (the
        quality tier), else Hugging Face, else Gemini Imagen.
        """
        # `dimensions` was only ever stored as metadata — the shape actually generated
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
                    "No image provider configured. Set RECRAFT_API_KEY (best quality — "
                    "recraft.ai), or HF_TOKEN (free tier at "
                    "huggingface.co/settings/tokens), or GEMINI_API_KEY in .env"
                ),
            }

        full_prompt = self._build_image_prompt(prompt, style, platform, context)

        # Each provider falls back down the chain, never up: dropping from Recraft to the
        # free 4-step model is a visible quality cliff, so it only happens if Recraft
        # actually failed — never as a silent default.
        image_bytes = None
        if provider == "recraft":
            image_bytes = self._call_recraft(full_prompt, aspect_ratio, style)
            if not image_bytes and HF_TOKEN and IMAGE_PROVIDER == "auto":
                log.warning("Recraft failed — falling back to Hugging Face (lower quality)")
                image_bytes = self._call_huggingface(full_prompt, aspect_ratio)
        elif provider == "huggingface":
            image_bytes = self._call_huggingface(full_prompt, aspect_ratio)
            if not image_bytes and GEMINI_API_KEY and IMAGE_PROVIDER == "auto":
                log.info("HF image failed — falling back to Gemini")
                image_bytes = self._call_gemini_image(full_prompt, aspect_ratio)
        else:
            # generateContent first: the Imagen :predict models are closed to new keys.
            image_bytes = self._call_gemini_image(full_prompt, aspect_ratio)
            if not image_bytes:
                image_bytes = self._call_imagen(full_prompt, aspect_ratio)
            if not image_bytes and HF_TOKEN and IMAGE_PROVIDER == "auto":
                log.info("Imagen failed — falling back to Hugging Face")
                image_bytes = self._call_huggingface(full_prompt, aspect_ratio)

        if not image_bytes:
            detail = getattr(self, "_last_image_error", None) or "Image generation failed"
            return {"success": False, "error": detail}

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

    @staticmethod
    def _resolve_image_provider() -> str | None:
        if IMAGE_PROVIDER == "recraft":
            return "recraft" if RECRAFT_API_KEY else None
        if IMAGE_PROVIDER == "huggingface":
            return "huggingface" if HF_TOKEN else None
        if IMAGE_PROVIDER == "gemini":
            return "gemini" if GEMINI_API_KEY else None
        # auto — best available first. Gemini outranks HF because HF's free inference
        # provider no longer serves image models at all (410 deprecated), so trying it
        # first only buys two timeouts before the same fallback.
        if RECRAFT_API_KEY:
            return "recraft"
        if GEMINI_API_KEY:
            return "gemini"
        if HF_TOKEN:
            return "huggingface"
        if GEMINI_API_KEY:
            return "gemini"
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
        # Decks, social graphics, brand visuals — what this product actually makes.
        return RECRAFT_STYLE or "digital_illustration"

    def _call_recraft(
        self, prompt: str, aspect_ratio: str = "1:1", style: str = "",
    ) -> bytes | None:
        """Recraft V3 — design-grade images with legible text."""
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
                # Recraft hands back a URL, not bytes — fetch it so the asset is stored
                # locally like every other provider's (their URLs expire).
                img = client.get(data[0]["url"])
                img.raise_for_status()
                self._last_image_error = None
                return img.content
        except Exception as e:
            self._last_image_error = f"Recraft request failed: {e}"
            log.error(self._last_image_error)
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
        """Hugging Face Inference API — free monthly credits on HF account."""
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

    def _build_image_prompt(self, prompt: str, style: str, platform: str, context: str) -> str:
        """Enhance the prompt with style and platform-specific guidance."""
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
        if platform:
            parts.append(f"Composed for {platform.replace('_', ' ')} placement.")
        if context:
            parts.append(context)
        parts.append(
            "High quality, professional. Render only the ad's own copy as text — never draw "
            "platform names, technical labels, watermarks, or logos of the ad network."
        )
        return " ".join(parts)

    def _call_gemini_image(self, prompt: str, aspect_ratio: str = "1:1") -> bytes | None:
        """Generate via Gemini's image model (generateContent, inline image parts).

        The Imagen `:predict` models are closed to new API keys, so this is the path
        that actually works with an AI Studio key.
        """
        key = GEMINI_API_KEY or ""
        if not key:
            return None

        url = f"{_GEMINI_IMAGE_URL_BASE}/{GEMINI_IMAGE_MODEL}:generateContent"
        ratio = _gemini_aspect(aspect_ratio)

        try:
            with httpx.Client(timeout=120) as client:
                resp = client.post(
                    url,
                    headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"imageConfig": {"aspectRatio": ratio}},
                    },
                )

            if resp.status_code >= 400:
                detail = resp.text[:200]
                log.error(f"Gemini image API error {resp.status_code}: {detail}")
                self._last_image_error = f"Gemini image generation failed ({resp.status_code}): {detail}"
                return None

            for part in (
                (resp.json().get("candidates") or [{}])[0].get("content", {}).get("parts") or []
            ):
                data = (part.get("inlineData") or {}).get("data")
                if data:
                    return base64.b64decode(data)

            log.warning("Gemini image returned no inline image data")
            self._last_image_error = "Gemini image model returned no image (prompt may have been blocked)"
            return None

        except Exception as e:
            log.error(f"Gemini image generation failed: {e}")
            self._last_image_error = f"Gemini image generation failed: {e}"
            return None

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
