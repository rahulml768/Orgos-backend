"""Parse tool calls embedded in LLM text (DeepSeek DSML leak)."""

from __future__ import annotations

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


def parse_embedded_tool_calls(text: str) -> list[tuple[str, dict]]:
    """
    When the model prints DSML/XML tool markup in content instead of tool_calls,
    salvage (function_name, args) pairs so we can still execute them.
    """
    if not text:
        return []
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


def strip_embedded_tool_markup(text: str) -> str:
    """Remove DSML / embedded tool blocks from text shown to the user."""
    if not text:
        return ""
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
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()
