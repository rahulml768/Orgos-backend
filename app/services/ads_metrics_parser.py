"""Normalize ad-platform API responses into guardian-ready metrics."""

from __future__ import annotations

from typing import Any


_SPEND_KEYS = ("spend_today", "spend", "amount_spent", "cost", "total_spend", "daily_spend")
_CONV_KEYS = ("conversions", "conversion", "results", "purchases", "leads")
_CPA_KEYS = ("cpa", "cost_per_action", "cost_per_conversion", "cpc")
_ROAS_KEYS = ("roas", "purchase_roas", "return_on_ad_spend", "value_per_cost")
_CTR_KEYS = ("ctr", "click_through_rate")
_CLICK_KEYS = ("clicks", "link_clicks")
_IMP_KEYS = ("impressions", "impression")


def _num(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("₹", "").replace("$", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _flatten(obj: Any, prefix: str = "", out: dict | None = None) -> dict[str, Any]:
    out = out or {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            lk = str(k).lower()
            out[lk] = v
            out[key.lower()] = v
            if isinstance(v, (dict, list)):
                _flatten(v, key, out)
    elif isinstance(obj, list):
        for i, item in enumerate(obj[:20]):
            _flatten(item, f"{prefix}[{i}]", out)
    return out


def _first_num(flat: dict, keys: tuple[str, ...]) -> float | None:
    for k in keys:
        if k in flat:
            n = _num(flat[k])
            if n is not None:
                return n
    for fk, fv in flat.items():
        for k in keys:
            if k in fk:
                n = _num(fv)
                if n is not None:
                    return n
    return None


def normalize_metrics(raw: Any) -> dict:
    """
    Extract standard metrics from arbitrary Pipedream / ads API payloads.
    Returns dict with spend_today, conversions, cpa, roas, ctr, clicks, impressions.
    """
    if raw is None:
        return {}
    flat = _flatten(raw)
    spend = _first_num(flat, _SPEND_KEYS)
    conversions = _first_num(flat, _CONV_KEYS)
    cpa = _first_num(flat, _CPA_KEYS)
    roas = _first_num(flat, _ROAS_KEYS)

    if cpa is None and spend is not None and conversions and conversions > 0:
        cpa = spend / conversions
    if roas is None:
        roas = _first_num(flat, ("value", "revenue", "purchase_value"))

    return {
        k: v
        for k, v in {
            "spend_today": spend,
            "conversions": conversions,
            "cpa": cpa,
            "roas": roas,
            "ctr": _first_num(flat, _CTR_KEYS),
            "clicks": _first_num(flat, _CLICK_KEYS),
            "impressions": _first_num(flat, _IMP_KEYS),
        }.items()
        if v is not None
    }
