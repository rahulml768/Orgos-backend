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
# ever executing the embedded "code" - only literal keyword-argument values
# (via ast.literal_eval) are accepted, never eval()/exec().

_GEMINI_TOOL_CODE_FENCE = re.compile(
    r"```(?:json|python|tool_code)?\s*(\{[\s\S]*?\"tool_code\"[\s\S]*?\})\s*```",
    re.IGNORECASE,
)


def _parse_python_call(expr: str) -> tuple[str, dict] | None:
    """Safely read a 'fn_name(kw=value, ...)' expression via the AST - never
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


# Some models narrate the tool call as a bare JSON envelope in the reply text -
#   {"action":"track_commitment","description":"..."}✅ Commitment logged: ...
# The call itself still runs; what leaks is the envelope, and the user sees machine
# guts before the sentence. Three guards keep this from eating real content: the
# object's first key must be action/tool/name with a bare identifier value, it must
# start a line (a leak is emitted before the prose, whereas JSON the user is being
# shown sits inside a sentence - "the webhook body is {...}"), and anything inside a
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
    {"tool":"web_search","parameters":{...}} is the one closing `parameters` -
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


def _strip_concatenated_json_chains(text: str) -> str:
    """Two or more raw JSON objects glued directly back-to-back (no prose between them,
    `}{` adjacency) is never intended content - it's a leaked multi-step tool-call/result
    trace the model wrote into its own reply text instead of using real tool calls.
    Measured live: a call envelope glued straight onto its result with zero newline
    between them slips past _strip_action_envelopes above (which only fires at the
    start of a line), and the RESULT objects (`{"results": ...}`, `{"success": false,
    ...}`) never match its action/tool/name key check at all regardless of position.
    Whole chains of 2+ are removed outright, on the strength of the adjacency alone -
    ordinary prose never contains two raw JSON objects glued together with no text
    between them, no matter what keys they use."""
    out = []
    i, n = 0, len(text)
    while i < n:
        if text[i] == "{":
            spans = []
            j = i
            while j < n and text[j] == "{":
                end = _match_object(text, j)
                if end is None:
                    break
                try:
                    json.loads(text[j:end])
                except (json.JSONDecodeError, ValueError):
                    break
                spans.append((j, end))
                k = end
                while k < n and text[k] in " \t":
                    k += 1
                j = k if k < n and text[k] == "{" else -1
                if j == -1:
                    break
            if len(spans) >= 2:
                i = spans[-1][1]
                continue
        out.append(text[i])
        i += 1
    return "".join(out)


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
        if end is None:                     # unterminated - leave it rather than
            break                           # truncate the rest of the reply
        guarded = guarded[:m.start()] + guarded[end:]

    for i, block in enumerate(fences):
        guarded = guarded.replace(f"\x00FENCE{i}\x00", block)
    return guarded


# ── "(tool_name){json}" leak ─────────────────────────────────────────────────
# A third shape, seen in production from Grok: the model narrates its own plan and
# then prints the call as a paren-wrapped name followed by a JSON argument object -
#
#   We need to call delegate_to_department now.Now call the tool.(delegate_to_department){
#     "department": "Marketing", "task": "Create a LinkedIn post ..."
#   }Here's the post ...
#
# Neither the DSML nor the tool_code parser matches that, so it executed nothing and
# the raw call sat in the user's transcript. Matches `(name){...}` and `name({...})`;
# the body must parse as a JSON object, which keeps ordinary prose from matching.
_PAREN_JSON_CALL = re.compile(
    r"\(\s*([a-z][a-z0-9_]{3,40})\s*\)\s*(\{.*?\})"      # (delegate_to_department){...}
    r"|\b([a-z][a-z0-9_]{3,40})\s*\(\s*(\{.*?\})\s*\)",  # delegate_to_department({...})
    re.DOTALL,
)

# The thinking-out-loud that surrounds such a leak. This is the model instructing ITSELF
# ("Now call the tool.") - internal monologue that means nothing to the reader and makes
# the product look broken. Each alternative is a whole sentence, so removing one never
# clips real prose mid-thought.
# Deliberately narrow. An earlier, looser version matched the verb "use" on its own and
# deleted ordinary sentences ("I will use these numbers from the research you gave me."
# vanished entirely). Only two things are stripped now, and neither occurs in real copy:
#   1. an explicit reference to "the tool"/"the function"
#   2. calling something snake_cased - a tool identifier, never English prose
_TOOL_NARRATION = re.compile(
    r"(?:"
    r"\s*(?:now,?\s*)?(?:let'?s\s+|let\s+me\s+|we\s+(?:should|will|'ll)\s+|i\s+(?:should|will|'ll)\s+)?"
    r"(?:call|invoke)\s+the\s+(?:tool|function)\b[^.\n]{0,30}\.?"
    r"|\s*(?:we|i)\s*(?:'ll|'m)?\s*(?:will\s+|need\s+to\s+|should\s+|am\s+going\s+to\s+)?"
    r"(?:call|invoke)\s+(?:the\s+)?[a-z]+_[a-z_]{2,40}\b[^.\n]{0,30}\.?"
    # "We need to suggest connecting Gmail tool." Same self-instruction, none of the verbs
    # above. It reads as the product thinking out loud at the person it is serving.
    r"|\s*(?:we|i)\s*(?:'ll|'m)?\s*(?:will\s+|need\s+to\s+|should\s+|have\s+to\s+)?"
    r"(?:suggest|use|trigger|run)\s+[^.\n]{0,40}?\btool\b[^.\n]{0,20}\.?"
    r")",
    re.IGNORECASE,
)


def _parse_paren_json_calls(text: str) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    seen: set[str] = set()
    for m in _PAREN_JSON_CALL.finditer(text or ""):
        name = m.group(1) or m.group(3)
        raw = m.group(2) or m.group(4)
        if not name or not raw or name in seen:
            continue
        try:
            args = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(args, dict):
            continue
        seen.add(name)
        out.append((name, args))
    return out


# ── The name-in-prose leak ───────────────────────────────────────────────────────
#
# Reported from the running product, on Cerebras (gpt-oss-120b). The model wrote the tool
# NAME into the sentence and the ARGUMENTS as a bare object beside it:
#
#     We need to suggest connecting Gmail tool.{"provider": "gmail",
#     "reason": "to send the urgent meeting email", "_why": "..."}I'm ready to fire off…
#
# Every shape above is found by locating the function name in the markup. Here there is no
# markup - just prose and an object - so nothing matched, nothing executed, and the raw
# JSON went out on screen. The founder asked for an email and got the machine's internals.
#
# Matching on the ARGUMENT SIGNATURE is what makes this recoverable. A tool's required
# parameters are a fingerprint: an object whose keys are exactly {provider, reason} is
# suggest_connect_tool's arguments and nothing else a person would type. Only tools with a
# distinctive signature are listed - the point is to salvage a call we can be sure of, not
# to guess at every object that happens to appear in a message.
#
# `_why` and friends are the model's own commentary and are dropped: they are not in any
# schema, and passing them through would fail the handler that receives them.
_LEAKED_SIGNATURES: tuple[tuple[str, frozenset[str]], ...] = (
    ("suggest_connect_tool", frozenset({"provider", "reason"})),
    ("prepare_tool_action", frozenset({"provider", "action_name", "action_label", "props"})),
    ("check_integration", frozenset({"provider"})),
)
_COMMENTARY_KEYS = frozenset({"_why", "_reason", "_thought", "why", "reasoning"})


def _fenced_spans(text: str) -> list[tuple[int, int]]:
    """Where fenced code blocks are, so nothing inside one is touched.

    JSON the founder ASKED for comes back fenced. Removing it would mean answering "give
    me that as JSON" with an empty code block - the same class of bug as leaking the
    machine's own arguments, pointing the other way.
    """
    return [(m.start(), m.end()) for m in re.finditer(r"```.*?```", text, re.S)]


_ENVELOPE_NAME_KEYS = ("tool", "tool_name", "name", "action")
_ENVELOPE_ARG_KEYS = ("args", "arguments", "parameters", "input")


def _schema_match(obj: dict, tools: list[dict] | None) -> tuple[str, dict] | None:
    """The one tool these arguments can belong to, read from the tools the agent HAS.

    The fixed list above was written one leak at a time, so the next tool to leak was
    always one it did not list: Alex wrote {"kind": "department_request", "id": ...,
    "note": ...} - resolve's arguments, exactly - nothing matched, and the founder's answer
    to Sales was printed instead of recorded. The schemas already say what each tool's
    arguments look like.

    Two shapes:
    - an envelope naming a tool the agent has: {"tool": "resolve", "args": {...}}
    - bare arguments that fit exactly ONE tool: every required key present, no key that
      tool does not take, every enum value one it allows. Two or more keys - a lone key
      fits too many things to be sure of.
    """
    if not tools:
        return None
    schemas = {}
    for t in tools:
        fn = (t or {}).get("function") or {}
        if fn.get("name"):
            schemas[fn["name"]] = fn.get("parameters") or {}

    for key in _ENVELOPE_NAME_KEYS:
        name = obj.get(key)
        if isinstance(name, str) and name in schemas:
            inner = next((obj[k] for k in _ENVELOPE_ARG_KEYS if isinstance(obj.get(k), dict)), None)
            args = inner if inner is not None else {
                k: v for k, v in obj.items() if k != key and k not in _COMMENTARY_KEYS}
            return name, {k: v for k, v in args.items() if k not in _COMMENTARY_KEYS}

    args = {k: v for k, v in obj.items() if k not in _COMMENTARY_KEYS}
    if len(args) < 2:
        return None
    fits = []
    for name, params in schemas.items():
        props = params.get("properties") or {}
        required = set(params.get("required") or [])
        if not required <= set(args) or not set(args) <= set(props):
            continue
        if any("enum" in (props.get(k) or {}) and v not in props[k]["enum"]
               for k, v in args.items()):
            continue
        fits.append(name)
    return (fits[0], args) if len(fits) == 1 else None


def _parse_bare_arg_objects(text: str, tools: list[dict] | None = None) -> list[tuple[str, dict]]:
    """Calls recovered from a bare argument object sitting in prose."""
    fenced = _fenced_spans(text)
    out: list[tuple[str, dict]] = []
    cursor = 0
    for match in re.finditer(r"\{", text):
        # An object inside one already read is part of it - the "args" of an envelope
        # would otherwise be read a second time as a call of its own.
        if match.start() < cursor or any(a <= match.start() < b for a, b in fenced):
            continue
        end = _match_object(text, match.start())
        if end is None:
            continue
        try:
            obj = json.loads(text[match.start():end])
        except Exception:
            continue
        if not isinstance(obj, dict) or not obj:
            continue
        cursor = end
        args = {k: v for k, v in obj.items() if k not in _COMMENTARY_KEYS}
        keys = frozenset(args)
        named = next((name for name, signature in _LEAKED_SIGNATURES if keys == signature), None)
        if named:
            out.append((named, args))
            continue
        matched = _schema_match(obj, tools)
        if matched:
            out.append(matched)
    return out


def _strip_bare_arg_objects(text: str) -> str:
    """Remove those objects from what the reader sees.

    Stripping is deliberately wider than recovery: an object we could not attribute to a
    tool is still machine output that no reader wants, so anything that parses as JSON and
    carries no prose is removed whether or not we managed to execute it. What survives is
    the sentence around it, which is usually the only part meant for a human.
    """
    fenced = _fenced_spans(text)
    out, cursor = [], 0
    for match in re.finditer(r"\{", text):
        if match.start() < cursor:
            continue
        if any(a <= match.start() < b for a, b in fenced):
            continue
        end = _match_object(text, match.start())
        if end is None:
            continue
        chunk = text[match.start():end]
        try:
            obj = json.loads(chunk)
        except Exception:
            continue
        if not isinstance(obj, dict) or not obj:
            continue
        # Every value is a scalar or a small object - i.e. arguments, not content a
        # person wrote. A JSON block the founder pasted themselves stays.
        if not all(isinstance(k, str) and len(k) <= 40 for k in obj):
            continue
        out.append(text[cursor:match.start()])
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def parse_embedded_tool_calls(text: str, tools: list[dict] | None = None) -> list[tuple[str, dict]]:
    """
    When the model prints tool markup in content instead of using tool_calls
    (DeepSeek's DSML leak, Gemini's tool_code leak, Grok's "(name){json}" leak),
    salvage (function_name, args) pairs so we can still execute them.

    `tools` - the tools the agent has. With them, a bare argument object or a
    {"tool": name, ...} envelope is matched against the real schemas (see _schema_match).
    """
    if not text:
        return []
    dsml = _parse_embedded_dsml(text)
    if dsml:
        return dsml
    gemini = _parse_gemini_tool_code(text)
    if gemini:
        return gemini
    paren = _parse_paren_json_calls(text)
    if paren:
        return paren
    return _parse_bare_arg_objects(text, tools)


def strip_embedded_tool_markup(text: str) -> str:
    """Remove DSML / Gemini tool_code / embedded tool blocks from text shown
    to the user."""
    if not text:
        return ""
    cleaned = _strip_embedded_dsml(text)
    cleaned = _GEMINI_TOOL_CODE_FENCE.sub("", cleaned)
    cleaned = _PAREN_JSON_CALL.sub("", cleaned)
    cleaned = _TOOL_NARRATION.sub("", cleaned)
    cleaned = _strip_action_envelopes(cleaned)
    cleaned = _strip_concatenated_json_chains(cleaned)
    cleaned = _strip_bare_arg_objects(cleaned)
    # Kill raw HTML/report-source dumps an agent sometimes pastes into the chat text - a
    # full ```html fenced block, a <!DOCTYPE ...></html>, or a bare <html>...</html>. The
    # real report is a separate styled FILE (shown as a chip); dumping its source into the
    # message is unreadable clutter and often carries hand-written, fabricated tables. This
    # only touches the chat text, never the generated report files.
    # A fenced snippet is kept: asked to "add structured-data blocks", a reply's three
    # JSON-LD <script> blocks and its comparison <table> were all taken out, leaving
    # three headings over nothing. Only a whole page in a fence is a report dump.
    cleaned = re.sub(r"```+\s*html\b(?:(?!```).)*?<(?:!DOCTYPE|html|head|body)\b.*?```+", "",
                     cleaned, flags=re.I | re.S)
    cleaned = re.sub(r"<!DOCTYPE\s+html\b.*?</html\s*>", "", cleaned, flags=re.I | re.S)
    cleaned = re.sub(r"<html\b[^>]*>.*?</html\s*>", "", cleaned, flags=re.I | re.S)
    # Runs of spaces are squeezed in prose only: inside a fence they are the code's indentation.
    parts = re.split(r"(```.*?```)", cleaned, flags=re.S)
    cleaned = "".join(p if p.startswith("```") else re.sub(r"[ \t]{2,}", " ", p) for p in parts)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()
