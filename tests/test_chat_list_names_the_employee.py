"""A thread with one of the team says who it is with - in the session list, not only at creation.

Measured: opened from a reload or the history panel, a chat with Reese read "Chat with Team
member", a "T" for a face and "Message team member…" - the list carried only employee_id.
"""

from app.services import chat_service
from tests.fake_supabase import DB


def test_employee_threads_carry_name_role_team_and_portrait(monkeypatch):
    db = DB()
    db.tables["department_employees"] = [
        {"id": "e1", "name": "Reese", "role": "seo_specialist", "departments": {"name": "Marketing"}},
    ]
    reads = []
    real = db.table
    db.table = lambda name: (reads.append(name), real(name))[1]
    monkeypatch.setattr("app.db.client.supabase", db)
    rows = [{"id": "s1", "employee_id": "e1", "session_kind": "employee"},
            {"id": "s2", "employee_id": None, "session_kind": "alex"}]
    chat_service._with_employees(rows)
    assert rows[0]["employee_name"] == "Reese" and rows[0]["employee_role"] == "seo_specialist"
    assert rows[0]["department_name"] == "Marketing"
    assert rows[0]["employee_avatar"]                      # the backend's own portrait slug
    assert "employee_name" not in rows[1]                  # Alex's thread is left alone
    assert reads.count("department_employees") == 1        # one read for the whole page


def test_a_page_with_no_employee_threads_reads_nothing(monkeypatch):
    monkeypatch.setattr("app.db.client.supabase", None)    # would raise if touched
    rows = [{"id": "s1", "employee_id": None}]
    chat_service._with_employees(rows)
    assert rows == [{"id": "s1", "employee_id": None}]


def test_work_handed_back_is_not_open_work():
    """Reese listed a keyword map she finished days ago under 'Open tasks' - its task stays
    in_progress after hand-back, which the Work page reads as waiting on the founder."""
    from app.services.employee_chat_service import EmployeeChatService, _handed_back
    done_and_waiting = {"status": "in_progress", "output": {"deliverable": "Keyword map ..."}}
    assert _handed_back(done_and_waiting) and not _handed_back({"status": "in_progress", "output": {}})
    assert not _handed_back({"status": "pending", "output": {"deliverable": "x"}})
    status = {"availability": "delivered", "tasks": [
        {"title": "Create a keyword map", "status": "in_progress", "handed_back": True},
        {"title": "Fix the robots file", "status": "in_progress", "handed_back": False}]}
    reply = EmployeeChatService._format_status_reply(None, {"name": "Reese", "role": "seo_specialist"}, status)
    open_part, waiting_part = reply.split("Handed back - waiting for your review:")
    assert "Fix the robots file" in open_part and "Create a keyword map" not in open_part
    assert "Create a keyword map" in waiting_part


def test_the_status_shows_what_was_learned_not_task_echoes():
    from app.services.employee_chat_service import EmployeeChatService
    status = {"availability": "idle", "tasks": [], "recent_memory": [
        {"content": "seo_specialist: Execute ONLY the assigned mission step with your own tools.", "memory_type": "agent_work"},
        {"content": "seo_specialist learning: Service pages rank for 'AI SEO agent' at position 18.", "memory_type": "agent_learning"}]}
    reply = EmployeeChatService._format_status_reply(None, {"name": "Reese", "role": "seo_specialist"}, status)
    assert "Execute ONLY" not in reply
    assert "What I remember:\n- Service pages rank for 'AI SEO agent' at position 18." in reply
