"""
Asset Generation & Storage Service.

Handles:
- AI image generation (Gemini Imagen 3)
- Asset storage on disk (storage/assets/{company_id}/)
- Database tracking (creative_assets table) for reuse
- Memory integration so agents can recall past visuals

Generated assets are stored both as files and tracked in DB with metadata
(prompt, style, platform, dimensions) so they can be searched and reused.
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx

from app.core.config import GEMINI_API_KEY
from app.core.logger import get_logger

log = get_logger(__name__)

_STORAGE_ROOT = Path(__file__).resolve().parents[2] / "storage" / "assets"
_IMAGEN_URL = "https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict"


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
        aspect_ratio: str = "1:1",
        agent_role: str = "",
        department_id: str | None = None,
        tags: list[str] | None = None,
        context: str = "",
    ) -> dict:
        """Generate an image using Gemini Imagen and store it.

        Returns asset metadata dict with file path, URL, and DB record ID.
        """
        if not GEMINI_API_KEY:
            return {"success": False, "error": "GEMINI_API_KEY not configured"}

        full_prompt = self._build_image_prompt(prompt, style, platform, context)

        image_bytes = self._call_imagen(full_prompt, aspect_ratio)
        if not image_bytes:
            return {"success": False, "error": "Image generation failed"}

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
            parts.append(f"Optimized for {platform} social media.")
        if context:
            parts.append(context)
        parts.append("No text in the image unless specifically requested. High quality, professional.")
        return " ".join(parts)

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
