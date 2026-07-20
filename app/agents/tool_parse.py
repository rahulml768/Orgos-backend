"""Parse tool calls embedded in LLM text (DeepSeek DSML leak, Gemini tool_code leak)."""

from __future__ import annotations

import ast
import json
import re


def _normalize_dsml(text: str) -> str:
    """Fullwidth pipes and DSML markers → ASCII for regex."""
    return (
        text.replace("\uff5c", "|")
        .replace("｜", "|")
        .replace("\u258c", "|")
    )


_DSML_TAG = r"<\|+\s*DSML\s*\|+"
_DSML_CLOSE_INVOKE_A = r"</\|+\s*DSML\s*\|+>\s*invoke>"
_DSML_CLOSE_INVOKE_B = r"</\|+\s*DSML\s*\|+invoke>"
_DSML_CLOSE_TOOL_CALLS_A = r"</\|+\s*DSML\s*\|+>\s*tool_calls>"
_DSML_CLOSE_TOOL_CALLS_B = r"</\|+\s*DSML\s*\|+tool_calls>"
_DSML_CLOSE_PARAM_A = r"</\|+\s*DSML\s*\|+>\s*parameter>"
_DSML_CLOSE_PARAM_B = r"</\|+\s*DSML\s*\|+parameter>"

# Format A: <|DSML|>invoke …   Format B: <||DSML||invoke …
_INVOKE_OPENS = (
    _DSML_TAG + r">invoke\s+name=[\"']([^\"']+)[\"'][^>]*>",
    _DSML_TAG + r"invoke\s+name=[\"']([^\"']+)[\"'][^>]*>",
    
)
_PARAM_PATTERNS = (
    _DSML_TAG + r">parameter\s+name=[\"']([^\"']+)[\"'][^>]*>(.*?)(?=" + _DSML_CLOSE_PARAM_A + r")",
    _DSML_TAG + r"parameter\s+name=[\"']([^\"']+)[\"'][^>]*>(.*?)(?=" + _DSML_CLOSE_PARAM_B + r")",
)


def _parse_embedded_dsml(text: str) -> list[tuple[str, dict]]:
    norm = _normalize_dsml(text)
    if "invoke" not in norm.lower() and "tool_calls" not in norm.lower():
        return []

    out: list[tuple[str, dict]] = []
    seen: set[str] = set()

    for invoke_pat in _INVOKE_OPENS:
        for m in re.finditer(invoke_pat, norm, re.IGNORECASE):
            fn_name = m.group(1).strip()
            if not fn_name or fn_name in seen:
                continue
            start = m.end()
            end_m = re.search(
                f"(?:{_DSML_CLOSE_INVOKE_A}|{_DSML_CLOSE_INVOKE_B})",
                norm[start:],
                re.IGNORECASE,
            )
            if not end_m:
                continue
            body = norm[start:start + end_m.start()]
            args: dict = {}
            for param_pat in _PARAM_PATTERNS:
                for pm in re.finditer(param_pat, body, re.DOTALL | re.IGNORECASE):
                    key = pm.group(1).strip()
                    val = pm.group(2).strip()
                    if key:
                        args[key] = val
            seen.add(fn_name)
            out.append((fn_name, args))
    return out


def _strip_embedded_dsml(text: str) -> str:
    norm = _normalize_dsml(text)
    cleaned = norm
    strip_patterns = (
        _DSML_TAG + r">tool_calls\s*>[\s\S]*?" + f"(?:{_DSML_CLOSE_TOOL_CALLS_A}|{_DSML_CLOSE_TOOL_CALLS_B})",
        _DSML_TAG + r"tool_calls\s*>[\s\S]*?" + f"(?:{_DSML_CLOSE_TOOL_CALLS_A}|{_DSML_CLOSE_TOOL_CALLS_B})",
        _DSML_TAG + r">invoke[^>]*>[\s\S]*?" + f"(?:{_DSML_CLOSE_INVOKE_A}|{_DSML_CLOSE_INVOKE_B})",
        _DSML_TAG + r"invoke[^>]*>[\s\S]*?" + f"(?:{_DSML_CLOSE_INVOKE_A}|{_DSML_CLOSE_INVOKE_B})",
        _DSML_TAG + r">[\s\S]*?" + f"(?:{_DSML_CLOSE_TOOL_CALLS_A}|{_DSML_CLOSE_TOOL_CALLS_B}|{_DSML_CLOSE_INVOKE_A}|{_DSML_CLOSE_INVOKE_B})",
    )
    for _ in range(8):
        prev = cleaned
        for pat in strip_patterns:
            cleaned = re.sub(pat, "", cleaned, flags=re.IGNORECASE | re.DOTALL)
        if cleaned == prev:
            break
    cleaned = re.sub(_DSML_TAG + r"[^>]*>[\s\S]*", "", cleaned, flags=re.IGNORECASE)
    return cleaned


# ── Gemini "tool_code" leak ──────────────────────────────────────────────────
# When Gemini isn't driven through native function-calling it sometimes falls
# back to its code-execution convention and prints a fenced JSON block like:
#   ```json
#   {"tool_code": "print(growth_insight(focus_area='overall'))"}
#   ```
# instead of a real tool call. Salvage (fn_name, kwargs) from that text without
# ever executing the embedded "code" — only literal keyword-argument values
# (via ast.literal_eval) are accepted, never eval()/exec().

_GEMINI_TOOL_CODE_FENCE = re.compile(
    r"```(?:json|python|tool_code)?\s*(\{[\s\S]*?\"tool_code\"[\s\S]*?\})\s*```",
    re.IGNORECASE,
)


def _parse_python_call(expr: str) -> tuple[str, dict] | None:
    """Safely read a 'fn_name(kw=value, ...)' expression via the AST — never
    eval()/exec(). Returns None for anything that isn't a simple call with
    literal keyword arguments (positional args, **kwargs, or non-literal
    values are rejected rather than guessed at)."""
    expr = expr.strip()
    m = re.fullmatch(r"print\((.*)\)\s*", expr, re.DOTALL)
    if m:
        expr = m.group(1).strip()
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError):
        return None
    call = tree.body
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
        return None
    if call.args:
        return None
    args: dict = {}
    for kw in call.keywords:
        if kw.arg is None:
            return None
        try:
            args[kw.arg] = ast.literal_eval(kw.value)
        except (ValueError, SyntaxError):
            return None
    return call.func.id, args


def _parse_gemini_tool_code(text: str) -> list[tuple[str, dict]]:
    if "tool_code" not in text.lower():
        return []
    out: list[tuple[str, dict]] = []
    seen: set[str] = set()
    for m in _GEMINI_TOOL_CODE_FENCE.finditer(text):
        try:
            obj = json.loads(m.group(1))
        except (json.JSONDecodeError, ValueError):
            continue
        code = obj.get("tool_code") if isinstance(obj, dict) else None
        if not isinstance(code, str):
            continue
        parsed = _parse_python_call(code)
        if not parsed or parsed[0] in seen:
            continue
        seen.add(parsed[0])
        out.append(parsed)
    return out


# Some models narrate the tool call as a bare JSON envelope in the reply text —
#   {"action":"track_commitment","description":"..."}✅ Commitment logged: ...
# The call itself still runs; what leaks is the envelope, and the user sees machine
# guts before the sentence. Three guards keep this from eating real content: the
# object's first key must be action/tool/name with a bare identifier value, it must
# start a line (a leak is emitted before the prose, whereas JSON the user is being
# shown sits inside a sentence — "the webhook body is {...}"), and anything inside a
# code fence is left completely alone.
_ENVELOPE_START = re.compile(
    r'(?:(?<=\A)|(?<=\n))[ \t]*'
    r'\{\s*"(?:action|tool|tool_name|name)"\s*:\s*"[a-z][a-z0-9_]{2,}"',
    re.IGNORECASE,
)
_FENCE = re.compile(r"```[\s\S]*?```")


def _match_object(text: str, start: int) -> int | None:
    """Index just past the object opening at `start`, counting nested braces.

    Regex cannot do this: a non-greedy match stops at the first `}`, which for
    {"tool":"web_search","parameters":{...}} is the one closing `parameters` —
    leaving a stray brace on screen. Quotes are tracked so a `}` inside a string
    value doesn't end the object early.
    """
    depth = 0
    in_str = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return None


def _strip_action_envelopes(text: str) -> str:
    if not any(k in text for k in ('"action"', '"tool"', '"tool_name"', '"name"')):
        return text

    fences: list[str] = []

    def keep(m):
        fences.append(m.group(0))
        return f"\x00FENCE{len(fences) - 1}\x00"

    guarded = _FENCE.sub(keep, text)

    while True:
        m = _ENVELOPE_START.search(guarded)
        if not m:
            break
        end = _match_object(guarded, guarded.index("{", m.start()))
        if end is None:                     # unterminated — leave it rather than
            break                           # truncate the rest of the reply
        guarded = guarded[:m.start()] + guarded[end:]

    for i, block in enumerate(fences):
        guarded = guarded.replace(f"\x00FENCE{i}\x00", block)
    return guarded


def parse_embedded_tool_calls(text: str) -> list[tuple[str, dict]]:
    """
    When the model prints tool markup in content instead of using tool_calls
    (DeepSeek's DSML leak, Gemini's tool_code leak), salvage (function_name,
    args) pairs so we can still execute them.
    """
    if not text:
        return []
    dsml = _parse_embedded_dsml(text)
    if dsml:
        return dsml
    return _parse_gemini_tool_code(text)


def strip_embedded_tool_markup(text: str) -> str:
    """Remove DSML / Gemini tool_code / embedded tool blocks from text shown
    to the user."""
    if not text:
        return ""
    cleaned = _strip_embedded_dsml(text)
    cleaned = _GEMINI_TOOL_CODE_FENCE.sub("", cleaned)
    cleaned = _strip_action_envelopes(cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()
