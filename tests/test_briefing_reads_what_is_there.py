"""A week of one workspace's briefings, checked against its records: each wrong line, read right."""
from app.services.social import digest_format as d

# Alex's update as it came back one morning: every heading plain, no asterisks.
PLAIN_UPDATE = (
    "Since yesterday\n"
    "- The demo-request form is still not live.\n\n"
    "What I did\n"
    "- Produced the CSS plan three days ago.\n\n"
    "What needs you\n"
    "- Confirm the embed code for the form.\n\n"
    "What happens next\n"
    "- Once confirmed, the form goes live."
)
BRIEFING = (
    "*Needs you*\n"
    "- Approve the five draft posts.\n\n"
    "*At risk*\n"
    "- The welcome emails are overdue.\n\n"
    "*Marketing — needs your decision*\n"
    "- Review the five draft posts."
)


def test_plain_headings_are_read_as_headings():
    titles = [s["title"] for s in d.parse(PLAIN_UPDATE)]
    assert titles == ["Since yesterday", "What I did", "What needs you", "What happens next"]


def test_the_email_counts_what_needs_the_founder_not_the_update_under_it():
    sections = d.parse(BRIEFING + "\n\n" + PLAIN_UPDATE)
    assert d.action_count(sections) == 4          # was 9: the update's eight lines sat under "needs your decision"


def test_a_short_sentence_is_not_taken_for_a_heading():
    text = "*Needs you*\n- Approve the posts\nThe form is late\n- second item"
    assert [s["title"] for s in d.parse(text)] == ["Needs you"]
    assert d.parse("What I did\nno item follows")[0]["title"] == ""       # a name with nothing listed under it stays text
    assert d.parse("Candidates\n- one")[0]["title"] == ""                 # "did" inside a word is not the name


def test_alex_update_with_plain_headings_reports_only_what_ran_today():
    from app.services.company.proactive_service import ProactiveService
    svc = ProactiveService.__new__(ProactiveService)
    out = svc._reconcile_did(PLAIN_UPDATE, actions=[{"type": "research_done", "topic": "the site", "sources": 1}])
    assert "CSS plan" not in out
    assert out.count("What I did") == 1 and "Researched “the site” against 1 source." in out
    assert "*What needs you*" in out and "embed code" in out


def test_a_steps_files_get_links(tmp_path, monkeypatch):
    from app.services.content import deliverable_files
    from app.services.departments.marketing_evidence import file_links, summary
    monkeypatch.setattr(deliverable_files, "STORAGE_ROOT", tmp_path)
    (tmp_path / "co" / "r1").mkdir(parents=True)
    (tmp_path / "co" / "r1" / "queue.html").write_text("<table></table>")
    flat = [{"report_id": "r1", "name": "queue.html", "title": "Posting queue", "format": "html"},
            {"report_id": "r1", "name": "gone.xlsx", "title": "Posting queue", "format": "xlsx"}]
    links = file_links("co", flat, "https://app.example")
    assert [link["label"] for link in links] == ["Posting queue (HTML)"]
    text = summary({"missions": [{"steps": [{"owner": "Marketing", "status": "done", "title": "X posts",
                                             "returned": {"when": "today 00:02", "file_links": links}}]}]})
    assert "[Posting queue (HTML)](https://app.example/deliverable?report=r1" in text
    assert "no verified file link" not in text


def test_a_question_that_only_says_approvals_wait_is_not_repeated():
    from app.services.company.team_activity import _only_waiting_approvals
    assert _only_waiting_approvals({"acted_on": ["waiting"], "subject_ids": ["waiting"]})
    assert not _only_waiting_approvals({"acted_on": ["waiting", "no_channel"]})
    assert not _only_waiting_approvals({"acted_on": []})


def test_numbered_parts_of_one_thing_are_one_approval():
    from datetime import datetime, timezone
    from app.services.company.team_activity import _grouped_approvals
    now = datetime(2026, 12, 9, tzinfo=timezone.utc)
    rows = [{"title": f"Schedule email: Welcome - Email {n}", "type": "email_campaign",
             "created_at": "2026-11-24T03:44:00+00:00"} for n in (1, 2, 3)]
    rows.append({"title": "Approve all: week posts (5 posts)", "type": "social_campaign",
                 "created_at": "2026-11-29T12:16:00+00:00"})
    groups = _grouped_approvals(rows, now)
    assert groups[0] == {"title": "Schedule email: Welcome - Email 1/2/3", "type": "email_campaign",
                         "count": 3, "waiting_days": 14}
    assert groups[1]["title"] == "Approve all: week posts (5 posts)" and groups[1]["count"] == 1


def test_the_briefing_writer_sees_each_approval_and_its_age():
    from app.services.company.briefing_service import BriefingService
    svc = BriefingService.__new__(BriefingService)
    data = {"team": {"approvals": [{"title": "Schedule email: Welcome 1", "waiting_days": 15},
                                   {"title": "Approve all: week posts (5 posts)", "waiting_days": 10}]},
            "pending_approvals": 2, "overdue": [], "commitments": [], "open_tasks": 0, "stale": [],
            "questions": [], "meetings": [], "okrs": [], "company": {}}
    text = svc._structured_summary(data)
    assert "PENDING APPROVALS (2), oldest first" in text
    assert "'Schedule email: Welcome 1' (waiting 15 days)" in text
    assert "(waiting 10 days)" in text


def test_a_csv_written_in_the_reply_is_saved_as_a_spreadsheet(tmp_path, monkeypatch):
    from app.services.analytics import research_deliverable_service as rds
    from app.services.company.initiative_runner import tables_in_reply
    from app.agents.ceo.delegation_result import _harvest_artifacts
    monkeypatch.setattr(rds, "_STORAGE_ROOT", tmp_path)
    reply = ("**Weekly forecast template**\n\n```csv\ndate,demo_requests,approvals\n"
             "2026-12-09,0,0\n2026-12-10,0,0\n```\nDone.")
    files = _harvest_artifacts({"artifacts": tables_in_reply("co", reply, title="Weekly forecast", role="analyst")})
    assert files and all(f["report_id"] for f in files)
    assert any(f["name"].endswith((".xlsx", ".csv")) for f in files)
    assert (tmp_path / "co" / files[0]["report_id"] / files[0]["name"]).exists()
    assert tables_in_reply("co", "no table here", title="x", role="analyst") == []
    assert tables_in_reply("co", "```csv\nonly_a_header\n```", title="x", role="analyst") == []


def test_the_weekly_review_starts_at_its_first_part():
    from app.services.company.proactive_service import ProactiveService
    text = ("**Task creation failed** - the request was missing a title.\n\n---\n\n"
            "**Company summary**\nThings moved.\n\n**Risks**\n- The form is late.")
    out = ProactiveService._from_first_part(text)
    assert out.startswith("**Company summary**") and "Task creation failed" not in out
    whole = "**1. Company summary**\nThings moved."
    assert ProactiveService._from_first_part(whole) == whole


def test_posts_for_review_are_checked_for_an_approval():
    import inspect
    from app.services.company import initiative_runner
    assert "the posts in Approvals" in inspect.getsource(initiative_runner.what_was_delivered)


def test_a_passed_event_is_not_what_moved_lately():
    from app.repositories.temporal_repository import TemporalRepository
    calls = []

    class Chain:
        def __getattr__(self, name):
            return lambda *a, **k: (calls.append((name, a)), self)[1]

        def execute(self):
            return type("R", (), {"data": []})()

    repo = TemporalRepository.__new__(TemporalRepository)
    repo._db, repo._table = type("DB", (), {"table": lambda self, t: Chain()})(), "temporal_memory"
    repo.recent("co")
    assert ("or_", ("kind.is.null,kind.neq.event",)) in calls


def test_an_item_that_says_nothing_goes_with_its_heading():
    from app.services.company.briefing_service import BriefingService
    text = "*Needs you*\n- Approve the posts\n\n*Next*\n- (No new work confirmed as started today.)\n\nApprove them now."
    out = BriefingService._without_copied_times(BriefingService._without_empty_items(text), "")
    assert "*Next*" not in out and "No new work" not in out
    assert "*Needs you*" in out and "Approve them now." in out


def test_an_unchanged_site_score_raised_again_says_it_is_not_news(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.services.analytics import opportunity_service
    from app.services.company.proactive_service import ProactiveService
    site = {"url": "https://site.example", "performance_score": 94, "lcp": "1.4 s", "cls": 0,
            "top_opportunities": [{"issue": "Reduce unused CSS", "savings_ms": 150}]}
    monkeypatch.setattr(opportunity_service.OpportunityService, "__init__", lambda self: None)
    monkeypatch.setattr(opportunity_service.OpportunityService, "gather", lambda self, *a, **k: {"site_health": site})
    day = (datetime.now(timezone.utc) - timedelta(days=6)).strftime("%Y-%m-%d")
    svc = ProactiveService.__new__(ProactiveService)
    svc._memory = type("M", (), {"get_by_type": lambda self, *a, **k: [{"content": f"{day}|94"}],
                                 "save": lambda self, *a, **k: None})()
    out = svc._outside("co")
    assert "94/100" in out and f"UNCHANGED since {day}" in out
    svc._memory = type("M", (), {"get_by_type": lambda self, *a, **k: [{"content": f"{day}|70"}],
                                 "save": lambda self, *a, **k: None})()
    assert "UNCHANGED" not in svc._outside("co")


def test_a_chat_request_whose_work_came_back_is_done_not_in_progress():
    from app.agents.ceo.delegation import _work_item_state
    done = _work_item_state({"output": "Here is the post: " + "a launch line people can use. " * 4}, [], [], [])
    assert done["status"] == "done" and done["completed_at"]
    pointer = {"output": "The tracking plan is fully detailed above; no additional clarification or tool calls are required."}
    assert _work_item_state(pointer, [], [], []) == {"status": "in_progress"}
    assert _work_item_state({"output": "x", "failed": True}, [], [], []) == {"status": "in_progress"}
    waiting = _work_item_state({"output": ""}, [{"provider": "twitter"}], [], [])
    assert waiting == {"status": "in_progress"}


def test_work_written_into_the_reply_links_to_the_chat():
    from app.services.company.team_activity import _chat_url
    from app.services.departments.marketing_evidence import summary
    url = _chat_url({"delivery": {"refs": {"chat": {"session_id": "s1"}}}}, "https://app.example/")
    assert url == "https://app.example/chat/s1"
    assert _chat_url({}, "https://app.example") is None
    text = summary({"missions": [{"steps": [{"owner": "Marketing", "status": "done", "title": "Forecast template",
                                             "returned": {"when": "yesterday 00:01", "chat_url": url}}]}]})
    assert "[read it in the chat](https://app.example/chat/s1)" in text
    assert "no verified file link" not in text
