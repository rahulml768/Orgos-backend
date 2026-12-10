"""A teammate who is stuck asks - more than once if the work needs it - and work that stopped
on the founder comes back to them the moment the founder answers.

Two gaps this closes. A specialist could ask its director one question per run; with two real
gaps the second was answered "use your judgement", which is how a draft ships with a guessed
name. And a specialist that stopped because only the founder knew something wrote "I need X"
and ended: nothing held the question, so an answer given later found no work to go back to.
"""
from types import SimpleNamespace

import app.services.company.waiting_work as ww
from app.agents.base import CLARIFY_LIMIT, EmployeeAgent
from app.agents.ceo.agent import NEEDS_FOUNDER


def _specialist(replies):
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.node = {"id": "n1", "name": "Quinn", "role": "social_media_manager",
                  "department_id": "d1"}
    agent.company_id = "co"
    agent._task = "Write the post announcing our partnership."
    agent._chat_session_id = "thread-1"
    agent._clarifications_used = 0
    agent._clarify_log = []
    agent._needs_founder = ""
    agent._orch_emit = None
    agent._orch_node_id = None
    agent._agents = SimpleNamespace(get_department=lambda _id: {"name": "Marketing"})
    asked = []

    def reply(question):
        asked.append(question)
        return replies.pop(0)
    agent._director_reply_fn = reply
    return agent, asked


def test_a_second_question_is_answered_and_carries_the_first_one_with_it():
    agent, asked = _specialist(["Friendly, two lines.", "Use the logo top-right."])
    first, _ = agent._clarify({"question": "What tone?"})
    second, _ = agent._clarify({"question": "Where does the logo go?"})
    assert first["director_answer"] == "Friendly, two lines."
    assert second["director_answer"] == "Use the logo top-right."
    # The director sees what it already said, so a repeat is pointed back, not re-asked.
    assert "Q: What tone?" in asked[1] and "A: Friendly, two lines." in asked[1]


def test_the_ceiling_still_holds_past_the_limit():
    agent, asked = _specialist([f"answer {i}" for i in range(CLARIFY_LIMIT)])
    for i in range(CLARIFY_LIMIT):
        agent._clarify({"question": f"question {i}"})
    over, event = agent._clarify({"question": "one more"})
    assert CLARIFY_LIMIT == 3 and len(asked) == CLARIFY_LIMIT
    assert event["type"] == "clarification_skipped" and "proceed" in over["answer"]


def test_only_the_founder_knows_stops_the_work_and_names_the_gap_with_the_marker():
    agent, asked = _specialist([f"{NEEDS_FOUNDER}: the partner's name"])
    out, event = agent._clarify({"question": "Who is the partner?"})
    assert agent._needs_founder == "the partner's name"
    assert event["type"] == "clarification_needs_founder"
    assert "do NOT write the deliverable" in out["director_answer"]
    # The same marker every specialist uses for a missing value - one way to detect it.
    assert f"'{ww.MARKER} <what it is>'" in out["director_answer"]
    assert "the work comes back to you when they answer" in out["director_answer"]
    # Waiting on the founder, the director cannot unblock it - no more questions to it.
    again, event = agent._clarify({"question": "Any guess at the name?"})
    assert len(asked) == 1 and event["type"] == "clarification_skipped"
    assert "already waiting on the founder" in again["answer"]


class _Store:
    def __init__(self, open_rows=()):
        self.open_rows, self.recorded = list(open_rows), []

    def open_requests(self, company_id):
        return self.open_rows

    def record(self, row):
        self.recorded.append(row)
        return {"id": "new", **row}


def _record(monkeypatch, store, **over):
    monkeypatch.setattr("app.repositories.department_signal_repository."
                        "DepartmentSignalRepository", lambda: store)
    args = dict(node={"id": "n1", "name": "Quinn", "role": "social_media_manager"},
                agent_id="n1", department="Marketing", task="Write the post.",
                missing="the partner's name", session_id="thread-1")
    args.update(over)
    return ww.record("co", **args)


def test_stopped_work_is_held_as_an_open_request_with_everything_needed_to_resume(monkeypatch):
    store = _Store()
    row = _record(monkeypatch, store)
    saved = store.recorded[0]
    assert row["id"] == "new"
    assert saved["kind"] == ww.WORK_WAITING and saved["decision"] == "escalate"
    assert saved["department"] == "Marketing"
    assert "Quinn (social media manager) stopped and is waiting on you: the partner's name" \
        == saved["reason"]
    assert saved["payload"] == {"agent_id": "n1", "role": "social_media_manager", "name": "Quinn",
                                "task": "Write the post.", "missing": "the partner's name",
                                "session_id": "thread-1", "founder_said": ""}


def test_the_same_stop_retried_is_one_question_and_work_outside_a_chat_is_not_held(monkeypatch):
    existing = {"id": "old", "kind": ww.WORK_WAITING,
                "payload": {"role": "social_media_manager", "session_id": "thread-1",
                            "task": "Write the post."}}
    store = _Store([existing])
    assert _record(monkeypatch, store)["id"] == "old" and not store.recorded
    # Plan steps and routines keep their own record of what they need.
    assert _record(monkeypatch, _Store(), session_id=None) is None


def test_the_gaps_a_draft_names_are_read_off_its_marker_lines():
    draft = ("Here is the post.\n\nWe are partnering with **Needs your input: partner name** to...\n"
             "Needs your input: go-live date\n- Needs your input: partner name\nNothing else.")
    assert ww.missing_in(draft) == ["partner name", "go-live date"]
    assert ww.missing_in("| Partner | Needs your input: partner's legal name |") == \
        ["partner's legal name"]
    # The marker set in bold, as the playbook documents write it.
    assert ww.missing_in("**Needs your input:** which companies do customers compare you with?") \
        == ["which companies do customers compare you with?"]
    assert ww.missing_in("All done, nothing missing.") == []
    # The specialist rules prescribe exactly this marker; changing one means changing both.
    from app.agents.base import EmployeeAgent
    import inspect
    assert ww.MARKER.rstrip(":") in inspect.getsource(EmployeeAgent)


def test_a_hand_off_that_came_back_waiting_is_held_and_alex_is_told_how_to_close_it(monkeypatch):
    held = []
    monkeypatch.setattr(ww, "record", lambda company_id, **k: held.append(k) or
                        {"id": "req-9", "payload": {"missing": k["missing"]}})
    agent = SimpleNamespace(_needs_founder="")
    result = {"output": "Draft ready.\nNeeds your input: partner name\nNeeds your input: go-live date"}
    row = ww.from_run("co", result, agent=agent, node={"id": "n1", "name": "Quinn"},
                      department="Marketing", task="Write the post.", session_id="thread-1")
    assert held[0]["missing"] == "partner name; go-live date" and held[0]["session_id"] == "thread-1"
    note = ww.note_for_alex(row, "Quinn")
    assert "QUINN IS WAITING ON THE FOUNDER FOR: partner name; go-live date" in note
    assert "resolve it (kind=department_request, id=req-9" in note
    assert "Do not fill any of it in yourself" in note
    # A clarify that stopped on the founder counts even if the draft forgot the marker.
    held.clear()
    ww.from_run("co", {"output": "I need one thing first."}, agent=SimpleNamespace(
        _needs_founder="the partner's name"), node={"id": "n1"}, department="M", task="t",
        session_id="s")
    assert held[0]["missing"] == "the partner's name"
    # With its own marker lines, those say it - not both, which named the same two things twice.
    held.clear()
    ww.from_run("co", {"output": "Needs your input: - Partner name\nNeeds your input: go-live date"},
                agent=SimpleNamespace(_needs_founder="partner name, go-live date"),
                node={"id": "n1"}, department="M", task="t", session_id="s")
    assert held[0]["missing"] == "Partner name; go-live date"
    # Finished work is not held.
    held.clear()
    assert ww.from_run("co", {"output": "Here is the post."}, agent=agent, node={"id": "n1"},
                       department="M", task="t", session_id="s") is None and not held


def test_alex_s_hand_off_carries_the_waiting_note(monkeypatch):
    from app.agents.ceo.agent import CeoAgent
    monkeypatch.setattr(ww, "from_run", lambda *a, **k: {"id": "req-9",
                                                          "payload": {"missing": "partner name"}})
    alex = CeoAgent.__new__(CeoAgent)
    alex.company_id, alex._thread_id = "co", "thread-1"
    out = {"instruction": "Show the draft."}
    alex._hold_waiting_work(out, {"output": "x"}, SimpleNamespace(), {"name": "Quinn"},
                            "Marketing", "Write the post.")
    assert out["waiting_on_founder"] == {"request_id": "req-9", "missing": "partner name"}
    assert out["instruction"].startswith("Show the draft.") and "req-9" in out["instruction"]


def test_answering_hands_the_task_back_with_the_answer_and_posts_into_its_chat(monkeypatch):
    posted, ran = [], {}

    class Worker:
        _needs_founder = ""

        def run(self, task):
            ran["task"] = task
            ran["job"] = (self._job.request, list(self._job.earlier_requests))
            ran["flags"] = {k: getattr(self, k, None) for k in ("_hold_sends", "_drafts_allowed")}
            ran["director"] = getattr(self, "_director_name", None)
            return {"output": "Here is the post: we are partnering with Acme."}

    monkeypatch.setattr("app.agents.registry.agent_for", lambda company_id, node, depth=0: Worker())
    monkeypatch.setattr(ww, "_post", lambda session, body, meta: posted.append((session, body, meta)))
    request = {"id": "req-1", "kind": ww.WORK_WAITING,
               "payload": {"role": "social_media_manager", "name": "Quinn",
                           "task": "Write the post.", "missing": "the partner's name",
                           "session_id": "thread-1",
                           "founder_said": "Announce our new partner on LinkedIn"}}
    ww._finish("co", request, "Acme", {"name": "Quinn", "role": "social_media_manager"},
               {"_hold_sends": True, "_drafts_allowed": False}, reply_fn=lambda q: "ok")
    assert ran["task"].startswith("Write the post.")
    assert "WAITING FOR THE FOUNDER: the partner's name" in ran["task"]
    assert "THE FOUNDER HAS NOW ANSWERED: Acme" in ran["task"]
    assert ran["flags"] == {"_hold_sends": True, "_drafts_allowed": False}
    assert ran["director"] == "Alex"
    # The founder's own words go in as the job's request: what the claim check counts as said.
    assert ran["job"][0] == "Acme" and "Announce our new partner" in ran["job"][1][0]
    session, body, meta = posted[0]
    assert session == "thread-1" and "Quinn picked this back up" in body and "Acme" in body
    assert meta["resumed_work"]["status"] == "done" and meta["unprompted"] is True


def test_a_request_that_is_not_waiting_work_or_has_no_teammate_is_not_resumed(monkeypatch):
    assert ww.resume("co", {"kind": "DEPARTMENT_BLOCKER", "payload": {}}, "x")["resumed"] is False
    monkeypatch.setattr(ww, "_remember", lambda *a: None)
    monkeypatch.setattr(ww, "_find_node", lambda company_id, payload: None)
    gone = ww.resume("co", {"kind": ww.WORK_WAITING,
                            "payload": {"task": "t", "session_id": "s", "name": "Quinn"}}, "x")
    assert gone == {"resumed": False, "why": "Quinn is no longer on the team"}


def test_alex_resolving_waiting_work_restarts_it_and_says_where_it_will_land(monkeypatch):
    from app.agents.ceo.agent import CeoAgent
    row = {"id": "req-1", "kind": ww.WORK_WAITING, "department": "Marketing",
           "payload": {"task": "Write the post.", "session_id": "thread-1"}}
    monkeypatch.setattr("app.repositories.department_signal_repository."
                        "DepartmentSignalRepository",
                        lambda: SimpleNamespace(answer=lambda sid, co, answer: row))
    monkeypatch.setattr("app.agents.ceo.agent._invalidate_snapshot", lambda co: None)
    started = {}
    monkeypatch.setattr(ww, "resume", lambda co, request, answer, flags=None, reply_fn=None,
                        post_to=None: started.update(answer=answer, flags=flags, post_to=post_to) or
                        {"resumed": True, "agent": "Quinn", "session_id": post_to})
    alex = CeoAgent.__new__(CeoAgent)
    alex.company_id, alex._thread_id = "co", "thread-1"
    alex._make_alex_reply_fn = lambda task: (lambda q: "ok")
    out, event = alex._resolve_department_request({"signal_id": "req-1", "answer": "Acme"})
    assert started["answer"] == "Acme" and "_hold_sends" in started["flags"]
    # The finished work lands where the founder answered - the chat they are looking at.
    assert started["post_to"] == "thread-1"
    assert event["type"] == "waiting_work_resumed" and out["resumed"] is True
    assert "in this chat" in out["note"] and "do not claim it is finished" in out["note"]


def test_an_answered_request_is_not_answered_twice():
    """A second answer would restart the same work twice - the update is open-only."""
    calls = []

    class Q:
        def __getattr__(self, name):
            return lambda *a, **k: calls.append((name, a)) or self

    from app.repositories.department_signal_repository import DepartmentSignalRepository
    repo = DepartmentSignalRepository.__new__(DepartmentSignalRepository)
    repo._db, repo._table = SimpleNamespace(table=lambda name: Q()), "department_signals"
    repo._run = lambda query: []
    assert repo.answer("req-1", "co", "Acme") is None
    assert ("is_", ("outcome", "null")) in calls


def test_both_post_writers_keep_the_founder_s_point_and_name_what_it_lacks():
    # Live: asked to announce a partner it had not been told the name of, the writer dropped
    # the partnership and wrote the general company pitch - the one thing it did know. Told
    # to mark the gap inside the copy instead, the editing passes turned the marker into
    # "Agentra and we need your input:" - so the gap is a field, not text in the post.
    import inspect
    from app.agents.marketing.social_copy import SocialCopyMixin
    from app.agents.marketing import social_media_manager, writer_formats
    src = inspect.getsource(SocialCopyMixin.social_shape_brief)
    assert "THE FOUNDER'S POINT IS THE POST" in src
    assert "do not write around the gap" in src and "NEEDS_FIELD" in src
    assert "put the general company pitch in its place" in src
    # Both writers ask for the field and stop on it before anything is stored or drawn.
    for module, tool in ((social_media_manager, "adapt_posts_for_platforms"),
                         (writer_formats, "write_social_posts")):
        body = inspect.getsource(module)
        assert "self.NEEDS_SPEC" in body
        assert f'founder_gap_error("{tool}", gaps)' in body


def test_a_draft_that_names_a_gap_stops_and_sends_the_agent_to_ask():
    from app.agents.marketing.social_copy import SocialCopyMixin
    from app.agents.base import CLARIFY_FOUNDER_FACT

    class Writer(SocialCopyMixin):
        def _err(self, tool, message):
            return ({"error": message}, {"type": "error", "tool": tool})

    w = Writer()
    assert w.founder_gap({"posts": [], "needs_from_founder": [" partner name ", "", "go-live date"]}) \
        == ["partner name", "go-live date"]
    assert w.founder_gap({"posts": [{"copy": "x"}]}) == [] and w.founder_gap(None) == []
    out, event = w.founder_gap_error("adapt_posts_for_platforms", ["partner name"])
    assert "cannot say what the founder asked without: partner name" in out["error"]
    assert f"about='{CLARIFY_FOUNDER_FACT}'" in out["error"]
    assert f"'{ww.MARKER} <what it is>'" in out["error"]


def test_a_fact_only_the_founder_has_is_asked_at_once_not_sent_back_to_look():
    # Live: the social media manager planned to ask first for a partner's name nobody had
    # given; sent back to run its tools, it wrote a generic post and paid for three pictures
    # of "[Partner Name]".
    from app.agents.base import CLARIFY_FOUNDER_FACT, CLARIFY_UNCLEAR
    asked = []
    agent, _ = _specialist([f"{NEEDS_FOUNDER}: the partner's name"])
    agent._plan = ["recall", "adapt_posts_for_platforms"]
    agent._plan_shortfall = lambda: ["recall", "adapt_posts_for_platforms"]
    agent._asked_before_acting = False
    agent._tools_override = None
    agent._allowed_tools = None
    agent._clarify = lambda args: asked.append(args) or ({"ok": True}, {"type": "clarification"})
    out, _ = agent._execute("clarify", {"question": "Which partner?", "about": CLARIFY_FOUNDER_FACT}, [])
    assert asked and out == {"ok": True}
    # Something unclear in the brief still goes back to the agent's own tools first.
    asked.clear()
    agent._asked_before_acting = False
    out, _ = agent._execute("clarify", {"question": "Which tone?", "about": CLARIFY_UNCLEAR}, [])
    assert not asked and out.get("not_yet") is True


def test_a_department_director_can_say_only_the_founder_knows_too():
    # Only Alex's answer path carried the marker: asked through a director, a missing name
    # came back as "use your judgement" and was guessed.
    import inspect
    src = inspect.getsource(EmployeeAgent._make_director_reply_fn)
    assert "JUDGEMENT question" in src and "FACT question" in src and "NEEDS_FOUNDER" in src


def test_the_founder_s_answer_is_kept_as_a_company_fact_for_the_next_job(monkeypatch):
    saved = []
    monkeypatch.setattr("app.repositories.memory_repository.MemoryRepository.save",
                        lambda self, company_id, kind, **k: saved.append((company_id, kind, k)))
    ww._remember("co", {"missing": "partner name; go-live date"}, "  Brightwave Labs,  15 Jan ")
    company_id, kind, k = saved[0]
    assert (company_id, kind) == ("co", ww.FOUNDER_ANSWER)
    assert k["content"] == "partner name; go-live date: Brightwave Labs, 15 Jan"
    assert k["permanent"] is True and k["source"] == "founder"
    ww._remember("co", {"missing": "x"}, "   ")
    assert len(saved) == 1


def test_work_finished_in_the_same_chat_closes_its_request_and_keeps_the_answer(monkeypatch):
    # Live: the founder answered in the same chat, Alex handed the work straight back in that
    # turn and the post came back right - but the request stayed open and the answer unkept.
    answered, kept = [], []
    rows = [
        {"id": "mine", "kind": ww.WORK_WAITING, "department": "Marketing",
         "payload": {"role": "social_media_manager", "session_id": "thread-1", "missing": "partner name"}},
        {"id": "other-chat", "kind": ww.WORK_WAITING, "department": "Marketing",
         "payload": {"role": "social_media_manager", "session_id": "thread-2"}},
        {"id": "other-team", "kind": ww.WORK_WAITING, "department": "Sales",
         "payload": {"role": "account_executive", "session_id": "thread-1"}},
        {"id": "a-blocker", "kind": "DEPARTMENT_BLOCKER", "department": "Marketing", "payload": {}},
    ]
    store = SimpleNamespace(open_requests=lambda co: rows,
                            answer=lambda sid, co, note: answered.append((sid, note)) or {"id": sid})
    monkeypatch.setattr("app.repositories.department_signal_repository."
                        "DepartmentSignalRepository", lambda: store)
    monkeypatch.setattr(ww, "_remember", lambda co, payload, note: kept.append((payload, note)))
    # The director's hand-off finishes what the specialist under it stopped on.
    closed = ww.close_finished("co", department="Marketing", session_id="thread-1",
                               founder_said="Partner ka naam  Brightwave Labs hai")
    assert closed == ["mine"]
    assert answered == [("mine", "Partner ka naam Brightwave Labs hai")]
    assert kept[0][1] == "Partner ka naam Brightwave Labs hai"
    assert ww.close_finished("co", department="Marketing", session_id=None, founder_said="x") == []


def test_a_hand_off_closes_waiting_work_only_when_it_delivered(monkeypatch):
    from app.agents.ceo.agent import CeoAgent
    closed = []
    monkeypatch.setattr(ww, "from_run", lambda *a, **k: None)
    monkeypatch.setattr(ww, "close_finished", lambda co, **k: closed.append(k) or [])
    alex = CeoAgent.__new__(CeoAgent)
    alex.company_id, alex._thread_id = "co", "thread-1"
    alex._current_user_message = "Brightwave Labs, 15 Jan"
    alex._hold_waiting_work({}, {"output": "Here is the post."}, SimpleNamespace(),
                            {"name": "Quinn", "role": "social_media_manager"}, "Marketing", "t")
    assert closed == [{"department": "Marketing", "session_id": "thread-1",
                       "founder_said": "Brightwave Labs, 15 Jan", "request_id": ""}]
    # Alex names the request it finishes, wherever it was raised.
    closed.clear()
    alex._hold_waiting_work({}, {"output": "Here is the post."}, SimpleNamespace(),
                            {"name": "Quinn", "role": "social_media_manager"}, "Marketing", "t",
                            finishes="req-7")
    assert closed[0]["request_id"] == "req-7"
    # A run that broke delivered nothing - nothing it waited on is finished.
    closed.clear()
    alex._hold_waiting_work({}, {"output": "", "failed": True}, SimpleNamespace(),
                            {"name": "Quinn", "role": "social_media_manager"}, "Marketing", "t")
    assert closed == []


def test_a_request_alex_names_is_closed_even_when_it_was_raised_in_another_chat(monkeypatch):
    # Live: answered in a new chat, Alex handed the work back there - the right place - and
    # the stopped request, raised in the old chat, stayed open.
    answered = []
    rows = [{"id": "old-chat", "kind": ww.WORK_WAITING, "department": "Marketing",
             "payload": {"role": "social_media_manager", "session_id": "thread-1", "missing": "x"}},
            {"id": "not-waiting-work", "kind": "DEPARTMENT_BLOCKER", "department": "Marketing",
             "payload": {}}]
    store = SimpleNamespace(open_requests=lambda co: rows,
                            answer=lambda sid, co, note: answered.append(sid) or {"id": sid})
    monkeypatch.setattr("app.repositories.department_signal_repository."
                        "DepartmentSignalRepository", lambda: store)
    monkeypatch.setattr(ww, "_remember", lambda *a: None)
    assert ww.close_finished("co", department="Marketing", session_id="thread-2",
                             founder_said="Brightwave", request_id="old-chat") == ["old-chat"]
    # A named id that is not open waiting work closes nothing.
    answered.clear()
    assert ww.close_finished("co", department="Marketing", session_id="thread-2",
                             founder_said="x", request_id="not-waiting-work") == []


def test_alex_sees_waiting_work_on_every_turn_with_both_ways_to_close_it(monkeypatch):
    from app.agents.ceo.agent import CeoAgent
    rows = [{"id": "req-1", "kind": ww.WORK_WAITING, "department": "Marketing",
             "payload": {"name": "Quinn", "session_id": "thread-1", "missing": "partner name",
                         "task": "Write the partnership post."}},
            {"id": "b", "kind": "DEPARTMENT_BLOCKER", "payload": {}}]
    monkeypatch.setattr("app.repositories.department_signal_repository."
                        "DepartmentSignalRepository",
                        lambda: SimpleNamespace(open_requests=lambda co: rows))
    alex = CeoAgent.__new__(CeoAgent)
    alex.company_id, alex._thread_id = "co", "thread-2"
    line = alex._waiting_work_line()
    assert line.startswith("[WORK WAITING ON THE FOUNDER]")
    assert "[req-1] Quinn (Marketing, stopped in another chat) needs: partner name" in line
    assert "finishes_request=<its id>" in line and "resolve(kind=department_request" in line
    assert "never both" in line and "[b]" not in line
    rows.clear()
    assert alex._waiting_work_line() == ""


def test_both_hand_off_tools_can_name_the_request_they_finish():
    from app.agents.ceo.tools import _HANDLER_TOOLS
    by_name = {t["function"]["name"]: t["function"] for t in _HANDLER_TOOLS}
    for name in ("delegate_to_specialist", "delegate_to_department"):
        props = by_name[name]["parameters"]["properties"]
        assert "finishes_request" in props
        assert "finishes_request" not in by_name[name]["parameters"]["required"]


def test_waiting_work_is_not_counted_done_and_its_item_closes_when_the_work_does(monkeypatch):
    # A chat request's work item is saved done once the team delivered (2bdda5e). Work that
    # came back waiting on the founder is not delivered: it stays open, and is closed when its
    # answer finishes it - not left open for weeks.
    from app.agents.ceo.agent import CeoAgent
    updates, attached = [], []
    row = {"id": "req-9", "payload": {"missing": "partner name"}}
    monkeypatch.setattr(ww, "from_run", lambda *a, **k: row)
    monkeypatch.setattr(ww, "attach_task", lambda co, r, tid: attached.append(tid))
    alex = CeoAgent.__new__(CeoAgent)
    alex.company_id, alex._thread_id = "co", "thread-1"
    alex._tasks = SimpleNamespace(update=lambda tid, co, data: updates.append((tid, data)))
    out = {"instruction": "x", "outcome": "delivered", "saved_task_id": "task-1"}
    alex._hold_waiting_work(out, {"output": "x"}, SimpleNamespace(), {"name": "Quinn"}, "Marketing", "t")
    assert out["outcome"] == "awaiting_founder"
    assert updates == [("task-1", {"status": "in_progress", "completed_at": None})]
    assert attached == ["task-1"]

    closed = []
    monkeypatch.setattr("app.repositories.task_repository.TaskRepository.update",
                        lambda self, tid, co, data: closed.append((tid, data["status"])))
    ww.close_task("co", {"task_id": "task-1"})
    ww.close_task("co", {})
    assert closed == [("task-1", "done")]


def test_the_founder_s_words_and_answers_count_as_what_the_company_said(monkeypatch):
    # Measured: given the partner's name and date, the post said them, and the claim check -
    # which read only the founder's current message - cut the partnership out, leaving the
    # general pitch. That was the "generic post".
    from app.agents.job_file import JobFile
    from app.agents.marketing.social_copy import SocialCopyMixin

    class Writer(SocialCopyMixin):
        company_id = "co"

        def _brand_profile_block(self):
            return ""

    monkeypatch.setattr("app.repositories.agent_repository.AgentRepository.get_company",
                        lambda self, co: {})
    monkeypatch.setattr("app.services.content.site_story.story_block", lambda *a, **k: "")
    monkeypatch.setattr("app.services.content.founder_voice.as_source", lambda co: "")
    monkeypatch.setattr("app.repositories.memory_repository.MemoryRepository.of_type",
                        lambda self, co, kind, limit=10: [{"content": "partner name: Northgate Analytics"}]
                        if kind == ww.FOUNDER_ANSWER else [])
    w = Writer()
    w._job = JobFile("It is Northgate Analytics, live on 20 January.",
                     earlier_requests=["Announce our new distribution partnership on LinkedIn."])
    sources = w.claim_sources()
    assert "WHAT THE FOUNDER SAID IN THIS REQUEST:\nIt is Northgate Analytics" in sources
    assert "Announce our new distribution partnership on LinkedIn." in sources
    assert "WHAT THE FOUNDER ANSWERED WHEN THE TEAM ASKED:\n- partner name: Northgate Analytics" in sources
