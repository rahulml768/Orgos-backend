"""
0G compute router as a chat provider (OpenAI-compatible) using httpx - no new packages.
Interface matches the Groq/Gemini/DeepSeek/Cerebras clients so the agent runtime can swap
to it transparently via LLM_PROVIDER=zerog or reach it through the fallback chain.

Already used here for images and video. It serves text models too, and that matters for
one reason: it is the tier that answers when everything else is out of credit. On the day
this was added Cerebras returned 402, Gemini's model had been retired to 404, xAI and Qwen
were both 403, and Groq was in a ten-minute token backoff - and ten chats in a row
produced no post at all.

Its chat models need their OWN key. A media key on this router answers "model not allowed
for this api key" to every text model, so ZEROG_LLM_API_KEY is separate from the media one
and falls back to it for anyone whose single key does both.

Slow by comparison and wired accordingly - see _fallback_chain. Measured on this router:
a router-shaped classification took 7-16s against Groq's 1.4s, and a long-form post
52-100s. Worth having only when the alternative is no answer.
"""
from __future__ import annotations

import json

import httpx

from app.core.config import ZEROG_BASE_URL, ZEROG_LLM_API_KEY, ZEROG_LLM_MODEL
from app.core.logger import get_logger
from app.core.provider_rest import note_refusal, refuse_if_resting
# The router returns the standard OpenAI response shape, so reuse the same lightweight
# response shims the Gemini client already defines.
from app.core.gemini_client import _Completion, _StreamChunk

log = get_logger(__name__)

_ZEROG_URL = f"{ZEROG_BASE_URL}/chat/completions"

#: Long. A long-form post measured 52-100 seconds on this router; cutting it off at the
#: 90s every other client uses would turn a slow answer into no answer, which is the one
#: thing this provider exists to prevent.
_TIMEOUT = 240

_sync_instance = None
_async_instance = None


def _build(model, messages, temperature, max_tokens, tools, tool_choice) -> dict:
    p: dict = {
        "model": model or ZEROG_LLM_MODEL,
        "messages": messages,
        "temperature": temperature,
        # THE MODELS HERE THINK INSIDE THE BUDGET THEY ANSWER FROM. Measured on this
        # router: a classification asked for 800 tokens came back EMPTY with
        # finish_reason="length" on glm-5.3 and deepseek-v4-pro - the same failure this
        # codebase already documents for Cerebras, where an empty reply was read as "no
        # JSON" and routing silently collapsed to a keyword fallback. qwen does not do
        # it, and the floor is kept anyway so swapping ZEROG_LLM_MODEL cannot bring the
        # bug back quietly. max_tokens is a limit, not a spend.
        "max_tokens": max(int(max_tokens or 0), 4096),
    }
    if tools:
        p["tools"] = tools
        if tool_choice and tool_choice != "none":
            p["tool_choice"] = tool_choice
    return p


def _headers() -> dict:
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {ZEROG_LLM_API_KEY or ''}",
    }


# ── Sync client ───────────────────────────────────────────────────────────────

class _CompletionsSync:
    def create(
        self,
        model=ZEROG_LLM_MODEL,
        messages=None,
        temperature=0.4,
        max_tokens=500,
        tools=None,
        tool_choice=None,
        **_,
    ) -> _Completion:
        refuse_if_resting("zerog")
        payload = _build(model, messages or [], temperature, max_tokens, tools,
                         tool_choice)
        with httpx.Client(timeout=_TIMEOUT) as c:
            res = c.post(_ZEROG_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            note_refusal("zerog", res.status_code, res.text)
            log.error(f"0G error {res.status_code}: {res.text[:300]}")
            res.raise_for_status()
        data = res.json()
        choices = data.get("choices", [])
        if choices:
            c0 = choices[0].get("message", {})
            finish = choices[0].get("finish_reason", "?")
            has_text = bool((c0.get("content") or "").strip())
            if not has_text and not (c0.get("tool_calls") or []) and finish == "length":
                # Said out loud rather than returned as a shrug: this is the exact shape
                # of the failure that once looked like "the model returned no JSON".
                log.error(f"0G returned EMPTY at max_tokens={payload['max_tokens']} "
                          f"(model={payload['model']}) - it spent the budget thinking")
            log.info(f"0G sync OK (model={payload['model']}) "
                     f"tool_calls={len(c0.get('tool_calls') or [])} "
                     f"has_text={has_text} finish={finish}")
        else:
            log.warning(f"0G sync OK (model={payload['model']}) but EMPTY choices")
        return _Completion(data)


class _ChatSync:
    completions = _CompletionsSync()


class ZerogSyncClient:
    chat = _ChatSync()


# ── Async client ──────────────────────────────────────────────────────────────

class _CompletionsAsync:
    async def create(
        self,
        model=ZEROG_LLM_MODEL,
        messages=None,
        temperature=0.4,
        max_tokens=500,
        tools=None,
        tool_choice=None,
        stream=False,
        **_,
    ):
        if stream:
            return self._stream(model, messages or [], temperature, max_tokens, tools,
                                tool_choice)
        refuse_if_resting("zerog")
        payload = _build(model, messages or [], temperature, max_tokens, tools,
                         tool_choice)
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            res = await c.post(_ZEROG_URL, headers=_headers(), json=payload)
        if res.status_code >= 400:
            note_refusal("zerog", res.status_code, res.text)
            log.error(f"0G error {res.status_code}: {res.text[:300]}")
            res.raise_for_status()
        log.info(f"0G async call OK (model={payload['model']})")
        return _Completion(res.json())

    def _stream(self, model, messages, temperature, max_tokens, tools, tool_choice):
        """Async generator yielding _StreamChunk objects (matches Groq's stream)."""
        async def _gen():
            refuse_if_resting("zerog")
            payload = _build(model, messages, temperature, max_tokens, tools,
                             tool_choice)
            payload["stream"] = True
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                async with client.stream("POST", _ZEROG_URL, headers=_headers(),
                                         json=payload) as resp:
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        note_refusal("zerog", resp.status_code, body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body))
                        log.error(f"0G stream error {resp.status_code}: {body[:300]}")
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


class ZerogAsyncClient:
    chat = _ChatAsync()


# ── Accessors ─────────────────────────────────────────────────────────────────

def get_zerog() -> ZerogSyncClient:
    global _sync_instance
    if _sync_instance is None:
        if not ZEROG_LLM_API_KEY:
            raise RuntimeError(
                "ZEROG_LLM_API_KEY not set in .env - the router's text models need their "
                "own key; the media key is refused for them.")
        _sync_instance = ZerogSyncClient()
    return _sync_instance


def get_async_zerog() -> ZerogAsyncClient:
    global _async_instance
    if _async_instance is None:
        if not ZEROG_LLM_API_KEY:
            raise RuntimeError(
                "ZEROG_LLM_API_KEY not set in .env - the router's text models need their "
                "own key; the media key is refused for them.")
        _async_instance = ZerogAsyncClient()
    return _async_instance
