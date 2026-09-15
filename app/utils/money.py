"""Money parsers; currency-aware ads amounts never imply a conversion."""

from __future__ import annotations

import re
import math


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


#: Words and symbols that NAME a currency. Used to notice when a founder's amount is in a
#: different currency from the account it would be spent in - never to convert it.
_CURRENCY_MARKS = (
    ("INR", ("₹", "inr", "rupee", "rupees", "rs", "rs.")),
    ("USD", ("$", "usd", "dollar", "dollars")),
    ("EUR", ("€", "eur", "euro", "euros")),
    ("GBP", ("£", "gbp", "pound", "pounds")),
    ("AED", ("aed", "dirham", "dirhams")),
)
#: Other ISO codes recognised when written out ("SGD 40"). A fixed list, so an ordinary
#: three-letter word is never read as a currency.
_ISO_CODES = frozenset({
    "JPY", "AUD", "CAD", "SGD", "CHF", "CNY", "HKD", "NZD", "SEK", "NOK", "DKK", "ZAR",
    "BRL", "MXN", "PLN", "IDR", "MYR", "PHP", "THB", "SAR", "QAR", "KWD", "BDT", "PKR",
    "LKR", "NPR", "KES", "NGN", "EGP", "TRY", "ILS", "KRW", "VND"})


def parse_money(value) -> tuple[float | None, str | None]:
    """An amount and the currency it names, if it names one: "₹1.5k/day" -> (1500.0, "INR").

    The currency is reported, not assumed. An ad account bills in exactly one currency, so
    the caller compares what was written against the account and refuses a mismatch - the
    old parser treated every figure as dollars and threw rupees away, on an account that
    bills in rupees.
    """
    if value is None:
        return None, None
    if isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float)):
        return (float(value), None) if math.isfinite(value) else (None, None)
    s = str(value).strip().lower()
    if not s:
        return None, None
    named = None
    for code, marks in _CURRENCY_MARKS:
        for m in marks:
            hit = m in s if not m.isalpha() else re.search(rf"(?<![a-z]){re.escape(m)}(?![a-z])", s)
            if hit:
                named = code
                break
        if named:
            break
    if not named:
        for iso in re.findall(r"(?<![a-z])([a-z]{3})(?![a-z])", s):
            if iso.upper() in _ISO_CODES:
                named = iso.upper()
                break
    # Every part must belong to the amount. Never extract a positive number from
    # arbitrary prose, a range, a second currency or an unsupported weekly budget.
    num = s.replace(",", "")
    explicit = {x.upper() for x in re.findall(r"\b[a-z]{3}\b", s)
                if x.upper() in _ISO_CODES | {"INR", "USD", "EUR", "GBP", "AED"}}
    if len(explicit) > 1:
        return None, None
    if explicit:
        named = next(iter(explicit))
        if "$" in num and named not in {"USD", "CAD", "AUD", "SGD", "HKD", "NZD"}:
            return None, named
    mentions = set(explicit)
    for code, marks in _CURRENCY_MARKS:
        for mark in marks:
            if mark == "$" and explicit & {"CAD", "AUD", "SGD", "HKD", "NZD"}:
                continue
            if re.search(rf"(?<![a-z]){re.escape(mark)}(?![a-z])", s):
                mentions.add(code)
    if len(mentions) > 1:
        return None, named
    for symbol, code in (("₹", "INR"), ("€", "EUR"), ("£", "GBP")):
        if symbol in num and named != code:
            return None, named
    num = re.sub(r"[₹$€£]", "", num)
    for iso in _ISO_CODES:
        num = re.sub(rf"\b{iso.lower()}\b", "", num)
    num = re.sub(r"(?<![a-z])(inr|usd|eur|gbp|aed|rupees?|rs\.?|dollars?|euros?|pounds?|dirhams?)(?![a-z])", "", num)
    num = re.sub(r"\b(per|a|an|every)\s+(day|month)\b|/\s*(day|month|mo)\b|\b(daily|monthly)\b", "", num).strip()
    m = re.fullmatch(r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(k|lakh|lac|l|cr|crore|m)?", num)
    if not m:
        return None, named
    mult = {"k": 1e3, "lakh": 1e5, "lac": 1e5, "l": 1e5, "cr": 1e7, "crore": 1e7, "m": 1e6}.get(m.group(2) or "", 1.0)
    amount = float(m.group(1)) * mult
    return (amount if math.isfinite(amount) else None), named


def budget_period(value) -> str | None:
    """"daily" or "monthly" when the text says which; None when it does not."""
    s = str(value or "").lower()
    if re.search(r"\b(per|a|an|every)\s+day\b|/\s*day\b|\bdaily\b|\bper diem\b", s):
        return "daily"
    if re.search(r"\b(per|a|an|every)\s+month\b|/\s*(month|mo)\b|\bmonthly\b", s):
        return "monthly"
    return None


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
