"""Google click-id capture helpers (gclid / gbraid / wbraid).

Phase 1 joined Ads→leads by utm_campaign (soft). Phase 2 adds the click id Google
appends to the landing URL so a lead can prove it came from a paid click, and so a
won deal can be uploaded back as an offline conversion.

Storage: ids live in leads.utm AND leads.gclid (first non-empty wins on capture).
Campaign join is still utm_campaign — a gclid alone does not name the campaign
without Click View; it proves Google paid click and enables offline upload.
"""

from __future__ import annotations

from typing import Any

CLICK_ID_KEYS = ("gclid", "gbraid", "wbraid")


def extract_click_ids(*sources: Any) -> dict[str, str]:
    """Pull gclid/gbraid/wbraid from dicts (utm, query, body). First non-empty wins."""
    out: dict[str, str] = {}
    for src in sources:
        if not isinstance(src, dict):
            continue
        for key in CLICK_ID_KEYS:
            if out.get(key):
                continue
            raw = src.get(key)
            if raw is None:
                continue
            val = str(raw).strip()
            if val:
                out[key] = val[:500]
    return out


def merge_click_ids_into_utm(utm: Any, *extra: Any) -> dict:
    """Return a clean utm dict with click ids merged in (never drops existing UTM)."""
    base = dict(utm) if isinstance(utm, dict) else {}
    # Drop empties so we don't store noise.
    cleaned = {k: v for k, v in base.items() if v is not None and str(v).strip()}
    clicks = extract_click_ids(cleaned, *extra)
    cleaned.update(clicks)
    return cleaned


def primary_gclid(utm: Any = None, *, gclid: str | None = None) -> str:
    """The id offline conversion upload wants — prefer gclid, then gbraid/wbraid."""
    if (gclid or "").strip():
        return str(gclid).strip()[:500]
    clicks = extract_click_ids(utm if isinstance(utm, dict) else {})
    return clicks.get("gclid") or clicks.get("gbraid") or clicks.get("wbraid") or ""
