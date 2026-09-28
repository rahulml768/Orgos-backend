"""Build a bounded, source-labelled work brief without an extra model request.

Conservative extraction is deliberate: unknown fields stay unknown and the original
request remains authoritative. Assistant drafts are never treated as factual sources.
"""
from __future__ import annotations

import re
from copy import deepcopy

BRIEF_CHARS = 1100
_FIELDS = ("format", "audience", "tone", "language", "length", "cta", "facts", "research")
#: The founder limiting the work to what they supplied. Read from the whole request -
#: "don't browse" is itself a negative clause - and inherited on revisions like any field.
_NO_RESEARCH = re.compile(
    r"\b(?:use|using|with)\s+only\s+(?:the\s+|these\s+|this\s+|my\s+|our\s+)?"
    r"(?:supplied\s+|provided\s+|following\s+|given\s+|below\s+|above\s+)?"
    r"(?:facts?|information|info|data|details|material|notes|points)\b"
    r"|\bonly\s+(?:use|using)\s+(?:the\s+|these\s+|this\s+|my\s+|our\s+)?"
    r"(?:facts?|information|info|data|details|material|notes|points|what i (?:gave|sent|provided|wrote))\b"
    r"|\b(?:don'?t|do not|no|without)\s+(?:browse|browsing|research|researching|web search|"
    r"search(?:ing)? (?:the )?(?:web|internet|online)|googl\w*|look(?:ing)? (?:it |things )?up)\b"
    r"|\b(?:no|without)\s+(?:external|outside|online|web)\s+(?:research|sources|info\w*)\b"
    r"|\bsirf\s+(?:ye|yeh|is|isi|meri|mera|mere|hamari|humari|di gayi|diye gaye)\b[^.!?\n]{0,40}?"
    r"\b(?:info\w*|data|facts?|details|points)\b"
    r"|\b(?:research|search|google)\s+(?:mat|nahi|nahin)\s+(?:karo|kar|karna)\b",
    re.I,
)
_LABEL = re.compile(
    r"\b(?P<label>audience|tone|language|format|cta|end(?:\s+(?:the\s+paragraph|the\s+draft))?"
    r"\s*(?:exactly|with exactly|with)?|(?:use only\s+)?(?:these\s+|supplied\s+|provided\s+)?facts)"
    r"\s*(?P<sep>:|\bis\b|\bshould be\b|\bto\b)\s*",
    re.I,
)
_RESET = re.compile(r"\b(?:new (?:unrelated )?task|unrelated task|start over|naya kaam|alag kaam)\b", re.I)
_REVISION = re.compile(
    r"\b(?:shorten|expand|rewrite|revise|rephrase|translate|adapt|turn|improve)\s+(?:that|this|it|the same)\b"
    r"|\bmake (?:it|that|this)\b"
    r"|\b(?:isko|ise|wahi|usi|isey)\b"
    r"|^\s*(?:shorter|longer|rewrite|revise|translate|correction|short (?:kar|karo)|chhota (?:kar|karo)|ab\s+(?:thoda\s+)?chhota)\b"
    r"|\b(?:same|previous|earlier)\s+(?:draft|post|article|introduction|email|reply|content)\b",
    re.I,
)
_ACKNOWLEDGEMENT = re.compile(r"\s*(?:thanks|thank you|thankyou|ok|okay|got it|understood|shukriya|theek hai)[.!\s]*", re.I)
_BRIEF_CORRECTION = re.compile(
    r"^\s*(?:(?:audience|tone|language|format|cta|length)\s*(?::|is\b|should be\b|to\b)"
    r"|(?:remove|drop|omit)\s+(?:the\s+)?(?:cta|call to action)\b)", re.I)
_FORMATS = (
    (r"\b(?:one|single)\s+(?:connected\s+)?paragraph\b", "one paragraph"),
    (r"\b(?:blog|article|blog introduction)\b", "article"),
    (r"\blinkedin\s+post\b", "LinkedIn post"),
    (r"\b(?:twitter|tweet|x post)\b", "X post"),
    (r"\binstagram\s+(?:post|caption)\b", "Instagram caption"),
    (r"\bemail\s+sequence\b", "email sequence"),
    (r"\bemail\b", "email"),
    (r"\b(?:slides|presentation|slide deck)\b", "presentation"),
    (r"\b(?:landing page|homepage)\b", "web page"),
)
_LENGTH = re.compile(
    r"\b(?:(?:at most|no more than|maximum|max|under|within|roughly|about|exactly)\s+)?"
    r"\d+(?:\s*(?:to|[-–])\s*\d+)?[\s-]+words?"
    r"(?:\s+(?:each|per (?:post|draft|email)|ke andar))?\b", re.I,
)


def _excerpt(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    marker = " … "
    side = (limit - len(marker)) // 2
    return text[:side] + marker + text[-side:]


def _unquoted(text: str) -> str:
    """Mask quoted material, keeping offsets so labelled values can be read verbatim."""
    return re.sub(r'```[\s\S]*?```|"[^"\n]*"|“[^”\n]*”|(?<!\w)\x27[^\x27\n]+\x27(?!\w)',
                  lambda m: " " * len(m.group()), text)


def _positive(text: str) -> str:
    """Do not derive a requested format/language/action from a prohibition."""
    return " ".join(clause for clause in re.split(r"(?<=[.!?;])\s+|\n", text)
                    if not re.search(r"\b(?:no|not|never|don't|without|mat|nahi|nahin)\b", clause, re.I))


def _extract(request: str) -> dict:
    text = _excerpt(request, 12000)
    instructions = _unquoted(text)
    positive = _positive(instructions)
    fields = {}
    matches = list(_LABEL.finditer(instructions))
    for index, match in enumerate(matches):
        label = match.group("label").lower()
        key = "facts" if "facts" in label else "cta" if label.startswith("end") else label
        # The label regex includes whitespace. Restore the start of a quoted value,
        # which was masked as spaces, by reading after the unmasked separator.
        start = match.end("sep")
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        value = text[start:end].strip()
        if value.startswith(('"', '“', "'")):
            close = '”' if value[0] == '“' else value[0]
            value = value[1:].split(close, 1)[0]
        elif key != "facts":
            value = re.split(r"(?<=[.!?])\s+|;|\n", value, maxsplit=1)[0]
        else:
            value = re.split(r"(?<=[.!?])\s+(?=(?:Write|Return|Show|Keep|End|Do not|No images)\b)",
                             value, maxsplit=1, flags=re.I)[0]
        if value:
            fields[key] = {"value": _excerpt(value, 600 if key == "facts" else 220),
                           "source": "current request"}
    if "format" not in fields:
        for pattern, name in _FORMATS:
            if name == "one paragraph" and re.search(r"\b(?:each|per)\b", positive, re.I) and re.search(
                    r"\b(?:emails|posts|variants)\b", positive, re.I):
                continue
            if re.search(pattern, positive, re.I):
                fields["format"] = {"value": name, "source": "current request"}
                break
    if "language" not in fields:
        found = re.search(r"\b(?:in|into)\s+(English|Hindi|Hinglish)\b|\b(English|Hindi|Hinglish)\s+(?:mein|me|copy|draft)\b",
                          positive, re.I)
        if found:
            fields["language"] = {"value": next(g for g in found.groups() if g),
                                  "source": "current request"}
    # "No more than" is a positive upper bound despite the word "no".
    length_text = _positive(re.sub(r"\bno more than\b", "at most", instructions, flags=re.I))
    lengths = [m.group() for m in _LENGTH.finditer(length_text)]
    if lengths:
        fields["length"] = {"value": "; ".join(lengths)[-220:], "source": "current request"}
    if _NO_RESEARCH.search(instructions):
        fields["research"] = {"value": "not allowed", "source": "current request"}
    constraints = []
    for clause in re.split(r"(?<=[.!?;])\s+|\n", instructions):
        if re.search(r"\b(?:no|never|do not|don't|without|only|mat|nahi|nahin)\b", clause, re.I):
            constraints.append({"value": _excerpt(clause, 220), "source": "current request"})
    return {"fields": fields, "constraints": constraints[-5:]}


def compile_brief(request: str, *, prior: dict | None = None,
                  earlier_requests: list[str] = ()) -> dict:
    instructions = _positive(_unquoted(request or ""))
    reset = bool(_RESET.search(instructions))
    has_context = bool(prior or earlier_requests)
    acknowledgement = bool(has_context and _ACKNOWLEDGEMENT.fullmatch(request or ""))
    revision = bool(not reset and (_REVISION.search(instructions)
                    or (has_context and _BRIEF_CORRECTION.search(_unquoted(request or "")))))
    inherited = {}
    if revision or acknowledgement:
        if isinstance(prior, dict) and prior.get("v") == 1:
            inherited = prior
        elif earlier_requests:
            # Reconstruct older clients' context using only founder requests.
            for previous in earlier_requests[-3:]:
                inherited = compile_brief(previous, prior=inherited)
    fields, constraints = {}, []
    if revision or acknowledgement:
        for key, item in (inherited.get("fields") or {}).items():
            if key in _FIELDS and isinstance(item, dict) and isinstance(item.get("value"), str):
                fields[key] = {"value": _excerpt(item["value"], 600 if key == "facts" else 220),
                               "source": "earlier user brief"}
        constraints = [{"value": _excerpt(item["value"], 220), "source": "earlier user brief"}
                       for item in (inherited.get("constraints") or [])[-5:]
                       if isinstance(item, dict) and isinstance(item.get("value"), str)]
    current = _extract(request)
    fields.update(current["fields"])
    # Earlier constraints remain labelled, never silently promoted above corrections.
    constraints = (constraints + current["constraints"])[-8:]
    operation = "revise"
    if re.search(r"\b(?:shorten|shorter|short|chhota)\b", instructions, re.I):
        operation = "shorten"
    elif re.search(r"\b(?:expand|longer)\b", instructions, re.I):
        operation = "expand"
    elif re.search(r"\btranslate\b", instructions, re.I):
        operation = "translate"
    if revision and operation in ("shorten", "expand") and "length" not in current["fields"]:
        fields["length"] = {
            "value": "fewer words than the previous draft" if operation == "shorten"
            else "more detail than the previous draft", "source": "current request"}
    if re.search(r"\b(?:remove|drop|omit|no)\s+(?:the\s+)?(?:cta|call to action)\b", _unquoted(request or ""), re.I):
        fields.pop("cta", None)
    if acknowledgement:
        # A thank-you must not replace the last substantive brief with an empty one.
        # This retains context only; it does not authorize another action.
        if inherited:
            continued = deepcopy(inherited)
            continued.update(mode="continuation", operation="acknowledge only", has_prior_brief=True)
            return continued
        return {"v": 1, "mode": "request",
            "operation": "acknowledge", "subject": "", "fields": {}, "constraints": [],
            "has_prior_brief": False}
    return {"v": 1, "mode": "revision" if revision else "new task" if reset else "request",
            "operation": operation if revision else "fulfil request",
            "subject": inherited.get("subject", "") if revision and inherited else
            _excerpt(re.split(r"(?<=[.!?])\s+", request or "", maxsplit=1)[0], 240),
            "fields": fields, "constraints": constraints,
            "has_prior_brief": bool(inherited) if revision else False}


def render_brief(brief: dict, *, limit: int = BRIEF_CHARS) -> str:
    if not brief:
        return ""
    lines = ["AUTO BRIEF (derived from user instructions; original wording wins):",
             f"Mode: {brief['mode']}; operation: {brief['operation']}."]
    if brief["mode"] == "revision":
        lines.append("Edit the previous displayed draft. Keep its subject and unchanged requirements; "
                     "current corrections override earlier rules. Shorten = fewer words.")
    elif brief["mode"] == "new task":
        lines.append("Do not inherit the previous task's audience, facts, CTA or style.")
    else:
        lines.append("Use current requirements; earlier tasks are background, not defaults.")
    # Reserve the final guard before adding optional fields; never cut an exact CTA.
    guard = ("Checks: satisfy the requested format and limits; ground claims in supplied facts "
             "and relevant verified context. Drafts are not evidence. Ask only for missing "
             "facts essential to proceed. This brief grants no sending/publishing permission.")
    for key in ("cta", "length", "format", "research", "subject", "audience", "tone",
                "language", "facts"):
        item = brief.get("fields", {}).get(key)
        if key == "subject" and brief["mode"] == "revision" and brief.get("subject"):
            item = {"value": brief["subject"], "source": "earlier user request"}
        if item:
            line = f"{key.upper()} [{item['source']}]: {item['value']}"
            if len("\n".join(lines + [line, guard])) <= limit:
                lines.append(line)
    for item in reversed(brief.get("constraints", [])):
        line = f"Rule [{item['source']}]: {item['value']}"
        if len("\n".join(lines + [line, guard])) <= limit:
            lines.append(line)
    if len("\n".join(lines + [guard])) > limit:
        return ""
    return "\n".join(lines + [guard])


def brief_snapshot(brief: dict) -> dict:
    return deepcopy(brief)
