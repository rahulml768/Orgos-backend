"""
Gemini fallback client using Google's OpenAI-compatible endpoint.
No new packages needed - uses httpx (already installed).
Interface matches Groq client so ceo_agent can swap transparently.
"""
import json
import time
import httpx
from app.core.config import GEMINI_API_KEY
from app.core.logger import get_logger

log = get_logger(__name__)

#: When Gemini has said it has no credit, stop asking for a while.
#: Live: every chat turn re-hit 429 "prepayment credits are depleted" (~5–15s each)
#: until the founder-facing stream timed out, while Cerebras and 0G were already
#: answering. Embeddings already stand aside; chat completions did not.
_QUIET_UNTIL = 0.0
_REST_BILLING = 900
_REST_RATELIMIT = 60


def gemini_stand_aside(seconds: int = 900) -> None:
    """Leave Gemini alone without waiting for the next 429. For test harnesses."""
    global _QUIET_UNTIL
    _QUIET_UNTIL = time.monotonic() + max(1, int(seconds))


def gemini_is_resting() -> bool:
    """True while Gemini is being left alone after a billing / 429 refusal."""
    return time.monotonic() < _QUIET_UNTIL


def _stand_aside(status: int, body: str) -> None:
    global _QUIET_UNTIL
    text = (body or "").lower()
    depleted = (
        "deplete" in text or "prepayment" in text or "resource_exhausted" in text
        or status in (402, 403)
    )
    rest = _REST_BILLING if depleted else _REST_RATELIMIT
    if not gemini_is_resting():
        log.error(
            f"Gemini unavailable ({status}) - standing aside for {rest}s. "
            f"{'Credits depleted; ' if depleted else ''}"
            f"other providers will answer until then."
        )
    _QUIET_UNTIL = time.monotonic() + rest


def _refuse_if_quiet() -> None:
    if gemini_is_resting():
        raise RuntimeError(
            "Gemini standing aside (prepayment credits depleted / 429 RESOURCE_EXHAUSTED)"
        )


def _raise_http(status: int, body: str) -> None:
    _stand_aside(status, body)
    snippet = (body or "")[:300]
    log.error(f"Gemini error {status}: {snippet}")
    raise RuntimeError(f"Gemini error {status}: {snippet}")

_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
GEMINI_MODEL = "gemini-3.5-flash"

_sync_instance = None
_async_instance = None


# ── Lightweight response objects (match groq response shape) ─────────────────

class _Fn:
    __slots__ = ("name", "arguments")
    def __init__(self, d: dict):
        self.name = d["name"]
        self.arguments = d["arguments"]

class _TC:
    __slots__ = ("id", "type", "function")
    def __init__(self, d: dict):
        self.id = d.get("id", "call_0")
        self.type = "function"
        self.function = _Fn(d["function"])

class _Msg:
    __slots__ = ("role", "content", "tool_calls", "reasoning_content")
    def __init__(self, d: dict):
        self.role = d.get("role", "assistant")
        self.content = d.get("content")
        # DeepSeek uses "reasoning_content"; Cerebras (gpt-oss) uses "reasoning".
        # Both are reused via this shared shim, so accept either.
        self.reasoning_content = d.get("reasoning_content") or d.get("reasoning")
        tcs = d.get("tool_calls") or []
        self.tool_calls = [_TC(t) for t in tcs] if tcs else None

class _Choice:
    __slots__ = ("message", "finish_reason")
    def __init__(self, d: dict):
        self.message = _Msg(d["message"])
        self.finish_reason = d.get("finish_reason", "stop")

class _Usage:
    __slots__ = ("prompt_tokens", "completion_tokens", "total_tokens")
    def __init__(self, d: dict):
        self.prompt_tokens = d.get("prompt_tokens", 0)
        self.completion_tokens = d.get("completion_tokens", 0)
        self.total_tokens = d.get("total_tokens", self.prompt_tokens + self.completion_tokens)

class _Completion:
    __slots__ = ("choices", "usage")
    def __init__(self, d: dict):
        self.choices = [_Choice(c) for c in d.get("choices", [])]
        self.usage = _Usage(d["usage"]) if d.get("usage") else None


# ── Streaming response objects (match groq streaming shape) ──────────────────

class _StreamFunction:
    __slots__ = ("name", "arguments")
    def __init__(self, d: dict):
        # Both arrive a few characters at a time and are stitched by the caller, so an
        # absent half is "" rather than None - concatenating None is the crash this
        # would otherwise hand to every reader.
        self.name = d.get("name") or ""
        self.arguments = d.get("arguments") or ""


class _StreamToolCall:
    __slots__ = ("index", "id", "type", "function")
    def __init__(self, d: dict, i: int = 0):
        # `index` is what a caller stitches fragments by. Providers that omit it send one
        # call at a time, so the position in this chunk is the same answer.
        self.index = d.get("index", i)
        self.id = d.get("id") or ""
        self.type = d.get("type") or "function"
        self.function = _StreamFunction(d.get("function") or {})


class _StreamDelta:
    __slots__ = ("content", "tool_calls")
    def __init__(self, d: dict):
        self.content = d.get("content")
        # TOOL CALLS SURVIVE STREAMING NOW. This class is the streaming shape for every
        # provider that is not Groq - Cerebras, DeepSeek, Grok, Gemini - and it carried
        # only the text. `getattr(delta, "tool_calls", None)` therefore answered None on
        # all four, so a streamed tool call was dropped on the floor, with no error
        # anywhere: the turn ended with finish_reason "tool_calls", nothing collected, no
        # text, and the founder was shown "Done - see the details below" over a tool that
        # never ran. Measured on one sentence five times while Groq was rate-limited and
        # Cerebras was answering: it landed once.
        #
        # It hid this long because it only bites on the fallback providers, and the
        # fallback is reached exactly when Groq is out of tokens for the minute - so the
        # same message worked or did not depending on how busy the last minute had been.
        raw = d.get("tool_calls") or []
        self.tool_calls = [_StreamToolCall(t, i) for i, t in enumerate(raw)] or None

class _StreamChoice:
    __slots__ = ("delta", "finish_reason")
    def __init__(self, d: dict):
        self.delta = _StreamDelta(d.get("delta", {}))
        self.finish_reason = d.get("finish_reason")

class _StreamChunk:
    __slots__ = ("choices",)
    def __init__(self, d: dict):
        self.choices = [_StreamChoice(c) for c in d.get("choices", [])]


# ── Payload builder ───────────────────────────────────────────────────────────

def _build(model, messages, temperature, max_tokens, tools, tool_choice) -> dict:
    p: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        p["tools"] = tools
    # Gemini supports "auto" but not "none" - just omit when "none"
    if tool_choice and tool_choice != "none":
        p["tool_choice"] = tool_choice
    return p


def _request_target() -> tuple[str, dict]:
    headers: dict = {"Content-Type": "application/json"}
    key = GEMINI_API_KEY or ""
    if key.startswith("AIza"):
        return f"{_GEMINI_URL}?key={key}", headers
    headers["Authorization"] = f"Bearer {key}"
    return _GEMINI_URL, headers


# ── Sync client ───────────────────────────────────────────────────────────────

class _GeminiCompletionsSync:
    def create(
        self,
        model=GEMINI_MODEL,
        messages=None,
        temperature=0.4,
        max_tokens=500,
        tools=None,
        tool_choice=None,
        timeout=60,
        reasoning_effort=None,
        **_,
    ) -> _Completion:
        _refuse_if_quiet()
        payload = _build(model, messages or [], temperature, max_tokens, tools, tool_choice)
        if reasoning_effort:
            # Gemini thinks by default and bills it, without counting it in completion_tokens.
            payload["reasoning_effort"] = reasoning_effort
        url, headers = _request_target()
        # A whole document from a reasoning model takes minutes, not the seconds a reply does.
        with httpx.Client(timeout=timeout) as c:
            res = c.post(url, headers=headers, json=payload)
        if res.status_code >= 400:
            _raise_http(res.status_code, res.text)
        data = res.json()
        choices = data.get("choices", [])
        if choices:
            c0 = choices[0].get("message", {})
            tc_count = len(c0.get("tool_calls") or [])
            has_text = bool((c0.get("content") or "").strip())
            finish = choices[0].get("finish_reason", "?")
            log.info(f"Gemini sync OK (model={model}) tool_calls={tc_count} "
                     f"has_text={has_text} finish={finish}")
            if "MALFORMED" in str(finish):
                log.warning(f"Gemini MALFORMED raw: {json.dumps(data, indent=None)[:800]}")
        else:
            log.warning(f"Gemini sync OK (model={model}) but EMPTY choices")
        return _Completion(data)


class _GeminiChatSync:
    completions = _GeminiCompletionsSync()


class GeminiSyncClient:
    chat = _GeminiChatSync()


# ── Async client ──────────────────────────────────────────────────────────────

class _GeminiCompletionsAsync:
    async def create(
        self,
        model=GEMINI_MODEL,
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
        _refuse_if_quiet()
        payload = _build(model, messages or [], temperature, max_tokens, tools, tool_choice)
        url, headers = _request_target()
        async with httpx.AsyncClient(timeout=60) as c:
            res = await c.post(url, headers=headers, json=payload)
        if res.status_code >= 400:
            _raise_http(res.status_code, res.text)
        log.info(f"Gemini async call OK (model={model})")
        return _Completion(res.json())

    def _stream(self, model, messages, temperature, max_tokens, tools, tool_choice):
        """Returns an async generator that yields _StreamChunk objects, matching Groq's stream interface."""
        async def _gen():
            _refuse_if_quiet()
            payload = _build(model, messages, temperature, max_tokens, tools, tool_choice)
            payload["stream"] = True
            url, headers = _request_target()
            async with httpx.AsyncClient(timeout=60) as client:
                async with client.stream("POST", url, headers=headers, json=payload) as resp:
                    if resp.status_code >= 400:
                        body = (await resp.aread()).decode("utf-8", "replace")
                        _raise_http(resp.status_code, body)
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


class _GeminiChatAsync:
    completions = _GeminiCompletionsAsync()


class GeminiAsyncClient:
    chat = _GeminiChatAsync()


# ── Accessors ─────────────────────────────────────────────────────────────────

def get_gemini() -> GeminiSyncClient:
    global _sync_instance
    if _sync_instance is None:
        if not GEMINI_API_KEY:
            raise RuntimeError("GEMINI_API_KEY not set in .env")
        _sync_instance = GeminiSyncClient()
    return _sync_instance


def get_async_gemini() -> GeminiAsyncClient:
    global _async_instance
    if _async_instance is None:
        if not GEMINI_API_KEY:
            raise RuntimeError("GEMINI_API_KEY not set in .env")
        _async_instance = GeminiAsyncClient()
    return _async_instance
