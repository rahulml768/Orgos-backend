"""Money helpers — ads budgets are USD-only ($ / USD)."""

from __future__ import annotations

import re


def parse_usd(value) -> float | None:
    """Parse a budget into a float USD amount. Rejects ₹ / INR strings."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().lower()
    if not s:
        return None
    # Ads budgets are dollar-only — never treat rupees as USD.
    if "₹" in s or "inr" in s or "rupee" in s or re.search(r"\brs\.?\b", s):
        return None
    s = (
        s.replace(",", "")
        .replace("$", "")
        .replace("usd", "")
        .replace("dollars", "")
        .replace("dollar", "")
        .strip()
    )
    s = re.sub(r"\b(per\s+)?(month|mo|monthly|day|daily|week|weekly)\b", "", s).strip()
    s = s.replace("/", " ").strip()
    mult = 1.0
    if s.endswith("k"):
        mult = 1_000.0
        s = s[:-1].strip()
    elif s.endswith("m"):
        mult = 1_000_000.0
        s = s[:-1].strip()
    try:
        return float(s) * mult
    except ValueError:
        m = re.search(r"[\d.]+", s)
        return float(m.group()) * mult if m else None


def parse_inr(value) -> float | None:
    """Parse INR-ish amounts (company guardrails). Plain numbers allowed."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().lower()
    if not s:
        return None
    s = (
        s.replace(",", "")
        .replace("₹", "")
        .replace("$", "")
        .replace("inr", "")
        .replace("usd", "")
        .replace("rupees", "")
        .replace("rupee", "")
        .replace("rs.", "")
        .replace("rs", "")
        .strip()
    )
    s = re.sub(r"\b(per\s+)?(month|mo|monthly|day|daily|week|weekly)\b", "", s).strip()
    s = s.replace("/", " ").strip()
    mult = 1.0
    if s.endswith("k"):
        mult = 1_000.0
        s = s[:-1].strip()
    elif s.endswith("lac") or s.endswith("lakh"):
        mult = 100_000.0
        s = re.sub(r"(lac|lakh)$", "", s).strip()
    elif s.endswith("l"):
        mult = 100_000.0
        s = s[:-1].strip()
    elif s.endswith("cr"):
        mult = 10_000_000.0
        s = s[:-2].strip()
    try:
        return float(s) * mult
    except ValueError:
        m = re.search(r"[\d.]+", s)
        return float(m.group()) * mult if m else None
