from app.agents.intent_router import IntentRouter

DEPTS = [{"id": "d1", "name": "Marketing"}, {"id": "d2", "name": "HR & People"}]
AGENTS = [
    {"name": "Blake", "role": "content_writer", "department_id": "d1"},
    {"name": "Elliot", "role": "email_marketing_manager", "department_id": "d1"},
    {"name": "Reese", "role": "seo_specialist", "department_id": "d1"},
]
# The real thread from the report.
EMAIL_HISTORY = [
    {"role": "user", "content": "hey i want to send an email for urgent meeting to my business partner"},
    {"role": "assistant", "content": "Sure thing. What exact time should we propose?"},
    {"role": "user", "content": "at 12 pm tomorrow at sindhi sweets, sector 17 chandigarh"},
    {"role": "assistant", "content": "The email will be sent from Rahul Mittal to Mohit at mohit11994cu@gmail.com, with the subject 'Urgent meeting'."},
]

print("--- follow-ups inside an email thread (want: chat) ---")
for m in ["give me draft", "shorter", "change the subject", "send it"]:
    d = IntentRouter().route(m, history=EMAIL_HISTORY, departments=DEPTS, agents=AGENTS)
    print(f"{'PASS' if d.action == 'chat' else 'FAIL'}  {d.action:<9} role={d.role}  <- {m!r}")

print("--- a real new brief (want: delegate) ---")
for m in ["write me a 1500 word blog post about AI departments",
          "draft a blog post on why SMBs need AI teams"]:
    d = IntentRouter().route(m, history=[], departments=DEPTS, agents=AGENTS)
    print(f"{'PASS' if d.action == 'delegate' else 'FAIL'}  {d.action:<9} role={d.role}  <- {m[:44]!r}")
