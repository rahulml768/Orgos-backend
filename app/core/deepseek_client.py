"""
DeepSeek client (OpenAI-compatible) using httpx - no new packages needed.
Interface matches the Groq/Gemini clients so the agent runtime can swap to it
transparently via LLM_PROVIDER=deepseek.

NOTE: deepseek-chat (V3) supports function/tool calling - keep the tool-driven
agents on it. deepseek-reasoner (R1) does NOT support tools, so don't point the
orchestration at it.
"""
from __future__ import annotations

import json
import httpx

from app.core.config import DEEPSEEK_API_KEY
from app.core.logger import get_logger
# DeepSeek returns the standard OpenAI response shape, so we reuse the same
# lightweight response shims the Gemini client already defines.
from app.core.gemini_client import _Completion, _StreamChunk

log = get_logger(__name__)

_DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions"
# V4 Flash: tool calls + cheapest tier. Legacy deepseek-chat maps here until Jul 2026.
DEEPSEEK_MODEL = "deepseek-v4-flash"

_sync_instance = None
_async_instance = None


def prepare_deepseek_messages(messages: list | None) -> list:
    """V4 thinking mode requires reasoning_content on assistant turns with tool_calls."""
    out: list = []
    for m in messages or []:
        if not isinstance(m, dict):
            out.append(m)
            continue
        msg = dict(m)
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            msg.setdefault("reasoning_content", "")
        out.append(msg)
    return out


def _build(model, messages, temperature, max_tokens, tools, tool_choice,
           thinking: bool | None = None) -> dict:
    p: dict = {
        "model": model,
        "messages": prepare_deepseek_messages(messages),
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if thinking is False:
        # V4 thinks before it writes by default: 1,087 reasoning tokens for a 140-token
        # paragraph. Long prose asks it not to, or the article is cut off mid-sentence.
        p["thinking"] = {"type": "disabled"}
    if tools:
        p["tools"] = tools
        # V4 thinking mode rejects tool_choice="required" and function-specific choices.
        if tool_choice == "auto":
            p["tool_choice"] = "auto"
    return p


def _headers() -> dict:
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {DEEPSEEK_API_KEY or ''}",
    }


# ── Sync client ───────────────────────────────────────────────────────────────

class _CompletionsSync:
    def create(
        self,
        model=DEEPSEEK_MODEL,
        messages=None,
        temperature=0.4,
        max_tokens=500,
        tools=None,
        tool_choice=None,
        thinking=None,
        **_,
    ) -> _Completion:
        payload = _build(model, messages or [], temperature, max_tokens, tools, tool_choice,
                         thinking)
        with httpx.Client(timeout=90) as c:
            res = c.post(_DEEPSEEK_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            log.error(f"DeepSeek error {res.status_code}: {res.text[:300]}")
            res.raise_for_status()
        data = res.json()
        choices = data.get("choices", [])
        if choices:
            c0 = choices[0].get("message", {})
            tc_count = len(c0.get("tool_calls") or [])
            has_text = bool((c0.get("content") or "").strip())
            finish = choices[0].get("finish_reason", "?")
            log.info(f"DeepSeek sync OK (model={model}) tool_calls={tc_count} "
                     f"has_text={has_text} finish={finish}")
        else:
            log.warning(f"DeepSeek sync OK (model={model}) but EMPTY choices")
        return _Completion(data)


class _ChatSync:
    completions = _CompletionsSync()


class DeepSeekSyncClient:
    chat = _ChatSync()


# ── Async client ──────────────────────────────────────────────────────────────

class _CompletionsAsync:
    async def create(
        self,
        model=DEEPSEEK_MODEL,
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
            res = await c.post(_DEEPSEEK_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            log.error(f"DeepSeek error {res.status_code}: {res.text[:300]}")
            res.raise_for_status()
        log.info(f"DeepSeek async call OK (model={model})")
        return _Completion(res.json())

    def _stream(self, model, messages, temperature, max_tokens, tools, tool_choice):
        """Async generator yielding _StreamChunk objects (matches Groq's stream)."""
        async def _gen():
            payload = _build(model, messages, temperature, max_tokens, tools, tool_choice)
            payload["stream"] = True
            async with httpx.AsyncClient(timeout=90) as client:
                async with client.stream("POST", _DEEPSEEK_URL, headers=_headers(), json=payload) as resp:
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        log.error(f"DeepSeek stream error {resp.status_code}: {body[:300]}")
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


class DeepSeekAsyncClient:
    chat = _ChatAsync()


# ── Accessors ─────────────────────────────────────────────────────────────────

def get_deepseek() -> DeepSeekSyncClient:
    global _sync_instance
    if _sync_instance is None:
        if not DEEPSEEK_API_KEY:
            raise RuntimeError("DEEPSEEK_API_KEY not set in .env")
        _sync_instance = DeepSeekSyncClient()
    return _sync_instance


def get_async_deepseek() -> DeepSeekAsyncClient:
    global _async_instance
    if _async_instance is None:
        if not DEEPSEEK_API_KEY:
            raise RuntimeError("DEEPSEEK_API_KEY not set in .env")
        _async_instance = DeepSeekAsyncClient()
    return _async_instance
