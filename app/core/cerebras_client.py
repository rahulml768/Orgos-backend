"""
Cerebras client (OpenAI-compatible) using httpx — no new packages needed.
Interface matches the Groq/Gemini/DeepSeek clients so the agent runtime can swap
to it transparently via LLM_PROVIDER=cerebras.

Cerebras Cloud inference is extremely fast (sub-100ms for typical tool-calling
turns in testing). gpt-oss-120b is a reasoning model like DeepSeek V4 — it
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
# Cerebras returns the standard OpenAI response shape, so reuse the same
# lightweight response shims the Gemini client already defines.
from app.core.gemini_client import _Completion, _StreamChunk

log = get_logger(__name__)

_CEREBRAS_URL = "https://api.cerebras.ai/v1/chat/completions"
# Overridable via CEREBRAS_MODEL in .env. gpt-oss-120b is the strongest tool-caller in
# the account's available set (llama-4-scout is not available on this key).
CEREBRAS_MODEL = os.getenv("CEREBRAS_MODEL", "gpt-oss-120b").strip()

_sync_instance = None
_async_instance = None


def _build(model, messages, temperature, max_tokens, tools, tool_choice) -> dict:
    p: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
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
        **_,
    ) -> _Completion:
        payload = _build(model, messages or [], temperature, max_tokens, tools, tool_choice)
        with httpx.Client(timeout=90) as c:
            res = c.post(_CEREBRAS_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            log.error(f"Cerebras error {res.status_code}: {res.text[:300]}")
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
        **_,
    ):
        if stream:
            return self._stream(model, messages or [], temperature, max_tokens, tools, tool_choice)
        payload = _build(model, messages or [], temperature, max_tokens, tools, tool_choice)
        async with httpx.AsyncClient(timeout=90) as c:
            res = await c.post(_CEREBRAS_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            log.error(f"Cerebras error {res.status_code}: {res.text[:300]}")
            res.raise_for_status()
        log.info(f"Cerebras async call OK (model={model})")
        return _Completion(res.json())

    def _stream(self, model, messages, temperature, max_tokens, tools, tool_choice):
        """Async generator yielding _StreamChunk objects (matches Groq's stream)."""
        async def _gen():
            payload = _build(model, messages, temperature, max_tokens, tools, tool_choice)
            payload["stream"] = True
            async with httpx.AsyncClient(timeout=90) as client:
                async with client.stream("POST", _CEREBRAS_URL, headers=_headers(), json=payload) as resp:
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        log.error(f"Cerebras stream error {resp.status_code}: {body[:300]}")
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
