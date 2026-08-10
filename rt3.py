from app.agents.intent_router import IntentRouter

DEPTS = [{"id": "d1", "name": "Marketing"}, {"id": "d2", "name": "HR & People"}]
AGENTS = [
    {"name": "Blake", "role": "content_writer", "department_id": "d1"},
    {"name": "Quinn", "role": "social_media_manager", "department_id": "d1"},
    {"name": "Jordan", "role": "creative_designer", "department_id": "d1"},
    {"name": "Taylor", "role": "marketing_director", "department_id": "d1"},
]

CASES = [
    ("Instagram ke liye ek post banao - Zavorik kya karta hai uspe. Image bhi chahiye.", "needs image -> department"),
    ("Make an Instagram post about what Zavorik does. I want an image too.", "needs image -> department"),
    ("write a linkedin post about our launch", "text only -> specialist ok"),
    ("make an instagram post with a carousel", "needs visuals -> department"),
]
for msg, note in CASES:
    d = IntentRouter().route(msg, departments=DEPTS, agents=AGENTS)
    print(f"action={d.action:<9} dept={str(d.department):<12} role={str(d.role):<22} | {note}")
