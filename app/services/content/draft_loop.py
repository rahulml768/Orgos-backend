"""Write, check, and - only when the checks fail - let the model rewrite its own prompt.

One call writes. Checks run in code plus one audit call. A draft that passes is done in
two calls. A draft that fails goes to a prompt coach: it reads the failures, writes the
instruction it should have been given (an edit of this draft, or a fresh draft), and
states the lesson in one line. That instruction runs, the result is checked again, and
the best draft seen is kept. Bounded, so a draft that cannot be fixed still ships as the
best attempt with its open issues listed.

The model calls are passed in, so the loop itself is plain code and tested offline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class Check:
    """What one draft failed. `blocking` holds a draft back; `advisory` is only passed on."""
    blocking: tuple[str, ...] = ()
    advisory: tuple[str, ...] = ()
    audit: str = "reviewed"          # reviewed | needs_revision | unavailable
    details: dict = field(default_factory=dict)

    @property
    def clean(self) -> bool:
        return not self.blocking and self.audit == "reviewed"

    @property
    def weight(self) -> int:
        return len(self.blocking) + (1 if self.audit == "unavailable" else 0)


@dataclass(frozen=True)
class LoopResult:
    text: str
    check: Check
    rounds: int                      # prompt-improvement rounds that ran
    prompts: tuple[str, ...] = ()    # the improved instructions, in order
    lesson: str = ""


def run(*, write: Callable[[str], str], check: Callable[[str], Check],
        improve: Callable[[str, Check], dict], revise: Callable[[str, str], str],
        max_rounds: int = 2) -> LoopResult:
    """`write(extra)` drafts, with `extra` added to the brief; `check(text)` judges;
    `improve(text, check)` returns {"mode": "edit"|"redraft", "prompt", "lesson"};
    `revise(prompt, text)` edits a draft, "" when the edit could not be used."""
    draft = write("")
    if not draft:
        return LoopResult("", Check(("The writer returned nothing.",), audit="unavailable"), 0)
    best, best_check = draft, check(draft)
    prompts: list[str] = []
    lesson = ""
    rounds = 0
    # Only blocking findings are something to fix; an audit that could not run is not.
    while best_check.blocking and rounds < max_rounds:
        plan = improve(best, best_check) or {}
        prompt = str(plan.get("prompt") or "").strip()
        if not prompt:
            break
        rounds += 1
        prompts.append(prompt)
        lesson = str(plan.get("lesson") or "").strip() or lesson
        candidate = write(prompt) if plan.get("mode") == "redraft" else revise(prompt, best)
        if not candidate:
            continue
        candidate_check = check(candidate)
        # Ties go to the newer draft: it was written to the better instruction.
        if candidate_check.weight <= best_check.weight:
            best, best_check = candidate, candidate_check
    return LoopResult(best, best_check, rounds, tuple(prompts), lesson)
