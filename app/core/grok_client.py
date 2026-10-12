"""
xAI Grok client (OpenAI-compatible) using httpx - no new packages needed.
Interface matches the Groq/Gemini/DeepSeek/Cerebras clients so the agent runtime
can swap to it transparently via LLM_PROVIDER=grok.

grok-4.3 returns a separate "reasoning_content" field alongside content/tool_calls,
but (verified) does NOT require it echoed back on the next turn - so no special
message pre-processing is needed here. 1M-token context.
"""
from __future__ import annotations

import json
import time
import httpx

from app.core.config import XAI_API_KEY
from app.core.logger import get_logger
# xAI returns the standard OpenAI response shape, so reuse the same lightweight
# response shims the Gemini client already defines.
from app.core.gemini_client import _Completion, _StreamChunk

log = get_logger(__name__)

_GROK_URL = "https://api.x.ai/v1/chat/completions"
GROK_MODEL = "grok-4.3"
# Non-reasoning sibling for the FINAL chat reply. grok-4.3 spends 3-4s in a hidden
# reasoning phase before its first token; the non-reasoning model returns the first
# token in ~1.4s with equal-or-better conversational quality (measured). Tool routing
# still uses grok-4.3 - only the user-facing reply stream uses this.
GROK_CHAT_MODEL = "grok-4.20-0309-non-reasoning"

_sync_instance = None
_async_instance = None

# A shared account that refused billing cannot answer the next prose rewrite either.
# Keep the refusal local to this process and retry after fifteen minutes, as Gemini does.
_QUIET_UNTIL = 0.0
_REST_BILLING = 900


def grok_is_resting() -> bool:
    return time.monotonic() < _QUIET_UNTIL


def _stand_aside(status: int, body: str) -> bool:
    """Rest only for an explicit exhausted-credit/spending refusal, not generic 403s."""
    global _QUIET_UNTIL
    if status not in (402, 403):
        return False
    text = " ".join((body or "").lower().replace("_", " ").replace("-", " ").split())
    depleted = any(marker in text for marker in (
        "used all available credits", "credits are depleted", "credits depleted",
        "credits exhausted", "exhausted credits", "credit balance exhausted",
        "insufficient credits", "insufficient credit balance", "insufficient balance",
        "out of credits", "no credits remaining", "budget exhausted", "billing hard limit reached",
    ))
    spent = any(marker in text for marker in ("spending limit", "spend limit", "monthly budget")) and any(
        marker in text for marker in ("reached", "exceeded", "exhausted", "depleted"))
    if not (depleted or spent):
        return False
    if not grok_is_resting():
        log.warning("Grok billing refusal - standing aside for 900s; other providers can answer.")
    _QUIET_UNTIL = time.monotonic() + _REST_BILLING
    return True


def _refuse_if_quiet() -> None:
    if grok_is_resting():
        request = httpx.Request("POST", _GROK_URL)
        raise httpx.HTTPStatusError(
            "Grok billing error: standing aside after exhausted credits or spending limit.",
            request=request, response=httpx.Response(402, request=request))


def _raise_http(response: httpx.Response) -> None:
    billing = _stand_aside(response.status_code, response.text)
    # Error bodies can carry account identifiers or echoed credentials. Status is enough
    # for logs; the caller still receives an HTTP error with its original response.
    log.error(f"Grok HTTP error {response.status_code}")
    if billing:
        raise httpx.HTTPStatusError(
            f"Grok billing error {response.status_code}: credits or spending limit exhausted.",
            request=response.request, response=response)
    response.raise_for_status()


def _build(model, messages, temperature, max_tokens, tools, tool_choice,
           response_format=None, reasoning_effort=None) -> dict:
    p: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    # grok-4.3 spends most of its wall-clock in a hidden reasoning phase before the first
    # token - measured at 5-9s on the chat snapshot. "minimal" cuts that roughly in half
    # and still picks the right tool: choosing which of Alex's tools to call is a routing
    # decision, not a proof. Only set it where that's true.
    if reasoning_effort:
        p["reasoning_effort"] = reasoning_effort
    if tools:
        p["tools"] = tools
        if tool_choice and tool_choice != "none":
            p["tool_choice"] = tool_choice
    # Callers that need machine-readable output (the intent router) pass
    # {"type": "json_object"}. Without forwarding it the model is free to answer the
    # user's message in prose instead of returning the classification JSON.
    if response_format:
        p["response_format"] = response_format
    return p


def _headers() -> dict:
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {XAI_API_KEY or ''}",
    }


# ── Sync client ───────────────────────────────────────────────────────────────

class _CompletionsSync:
    def create(
        self,
        model=GROK_MODEL,
        messages=None,
        temperature=0.4,
        max_tokens=500,
        tools=None,
        tool_choice=None,
        response_format=None,
        reasoning_effort=None,
        **_,
    ) -> _Completion:
        _refuse_if_quiet()
        payload = _build(model, messages or [], temperature, max_tokens, tools, tool_choice,
                         response_format, reasoning_effort)
        with httpx.Client(timeout=120) as c:
            res = c.post(_GROK_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            _raise_http(res)
        data = res.json()
        choices = data.get("choices", [])
        if choices:
            c0 = choices[0].get("message", {})
            tc_count = len(c0.get("tool_calls") or [])
            has_text = bool((c0.get("content") or "").strip())
            finish = choices[0].get("finish_reason", "?")
            log.info(f"Grok sync OK (model={model}) tool_calls={tc_count} "
                     f"has_text={has_text} finish={finish}")
        else:
            log.warning(f"Grok sync OK (model={model}) but EMPTY choices")
        return _Completion(data)


class _ChatSync:
    completions = _CompletionsSync()


class GrokSyncClient:
    chat = _ChatSync()


# ── Async client ──────────────────────────────────────────────────────────────

class _CompletionsAsync:
    async def create(
        self,
        model=GROK_MODEL,
        messages=None,
        temperature=0.4,
        max_tokens=500,
        tools=None,
        tool_choice=None,
        stream=False,
        **_,
    ):
        _refuse_if_quiet()
        if stream:
            return self._stream(model, messages or [], temperature, max_tokens, tools, tool_choice)
        payload = _build(model, messages or [], temperature, max_tokens, tools, tool_choice)
        async with httpx.AsyncClient(timeout=120) as c:
            res = await c.post(_GROK_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            _raise_http(res)
        log.info(f"Grok async call OK (model={model})")
        return _Completion(res.json())

    def _stream(self, model, messages, temperature, max_tokens, tools, tool_choice):
        """Async generator yielding _StreamChunk objects (matches Groq's stream)."""
        async def _gen():
            _refuse_if_quiet()
            payload = _build(model, messages, temperature, max_tokens, tools, tool_choice)
            payload["stream"] = True
            async with httpx.AsyncClient(timeout=120) as client:
                async with client.stream("POST", _GROK_URL, headers=_headers(), json=payload) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        _raise_http(resp)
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


class GrokAsyncClient:
    chat = _ChatAsync()


# ── Accessors ─────────────────────────────────────────────────────────────────

def get_grok() -> GrokSyncClient:
    global _sync_instance
    if _sync_instance is None:
        if not XAI_API_KEY:
            raise RuntimeError("XAI_API_KEY not set in .env")
        _sync_instance = GrokSyncClient()
    return _sync_instance


def get_async_grok() -> GrokAsyncClient:
    global _async_instance
    if _async_instance is None:
        if not XAI_API_KEY:
            raise RuntimeError("XAI_API_KEY not set in .env")
        _async_instance = GrokAsyncClient()
    return _async_instance
