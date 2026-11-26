"""
Cerebras client (OpenAI-compatible) using httpx - no new packages needed.
Interface matches the Groq/Gemini/DeepSeek clients so the agent runtime can swap
to it transparently via LLM_PROVIDER=cerebras.

Cerebras Cloud inference is extremely fast (sub-100ms for typical tool-calling
turns in testing). gpt-oss-120b is a reasoning model like DeepSeek V4 - it
returns a separate "reasoning" field alongside "content"/"tool_calls", but
(unlike DeepSeek) it does NOT require that reasoning be echoed back on the next
turn, so no special message pre-processing is needed here.
"""
from __future__ import annotations

import json
import httpx

import os

from app.core.config import CEREBRAS_API_KEY
from app.core.logger import get_logger
from app.core.provider_rest import note_refusal, refuse_if_resting
# Cerebras returns the standard OpenAI response shape, so reuse the same
# lightweight response shims the Gemini client already defines.
from app.core.gemini_client import _Completion, _StreamChunk

log = get_logger(__name__)

#: The endpoint, overridable. Cerebras' own is the default and nothing changes without
#: CEREBRAS_URL being set - but every OpenAI-compatible host speaks this exact shape, so a
#: spent quota (Cerebras answers 402 when the account runs dry) stops being a dead end:
#: point this at another host and the same payloads, the same parsing and the same
#: fallback chain keep working.
_CEREBRAS_URL = os.getenv(
    "CEREBRAS_URL", "https://api.cerebras.ai/v1/chat/completions").strip()
# Overridable via CEREBRAS_MODEL in .env. gpt-oss-120b is the strongest tool-caller in
# the account's available set (llama-4-scout is not available on this key).
CEREBRAS_MODEL = os.getenv("CEREBRAS_MODEL", "gpt-oss-120b").strip()

_sync_instance = None
_async_instance = None


def _build(model, messages, temperature, max_tokens, tools, tool_choice,
           reasoning_effort=None) -> dict:
    p: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    # gpt-oss thinks inside the SAME budget it answers from, so this is not a quality
    # dial, it is an allocation one. Measured on a 1370-word copy-edit: the default
    # spent 10,630 characters reasoning about a mechanical rewrite, while "low" did the
    # identical job on 200 and left the whole budget for output. Left unset, long
    # rewrites lose their tail to deliberation nobody asked for, and short judgement
    # calls get less thought than they deserve.
    if reasoning_effort:
        # gpt-oss-120b's chat template applies ONLY low/medium/high. The request schema
        # also advertises "none", but it 400s at template time ("Unsupported reasoning
        # effort: none") - so it is NOT usable here. Other stacks (and our own call sites)
        # speak OpenAI's "minimal", which Cerebras also rejects. Clamp at the boundary so
        # no caller can break the request: "minimal"/"none"/anything unknown -> "low".
        _VALID = {"low", "medium", "high"}
        eff = str(reasoning_effort).strip().lower()
        p["reasoning_effort"] = eff if eff in _VALID else "low"
    if tools:
        p["tools"] = tools
        if tool_choice and tool_choice != "none":
            p["tool_choice"] = tool_choice
    return p


def _headers() -> dict:
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {CEREBRAS_API_KEY or ''}",
    }


# ── Sync client ───────────────────────────────────────────────────────────────

class _CompletionsSync:
    def create(
        self,
        model=CEREBRAS_MODEL,
        messages=None,
        temperature=0.4,
        max_tokens=500,
        tools=None,
        tool_choice=None,
        reasoning_effort=None,
        **_,
    ) -> _Completion:
        refuse_if_resting("cerebras")
        payload = _build(model, messages or [], temperature, max_tokens, tools,
                         tool_choice, reasoning_effort)
        with httpx.Client(timeout=90) as c:
            res = c.post(_CEREBRAS_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            note_refusal("cerebras", res.status_code, res.text)
            log.error(f"Cerebras error {res.status_code} model={model}: {res.text[:300]}")
            res.raise_for_status()
        data = res.json()
        choices = data.get("choices", [])
        if choices:
            c0 = choices[0].get("message", {})
            tc_count = len(c0.get("tool_calls") or [])
            has_text = bool((c0.get("content") or "").strip())
            finish = choices[0].get("finish_reason", "?")
            log.info(f"Cerebras sync OK (model={model}) tool_calls={tc_count} "
                     f"has_text={has_text} finish={finish}")
        else:
            log.warning(f"Cerebras sync OK (model={model}) but EMPTY choices")
        return _Completion(data)


class _ChatSync:
    completions = _CompletionsSync()


class CerebrasSyncClient:
    chat = _ChatSync()


# ── Async client ──────────────────────────────────────────────────────────────

class _CompletionsAsync:
    async def create(
        self,
        model=CEREBRAS_MODEL,
        messages=None,
        temperature=0.4,
        max_tokens=500,
        tools=None,
        tool_choice=None,
        stream=False,
        reasoning_effort=None,
        **_,
    ):
        if stream:
            return self._stream(model, messages or [], temperature, max_tokens, tools,
                                tool_choice, reasoning_effort)
        refuse_if_resting("cerebras")
        payload = _build(model, messages or [], temperature, max_tokens, tools,
                         tool_choice, reasoning_effort)
        async with httpx.AsyncClient(timeout=90) as c:
            res = await c.post(_CEREBRAS_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            note_refusal("cerebras", res.status_code, res.text)
            log.error(f"Cerebras error {res.status_code} model={model}: {res.text[:300]}")
            res.raise_for_status()
        log.info(f"Cerebras async call OK (model={model})")
        return _Completion(res.json())

    def _stream(self, model, messages, temperature, max_tokens, tools, tool_choice,
                reasoning_effort=None):
        """Async generator yielding _StreamChunk objects (matches Groq's stream)."""
        async def _gen():
            refuse_if_resting("cerebras")
            payload = _build(model, messages, temperature, max_tokens, tools,
                             tool_choice, reasoning_effort)
            payload["stream"] = True
            async with httpx.AsyncClient(timeout=90) as client:
                async with client.stream("POST", _CEREBRAS_URL, headers=_headers(), json=payload) as resp:
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        note_refusal("cerebras", resp.status_code, body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body))
                        log.error(f"Cerebras stream error {resp.status_code} model={model}: {body[:300]}")
                        resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data = line[6:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            yield _StreamChunk(json.loads(data))
                        except (json.JSONDecodeError, KeyError):
                            continue
        return _gen()


class _ChatAsync:
    completions = _CompletionsAsync()


class CerebrasAsyncClient:
    chat = _ChatAsync()


# ── Accessors ─────────────────────────────────────────────────────────────────

def get_cerebras() -> CerebrasSyncClient:
    global _sync_instance
    if _sync_instance is None:
        if not CEREBRAS_API_KEY:
            raise RuntimeError("CEREBRAS_API_KEY not set in .env")
        _sync_instance = CerebrasSyncClient()
    return _sync_instance


def get_async_cerebras() -> CerebrasAsyncClient:
    global _async_instance
    if _async_instance is None:
        if not CEREBRAS_API_KEY:
            raise RuntimeError("CEREBRAS_API_KEY not set in .env")
        _async_instance = CerebrasAsyncClient()
    return _async_instance
