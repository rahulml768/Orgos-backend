"""Who is waiting on a reply, with what we know about each person - read in a few queries.

Measured: the context ran five queries per person (card, card again, links out, links in,
linked names). A dozen people meant ~60 round trips, and the dashboard's status line waited
on every one of them. Mocked database - counts the reads.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services.inbox.awaiting_reply_service import AwaitingReplyService
from tests.fake_supabase import DB

AGO = (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()


def _mail(i, address, name):
    return {"id": f"m{i}", "company_id": "co", "thread_id": f"t{i}", "from_name": name,
            "subject": f"Question {i}", "received_at": AGO, "sent_at": None, "reply_to": None,
            "original_from": address, "original_to": "founder@ourco.example", "attention": "surface",
            "is_correspondence": True, "draft_status": None, "draft_unknowns": None,
            "source": "inbox", "mail_category": "person_waiting"}


@pytest.fixture
def db(monkeypatch):
    d = DB()
    people = [("p1", "Rohan Mehta", "rohan@client.example"), ("p2", "Asha Rao", "asha@partner.example")]
    d.tables["graph_entities"] = (
        [{"id": pid, "company_id": "co", "type": "person", "name": n, "attributes": {"emails": [a]}}
         for pid, n, a in people]
        + [{"id": "x1", "company_id": "co", "type": "project", "name": "Clinic rollout", "attributes": {}},
           {"id": "x2", "company_id": "co", "type": "company", "name": "Partner Labs", "attributes": {}}])
    d.tables["graph_edges"] = [
        {"company_id": "co", "src_id": "p1", "relation": "works_on", "dst_id": "x1"},
        {"company_id": "co", "src_id": "p1", "relation": "works_on", "dst_id": "x1"},   # same fact twice
        {"company_id": "co", "src_id": "p2", "relation": "works_at", "dst_id": "x2"},
    ]
    d.tables["inbound_emails"] = [_mail(1, "rohan@client.example", "Rohan"),
                                  _mail(2, "asha@partner.example", "Asha")]
    d.tables["commitments"] = [{"id": "c1", "company_id": "co", "status": "open", "thread_id": "t1",
                                "description": "Send Rohan the rollout dates", "created_at": AGO}]
    monkeypatch.setattr("app.db.client.supabase", d)
    monkeypatch.setattr("app.db.base_repository.supabase", d)      # commitments read through it
    reads = []
    real = d.table
    d.table = lambda name: (reads.append(name), real(name))[1]
    d.reads = reads
    return d


def test_each_person_carries_their_card_links_and_open_promises(db):
    svc = AwaitingReplyService()
    svc._db = db
    rows = {r["who"]: r for r in svc.with_context("co")}
    assert set(rows) == {"Rohan Mehta", "Asha Rao"}
    assert rows["Rohan Mehta"]["works_on"] == [{"relation": "works on", "what": "Clinic rollout"}]
    assert rows["Asha Rao"]["works_on"] == [{"relation": "works at", "what": "Partner Labs"}]
    assert rows["Rohan Mehta"]["emails"] == ["rohan@client.example"]
    assert rows["Rohan Mehta"]["open_promises"] == ["Send Rohan the rollout dates"]
    assert rows["Asha Rao"]["open_promises"] == []


def test_the_context_is_a_few_reads_not_five_per_person(db):
    svc = AwaitingReplyService()
    svc._db = db
    svc.with_context("co")
    graph_reads = [t for t in db.reads if t in ("graph_entities", "graph_edges")]
    # contacts once, links out + in, the names at their ends - whatever the number of people.
    assert len(graph_reads) == 4, graph_reads


def test_a_thread_the_owner_answered_from_gmail_is_not_waiting(db):
    """Measured: a client thread the founder answered in the Gmail app (synced as source 'sent')
    stayed on the waiting list, because only replies sent through us counted as answers."""
    later = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    # First, as the real query returns it (newest first); the fake does not sort.
    db.tables["inbound_emails"].insert(0, {**_mail(9, "founder@ourco.example", "Founder"),
                                        "thread_id": "t1", "source": "sent", "received_at": later,
                                        "mail_category": "person_waiting"})
    svc = AwaitingReplyService()
    svc._db = db
    assert [r["who"] for r in svc.waiting("co")] == ["Asha Rao"]
