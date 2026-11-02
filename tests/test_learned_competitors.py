"""Step 4 of onboarding shows who the company is up against. A founder who was never asked to
name rivals still sees the ones the search found, and the ones they named come first."""
import json
from types import SimpleNamespace

from app.services.company import onboarding_learned_service as svc


class _Table:
    def __init__(self, rows_by_type):
        self.rows_by_type, self.kind = rows_by_type, None

    def select(self, *_a, **_k): return self
    def eq(self, column, value):
        if column == "memory_type":
            self.kind = value
        return self
    def order(self, *_a, **_k): return self
    def limit(self, *_a, **_k): return self
    def execute(self):
        return SimpleNamespace(data=self.rows_by_type.get(self.kind, []))


def _db(monkeypatch, rows_by_type):
    monkeypatch.setattr("app.db.client.supabase", SimpleNamespace(table=lambda _n: _Table(rows_by_type)))


FOUND = json.dumps([
    {"name": "Sintra", "url": "https://sintra.ai/product", "reason": "AI employees for small teams", "quote": "x"},
    {"name": "Motion", "url": "https://www.usemotion.com", "reason": "AI employee work platform", "quote": "y"},
])


def test_rivals_the_search_found_show_even_when_the_founder_named_none(monkeypatch):
    _db(monkeypatch, {"competitor_discovery": [{"content": FOUND}]})
    out = svc._competitors("co")
    assert [(c["name"], c["domain"], c["found_by"]) for c in out] == [
        ("Sintra", "sintra.ai", "search"), ("Motion", "usemotion.com", "search")]
    assert out[0]["what_they_do"] == "AI employees for small teams" and out[0]["url"].startswith("https://sintra.ai")


def test_rivals_the_founder_named_come_first_and_are_not_repeated(monkeypatch):
    named = "COMPETITOR Sintra (sintra.ai): Role-based AI workers. Positioning: friendly."
    _db(monkeypatch, {"competitor_intel": [{"content": named}], "competitor_discovery": [{"content": FOUND}]})
    out = svc._competitors("co")
    assert [c["name"] for c in out] == ["Sintra", "Motion"]
    assert "found_by" not in out[0]                       # the founder's own entry won, not the search's


def test_unreadable_discovery_data_shows_nothing_rather_than_failing(monkeypatch):
    _db(monkeypatch, {"competitor_discovery": [{"content": "not json at all"}]})
    assert svc._competitors("co") == []
