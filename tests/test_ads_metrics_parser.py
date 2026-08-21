from app.services.analytics.ads_metrics_parser import normalize_metrics


def test_normalize_meta_style():
    raw = {
        "data": [{
            "spend": "1250.50",
            "impressions": "45000",
            "clicks": "890",
            "actions": [{"action_type": "purchase", "value": "12"}],
            "ctr": "1.98",
        }]
    }
    m = normalize_metrics(raw)
    assert m.get("spend_today") == 1250.5
    assert m.get("clicks") == 890.0
    assert m.get("impressions") == 45000.0


def test_normalize_google_style():
    raw = {"cost": 500, "conversions": 10, "cost_per_conversion": 50, "roas": 2.1}
    m = normalize_metrics(raw)
    assert m["spend_today"] == 500
    assert m["conversions"] == 10
    assert m["cpa"] == 50
    assert m["roas"] == 2.1


def test_cpa_derived():
    m = normalize_metrics({"spend": 200, "conversions": 4})
    assert m["cpa"] == 50.0
