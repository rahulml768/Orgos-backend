"""
Integration tests - hit the real Supabase DB (and a little LLM/embedding).
Run only these:   pytest -m integration
Skip them:        pytest -m "not integration"

Each test creates its own data with a unique marker and cleans up after itself.
"""
import uuid
import pytest

from app.db.client import supabase
from app.repositories.memory_repository import MemoryRepository
from app.repositories.okr_repository import OkrRepository
from app.repositories.commitment_repository import CommitmentRepository
from app.services.workflow.approval_service import ApprovalService

pytestmark = pytest.mark.integration

TAG = uuid.uuid4().hex[:8]  # unique per test run so we never collide / pollute


@pytest.fixture(autouse=True)
def _needs_its_own_company(company_id):
    """These write rows against a dedicated test company. Without that row every insert
    fails on the foreign key and the tests fail for a reason that has nothing to do with
    the code - and they must never be pointed at a real workspace instead: one of them
    approves an ads campaign."""
    try:
        there = supabase.table("companies").select("id").eq("id", company_id).limit(1).execute().data
    except Exception as e:
        pytest.skip(f"database unreachable: {e}")
    if not there:
        pytest.skip(f"test company {company_id} is not in this database")


# ── Memory: 3-level scope ──

def test_memory_save_and_scoped_recall(company_id):
    mem = MemoryRepository()
    aid = f"test-agent-{TAG}"
    dept = None
    try:
        mem.save(company_id, "agent_work", content=f"Zephyr-{TAG} contract is 250000 dollars",
                 agent_id=aid)
        # company-level semantic search finds it
        hits = mem.search(company_id, f"Zephyr-{TAG} contract value", limit=5)
        blob = " ".join(h.get("content", "") for h in hits)
        assert "250000" in blob
        # agent-level scoped fetch finds only this agent's row
        mine = mem.get_agent_memory(company_id, aid, limit=5)
        assert any("250000" in (m.get("content") or "") for m in mine)
    finally:
        supabase.table("memories").delete().eq("company_id", company_id).eq("agent_id", aid).execute()


# ── OKR: create + KR progress ──

def test_okr_create_update_progress(company_id):
    okrs = OkrRepository()
    obj = okrs.create_objective(
        company_id, f"OKR-{TAG} reach customers", "Q3 2026",
        key_results=[{"description": "customers", "target_value": 100, "current_value": 40, "unit": "users"}],
    )
    try:
        assert obj and obj["key_results"]
        kr_id = obj["key_results"][0]["id"]
        okrs.update_key_result(kr_id, company_id, 75)
        fetched = okrs.get_okrs(company_id, "active")
        mine = next(o for o in fetched if o["id"] == obj["id"])
        kr = mine["key_results"][0]
        assert float(kr["current_value"]) == 75
        assert kr["progress"] == 75  # 75/100
    finally:
        supabase.table("objectives").delete().eq("id", obj["id"]).execute()


# ── Commitments: open then resolve ──

def test_commitment_lifecycle(company_id):
    repo = CommitmentRepository()
    row = repo.add(company_id, f"Follow up {TAG}", owner="alex")
    try:
        assert row and row["status"] == "open"
        opens = repo.get_open(company_id)
        assert any(c["id"] == row["id"] for c in opens)
        repo.resolve(row["id"], company_id, "done")
        opens_after = repo.get_open(company_id)
        assert all(c["id"] != row["id"] for c in opens_after)
    finally:
        supabase.table("commitments").delete().eq("id", row["id"]).execute()


# ── Approval: request → approve → execute dispatcher ──

def test_approval_request_and_execute(company_id):
    svc = ApprovalService()
    appr = svc.request_approval(
        company_id, f"Launch ads {TAG}", "ads_campaign",
        {"platform": "meta_ads", "budget": 5000}, risk_level="high",
    )
    try:
        assert appr and appr["status"] == "pending"
        updated = svc.review_approval(appr["id"], company_id, "approved")
        assert updated["status"] == "approved"
        # execute-on-approve dispatcher ran
        assert updated.get("execution_result", {}).get("status") == "queued"
    finally:
        supabase.table("approvals").delete().eq("id", appr["id"]).execute()
