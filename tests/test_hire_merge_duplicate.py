"""Same role + location + seniority → bump headcount, not a second careers slug."""

from app.services.hiring import CareersService, RequisitionService
from app.services.hiring.hiring_service import HiringService


def test_role_match_key_normalizes_marketing_suffix():
    assert HiringService.role_match_key("SEO Analyst – Marketing") == \
        HiringService.role_match_key("Seo Analyst")
    assert HiringService.role_match_key("SEO Analyst – Marketing") == \
        HiringService.role_match_key("seo-analyst-marketing")


def test_find_duplicate_matches_location_and_seniority(monkeypatch):
    rows = [
        {
            "id": "old",
            "title": "SEO Analyst – Marketing",
            "hire_type": "human",
            "status": "open",
            "headcount": 1,
            "location": "mohali,india",
            "role_spec": {
                "owner_terms": {
                    "location": "mohali,india",
                    "comp_band": "20k",
                    "seniority": "Junior",
                },
            },
        },
        {
            "id": "other-city",
            "title": "SEO Analyst – Marketing",
            "hire_type": "human",
            "status": "open",
            "role_spec": {
                "owner_terms": {
                    "location": "bangalore",
                    "comp_band": "20k",
                    "seniority": "Junior",
                },
            },
        },
    ]
    hs = HiringService()
    # Patched on the class that owns the method, not on the facade instance: the facade
    # delegates to a freshly composed RequisitionService, so an instance attribute on the
    # facade is never the one that runs.
    monkeypatch.setattr(RequisitionService, "list_requisitions", lambda self, *a, **k: rows)
    hit = hs.find_duplicate_human_hire(
        "co1", "SEO Analyst", location="Mohali, India", seniority="Junior",
    )
    assert hit and hit["id"] == "old"
    miss = hs.find_duplicate_human_hire(
        "co1", "SEO Analyst", location="Pune", seniority="Junior",
    )
    assert miss is None


def test_merge_bumps_headcount_and_cancels_duplicate(monkeypatch):
    keeper = {
        "id": "old",
        "title": "SEO Analyst – Marketing",
        "hire_type": "human",
        "status": "open",
        "headcount": 1,
        "published_at": "yesterday",
        "public_slug": "seo-analyst-marketing",
        "role_spec": {
            "owner_terms": {
                "location": "mohali,india",
                "comp_band": "20k",
                "seniority": "Junior",
            },
        },
    }
    newbie = {
        "id": "new",
        "title": "SEO Analyst – Marketing",
        "hire_type": "human",
        "status": "open",
        "headcount": 1,
        "role_spec": {
            "owner_terms": {
                "location": "mohali,india",
                "comp_band": "20k",
                "seniority": "Junior",
            },
        },
    }
    store = {"old": dict(keeper), "new": dict(newbie)}
    calls = {"status": None, "unpublish": False}

    hs = HiringService()
    monkeypatch.setattr(RequisitionService, "list_requisitions",
                        lambda self, *a, **k: list(store.values()))
    monkeypatch.setattr(hs._reqs, "get_by_id", lambda rid: store.get(rid))

    def set_public(rid, patch):
        store[rid] = {**store[rid], **patch}
        if "role_spec" in patch:
            store[rid]["role_spec"] = {
                **(store[rid].get("role_spec") or {}),
                **patch["role_spec"],
            }
        return store[rid]

    monkeypatch.setattr(hs._reqs, "set_public", set_public)
    monkeypatch.setattr(
        hs._reqs, "set_status",
        lambda rid, status: calls.__setitem__("status", (rid, status)) or store[rid].__setitem__("status", status) or store[rid],
    )
    monkeypatch.setattr(
        CareersService, "unpublish_requisition",
        lambda self, *a, **k: calls.__setitem__("unpublish", True) or {"published": False},
    )

    out, merged = hs.merge_duplicate_human_hire("co1", newbie)
    assert merged is True
    assert out["id"] == "old"
    assert out["headcount"] == 2
    assert calls["status"] == ("new", "cancelled")
