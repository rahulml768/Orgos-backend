"""The shared job file - what survives a handoff, and what must not leak through one."""

import threading

from app.agents.job_file import PERSIST_MAX, JobFile

REQUEST = "pricing page likho enterprise ke liye, koi discount mat likhna"


def _file(**kw) -> JobFile:
    return JobFile(REQUEST, **kw)


def test_request_reaches_the_reader_word_for_word():
    """The point of the whole file: no hop gets to rewrite what was asked."""
    rendered = _file().render()
    assert REQUEST in rendered
    assert "koi discount mat likhna" in rendered


def test_earlier_asks_are_marked_as_background_not_instructions():
    job = JobFile.open(
        "ab thoda chhota karo",
        history=[
            {"role": "user", "content": REQUEST},
            {"role": "assistant", "content": "done"},
        ],
    )
    rendered = job.render()
    assert "EARLIER IN THIS CONVERSATION" in rendered
    assert REQUEST in rendered


def test_assignments_show_who_else_is_working_and_mark_the_reader():
    job = _file()
    job.assign("Taylor (marketing director)", "Blake (content writer)", "write the page copy")
    job.assign("Taylor (marketing director)", "Jordan (creative designer)", "make the header image")
    rendered = job.render(viewer="Blake")
    assert "Blake (content writer) ← you" in rendered
    assert "Jordan (creative designer)" in rendered


def test_same_pair_recorded_twice_is_one_assignment():
    """The dispatcher and _delegate both record; that is one piece of work, not two."""
    job = _file()
    job.assign("Taylor", "Blake (content writer)", "write the page copy")
    job.assign("Taylor", "blake (content writer)", "write the page copy\n\nInput from research…")
    assignments = [e for e in job.entries() if e["kind"] == "assignment"]
    assert len(assignments) == 1
    assert "Input from research" not in assignments[0]["text"]


def test_outputs_are_pointers_not_the_deliverable():
    job = _file()
    job.deliver("Morgan (research analyst)", "x" * 5000, files=["Competitor scan"])
    entry = [e for e in job.entries() if e["kind"] == "output"][0]
    assert len(entry["text"]) <= 400
    assert entry["files"] == ["Competitor scan"]
    assert "Competitor scan" in job.render()


def test_notes_are_attributed_and_kinds_are_bounded():
    job = _file()
    job.note("Taylor (marketing director)", "decision", "Aimed at enterprise buyers only")
    job.note("Blake (content writer)", "open_question", "Which plan names are final?")
    job.note("Blake (content writer)", "nonsense_kind", "treated as a decision")
    kinds = [e["kind"] for e in job.entries()]
    assert kinds == ["decision", "open_question", "decision"]
    rendered = job.render()
    assert "Taylor (marketing director): Aimed at enterprise buyers only" in rendered
    assert "ONLY THE FOUNDER CAN ANSWER" in rendered


def test_external_agent_sees_the_rules_and_its_own_brief_only():
    """Containment: a rented agent must not read the founder's raw message or other
    teams' work just because it is on the same job."""
    job = _file()
    job.note("Taylor (marketing director)", "constraint", "No discount language anywhere")
    job.assign("Taylor", "Vendor bot (copywriter)", "draft the feature table")
    job.deliver("Morgan (research analyst)", "Competitor pricing: Acme charges $99")
    view = job.render_for_external(viewer="Vendor bot")
    assert "No discount language anywhere" in view
    assert "draft the feature table" in view
    assert REQUEST not in view
    assert "Acme" not in view


def test_decisions_text_carries_only_decisions_into_long_term_memory():
    job = _file()
    job.note("Taylor", "decision", "Enterprise only")
    job.assign("Taylor", "Blake", "write the copy")
    job.deliver("Blake", "Here is the draft")
    text = job.decisions_text()
    assert "Enterprise only" in text
    assert "write the copy" not in text
    assert "Here is the draft" not in text


def test_persisted_file_drops_assignments_and_stays_bounded():
    job = _file()
    job.assign("Taylor", "Blake", "write the copy")
    for i in range(PERSIST_MAX + 5):
        job.note("Blake", "decision", f"call number {i}")
    data = job.to_persist()
    assert len(data["entries"]) == PERSIST_MAX
    assert all(e["kind"] != "assignment" for e in data["entries"])
    assert all(e["ask"] == REQUEST[:140] for e in data["entries"])


def test_carried_entries_are_flagged_as_earlier_work():
    prior = {"entries": [{"kind": "decision", "by": "Taylor", "text": "Enterprise only",
                          "ask": REQUEST}]}
    job = JobFile.open("ab chhota karo", prior=prior)
    rendered = job.render()
    assert "Enterprise only" in rendered
    assert "[earlier request]" in rendered
    # Carried decisions are not re-fed to long-term memory: they were captured already.
    assert job.decisions_text() == ""


def test_same_request_carried_forward_is_not_demoted_to_background():
    """A workflow's later steps, and a founder repeating the same ask, are the same job -
    calling their own decisions 'background' invites the next agent to ignore them."""
    prior = {"entries": [{"kind": "decision", "by": "Taylor", "text": "Enterprise only",
                          "ask": REQUEST[:140]}]}
    def decision_line(job) -> str:
        return next(ln for ln in job.render().splitlines() if "Enterprise only" in ln)

    same = JobFile.open(REQUEST, prior=prior)
    assert "[earlier request]" not in decision_line(same)
    different = JobFile.open("ab LinkedIn post banao", prior=prior)
    assert "[earlier request]" in decision_line(different)
    # Either way it was captured on the turn it was made, so it is not re-fed to memory.
    assert same.decisions_text() == ""


def test_render_stays_within_budget_and_keeps_the_decisions():
    """A long job must not put thousands of tokens into every agent's prompt on every hop."""
    job = _file()
    for i in range(40):
        job.deliver(f"agent {i}", "x" * 400)
    job.note("Taylor", "constraint", "No discount language anywhere")
    rendered = job.render()
    assert len(rendered) <= 5200, len(rendered)
    assert "No discount language anywhere" in rendered
    assert REQUEST in rendered


def test_latest_persisted_ignores_a_job_file_from_far_back():
    old = {"entries": [{"kind": "decision", "by": "Taylor", "text": "Enterprise only"}]}
    history = [{"role": "assistant", "content": "…", "metadata": {"job_file": old}}]
    history += [{"role": "user", "content": f"msg {i}"} for i in range(20)]
    assert JobFile.latest_persisted(history) is None
    assert JobFile.latest_persisted(history, look_back=40) == old


def test_workflow_steps_share_one_file_through_the_run_state():
    """Steps run minutes apart, in different processes - the file survives in the run's
    state or each step is back to knowing only its own rendered task."""
    from app.workflows.engine import WorkflowEngine

    engine = WorkflowEngine()
    inputs = {"brief": "enterprise pricing page", "limits": "no discount language"}
    state: dict = {"steps": {}, "context": {}}

    first = engine._run_job_file(inputs, state)
    assert "no discount language" in first.render()
    first.note("Morgan (research analyst)", "decision", "Aimed at enterprise buyers only")
    engine._keep_job_file(state, first)

    second = engine._run_job_file(inputs, state)
    rendered = second.render()
    assert "Aimed at enterprise buyers only" in rendered
    # Same workflow, same request - a later step must not read the run's own decisions as
    # background from some other request.
    assert "[earlier request]" not in next(
        ln for ln in rendered.splitlines() if "enterprise buyers only" in ln)


def test_workflow_steps_are_told_which_workflow_they_are_in():
    """Most steps never see the template, so the name is carried on the run - otherwise
    the request reads 'Workflow started: this workflow', which tells the agent nothing."""
    from app.workflows.engine import WorkflowEngine

    engine = WorkflowEngine()
    state: dict = {"steps": {}, "context": {"workflow_name": "Weekly content pipeline"}}
    rendered = engine._run_job_file({"topic": "AI employees"}, state).render()
    asked = next(ln for ln in rendered.splitlines() if ln.startswith('"Workflow started:'))
    assert asked == '"Workflow started: Weekly content pipeline'


def test_parallel_specialists_can_all_record_at_once():
    """Specialists run in threads; a lost note is a decision somebody silently contradicts."""
    job = _file()

    def work(n: int):
        job.note(f"agent {n}", "decision", f"choice {n}")

    threads = [threading.Thread(target=work, args=(i,)) for i in range(25)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len([e for e in job.entries() if e["kind"] == "decision"]) == 25


def test_empty_file_renders_nothing():
    assert JobFile("").render() == ""


def test_snapshots_and_returned_entries_cannot_mutate_shared_state():
    job = _file()
    recorded = job.deliver("Blake", "Draft", ["copy.md"])
    recorded["files"].append("wrong.md")
    snapshot = job.entries()
    snapshot[0]["text"] = "changed"
    snapshot[0]["files"].clear()
    persisted = job.to_persist()
    persisted["entries"][0]["files"].clear()
    assert job.entries()[0]["text"] == "Draft"
    assert job.entries()[0]["files"] == ["copy.md"]
    carried = JobFile.open("follow up", prior=job.to_persist())
    prior = job.to_persist()
    other = JobFile.open("follow up", prior=prior)
    prior["entries"][0]["files"].clear()
    assert other.entries() == carried.entries()


def test_render_exact_budget_includes_file_names_and_keeps_early_rules():
    from app.agents.job_file import RENDER_CHARS
    job = JobFile("x" * 2000, earlier_requests=["y" * 400] * 3)
    job.note("Taylor", "constraint", "Never mention discounts")
    for i in range(40):
        job.deliver(str(i) * 80, "z" * 400, ["f" * 80] * 6)
    rendered = job.render()
    assert len(rendered) <= RENDER_CHARS
    assert "Never mention discounts" in rendered


def test_agent_refresh_reads_new_notes_without_duplicating_context():
    from app.agents.base import EmployeeAgent
    agent = object.__new__(EmployeeAgent)
    agent.node = {"name": "Blake"}
    agent._task = "write the copy"
    agent._job = _file()
    messages = [{"role": "system", "content": "Standing instructions" + agent._job_prompt_block()}]
    agent._job.note("Taylor", "constraint", "Use the same CTA: Book a demo")
    agent._refresh_job_context(messages)
    agent._refresh_job_context(messages)
    assert "Book a demo" in messages[0]["content"]
    assert messages[0]["content"].count("JOB FILE - ") == 1
    assert messages[0]["content"].startswith("Standing instructions")


def test_task_with_same_prefix_does_not_hide_original_constraints():
    from app.agents.base import EmployeeAgent
    agent = object.__new__(EmployeeAgent)
    agent.node = {"name": "Blake"}
    agent._task = "x" * 210 + " offer a discount"
    agent._job = JobFile("x" * 210 + " never offer discounts")
    assert "never offer discounts" in agent._job_prompt_block()


def test_many_deliveries_do_not_evict_constraints_from_followup():
    job = _file()
    job.note("Taylor", "constraint", "Never mention discounts")
    for i in range(20):
        job.deliver("Blake", f"Draft {i}")
    followup = JobFile.open("Make it shorter", prior=job.to_persist())
    assert "Never mention discounts" in followup.render()


def test_persisted_chat_metadata_is_not_sent_to_model():
    from app.agents.ceo.memory import MemoryMixin
    from app.agents.ceo.agent import RECENT_TURNS
    memory = MemoryMixin()
    job = _file()
    job.note("Taylor", "constraint", "Enterprise only")
    message = {"role": "assistant", "content": "Draft", "id": "db-id",
               "metadata": {"job_file": job.to_persist()}}
    for history in ([message], [message] * (RECENT_TURNS + 2)):
        cleaned = memory._history_messages_fast(history)
        assert all(set(m) <= {"role", "content"} for m in cleaned)
        assert cleaned[-1]["content"] == "Draft"
    assert message["metadata"]["job_file"] == job.to_persist()


def test_change_claim_judge_sees_request_and_delivered_text(monkeypatch):
    from types import SimpleNamespace
    from app.agents.ceo.agent import CeoAgent
    seen = {}

    def judge(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content='{"claimed": false, "quote": ""}'))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", judge)
    alex = object.__new__(CeoAgent)
    alex._current_user_message = "Draft a pricing comment reply"
    alex._job = JobFile(alex._current_user_message)
    alex._job.deliver("Quinn", "Thanks for asking about pricing.")
    assert alex._claimed_a_change(
        "Thanks for asking about pricing. We will get back to you with the details.",
        [{"type": "specialist_delegated", "tools_used": [], "changed_something": False}],
    ) == ""
    prompt = seen["messages"][-1]["content"]
    assert alex._current_user_message in prompt
    assert "Thanks for asking about pricing." in prompt
    assert "not evidence of external actions" in prompt


def test_alex_clarification_and_synthesis_read_latest_shared_notes(monkeypatch):
    from types import SimpleNamespace
    from app.agents.ceo.agent import CeoAgent
    prompts = []

    def respond(*args, **kwargs):
        prompts.append(kwargs["messages"][-1]["content"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Use the agreed CTA."))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call", respond)
    monkeypatch.setattr("app.agents.ceo.agent._use_primary_provider", lambda: False)
    alex = object.__new__(CeoAgent)
    alex.company_id = "test-company"
    alex._job = _file()
    clarify = alex._make_alex_reply_fn("Write a draft")
    alex._job.note("Taylor", "decision", "CTA: Book a demo")
    clarify("Which CTA?")
    alex._synthesise_cross_dept("Combine the drafts", {"Marketing": "Draft one"})
    assert len(prompts) == 3
    assert all("CTA: Book a demo" in p and REQUEST in p for p in prompts[:2])
    assert REQUEST in prompts[2]


def test_decomposer_sees_carried_decisions_for_short_followup(monkeypatch):
    from types import SimpleNamespace
    from app.agents.marketing.director import MarketingDirector
    prompts = []

    def respond(messages, *args, **kwargs):
        prompts.append(messages[-1]["content"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"sub_tasks": []}'))])

    monkeypatch.setattr("app.agents.marketing.director.llm", respond)
    director = object.__new__(MarketingDirector)
    director.node = {"name": "Taylor", "role": "marketing_director"}
    director._recall_brand_profile = lambda: None
    prior = _file()
    prior.note("Taylor", "decision", "CTA: Book a demo")
    director._job = JobFile.open("Make it shorter", prior=prior.to_persist())
    director._decompose_task({"task": "Make it shorter"})
    assert "CTA: Book a demo" in prompts[0]


def test_future_handoff_is_not_a_completed_send_claim(monkeypatch):
    import json
    from types import SimpleNamespace
    from app.agents.ceo.agent import CeoAgent
    quote = "On it – I’ll draft the LinkedIn post and send it to the social media manager."

    def judge(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content=json.dumps({"claimed": True, "quote": quote})))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", judge)
    alex = object.__new__(CeoAgent)
    actions = [{"type": "department_delegated", "tools_used": []}]
    assert alex._claimed_a_change(quote, actions) == ""
    quote = "I’ll follow up tomorrow; I already sent the message to the customer."
    assert alex._claimed_a_change(quote, actions) == quote


def test_an_intent_in_any_language_is_not_a_claim_of_finished_work(monkeypatch):
    """The English "I'll" check let a Hinglish hand-off through as a finished send, and
    "nothing was actually changed" was stamped under a deck that had just been built."""
    import json
    from types import SimpleNamespace
    from app.agents.ceo.agent import CeoAgent
    handoff = ("On it – presentation specialist ko 6-slide deck bhej raha hoon. Usme team, "
               "is hafte ka kaam aur next steps honge.")
    asked = []

    def judge(kind):
        def reply(**kwargs):
            asked.append(kwargs["messages"][0]["content"])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content=json.dumps({"claimed": True, "quote": handoff, "quote_says": kind})))])
        return reply

    alex = object.__new__(CeoAgent)
    actions = [{"type": "department_delegated", "tools_used": ["build_slide_deck - laid out 6 slides"]}]
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", judge("intended"))
    assert alex._claimed_a_change(handoff, actions) == ""
    assert '"quote_says": "finished|intended"' in asked[0]
    assert "whatever language or tense" in asked[0]
    # the same sentence judged a report of finished work is still a claim
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", judge("finished"))
    assert alex._claimed_a_change(handoff, actions) == handoff


def test_followup_carries_actual_displayed_draft_not_only_specialist_excerpt():
    from app.agents.job_file import RENDER_CHARS
    original = "Reliability and human oversight matter. What does your team evaluate first?"
    job = JobFile.open("Make it shorter", history=[
        {"role": "user", "content": REQUEST},
        {"role": "assistant", "content": original},
    ])
    assert original in job.render()
    assert REQUEST in job.render()
    assert "fewer words" in job.render()
    worst = JobFile("x" * 2000, earlier_requests=["y" * 400] * 3,
                    previous_reply="z" * 5000)
    worst.note("Taylor", "constraint", "No discounts")
    assert len(worst.render()) <= RENDER_CHARS
    assert "No discounts" in worst.render()


def test_nested_writing_call_receives_latest_shared_rules(monkeypatch):
    from types import SimpleNamespace
    from app.agents.base import EmployeeAgent
    prompts = []

    def respond(messages, *args, **kwargs):
        prompts.append(messages)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content='{"reply": "What workflow would you like to evaluate?"}'))])

    monkeypatch.setattr("app.agents.base.llm", respond)
    agent = object.__new__(EmployeeAgent)
    agent.node = {"name": "Quinn"}
    agent._task = "Reply to the customer"
    agent._job = JobFile("Decline discounts. At most 35 words. End: What workflow would you like to evaluate?")
    agent._job.note("Alex", "constraint", "Do not promise ROI")
    result = agent.llm_json('Return JSON with a reply field.', 'Customer wants a discount.')
    context = "\n".join(m["content"] for m in prompts[0])
    assert agent._job.request in context
    assert "Do not promise ROI" in context
    assert result["reply"] == "What workflow would you like to evaluate?"


def test_long_previous_request_preserves_topic_and_trailing_exact_cta():
    from app.agents.job_file import EARLIER_CHARS
    original = "Draft a reply about workflow evaluation. " + "Background context. " * 30
    original += "End exactly: What workflow would you like to evaluate? Draft only."
    job = JobFile.open("Shorter, same final question.", history=[{"role": "user", "content": original}])
    assert "workflow evaluation" in job.render()
    assert "What workflow would you like to evaluate?" in job.render()
    assert len(job.earlier_requests[0]) <= EARLIER_CHARS


def test_exact_output_request_reaches_lead_in_classifier_untruncated(monkeypatch):
    from types import SimpleNamespace
    from app.agents.ceo.agent import CeoAgent
    seen = {}

    def respond(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="NO_LEAD_IN"))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", respond)
    alex = object.__new__(CeoAgent)
    request = "Background. " * 60 + "Return only the draft, no introductory text."
    route = SimpleNamespace(role="writer", department="Marketing", departments=[])
    assert alex._quick_lead_in(request, route) == ""
    assert alex._reply_output_only
    assert request in seen["messages"][-1]["content"]
