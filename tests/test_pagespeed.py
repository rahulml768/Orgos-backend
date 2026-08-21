"""PageSpeed service - parsing of the Google PSI response into Core Web Vitals.
Mocked HTTP: no network, no key, no cost."""

import app.services.seo.pagespeed_service as psm
from app.services.seo.pagespeed_service import PageSpeedService, _normalize_url

_PSI_RESPONSE = {
    "lighthouseResult": {
        "categories": {"performance": {"score": 0.42}},
        "audits": {
            "largest-contentful-paint": {"displayValue": "3.8 s", "numericValue": 3800},
            "first-contentful-paint": {"displayValue": "1.9 s", "numericValue": 1900},
            "cumulative-layout-shift": {"displayValue": "0.12", "numericValue": 0.12},
            "total-blocking-time": {"displayValue": "420 ms", "numericValue": 420},
            "speed-index": {"displayValue": "4.1 s", "numericValue": 4100},
            "unused-javascript": {
                "title": "Reduce unused JavaScript", "score": 0.3,
                "description": "Remove dead code to cut bytes.",
                "details": {"overallSavingsMs": 1200},
            },
            "render-blocking-resources": {
                "title": "Eliminate render-blocking resources", "score": 0.5,
                "description": "Defer non-critical CSS/JS.",
                "details": {"overallSavingsMs": 600},
            },
            "tiny-saving": {  # below the 100ms threshold -> ignored
                "title": "Trivial", "score": 0.4,
                "details": {"overallSavingsMs": 50},
            },
        },
    },
    "loadingExperience": {
        "metrics": {
            "LARGEST_CONTENTFUL_PAINT_MS": {"percentile": 3600},
            "CUMULATIVE_LAYOUT_SHIFT_SCORE": {"percentile": 10},
        }
    },
}


class _FakeResp:
    status_code = 200
    def json(self):
        return _PSI_RESPONSE


class _FakeClient:
    def get(self, *a, **k):
        return _FakeResp()


def test_normalize_url_adds_scheme():
    assert _normalize_url("example.com") == "https://example.com"
    assert _normalize_url("http://x.io") == "http://x.io"


def test_pagespeed_parses_core_web_vitals(monkeypatch):
    monkeypatch.setattr(psm, "get_client", lambda: _FakeClient())
    r = PageSpeedService().analyze("example.com")

    assert r["performance_score"] == 42           # 0.42 -> 42
    assert r["lcp"] == "3.8 s"
    assert r["cls"] == "0.12"
    assert r["tbt"] == "420 ms"
    assert r["field_lcp_ms"] == 3600              # CrUX field data
    # Opportunities sorted by savings, tiny one (<100ms) dropped.
    opps = r["top_opportunities"]
    assert len(opps) == 2
    assert opps[0]["issue"] == "Reduce unused JavaScript"
    assert opps[0]["savings_ms"] == 1200
    assert all(o["savings_ms"] >= 100 for o in opps)


def test_pagespeed_handles_http_error(monkeypatch):
    class _Err:
        status_code = 429
        def json(self): return {}
    class _ErrClient:
        def get(self, *a, **k): return _Err()
    monkeypatch.setattr(psm, "get_client", lambda: _ErrClient())
    r = PageSpeedService().analyze("example.com")
    assert "error" in r and "429" in r["error"]


def test_pagespeed_requires_url():
    assert "error" in PageSpeedService().analyze("")
