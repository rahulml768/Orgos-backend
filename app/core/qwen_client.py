"""
Qwen client (Alibaba DashScope, OpenAI-compatible) using httpx — no new packages.
Interface matches the Groq/DeepSeek clients so the runtime can swap to it via
LLM_PROVIDER=qwen.

Qwen supports multi-turn function/tool calling cleanly (unlike Gemini's OpenAI-compat
shim, which drops thought_signature and 400s on the second tool turn). Cheapest tier is
the "flash" family; the exact model is configurable via QWEN_MODEL.
"""
from __future__ import annotations

import json
import httpx

from app.core.config import QWEN_API_KEY, QWEN_MODEL, QWEN_BASE_URL
from app.core.logger import get_logger
from app.core.gemini_client import _Completion, _StreamChunk

log = get_logger(__name__)

_QWEN_URL = f"{QWEN_BASE_URL.rstrip('/')}/chat/completions"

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
        "Authorization": f"Bearer {QWEN_API_KEY or ''}",
    }


# ── Sync client ───────────────────────────────────────────────────────────────

class _CompletionsSync:
    def create(
        self,
        model=None,
        messages=None,
        temperature=0.4,
        max_tokens=500,
        tools=None,
        tool_choice=None,
        **_,
    ) -> _Completion:
        payload = _build(model or QWEN_MODEL, messages or [], temperature, max_tokens,
                         tools, tool_choice)
        with httpx.Client(timeout=90) as c:
            res = c.post(_QWEN_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            log.error(f"Qwen error {res.status_code}: {res.text[:300]}")
            res.raise_for_status()
        data = res.json()
        choices = data.get("choices", [])
        if choices:
            c0 = choices[0].get("message", {})
            tc_count = len(c0.get("tool_calls") or [])
            finish = choices[0].get("finish_reason", "?")
            log.info(f"Qwen sync OK (model={model or QWEN_MODEL}) tool_calls={tc_count} "
                     f"finish={finish}")
        else:
            log.warning(f"Qwen sync OK but EMPTY choices")
        return _Completion(data)


class _ChatSync:
    completions = _CompletionsSync()


class QwenSyncClient:
    chat = _ChatSync()


# ── Async client ──────────────────────────────────────────────────────────────

class _CompletionsAsync:
    async def create(
        self,
        model=None,
        messages=None,
        temperature=0.4,
        max_tokens=500,
        tools=None,
        tool_choice=None,
        stream=False,
        **_,
    ):
        if stream:
            return self._stream(model or QWEN_MODEL, messages or [], temperature,
                                max_tokens, tools, tool_choice)
        payload = _build(model or QWEN_MODEL, messages or [], temperature, max_tokens,
                         tools, tool_choice)
        async with httpx.AsyncClient(timeout=90) as c:
            res = await c.post(_QWEN_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            log.error(f"Qwen error {res.status_code}: {res.text[:300]}")
            res.raise_for_status()
        log.info(f"Qwen async call OK (model={model or QWEN_MODEL})")
        return _Completion(res.json())

    def _stream(self, model, messages, temperature, max_tokens, tools, tool_choice):
        async def _gen():
            payload = _build(model, messages, temperature, max_tokens, tools, tool_choice)
            payload["stream"] = True
            async with httpx.AsyncClient(timeout=90) as client:
                async with client.stream("POST", _QWEN_URL, headers=_headers(),
                                         json=payload) as resp:
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        log.error(f"Qwen stream error {resp.status_code}: {body[:300]}")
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


class QwenAsyncClient:
    chat = _ChatAsync()


# ── Accessors ─────────────────────────────────────────────────────────────────

def get_qwen() -> QwenSyncClient:
    global _sync_instance
    if _sync_instance is None:
        if not QWEN_API_KEY:
            raise RuntimeError("QWEN_API_KEY not set in .env")
        _sync_instance = QwenSyncClient()
    return _sync_instance


def get_async_qwen() -> QwenAsyncClient:
    global _async_instance
    if _async_instance is None:
        if not QWEN_API_KEY:
            raise RuntimeError("QWEN_API_KEY not set in .env")
        _async_instance = QwenAsyncClient()
    return _async_instance
