"""Searching for competitors again: new ones are added, nothing on the list is removed, one search
runs at a time per company, and the result is reported. No network, no database."""
import threading

from app.services.content import competitor_refresh as cr


class FakeIntake:
    def __init__(self, have):
        self.have = list(have)

    def _known_competitors(self, company_id):
        return list(self.have)

    def _merge_into_config(self, company_id, names):
        fresh = [n for n in names if n not in self.have]
        self.have += fresh
        return fresh


def test_new_rivals_are_added_and_the_founders_list_is_kept():
    intake = FakeIntake(["artisan.co", "Lindy"])
    found = [{"url": "https://www.artisan.co/"}, {"url": "https://www.adidas.co.in/running"},
             {"url": "https://in.puma.com/in/en"}, {"url": "https://www.adidas.co.in/other"}]
    assert cr.add_found(intake, "co", found) == ["adidas.co.in", "in.puma.com"]
    assert intake.have == ["artisan.co", "Lindy", "adidas.co.in", "in.puma.com"]


def test_the_list_stops_growing_at_its_limit():
    intake = FakeIntake([f"r{i}.com" for i in range(7)])
    found = [{"url": "https://a.com"}, {"url": "https://b.com"}]
    assert cr.add_found(intake, "co", found) == ["a.com"]
    assert cr.add_found(intake, "co", [{"url": "https://c.com"}]) == []


def test_one_search_at_a_time_and_its_result_is_reported(monkeypatch):
    gate = threading.Event()
    calls = []

    def discover(company):
        calls.append(company["id"])
        gate.wait(5)
        return [{"name": "Adidas", "url": "https://www.adidas.co.in"}]

    monkeypatch.setattr("app.services.departments.marketing_setup.discover", discover)
    monkeypatch.setattr("app.repositories.company_repository.CompanyRepository.get_by_id",
                        lambda self, cid: {"id": cid, "name": "Nike"})
    intake = FakeIntake([])
    monkeypatch.setattr("app.services.content.competitor_intake.CompetitorIntake", lambda: intake)
    monkeypatch.setattr("app.repositories.memory_repository.MemoryRepository.save", lambda *a, **k: True)
    cr._state.clear()
    assert cr.start("co-1")["status"] == "running"
    assert cr.start("co-1")["status"] == "running"          # a second click joins the running search
    gate.set()
    for _ in range(100):
        if cr.status("co-1")["status"] != "running":
            break
        threading.Event().wait(0.05)
    done = cr.status("co-1")
    assert done["status"] == "done" and done["added"] == ["adidas.co.in"] and calls == ["co-1"]
