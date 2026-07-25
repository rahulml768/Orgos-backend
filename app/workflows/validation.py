"""
Output validation rules for STEP_REVIEW.

All checks are pure Python - no LLM, no network, no side effects.
Each rule is a dict with a "check" key; extra keys are check-specific params.

Supported checks:
  word_count       {"check": "word_count",       "min": 1000}
  contains_cta     {"check": "contains_cta"}
  contains_keyword {"check": "contains_keyword", "keywords": ["Zavorik AI", "AI"]}
  has_heading      {"check": "has_heading"}
  min_sections     {"check": "min_sections",     "min": 3}
  contains_link    {"check": "contains_link"}
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.logger import get_logger

log = get_logger(__name__)


# ── Result types ──────────────────────────────────────────────────────────────

@dataclass
class CheckResult:
    check: str
    passed: bool
    detail: str  # human-readable; injected into reviewer prompt on failure


@dataclass
class ValidationResult:
    results: list[CheckResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results)

    @property
    def failures(self) -> list[CheckResult]:
        return [r for r in self.results if not r.passed]

    def reviewer_context(self) -> str:
        """Formatted check list for the reviewer prompt - failures first."""
        lines = []
        for r in sorted(self.results, key=lambda x: x.passed):
            icon = "✅" if r.passed else "❌"
            lines.append(f"{icon} {r.check}: {r.detail}")
        return "\n".join(lines)

    def as_record(self) -> list[dict]:
        """Serialisable snapshot saved to state['reviews']."""
        return [
            {"check": r.check, "passed": r.passed, "detail": r.detail}
            for r in self.results
        ]


# ── Individual checkers ───────────────────────────────────────────────────────

_CTA_PHRASES = (
    "sign up", "get started", "contact us", "click here", "learn more",
    "book a demo", "try for free", "download now", "subscribe", "register now",
    "start free", "get a quote", "request a demo", "buy now", "order now",
    "schedule a call", "talk to us", "join now", "apply now", "get access",
)

_HEADING_RE = re.compile(r"^#{1,3}\s+\S|\*\*[A-Z][^*]{2,}\*\*", re.MULTILINE)
_URL_RE = re.compile(r"https?://\S+")


def _check_word_count(output: str, rule: dict) -> CheckResult:
    min_words = int(rule.get("min") or 0)
    got = len(output.split())
    passed = got >= min_words
    return CheckResult(
        check="word_count",
        passed=passed,
        detail=f"{got} words ✓" if passed else f"got {got}, expected ≥ {min_words}",
    )


def _check_contains_cta(output: str, _rule: dict) -> CheckResult:
    low = output.lower()
    found = next((p for p in _CTA_PHRASES if p in low), None)
    return CheckResult(
        check="contains_cta",
        passed=found is not None,
        detail=f'found "{found}" ✓' if found else "no call-to-action phrase found",
    )


def _check_contains_keyword(output: str, rule: dict) -> CheckResult:
    keywords: list[str] = rule.get("keywords") or []
    low = output.lower()
    missing = [k for k in keywords if k.lower() not in low]
    passed = not missing
    return CheckResult(
        check="contains_keyword",
        passed=passed,
        detail="all keywords present ✓" if passed else f"missing: {', '.join(missing)}",
    )


def _check_has_heading(output: str, _rule: dict) -> CheckResult:
    passed = bool(_HEADING_RE.search(output))
    return CheckResult(
        check="has_heading",
        passed=passed,
        detail="heading found ✓" if passed else "no heading (## Heading or **Bold**) found",
    )


def _check_min_sections(output: str, rule: dict) -> CheckResult:
    min_s = int(rule.get("min") or 2)
    count = len(_HEADING_RE.findall(output))
    passed = count >= min_s
    return CheckResult(
        check="min_sections",
        passed=passed,
        detail=f"{count} sections ✓" if passed else f"{count} sections found, expected ≥ {min_s}",
    )


def _check_contains_link(output: str, _rule: dict) -> CheckResult:
    found = bool(_URL_RE.search(output))
    return CheckResult(
        check="contains_link",
        passed=found,
        detail="URL found ✓" if found else "no URL found",
    )


# ── Registry ─────────────────────────────────────────────────────────────────

_CHECKERS: dict[str, callable] = {
    "word_count":       _check_word_count,
    "contains_cta":     _check_contains_cta,
    "contains_keyword": _check_contains_keyword,
    "has_heading":      _check_has_heading,
    "min_sections":     _check_min_sections,
    "contains_link":    _check_contains_link,
}


# ── Public API ────────────────────────────────────────────────────────────────

def validate_output(output: str, rules: list[dict]) -> ValidationResult:
    """Run all validation rules against output. Returns a ValidationResult.

    Unknown rule names are skipped with a warning so a typo never blocks a run.
    """
    result = ValidationResult()
    for rule in (rules or []):
        check_name = (rule.get("check") or "").strip().lower()
        checker = _CHECKERS.get(check_name)
        if checker is None:
            log.warning(f"Unknown validation check '{check_name}' - skipped")
            continue
        result.results.append(checker(output, rule))
    return result
