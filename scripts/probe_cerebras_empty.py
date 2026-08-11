"""Why does Cerebras return empty content on decompose-style calls?"""
from dotenv import load_dotenv
load_dotenv()

from app.agents.base import llm
from app.core.cerebras_client import get_cerebras, CEREBRAS_MODEL

msgs = [
    {"role": "system", "content": "Return ONLY valid JSON, no markdown."},
    {"role": "user", "content": (
        "Break this into sub_tasks for marketing roles. "
        "Task: improve company reputation on social media. "
        "Team: content_writer, social_media_manager, research_analyst, brand_strategist. "
        'Return JSON: {"sub_tasks":[{"task":"...","role":"...","depends_on":null}]}'
    )},
]

print("--- via llm() wrapper (budget bump should apply) ---")
resp = llm(msgs, None, 0.1, max_tokens=1200, reasoning_effort="high",
           provider_override="cerebras")
m = resp.choices[0].message
print("finish:", resp.choices[0].finish_reason)
print("content_len:", len((m.content or "")))
print("content:", repr((m.content or "")[:300]))
for k in ("reasoning", "reasoning_content", "refusal"):
    v = getattr(m, k, None)
    if v:
        print(f"{k}_len:", len(str(v)), "head:", str(v)[:200])

print("\n--- raw Cerebras API @ max_tokens=8000 effort=high ---")
raw = get_cerebras().chat.completions.create(
    model=CEREBRAS_MODEL,
    messages=msgs,
    temperature=0.1,
    max_tokens=8000,
    reasoning_effort="high",
)
# _Completion wraps data - dig into it
data = getattr(raw, "_data", None) or getattr(raw, "data", None)
if data is None and hasattr(raw, "choices"):
    c0 = raw.choices[0]
    print("finish:", c0.finish_reason)
    print("content_len:", len((c0.message.content or "")))
    print("content:", repr((c0.message.content or "")[:300]))
    msg = c0.message
    # dump all attrs
    print("message attrs:", [a for a in dir(msg) if not a.startswith("_")])
    for k in ("reasoning", "reasoning_content", "refusal", "content"):
        v = getattr(msg, k, None)
        if v is not None:
            print(f"  {k}: len={len(str(v))} head={str(v)[:180]!r}")
else:
    print("raw type", type(raw), raw)
