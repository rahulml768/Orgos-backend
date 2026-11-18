"""The company's one brand voice guide: where it is kept, how it is read, how it is replaced.

Every writer, the quality gate and the founder's Brand review read it here, newest row by its
type - never by similarity search. Searched, the guide went missing from every prompt while the
embedding service refused calls, and the check for an existing guide wrote a new one each time:
one workspace held five guides written within a day, and its writers were handed two of them.

Writing replaces: there is one guide, and the rows before it are removed once the new one lands.
What the founder changed stays changed. Their edits and their pick of the line that sounds like
them are kept beside the guide and put back on top whenever it is written again from the site.
"""

from __future__ import annotations

import json
import re

from app.core.logger import get_logger

log = get_logger(__name__)

VOICE_TYPE = "brand_voice"
#: The founder's own rules, the rules they removed, and their pick - kept apart from the guide.
FOUNDER_TYPE = "brand_voice_founder"
#: Three lines in three voices for the founder to pick from, made once and kept.
SAMPLES_TYPE = "brand_voice_samples"
#: The guide is instruction, not background, so it travels whole: one guide of five to twelve rules.
GUIDE_CHARS = 4000
#: The rule the founder's pick becomes.
PICK_DIMENSION = "sounds like"

#: "dimension: guideline SAY: x NEVER: y" - one rule a line.
_LINE = re.compile(r"^(?P<dim>[^:]{1,60}):\s*(?P<rule>.*?)"
                   r"(?:\s+SAY:\s*(?P<say>.*?))?(?:\s+NEVER:\s*(?P<never>.*))?$")
_FIELDS = ("dimension", "guideline", "say", "never")


# ── the guide as text and as rules ──────────────────────────────────────────────

def _clean(value, limit: int = 300) -> str:
    return " ".join(str(value or "").split())[:limit]


def _key(dimension: str) -> str:
    return " ".join(str(dimension or "").casefold().split())


def _body(content: str) -> str:
    """The guide without the title save() puts in front: "Brand voice guide - Acme: tone: ..."."""
    text = str(content or "")
    if text.startswith("Brand voice guide"):
        text = text.split(": ", 1)[1] if ": " in text else ""
    return text.strip()


def parse(text: str) -> list[dict]:
    out = []
    for line in _body(text).splitlines():
        m = _LINE.match(line.strip())
        if m and m.group("rule"):
            out.append({"dimension": m.group("dim").strip(), "guideline": (m.group("rule") or "").strip(),
                        "say": (m.group("say") or "").strip(), "never": (m.group("never") or "").strip()})
    return out


def render(rules: list[dict]) -> str:
    lines = []
    for r in rules:
        line = f"{_clean(r.get('dimension'), 60) or 'note'}: {_clean(r.get('guideline'))}"
        if _clean(r.get("say")):
            line += f" SAY: {_clean(r.get('say'))}"
        if _clean(r.get("never")):
            line += f" NEVER: {_clean(r.get('never'))}"
        lines.append(line)
    return "\n".join(lines)


def title(name: str) -> str:
    return f"Brand voice guide - {name}" if (name or "").strip() else "Brand voice guide"


# ── reading ─────────────────────────────────────────────────────────────────────

def latest(memory, company_id: str) -> dict | None:
    try:
        rows = memory.get_by_type(company_id, VOICE_TYPE, limit=1) or []
    except Exception as e:
        log.debug(f"voice guide unreadable for {company_id}: {e}")
        return None
    return rows[0] if rows and str(rows[0].get("content") or "").strip() else None


def rules(memory, company_id: str) -> list[dict]:
    row = latest(memory, company_id)
    return parse(row.get("content") or "") if row else []


def text(memory, company_id: str) -> str:
    """The guide for a prompt, whole up to GUIDE_CHARS and cut only between rules; "" when none."""
    row = latest(memory, company_id)
    if not row:
        return ""
    body = _body(row.get("content") or "")
    if len(body) <= GUIDE_CHARS:
        return body
    cut = body.rfind("\n", 0, GUIDE_CHARS)
    return body[:cut if cut > 0 else GUIDE_CHARS].rstrip()


#: How a prompt carrying the guide says so - the writers' label and Skylar's own.
PROMPT_LABEL = "BRAND VOICE - how we sound"
_LABELS = (PROMPT_LABEL, "EXISTING VOICE GUIDE")


def for_prompt(memory, company_id: str) -> str:
    """The guide as every writer reads it. Its SAY lines carried claims ("order now and get instant
    order updates"), so the label says what they are for."""
    guide = text(memory, company_id)
    if not guide:
        return ""
    return (PROMPT_LABEL + " (follow it; the SAY lines show the sound and are not facts to state):\n"
            + guide)


def in_prompt(prompt_text: str) -> bool:
    """Whether a prompt already carries the guide."""
    return any(label in (prompt_text or "") for label in _LABELS)


def is_voice_row(row: dict) -> bool:
    """A recalled memory that is the guide or one of its records - already in the prompt whole."""
    kind = str((row or {}).get("memory_type") or "")
    return kind in (VOICE_TYPE, FOUNDER_TYPE, SAMPLES_TYPE) or \
        str((row or {}).get("content") or "").startswith("Brand voice guide")


# ── writing ─────────────────────────────────────────────────────────────────────

def _replace(memory, company_id: str, memory_type: str, *, title_: str | None, content: str,
             source: str) -> dict | None:
    """Write the new row, then remove the old ones: readers see the new one the moment it lands,
    and a failed write leaves the old one in place."""
    try:
        old = [r["id"] for r in (memory.get_by_type(company_id, memory_type, limit=20) or []) if r.get("id")]
    except Exception:
        old = []
    row = memory.save(company_id, memory_type, title=title_, content=content, source=source, permanent=True)
    if not row:
        return None
    try:
        memory.delete_ids([i for i in old if i != row.get("id")])
    except Exception as e:
        log.warning(f"old {memory_type} rows not removed for {company_id}: {e}")
    return row


def _json_row(memory, company_id: str, memory_type: str) -> dict | None:
    """The newest row of `memory_type` as JSON; None when there is no row."""
    try:
        rows = memory.get_by_type(company_id, memory_type, limit=1) or []
    except Exception:
        return None
    if not rows:
        return None
    raw = str(rows[0].get("content") or "")
    start = raw.find("{")
    try:
        data = json.loads(raw[start:]) if start >= 0 else {}
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def founder(memory, company_id: str) -> dict:
    """{"rules": {dimension key: [rules]}, "removed": [dimension keys], "pick": {label, line} | None}."""
    data = _json_row(memory, company_id, FOUNDER_TYPE)
    if data is None:
        # A guide the founder saved on Brand review before their edits were kept apart: all of it is theirs.
        row = latest(memory, company_id)
        if row and row.get("created_by") == "founder":
            return {"rules": _group(parse(row.get("content") or "")), "removed": [], "pick": None}
        data = {}
    own = data.get("rules") if isinstance(data.get("rules"), dict) else {}
    pick = data.get("pick") if isinstance(data.get("pick"), dict) and data["pick"].get("line") else None
    return {"rules": {k: [r for r in v if isinstance(r, dict)] for k, v in own.items() if isinstance(v, list)},
            "removed": [str(k) for k in data.get("removed") or []], "pick": pick}


def _save_founder(memory, company_id: str, edits: dict) -> bool:
    return bool(_replace(memory, company_id, FOUNDER_TYPE, title_="Brand voice - set by the founder",
                         content=json.dumps(edits, ensure_ascii=False), source="founder"))


def pick_rule(pick: dict) -> dict:
    label = _clean(pick.get("label"), 60)
    return {"dimension": PICK_DIMENSION,
            "guideline": "The founder picked this line as the one that sounds like us"
                         + (f" ({label})" if label else "") + ". Match its rhythm, register and plainness "
                         "in every piece; never repeat its words.",
            "say": _clean(pick.get("line")), "never": ""}


def _group(rule_list: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in rule_list:
        k = _key(r.get("dimension"))
        if k:
            out.setdefault(k, []).append({f: _clean(r.get(f), 60 if f == "dimension" else 300) for f in _FIELDS})
    return out


def merge(new_rules: list[dict], edits: dict) -> list[dict]:
    """A guide written again from the site, with the founder's changes on top: their rules in place of
    the new ones for the same dimension, the dimensions they removed left out, their pick first."""
    own = edits.get("rules") or {}
    removed = set(edits.get("removed") or [])
    pick = edits.get("pick")
    out: list[dict] = []
    placed: set[str] = set()
    if pick and _key(PICK_DIMENSION) not in own:
        out.append(pick_rule(pick))
        placed.add(_key(PICK_DIMENSION))
    for r in new_rules:
        k = _key(r.get("dimension"))
        if not k or k in removed or (k in placed and k not in own):
            continue
        if k in own:
            if k not in placed:
                out.extend(own[k])
                placed.add(k)
            continue
        out.append({f: _clean(r.get(f), 60 if f == "dimension" else 300) for f in _FIELDS})
    for k, rs in own.items():
        if k not in placed and k not in removed:
            out.extend(rs)
    return out


def write(memory, company_id: str, new_rules: list[dict], *, name: str,
          source: str = "brand_voice_specialist") -> list[dict]:
    """Replace the guide with `new_rules`, the founder's changes kept on top. The rules written; []
    when nothing was."""
    merged = merge(new_rules, founder(memory, company_id))
    if not merged:
        return []
    row = _replace(memory, company_id, VOICE_TYPE, title_=title(name), content=render(merged), source=source)
    return merged if row else []


def record_edit(memory, company_id: str, submitted: list[dict], *, name: str) -> bool:
    """The founder's edit on Brand review: the guide becomes what they saved, and every rule they
    changed, added or removed is remembered so a later rewrite from the site keeps it."""
    current, new = _group(rules(memory, company_id)), _group(submitted)
    edits = founder(memory, company_id)
    own = {k: v for k, v in edits["rules"].items() if k in new}
    for k, rs in new.items():
        if rs != current.get(k) or k in own:
            own[k] = rs
    removed = (set(edits["removed"]) | (set(current) - set(new))) - set(new)
    # Their pick stays only while its rule does: deleting the rule is un-picking it.
    pick = edits["pick"] if _key(PICK_DIMENSION) in new else None
    if not _save_founder(memory, company_id, {"rules": own, "removed": sorted(removed), "pick": pick}):
        return False
    kept = [{f: _clean(r.get(f), 60 if f == "dimension" else 300) for f in _FIELDS}
            for r in submitted if _key(r.get("dimension")) and _clean(r.get("guideline"))]
    return bool(_replace(memory, company_id, VOICE_TYPE, title_=title(name), content=render(kept),
                         source="founder"))


def record_pick(memory, company_id: str, pick: dict | None, *, name: str) -> bool:
    """The founder's pick of the line that sounds like them. The guide carries it at once, as its first
    rule; the other rules are rewritten around it after (OnboardingService.reshape_brand_voice)."""
    edits = founder(memory, company_id)
    edits["pick"] = ({"label": _clean(pick.get("label"), 60), "line": _clean(pick.get("line"))}
                     if pick and _clean(pick.get("line")) else None)
    edits["rules"].pop(_key(PICK_DIMENSION), None)
    if not _save_founder(memory, company_id, edits):
        return False
    rest = [r for r in rules(memory, company_id) if _key(r.get("dimension")) != _key(PICK_DIMENSION)]
    if not rest and not edits["pick"]:
        return True
    return bool(write(memory, company_id, rest, name=name))


# ── the three lines to pick from ────────────────────────────────────────────────

def samples(memory, company_id: str) -> list[dict]:
    data = _json_row(memory, company_id, SAMPLES_TYPE) or {}
    return [{"label": _clean(s.get("label"), 60), "line": _clean(s.get("line"))}
            for s in data.get("samples") or [] if isinstance(s, dict) and _clean(s.get("line"))]


def save_samples(memory, company_id: str, made: list[dict]) -> bool:
    return bool(_replace(memory, company_id, SAMPLES_TYPE, title_="Brand voice samples",
                         content=json.dumps({"samples": made}, ensure_ascii=False),
                         source="brand_voice_specialist"))
