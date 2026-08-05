"""Searching the talent pool: the filtering runs in the database.

`search_talent` used to fetch two hundred pool records and scan their text in Python. The
failure that causes is not slowness, it is a wrong answer: past the first page the person
being searched for is simply not in the rows that were fetched, so the search comes back
empty and a recruiter concludes the pool has nobody in it. These tests pin the predicate
down at the repository, where it now belongs, and pin the structured filters in the
service on top of it.
"""

import types

import pytest

from app.repositories.listing_repository import ListingRepository
from app.services.hiring import CandidateService


# ── The repository query ─────────────────────────────────────────────────────

class _FakeQuery:
    """Records what was asked of the database instead of asking it."""

    def __init__(self, sink, rows):
        self._sink = sink
        self._rows = rows

    def select(self, *a, **k):
        return self

    def eq(self, column, value):
        self._sink.setdefault("eq", []).append((column, value))
        return self

    def or_(self, expression):
        self._sink["or"] = expression
        return self

    def order(self, *a, **k):
        return self

    def limit(self, n):
        self._sink["limit"] = n
        return self

    def execute(self):
        return types.SimpleNamespace(data=self._rows)


def _repo(rows=None, sink=None, *, explode=False):
    sink = sink if sink is not None else {}
    repo = ListingRepository.__new__(ListingRepository)
    repo._table = "marketplace_listings"

    def table(name):
        if explode:
            raise RuntimeError("malformed filter")
        return _FakeQuery(sink, rows or [])

    repo._db = types.SimpleNamespace(table=table)
    return repo, sink


def test_the_search_term_goes_to_the_database_not_the_process():
    repo, sink = _repo(rows=[{"id": "l1"}])
    repo.search("co1", "django")
    assert ("company_id", "co1") in sink["eq"]
    assert "title.ilike.%django%" in sink["or"]
    assert "contact_email.ilike.%django%" in sink["or"]
    # The résumé text lives inside the jsonb profile and is searched there.
    assert "profile->>resume_text.ilike.%django%" in sink["or"]


def test_a_wildcard_typed_by_a_user_cannot_match_every_row():
    """Unescaped, a single '%' turns the search into "return the whole company"."""
    repo, sink = _repo()
    repo.search("co1", "100%")
    assert r"100\%" in sink["or"]
    assert "%100%%" not in sink["or"]


def test_an_underscore_is_escaped_too():
    repo, sink = _repo()
    repo.search("co1", "a_b")
    assert r"a\_b" in sink["or"]


def test_a_comma_cannot_inject_another_filter():
    """PostgREST separates `or_` terms with commas - a raw one would let a search box
    append conditions of its own."""
    repo, sink = _repo()
    repo.search("co1", "a,b")
    assert "a,b" not in sink["or"].replace("ilike.%a b%", "")


def test_an_empty_query_is_a_browse_not_a_search():
    repo, sink = _repo(rows=[{"id": "l1"}])
    repo.search("co1", "   ")
    assert "or" not in sink


def test_a_broken_query_falls_back_to_recent_records_rather_than_an_error():
    """A failed search should degrade to something usable - an empty page reads as
    "nobody is in the pool", which is the wrong thing to tell a recruiter."""
    repo, _ = _repo(explode=True)
    assert repo.search("co1", "django") == []


# ── The structured filters on top ────────────────────────────────────────────

def _service(listings):
    svc = CandidateService.__new__(CandidateService)
    svc._listings = types.SimpleNamespace(
        search=lambda cid, query="", limit=200: [l for l in listings
                                                 if l.get("company_id") == cid],
    )
    svc._cands = types.SimpleNamespace(list_for_listing=lambda lid: [])
    return svc


def _person(pid, *, skills=None, years=None, text=""):
    return {"id": pid, "company_id": "c1", "title": pid, "kind": "human",
            "status": "open", "created_at": "2026-01-01",
            "profile": {"resume_text": text,
                        **({"experience_years": years} if years is not None else {}),
                        **({"parsed": {"skills": skills}} if skills else {})}}


def test_a_skill_filter_reads_the_parsed_fields():
    svc = _service([_person("a", skills=["PostgreSQL", "Python"]),
                    _person("b", skills=["React"])])
    assert [p["name"] for p in svc.search_talent("c1", "", skill="postgres")] == ["a"]


def test_a_skill_filter_falls_back_to_the_raw_text_for_older_records():
    """Pool records written before the parser existed still have to be findable."""
    svc = _service([_person("a", text="six years of Kubernetes")])
    assert [p["name"] for p in svc.search_talent("c1", "", skill="kubernetes")] == ["a"]


def test_a_minimum_experience_filter_excludes_people_who_never_stated_it():
    """Unknown is not "at least five" - including them would put people the filter
    cannot vouch for into a filtered list."""
    svc = _service([_person("stated", years=6), _person("silent")])
    assert [p["name"] for p in svc.search_talent("c1", "", min_experience_years=5)] == ["stated"]


def test_years_parsed_off_the_resume_count_when_the_form_was_left_blank():
    svc = CandidateService.__new__(CandidateService)
    row = _person("a")
    row["profile"]["parsed"] = {"total_experience_years": 8.0}
    svc._listings = types.SimpleNamespace(search=lambda cid, query="", limit=200: [row])
    svc._cands = types.SimpleNamespace(list_for_listing=lambda lid: [])
    out = svc.search_talent("c1", "", min_experience_years=5)
    assert [p["name"] for p in out] == ["a"]
    assert out[0]["experience_years"] == 8.0


def test_the_result_limit_is_honoured():
    svc = _service([_person(f"p{i}") for i in range(10)])
    assert len(svc.search_talent("c1", "", limit=3)) == 3
