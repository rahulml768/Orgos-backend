"""Who owns a letter: Alex, or the email specialist?

Reported from the running product. Asked to email a business partner about an urgent
meeting, the request was delegated to the email marketing manager, whose only send tool
schedules a CAMPAIGN and requires an audience segment. A segment was invented to satisfy
it, and the founder was told their private email had been "dispatched to the
partner_meeting segment" - a list that never existed.

Two layers were wrong and only the second one mattered. The first attempt put the rule in
the `delegate_to_specialist` tool description, which the model never reads on this path:
when the router returns a department and role, the agent synthesises that call itself and
never offers Alex her tools. The rule had to go where the decision is actually made.

This test exists because a prompt change is not a fix until the answer moves. It calls the
real router against the real roster, and it guards BOTH directions - the line is the
audience, so a sequence and a drip must still belong to the specialist. A test that only
proved letters stopped being delegated would pass just as well if delegation broke
entirely.

Marked `llm` because it makes live classification calls: it is checking a model's
judgement, which no fake can stand in for.
"""

import pytest

from app.agents.intent_router import IntentRouter

pytestmark = pytest.mark.llm

DEPARTMENTS = [
    {"id": "d1", "name": "Marketing"},
    {"id": "d2", "name": "HR & People"},
]
AGENTS = [
    {"name": "Elliot", "role": "email_marketing_manager", "department_id": "d1"},
    {"name": "Blake", "role": "content_writer", "department_id": "d1"},
    {"name": "Reese", "role": "seo_specialist", "department_id": "d1"},
    {"name": "Harper", "role": "hr_director", "department_id": "d2"},
]

def _route(message: str):
    return IntentRouter().route(message, departments=DEPARTMENTS, agents=AGENTS)


@pytest.mark.parametrize("message", [
    # The message exactly as it was typed, misspellings and all - the reported one.
    "hey i wnat oto send an email for urgent meeting to my business parment ?",
    "send an urgent meeting email to my business partner jack",
    "email our investor the update for this month",
])
def test_a_letter_to_one_person_stays_with_alex(message):
    """`chat` does not mean "no tools" - it means Alex answers with her own, which is
    where gmail-send-email and schedule_event live. Both are needed here: the confirm
    button in the chat comes from the first, and the calendar offer from the second."""
    decision = _route(message)
    assert decision.action == "chat", f"{message!r} -> {decision.action}/{decision.role}"
    assert decision.needs_tools is True


@pytest.mark.parametrize("message", [
    "build a 5-email onboarding sequence for new signups",
    "set up a newsletter drip for our subscriber list",
])
def test_a_programme_still_belongs_to_the_email_specialist(message):
    """The other half, and the reason this is a principle rather than "stop delegating
    email". Same medium, same topic, different audience - and the audience is the line."""
    decision = _route(message)
    assert decision.action == "delegate", f"{message!r} -> {decision.action}"
    assert decision.role == "email_marketing_manager"
