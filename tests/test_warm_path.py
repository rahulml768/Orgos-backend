"""Warm paths: what counts as knowing somebody, and what must never be offered as one.

Every rule here was written because the first live run got it wrong. They are cheap to
break by accident and expensive to notice: a bad warm path does not error, it sends a
founder into a conversation on a relationship that is not there.
"""
from app.services.relationships.warm_path import (FREEMAIL, WarmPath, _is_role_mailbox,
                                                    strength)


def _card(**channels):
    return {"attributes": {k: v for k, v in channels.items()}}


def _recent(count):
    from datetime import datetime, timedelta, timezone
    return {"count": count,
            "last_at": (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()}


def _old(count):
    from datetime import datetime, timedelta, timezone
    return {"count": count,
            "last_at": (datetime.now(timezone.utc) - timedelta(days=1300)).isoformat()}


# ── Reciprocity ─────────────────────────────────────────────────────────────────
#
# Scored on volume alone, a newsletter we have received 400 times outranked a client we
# had met - and eight unanswered emails we sent read as a strong relationship, which is
# somebody ignoring us. Volume was never the signal.

def test_a_one_way_exchange_is_never_strong_however_large():
    inbound_only = strength(_card(inbound=_recent(400)))
    outbound_only = strength(_card(outbound=_recent(8)))
    for s in (inbound_only, outbound_only):
        assert s["label"] != "strong"
        assert "one-way" in s["evidence"]


def test_a_real_exchange_outranks_a_bigger_one_way_one():
    mutual = strength(_card(outbound=_recent(3), inbound=_recent(3)))
    one_way = strength(_card(inbound=_recent(400)))
    assert mutual["label"] == "strong"
    assert mutual["score"] > one_way["score"]


def test_a_meeting_alone_counts_as_mutual():
    """Somebody had to accept the invitation - that is the reciprocity."""
    assert strength(_card(meeting=_recent(4)))["label"] == "strong"


# ── Decay ───────────────────────────────────────────────────────────────────────

def test_an_old_relationship_decays_to_weak():
    assert strength(_card(outbound=_old(1), inbound=_old(1)))["label"] == "weak"


def test_no_contact_on_file_is_weak_and_says_so():
    s = strength(_card())
    assert s["label"] == "weak" and s["score"] == 0.0
    assert "no contact" in s["evidence"]


# ── Domains that are not employers ──────────────────────────────────────────────

def test_free_mail_is_never_a_company():
    assert "gmail.com" in FREEMAIL
    assert WarmPath().people_at("any-company", "gmail.com") == []


def test_a_domain_minting_one_address_per_message_is_refused(monkeypatch):
    """One person, six addresses on the same domain: a notification relay, not an employer.

    Answering "we know someone at Basecamp" from
    rachel-ru5s15ox9eqv@replies.app.basecamp.com would be a claim the founder cannot check
    and that nothing downstream would question.
    """
    finder = WarmPath()
    relay = "replies.app.basecamp.com"
    rows = [{"id": "1", "name": "Rachel", "attributes": {
        "emails": [f"rachel-{i}@{relay}" for i in range(6)]}}]

    monkeypatch.setattr(finder, "_our_addresses", lambda _c: set())
    monkeypatch.setattr(finder._graph, "_is_staff_card", staticmethod(lambda _e: False))

    class _Q:
        def select(self, *_a, **_k): return self
        def eq(self, *_a, **_k): return self
        def limit(self, *_a, **_k): return self
        def execute(self): return type("R", (), {"data": rows})()

    monkeypatch.setattr(finder._graph, "_db", type("D", (), {"table": lambda _s, _t: _Q()})())
    assert finder.people_at("any-company", relay) == []


# ── Ourselves ───────────────────────────────────────────────────────────────────

def test_our_own_domain_is_not_a_warm_path(monkeypatch):
    """The first live run offered the founder an introduction to himself."""
    finder = WarmPath()
    monkeypatch.setattr(finder, "_our_addresses",
                        lambda _c: {"rahul@ourcompany.com"})
    assert finder.people_at("any-company", "ourcompany.com") == []


def test_the_workspaces_own_website_counts_as_ours_too(monkeypatch):
    """Research finds companies by their site, so the trading domain has to be excluded
    as well as the one the founder sends mail from - otherwise their own product can be
    researched, scored and handed back as a prospect."""
    finder = WarmPath()
    monkeypatch.setattr(finder, "_our_addresses", lambda _c: {"rahul@mailbox.com"})
    monkeypatch.setattr(WarmPath, "_our_domains",
                        staticmethod(lambda _c, _o: {"mailbox.com", "ourproduct.com"}))
    assert finder.people_at("any-company", "ourproduct.com") == []


# ── A desk is not a person ──────────────────────────────────────────────────────

def test_role_mailboxes_are_recognised_whatever_they_are_dressed_up_as():
    assert _is_role_mailbox("info@acme.com")
    assert _is_role_mailbox("sales2@acme.com")          # numbered is the same desk
    assert _is_role_mailbox("info+web@acme.com")        # a plus-tag is not an identity
    assert _is_role_mailbox("no-reply@acme.com")
    assert not _is_role_mailbox("priya@acme.com")
    assert not _is_role_mailbox("jamie.reed@acme.com")


def test_a_shared_mailbox_is_not_a_warm_path_even_with_a_human_name(monkeypatch):
    """The live run offered "Kailash Bisht (info@canvasclient.com)" - a real name, because
    Kailash answered from the shared inbox that day. Opening with "we spoke" to info@
    reaches whoever is on the rota, and claims a relationship they know nothing about."""
    finder = WarmPath()
    rows = [{"id": "1", "name": "Kailash Bisht",
             "attributes": {"emails": ["info@acme.com"], "inbound": {"count": 3}}}]

    monkeypatch.setattr(finder, "_our_addresses", lambda _c: set())
    monkeypatch.setattr(WarmPath, "_our_domains", staticmethod(lambda _c, _o: set()))
    monkeypatch.setattr(finder._graph, "_is_staff_card", staticmethod(lambda _e: False))

    class _Q:
        def select(self, *_a, **_k): return self
        def eq(self, *_a, **_k): return self
        def limit(self, *_a, **_k): return self
        def execute(self): return type("R", (), {"data": rows})()

    monkeypatch.setattr(finder._graph, "_db", type("D", (), {"table": lambda _s, _t: _Q()})())
    assert finder.people_at("any-company", "acme.com") == []


# ── Reachability ranks, it does not qualify ─────────────────────────────────────
#
# The temptation is to add a fifth dimension and let a route in lift the score. That would
# quietly qualify leads on who we know rather than who needs the product - and the
# threshold was calibrated for four dimensions, so it would also move every existing
# decision without anyone choosing to. Verified live: two leads with identical descriptions,
# one with a contact and one without, both scored 5/4/4/5 = 18.

def test_reachability_is_not_one_of_the_scored_dimensions():
    from app.agents.sales.sdr import _DIMENSIONS, _REACH_RANK

    assert "reach" not in _DIMENSIONS
    assert "warm_path" not in _DIMENSIONS
    assert set(_REACH_RANK) == {"strong", "warm", "weak"}


def test_the_scoring_prompt_forbids_a_route_from_moving_the_score():
    import inspect

    from app.agents.sales.sdr import SalesDevelopmentRep

    src = inspect.getsource(SalesDevelopmentRep._qualify_leads)
    assert "WE KNOW SOMEONE HERE" in src
    assert "REACHABLE" in src
    assert "next_action" in src


def test_a_disqualified_lead_is_never_offered_an_introduction():
    """Asking somebody for a warm intro into a company we have already judged not worth
    pursuing spends a real relationship on a lead we are not going to work."""
    import inspect

    from app.agents.sales.sdr import SalesDevelopmentRep

    src = inspect.getsource(SalesDevelopmentRep._qualify_leads)
    assert 'r.get("verdict") != "disqualified"' in src


# ── Memory must never become a source of company names ──────────────────────────
#
# `_llm_json_ctx` puts recalled memory in front of the research, and to the model both
# blocks look the same. On a live run it returned four companies, two of which it had read
# in our own notes - one was a lead from an earlier test, written up as "Qualified lead in
# internal learning notes" and then given a resolved domain and stored as researched.
#
# This gets worse as memory fills: every list this tool writes becomes a source of names
# for the next one.

def test_a_company_not_in_the_research_is_dropped():
    from app.agents.sales.sdr import _only_from_evidence

    evidence = "SUIND, a Bengaluru drone startup, raised a seed round."
    kept, dropped = _only_from_evidence(
        [{"company": "SUIND"}, {"company": "RouteCo"}], evidence)
    assert [l["company"] for l in kept] == ["SUIND"]
    assert dropped == ["RouteCo"]


def test_spacing_does_not_hide_a_company_the_research_does_name():
    """"HeyNoah" and "Hey Noah" are one company written two ways."""
    from app.agents.sales.sdr import _only_from_evidence

    kept, _ = _only_from_evidence([{"company": "HeyNoah"}],
                                  "Hey Noah launched a voice product.")
    assert len(kept) == 1


def test_a_short_name_is_not_matched_inside_a_longer_word():
    """Squashing separators is what makes the spacing case work, and what would find
    "Rise" inside "enterprise" on every page about business software."""
    from app.agents.sales.sdr import _only_from_evidence

    kept, dropped = _only_from_evidence([{"company": "Rise"}],
                                        "Enterprise software is growing fast.")
    assert kept == [] and dropped == ["Rise"]
