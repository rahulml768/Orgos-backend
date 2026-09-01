"""Exactly what tests/test_correspondence_routing.py does, printed instead of asserted.

Same roster, same messages, same call. Run it a few times - it is a live model judgement,
so the interesting question is not one answer but whether the answer is stable.

    python scratchpad/email_routing_repro.py          # once
    python scratchpad/email_routing_repro.py 3        # three times each
"""
import io, sys, logging

sys.path.insert(0, "e:/OrgOs/OrgOsBackend")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
logging.disable(logging.WARNING)

from app.agents.intent_router import IntentRouter

# The test's own roster - deliberately small, and NOTABLY without any ads roles.
DEPARTMENTS = [{"id": "d1", "name": "Marketing"}, {"id": "d2", "name": "HR & People"}]
AGENTS = [
    {"name": "Elliot", "role": "email_marketing_manager", "department_id": "d1"},
    {"name": "Blake", "role": "content_writer", "department_id": "d1"},
    {"name": "Reese", "role": "seo_specialist", "department_id": "d1"},
    {"name": "Harper", "role": "hr_director", "department_id": "d2"},
]

LETTERS = [
    "hey i wnat oto send an email for urgent meeting to my business parment ?",
    "send an urgent meeting email to my business partner jack",
    "email our investor the update for this month",
]
PROGRAMMES = [
    "build a 5-email onboarding sequence for new signups",
    "set up a newsletter drip for our subscriber list",
]

runs = int(sys.argv[1]) if len(sys.argv) > 1 else 1

print("\n  A letter to ONE person -> expects action=chat AND needs_tools=True")
print("  (chat here does not mean 'no tools' - it means Alex sends it herself)\n")
for m in LETTERS:
    for i in range(runs):
        d = IntentRouter().route(m + " " * i, departments=DEPARTMENTS, agents=AGENTS)
        ok = d.action == "chat" and d.needs_tools is True
        print(f'  {"PASS" if ok else "FAIL"}  action={d.action:9} role={str(d.role):22} '
              f'needs_tools={d.needs_tools}  {m[:40]}')

print("\n  A PROGRAMME -> expects action=delegate AND role=email_marketing_manager\n")
for m in PROGRAMMES:
    for i in range(runs):
        d = IntentRouter().route(m + " " * i, departments=DEPARTMENTS, agents=AGENTS)
        ok = d.action == "delegate" and d.role == "email_marketing_manager"
        print(f'  {"PASS" if ok else "FAIL"}  action={d.action:9} role={str(d.role):22} '
              f'reason={str(d.reason)[:30]:32}  {m[:36]}')
