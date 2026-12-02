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

from app.core.gemini_client import get_gemini, GEMINI_MODEL, gemini_is_resting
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


def describe_image(image: str, question: str | None = None, *, max_tokens: int = 1200,
                   references: list[str] | None = None) -> str:
    """Return a text description/answer for an image (data URL, URL, or base64).
    `references` are further images sent after it, for the question to compare against.
    Never raises - returns a short error note the caller can surface instead."""
    url = _to_data_url(image)
    if not url:
        return "[Could not read the image - unsupported or empty data.]"
    prompt = (question or "").strip() or DEFAULT_PROMPT
    content = [{"type": "text", "text": prompt},
               {"type": "image_url", "image_url": {"url": url}}]
    for ref in references or []:
        ref_url = _to_data_url(ref)
        if ref_url:
            content.append({"type": "image_url", "image_url": {"url": ref_url}})
    messages = [{"role": "user", "content": content}]

    # ONE PROVIDER MEANT ONE POINT OF FAILURE, AND IT FAILED QUIETLY. This returned a
    # placeholder sentence on any error, and the designer's QA pass - which generates a
    # creative, describes it, and judges what it sees - went on to judge that sentence.
    # A check that cannot see is worse than no check, because it reports a verdict.
    attempts = []
    if not gemini_is_resting():
        attempts.append(("gemini", _describe_gemini))
    attempts.append(("0G", _describe_zerog))
    last = ""
    for name, fn in attempts:
        try:
            text = (fn(messages, max_tokens) or "").strip()
            if text:
                if name != attempts[0][0]:
                    log.info(f"describe_image answered by {name}")
                return text
            last = f"{name} returned nothing"
        except Exception as e:
            last = f"{name}: {e}"
            log.warning(f"describe_image via {name} failed: {str(e)[:150]}")
    log.error(f"describe_image: no vision provider answered ({last[:150]})")
    return "[Image analysis is temporarily unavailable.]"


def _describe_gemini(messages: list, max_tokens: int = 1200) -> str:
    # A thinking model spends much of this before it answers; a caller that asks for a
    # long structured reply (every word read off a busy graphic) passes more.
    resp = get_gemini().chat.completions.create(
        model=GEMINI_MODEL, messages=messages, temperature=0, max_tokens=max_tokens)
    return resp.choices[0].message.content or ""


def _describe_zerog(messages: list, max_tokens: int = 1200) -> str:
    """The 0G router's vision model - the second pair of eyes."""
    from app.core.config import (ZEROG_BASE_URL, ZEROG_LLM_API_KEY,
                                 ZEROG_VISION_MODEL)
    if not ZEROG_LLM_API_KEY:
        raise RuntimeError("no 0G chat key configured")
    import httpx
    r = httpx.post(
        f"{ZEROG_BASE_URL}/chat/completions", timeout=25,
        headers={"Authorization": f"Bearer {ZEROG_LLM_API_KEY}",
                 "Content-Type": "application/json"},
        json={"model": ZEROG_VISION_MODEL, "messages": messages,
              "temperature": 0, "max_tokens": max_tokens},
    )
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code} {r.text[:160]}")
    return r.json()["choices"][0]["message"].get("content") or ""
