"""Which kind of hire is asked where the conversation lives.

Asked to hire without saying which kind, the big router kept choosing "delegate", so the
hiring team was started only to ask a question - and then started fresh again for the
reply, which it read as a new request and asked the same thing twice.

Another paragraph in the router prompt was not going to fix that. It is already ~36k
characters and around forty of its rules exist because of one incident each, so a new one
arrives with almost no weight. The question is asked on its own instead, in a call small
enough that it is the only thing being decided, and applied here deterministically.
"""

from dataclasses import replace

from app.agents.intent_router import IntentRouter, RouteDecision


def _router(read):
    r = IntentRouter.__new__(IntentRouter)
    r._read_hire_track = lambda message, history: dict(read)
    return r


HR = RouteDecision(action="delegate", department="HR & People", task="hire an seo analyst")
MARKETING = RouteDecision(action="delegate", department="Marketing", role="seo_specialist",
                          task="do a technical seo audit")


# ── When the question is even asked ──────────────────────────────────────────

def test_ordinary_work_never_sees_the_fork():
    """The narrow call only runs where the router already thinks this is hiring, so a
    technical audit is not asked which kind of person it is."""
    called = []
    r = IntentRouter.__new__(IntentRouter)
    r._read_hire_track = lambda m, h: called.append(1) or {"is_hire": True}

    out = r._settle_hire_fork("do a technical seo audit", [], MARKETING)

    assert called == []
    assert out is MARKETING


def test_work_handed_to_a_named_specialist_is_not_a_hire():
    """Nobody is recruited by delegating to the recruiter. A dossier routed to an analyst
    who happens to sit in HR was reaching the fork and being turned into a question."""
    called = []
    r = IntentRouter.__new__(IntentRouter)
    r._read_hire_track = lambda m, h: called.append(1) or {"is_hire": True}
    dossier = replace(HR, role="research_analyst", task="dossier on a competitor")

    assert r._settle_hire_fork("dossier on someone", [], dossier) is dossier
    assert called == []


def test_other_hr_work_is_left_alone():
    """"Update the leave policy" reaches HR and is not about adding anybody."""
    r = _router({"is_hire": False})
    policy = replace(HR, task="update our leave policy")

    assert r._settle_hire_fork("update our leave policy", [], policy) is policy


def test_a_hire_action_is_checked_even_without_a_department():
    r = _router({"is_hire": True, "track": None, "quote": ""})
    out = r._settle_hire_fork("hire someone", [], RouteDecision(action="hire"))
    assert out.action == "ask_hire_track"


# ── No track stated ──────────────────────────────────────────────────────────

def test_with_no_track_alex_asks_and_nobody_is_delegated():
    """The reply comes back into this conversation, which a freshly started specialist
    would never see - so nobody is woken up to ask on its behalf."""
    r = _router({"is_hire": True, "track": None, "quote": ""})
    out = r._settle_hire_fork("i need to hire an seo analyst", [], HR)

    assert out.action == "ask_hire_track"
    assert out.role is None and out.task is None      # nothing is handed to anybody


def test_asking_does_not_forget_whose_question_it_is():
    """Dropping the team read as "no team was implied", and Alex uses that to decide which
    team to report as MISSING - so a workspace with HR installed was told it had none and
    offered a temporary one."""
    r = _router({"is_hire": True, "track": None, "quote": ""})
    out = r._settle_hire_fork("i need to hire an seo analyst", [], HR)

    assert out.department == "HR & People"


def test_a_track_with_no_words_behind_it_is_treated_as_unanswered():
    """An answer nobody can point to in what was said is an inference, and downstream
    refuses it anyway - asking is better than sending on something that will bounce."""
    r = _router({"is_hire": True, "track": "human", "quote": ""})
    assert r._settle_hire_fork("hire an analyst", [], HR).action == "ask_hire_track"


def test_a_track_outside_the_three_is_not_accepted():
    r = _router({"is_hire": True, "track": "contractor", "quote": "a contractor"})
    assert r._settle_hire_fork("hire an analyst", [], HR).action == "ask_hire_track"


# ── Track stated ─────────────────────────────────────────────────────────────

def test_their_words_travel_with_the_task():
    """The specialist is started fresh and this sentence is all it gets, so an answer that
    is not in it is an answer it will ask for again."""
    r = _router({"is_hire": True, "track": "human", "quote": "human"})
    out = r._settle_hire_fork("human", [], HR)

    assert out.action == "delegate"
    assert "human" in out.task.lower()


def test_a_chat_answer_to_the_fork_still_hands_off_to_hr():
    """One-word 'human' often comes back as chat from the big router. Leaving it as chat
    used to free-write the TEAM EXISTENCE CHECK speech - 'HR isn't installed, spin up a
    temporary one' - even when HR & People was on the roster."""
    r = _router({"is_hire": True, "track": "human", "quote": "human"})
    chat = RouteDecision(action="chat", source="llm", reason="short reply")
    out = r._settle_hire_fork(
        "human",
        [
            {"role": "user", "content": "i need to hire an seo analyst for my marketing team"},
            {"role": "assistant",
             "content": "Should this be a human, a native AI agent, or a paid external agent?"},
        ],
        chat,
        ["Marketing", "HR & People"],
    )

    assert out.action == "delegate"
    assert out.department == "HR & People"
    assert out.forced_tool_name() == "delegate_to_department"
    assert "seo analyst" in out.task.lower()
    assert "human" in out.task.lower()


def test_words_already_in_the_task_are_not_repeated():
    r = _router({"is_hire": True, "track": "agent", "quote": "as a native agent"})
    decision = replace(HR, task="hire an seo analyst as a native agent")
    out = r._settle_hire_fork("i need an seo analyst as a native agent", [], decision)

    assert out.task.lower().count("as a native agent") == 1


def test_a_stated_track_does_not_start_the_question_again():
    r = _router({"is_hire": True, "track": "paid_external_agent",
                 "quote": "a paid external agent"})
    out = r._settle_hire_fork("get me a paid external agent", [], HR)

    assert out.action == "delegate"
    assert out.department == "HR & People"


# ── When the small call fails ────────────────────────────────────────────────

def test_a_failed_read_changes_nothing():
    """A routing decision that already exists is better than one lost to a hiccup."""
    r = IntentRouter.__new__(IntentRouter)
    r._read_hire_track = lambda m, h: {"is_hire": False}

    assert r._settle_hire_fork("hire an analyst", [], HR) is HR


# ── Hire-terms form continue must not become ask_media ───────────────────────

def test_hire_terms_continue_goes_to_hr_not_ask_media():
    """'draft the job post' contains 'post'+'draft' - keyword path used to ask image/video."""
    r = IntentRouter.__new__(IntentRouter)
    msg = (
        "Hiring terms confirmed for SEO Analyst – Marketing: location: mohali,India; "
        "comp_band: 20k. Continue the human hire — draft the job post using ONLY these terms."
    )
    out = r._hire_continue_decision(msg, ["Marketing", "HR & People"])

    assert out is not None
    assert out.action == "delegate"
    assert out.department == "HR & People"
    assert out.forced_tool_name() == "delegate_to_department"


def test_keyword_ask_media_skips_job_listings():
    r = IntentRouter.__new__(IntentRouter)
    out = r._route_keyword(
        "draft the job post for the SEO analyst hire in mohali",
        [],
        ["Marketing", "HR & People"],
    )
    assert out.action != "ask_media"


def test_visual_concepts_about_hiring_are_not_a_requisition():
    """A brief whose SUBJECT is hiring still belongs to Jordan, not the hire fork."""
    r = _router({"is_hire": True, "track": None, "quote": ""})
    chat = RouteDecision(action="chat")
    msg = (
        "4 visual concepts do is brief ke liye, generate mat karo: "
        "founder hiring an AI ops team"
    )
    out = r._settle_hire_fork(msg, [], chat)
    assert out is chat
    assert out.action != "ask_hire_track"


# ── A hello is not a hire ────────────────────────────────────────────────────

def test_new_owner_saying_hello_is_not_asked_which_kind_of_hire():
    """Live: a brand-new owner's first message, "hi i am new here", was answered with
    human / native AI agent / paid external agent."""
    called = []
    r = IntentRouter.__new__(IntentRouter)
    r._read_hire_track = lambda m, h: called.append(1) or {"is_hire": True}
    chat = RouteDecision(action="chat")

    for msg in ("hi i am new here", "Hello!", "hey, I just signed up", "namaste main naya hoon"):
        assert r._settle_hire_fork(msg, [], chat) is chat, msg
    assert called == []


def test_a_greeting_that_asks_for_someone_still_reaches_the_fork():
    r = _router({"is_hire": True, "track": None, "quote": ""})
    out = r._settle_hire_fork("hi, I need a designer on marketing", [], RouteDecision(action="chat"))
    assert out.action == "ask_hire_track"
