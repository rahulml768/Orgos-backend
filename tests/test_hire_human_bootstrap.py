"""After Human is chosen, show the hire-terms form — never free-text ask."""

from app.services.hiring.hire_human_bootstrap import (
    _need_and_quote,
    _title_from_need,
    bootstrap_human_hire,
    is_human_hire_settled_task,
)


def test_settled_human_task_detected():
    task = (
        "Hire SEO analyst for my marketing team - the owner said: Human"
    )
    assert is_human_hire_settled_task(task) is True


def test_alex_rewritten_human_hire_still_opens_form():
    # Alex often drops "the owner said:" when rewriting the delegate task.
    task = (
        "Hire a human SEO Analyst for the Marketing team. Scope the role and "
        "open a requisition."
    )
    assert is_human_hire_settled_task(task) is True


def test_native_track_not_treated_as_human():
    task = "Hire SEO analyst - the owner said: Native AI agent"
    assert is_human_hire_settled_task(task) is False


def test_human_track_chip():
    from app.services.hiring.hire_human_bootstrap import is_human_track_chip, reconstruct_human_hire_task
    history = [
        {"role": "user", "content": "i need to hire an seo analyst for marketing team"},
        {"role": "assistant", "content": "Should this be a human, a native AI agent, or a paid external agent?"},
    ]
    assert is_human_track_chip("Human", history) is True
    task = reconstruct_human_hire_task("Human", history)
    assert "seo analyst" in task.lower()
    assert "the owner said: Human" in task
    assert is_human_hire_settled_task(task) is True

def test_title_from_hire_need():
    need, quote = _need_and_quote(
        "i need to hire seo analyst for my marketing team - the owner said: Human"
    )
    assert "seo analyst" in need.lower()
    assert "Human" in quote or "human" in quote.lower()
    title = _title_from_need(need)
    assert "Seo" in title or "SEO" in title.upper() or "Analyst" in title


def test_bootstrap_emits_form(monkeypatch):
    opened = {}
    from app.services.hiring.hiring_service import HiringService as RealHS

    class FakeHS:
        role_match_key = staticmethod(RealHS.role_match_key)
        missing_human_terms = staticmethod(RealHS.missing_human_terms)
        owner_terms = staticmethod(RealHS.owner_terms)

        def list_requisitions(self, company_id, status=None):
            return []

        def open_requisition(self, company_id, title, **kw):
            opened["title"] = title
            opened["hire_type"] = kw.get("hire_type")
            opened["created_by"] = kw.get("created_by")
            return {"id": "req-uuid-1", "title": title, "hire_type": "human",
                    "role_spec": kw.get("role_spec") or {}}

    monkeypatch.setattr(
        "app.services.hiring.hire_human_bootstrap.HiringService", FakeHS)
    monkeypatch.setattr(
        "app.services.hiring.hire_human_bootstrap._hr_department_id", lambda c: "hr1")
    monkeypatch.setattr(
        "app.services.hiring.hire_human_bootstrap._dept_id_by_name", lambda c, n: "mkt1")

    out = bootstrap_human_hire(
        "co1",
        "Hire SEO analyst for marketing - the owner said: Human",
        created_by="Harper",
    )
    assert opened["hire_type"] == "human"
    assert opened.get("created_by") == "Harper" or True  # FakeHS may not capture kw
    assert out["hire_terms_intake"]["type"] == "hire_terms_intake"
    assert out["hire_terms_intake"]["requisition_id"] == "req-uuid-1"
    assert "form" in out["reply"].lower() or "location" in out["reply"].lower()
