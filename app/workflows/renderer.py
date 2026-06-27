"""Dynamic {{variable}} rendering for workflow task templates."""

from __future__ import annotations

import re

_VAR = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")


def render_template(template: str, inputs: dict, state: dict) -> str:
    """Replace {{key}} from inputs and {{step_id.output}} from run state."""

    def resolve(key: str) -> str:
        if "." in key:
            root, field = key.split(".", 1)
            if field == "output":
                step = (state.get("steps") or {}).get(root) or {}
                val = step.get("output") or step.get("summary") or ""
                return str(val)
            return ""
        if key in inputs:
            return str(inputs[key] if inputs[key] is not None else "")
        ctx = state.get("context") or {}
        if key in ctx:
            return str(ctx[key])
        return ""

    def repl(match: re.Match) -> str:
        return resolve(match.group(1))

    return _VAR.sub(repl, template or "")
