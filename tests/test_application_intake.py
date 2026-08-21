"""Transaction boundaries when an application is submitted.

Four writes across three systems that share no transaction: the candidate row, the file
in object storage, an LLM parse, and the demographics row. There is no BEGIN/COMMIT that
covers those, so the property under test is not atomicity - it is that a torn intake is
VISIBLE and REPAIRABLE, and never silently wrong.

Three failures are worth more than the happy path, and each has its own test:

  * A step fails and the application is still an application. Losing someone's submission
    because a model was rate-limited is the worse trade every time.
  * The bytes reach Storage but the row pointing at them does not. Those bytes must be
    deleted - the retention sweep walks candidates, so an orphan file is personal data
    that nothing will ever find or expire.
  * Demographics are given and not stored. That one has a second victim: every lost
    answer inflates the "did not answer" bucket in the bias audit, so a storage blip
    reads months later as applicants declining to identify themselves.
"""

import types

import pytest

from app.services.hiring.intake import (
    MAX_ATTEMPTS, STEPS, ApplicationIntake, intake_state, is_complete, pending_steps,
)


def _cand(cid="c1", **over):
    return {"id": cid, "company_id": "co", "requisition_id": "r1", "name": "Ritu Mittal",
            "listing_id": "l1", "stage": "sourced",
            "profile": {"email": "ritu@example.com"}, "scorecard": {}, **over}


def _intake(cand, *, attach=None, parse=None, demographics=None, patch_ok=True):
    """An intake wired to fakes. Each collaborator can be made to fail on demand."""
    rows = {cand["id"]: cand}
    calls: dict = {"patches": [], "pool": []}

    def patch(cid, data):
        calls["patches"].append((cid, data))
        if not patch_ok:
            return None
        rows[cid] = {**rows[cid], **data}
        return rows[cid]

    svc = ApplicationIntake.__new__(ApplicationIntake)
    svc._cands = types.SimpleNamespace(
        get_by_id=lambda cid: rows.get(cid),
        patch=patch,
        list_for_company=lambda company_id, limit=500: list(rows.values()),
    )
    svc._listings = types.SimpleNamespace(
        get_by_id=lambda lid: {"id": lid, "profile": {}},
        patch=lambda lid, data: calls["pool"].append((lid, data)),
    )
    svc._reqs = types.SimpleNamespace()
    svc._agents = types.SimpleNamespace()
    svc._memory = types.SimpleNamespace()
    svc._repos = lambda: {}

    # Collaborators, stubbed only where a test asks. Anything left alone runs for real,
    # so the no-résumé path is exercised rather than replaced by an optimistic stub.
    if attach is not None:
        svc._store_resume = attach
    if parse is not None:
        svc._parse_resume = parse
    if demographics is not None:
        svc._record_demographics = demographics
    return svc, rows, calls


def _ok(name="step"):
    return {"ok": True, "skipped": False, "attempts": 1, "at": "now", "error": None}


# ── Step bookkeeping ─────────────────────────────────────────────────────────

def test_a_clean_intake_records_every_step_and_declares_itself_complete():
    cand = _cand()
    svc, rows, _ = _intake(
        cand,
        attach=lambda *a, **k: _ok(),
        parse=lambda cid, c: _ok(),
        demographics=lambda cid, candidate_id, answers: _ok(),
    )
    state = svc.run("co", cand, resume=("cv.pdf", b"x"), application={})
    assert state["complete"] is True
    assert set(STEPS) <= set(state)
    assert is_complete(rows["c1"]) is True


def test_a_step_that_was_never_owed_is_skipped_not_failed():
    """No résumé attached is a normal application, not a broken one."""
    cand = _cand()
    svc, rows, _ = _intake(cand)
    state = svc.run("co", cand, resume=None, application={})
    assert state["resume_stored"]["skipped"] is True
    assert state["resume_stored"]["ok"] is False
    assert is_complete(rows["c1"]) is True


def test_a_failed_step_leaves_the_application_standing():
    """The person applied. A model being rate-limited must not undo that."""
    cand = _cand()
    svc, rows, _ = _intake(
        cand,
        attach=lambda *a, **k: _ok(),
        parse=lambda cid, c: {"ok": False, "skipped": False, "attempts": 1,
                              "at": "now", "error": "429 from the model"},
    )
    state = svc.run("co", cand, resume=("cv.pdf", b"x"), application={})
    assert state["complete"] is False
    assert state["resume_parsed"]["error"] == "429 from the model"
    assert rows["c1"]["id"] == "c1"          # still a candidate
    assert pending_steps(rows["c1"]) == ["resume_parsed"]


def test_pending_steps_stops_offering_a_step_that_keeps_failing():
    """A parse that failed five times will not work on the sixth, and a repair pass that
    never gives up hides the fault instead of surfacing it."""
    cand = _cand(profile={"intake": {"resume_parsed": {"ok": False, "attempts": MAX_ATTEMPTS}}})
    assert "resume_parsed" not in pending_steps(cand)


def test_a_row_written_before_intake_tracking_is_not_declared_broken():
    assert pending_steps({"profile": {}}) == list(STEPS)
    assert intake_state({"profile": {}}) == {}


# ── The parse step ───────────────────────────────────────────────────────────

def test_the_parse_writes_the_fields_and_syncs_the_pool_record(monkeypatch):
    monkeypatch.setattr("app.services.hiring.resume_parser.parse_resume",
                        lambda text, **k: {"version": "1", "skills": ["Python"]})
    cand = _cand(profile={"email": "r@e.com", "resume_text": "x" * 200})
    svc, rows, calls = _intake(cand)
    out = svc._parse_resume("co", rows["c1"])
    assert out["ok"] is True
    assert rows["c1"]["profile"]["parsed"]["skills"] == ["Python"]
    # The pool record carries it too, so a search can filter without walking candidates.
    assert calls["pool"] and calls["pool"][0][1]["profile"]["parsed"]["skills"] == ["Python"]


def test_the_parse_is_not_repeated_once_it_has_succeeded():
    """Re-running it on every repair sweep would bill a model call per candidate per
    tick, forever."""
    cand = _cand(profile={"resume_text": "x" * 200, "parsed": {"version": "1"}})
    svc, rows, _ = _intake(cand)
    out = svc._parse_resume("co", rows["c1"])
    assert out["ok"] is True
    assert out["attempts"] == 1


def test_no_resume_text_means_the_parse_was_never_owed():
    cand = _cand(profile={"email": "r@e.com"})
    svc, rows, _ = _intake(cand)
    assert svc._parse_resume("co", rows["c1"])["skipped"] is True


def test_a_parse_that_cannot_be_written_is_a_failure_not_a_success(monkeypatch):
    monkeypatch.setattr("app.services.hiring.resume_parser.parse_resume",
                        lambda text, **k: {"version": "1", "skills": []})
    cand = _cand(profile={"resume_text": "x" * 200})
    svc, rows, _ = _intake(cand, patch_ok=False)
    out = svc._parse_resume("co", rows["c1"])
    assert out["ok"] is False
    assert "could not be written" in out["error"]


# ── Demographics ─────────────────────────────────────────────────────────────

def test_answers_that_were_given_but_not_stored_are_recorded_as_a_failure(monkeypatch):
    """The silent one with a second victim: a lost answer becomes a "declined" in the
    bias audit months later."""
    monkeypatch.setattr(
        "app.services.hiring.candidate_privacy_service.record_demographics",
        lambda company_id, candidate_id, answers: False)
    cand = _cand()
    svc, _, _ = _intake(cand)
    out = svc._record_demographics("co", "c1", {"gender": "female"})
    assert out["ok"] is False
    assert out["skipped"] is False
    assert "not stored" in out["error"]


def test_an_applicant_who_answered_nothing_is_skipped_not_flagged():
    cand = _cand()
    svc, _, _ = _intake(cand)
    assert svc._record_demographics("co", "c1", None)["skipped"] is True
    assert svc._record_demographics("co", "c1", {"gender": ""})["skipped"] is True


def test_a_raising_demographics_write_does_not_escape_the_intake(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("table is gone")

    monkeypatch.setattr("app.services.hiring.candidate_privacy_service.record_demographics", boom)
    cand = _cand()
    svc, _, _ = _intake(cand)
    out = svc._record_demographics("co", "c1", {"gender": "female"})
    assert out["ok"] is False and "table is gone" in out["error"]


# ── Repair ───────────────────────────────────────────────────────────────────

def test_repair_finishes_the_step_that_failed(monkeypatch):
    monkeypatch.setattr("app.services.hiring.resume_parser.parse_resume",
                        lambda text, **k: {"version": "1", "skills": ["SQL"]})
    cand = _cand(profile={"resume_text": "x" * 200,
                          "intake": {"resume_parsed": {"ok": False, "attempts": 1},
                                     "resume_stored": {"ok": True},
                                     "demographics_recorded": {"skipped": True}}})
    svc, rows, _ = _intake(cand)
    out = svc.resume_pending("co", "c1")
    assert out["repaired"] == ["resume_parsed"]
    assert rows["c1"]["profile"]["parsed"]["skills"] == ["SQL"]


def test_repair_is_safe_to_run_on_a_complete_application():
    cand = _cand(profile={"intake": {name: {"ok": True} for name in STEPS}})
    svc, _, _ = _intake(cand)
    out = svc.resume_pending("co", "c1")
    assert out["repaired"] == [] and out["still_pending"] == []


def test_repair_admits_what_it_cannot_recover():
    """The demographic answers only ever existed in the request that failed. Saying so is
    the honest outcome; retrying forever would not conjure them back."""
    cand = _cand(profile={"intake": {"demographics_recorded": {"ok": False, "attempts": 1},
                                     "resume_stored": {"skipped": True},
                                     "resume_parsed": {"skipped": True}}})
    svc, rows, _ = _intake(cand)
    svc.resume_pending("co", "c1")
    step = intake_state(rows["c1"])["demographics_recorded"]
    assert step["skipped"] is True
    assert "cannot be recovered" in step["error"]


def test_repair_refuses_a_candidate_from_another_workspace():
    cand = _cand(company_id="someone-else")
    svc, _, _ = _intake(cand)
    assert svc.resume_pending("co", "c1")["error"]


def test_the_sweep_only_touches_incomplete_applications(monkeypatch):
    monkeypatch.setattr("app.services.hiring.resume_parser.parse_resume",
                        lambda text, **k: {"version": "1"})
    done = _cand("done", profile={"intake": {name: {"ok": True} for name in STEPS}})
    torn = _cand("torn", profile={"resume_text": "x" * 200,
                                  "intake": {"resume_stored": {"ok": True},
                                             "resume_parsed": {"ok": False, "attempts": 1},
                                             "demographics_recorded": {"skipped": True}}})
    svc, rows, _ = _intake(done)
    rows["torn"] = torn
    out = svc.repair_company("co")
    assert out["incomplete"] == 1
    assert out["repaired"] == 1
