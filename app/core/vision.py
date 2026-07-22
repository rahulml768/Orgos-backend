"""
Vision helper - describe/answer questions about an image using Gemini (which is
multimodal via its OpenAI-compatible endpoint). Used both to pre-process image
attachments into text (so the text-only agent loop and any delegated specialist
can act on them) and as an on-demand base tool for agents.

Gemini 2.5-flash is a "thinking" model, so give it enough tokens or it spends the
whole budget reasoning and returns empty text.
"""
from __future__ import annotations

import base64
import binascii

from app.core.gemini_client import get_gemini, GEMINI_MODEL
from app.core.logger import get_logger

log = get_logger(__name__)

DEFAULT_PROMPT = (
    "Describe this image in detail for a colleague who cannot see it. Capture any "
    "text/labels/numbers verbatim, the type of content (photo, chart, screenshot, "
    "document, diagram), and anything decision-relevant. If it's a chart or table, "
    "report the actual data. Be concise but complete."
)


def _to_data_url(image: str) -> str | None:
    """Accept a data URL, an http(s) URL, or raw base64 → normalise to something
    the OpenAI-compatible image_url field accepts. Returns None if unusable."""
    s = (image or "").strip()
    if not s:
        return None
    if s.startswith("data:") or s.startswith("http://") or s.startswith("https://"):
        return s
    # Assume raw base64 → default to png (Gemini sniffs the actual bytes anyway).
    try:
        base64.b64decode(s, validate=True)
    except (binascii.Error, ValueError):
        return None
    return f"data:image/png;base64,{s}"


def describe_image(image: str, question: str | None = None) -> str:
    """Return a text description/answer for an image (data URL, URL, or base64).
    Never raises - returns a short error note the caller can surface instead."""
    url = _to_data_url(image)
    if not url:
        return "[Could not read the image - unsupported or empty data.]"
    prompt = (question or "").strip() or DEFAULT_PROMPT
    try:
        resp = get_gemini().chat.completions.create(
            model=GEMINI_MODEL,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": url}},
                ],
            }],
            temperature=0,
            max_tokens=1200,
        )
        text = (resp.choices[0].message.content or "").strip()
        return text or "[The image could not be interpreted.]"
    except Exception as e:
        log.warning(f"describe_image failed: {e}")
        return "[Image analysis is temporarily unavailable.]"
