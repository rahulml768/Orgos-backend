"""Memory maintenance - dedupe logic mocked (pure), plus an integration test
for real prune/delete against the DB (marked, self-cleaning)."""
import uuid
import pytest

from app.services.memory.memory_maintenance import MemoryMaintenance, PRUNE_TYPES


# ── Tier 2 dedupe logic (pure, no DB) ──

def test_dupe_ids_flags_near_duplicates():
    rows = [  # newest first
        {"id": "1", "content": "User email is rahul@example.com"},
        {"id": "2", "content": "User Email is Rahul@Example.com"},   # dup of 1 (older)
        {"id": "3", "content": "Company HQ is in Bangalore"},
    ]
    drop = MemoryMaintenance._dupe_ids(rows)
    assert drop == ["2"]            # the older duplicate dropped, newest kept


def test_dupe_ids_keeps_distinct():
    rows = [
        {"id": "1", "content": "Revenue grew 20 percent"},
        {"id": "2", "content": "Churn dropped last quarter"},
    ]
    assert MemoryMaintenance._dupe_ids(rows) == []


def test_dupe_ids_empty():
    assert MemoryMaintenance._dupe_ids([]) == []


# ── summariser guards (no LLM call when input too small) ──

def test_summarise_too_small_returns_empty():
    assert MemoryMaintenance._summarise(["hi", "ok"]) == ""


# ── Integration: real prune + dedupe against DB ──

@pytest.mark.integration
def test_prune_and_dedupe_real(company_id):
    from app.repositories.memory_repository import MemoryRepository
    from app.db.client import supabase
    mem = MemoryRepository()
    tag = uuid.uuid4().hex[:8]
    # insert 3 prune-type rows: 2 near-duplicates + 1 distinct (recent → not pruned by age)
    ids = []
    for content in [f"maint-{tag} duplicate fact alpha",
                    f"maint-{tag} Duplicate Fact Alpha!",
                    f"maint-{tag} distinct beta"]:
        row = mem.save(company_id, "agent_work", content=content, agent_id=f"maint-{tag}")
        if row:
            ids.append(row["id"])
    try:
        rows = mem.fetch_for_maintenance(company_id, PRUNE_TYPES, limit=300)
        mine = [r for r in rows if tag in (r.get("content") or "")]
        drop = MemoryMaintenance._dupe_ids(mine)
        assert len(drop) == 1                      # one near-duplicate detected
        assert mem.delete_ids(drop) == 1           # and deleted
    finally:
        supabase.table("memories").delete().eq("company_id", company_id).eq("agent_id", f"maint-{tag}").execute()
