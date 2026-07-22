"""
Sample external agent - a runnable reference implementation of the OrgOS marketplace
contract, INCLUDING how to verify OrgOS's request signature.

It hosts ONE endpoint that answers ANY task with real output (via the same Groq key in
your .env), so it genuinely PASSES capability verification - it's not a dummy.

The contract (what every third-party agent must implement):
    POST <url>
    headers:  X-OrgOS-Signature: sha256=<hmac>   X-OrgOS-Timestamp: <unix>
    body:     {"task": "...", "context": "...", "memory": "...", "agent": {...}}
    reply:    {"output": "<the work>"}     (or "result" / "text")

Signature check (recommended): HMAC_SHA256(secret, "<timestamp>.<raw body>") must equal
the hex in X-OrgOS-Signature. The `secret` is shown to you ONCE when you publish the
agent - set it here as the ORGOS_WEBHOOK_SECRET env var to enforce verification. If it's
unset, this sample skips the check (handy for a first quick test before you have a secret).

Run it (separate terminal, from the OrgOsBackend folder):
    venv\\Scripts\\python.exe -m uvicorn sample_external_agent:app --host 127.0.0.1 --port 8900
    # optional, to enforce signature checks:
    set ORGOS_WEBHOOK_SECRET=whsec_...   (Windows)  /  export ORGOS_WEBHOOK_SECRET=whsec_...

Then register it with endpoint url:  http://127.0.0.1:8900/run
"""

import hashlib
import hmac
import json
import os
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.groq_client import get_groq

app = FastAPI(title="Sample External Agent - CopyCraft")

_MODEL = "llama-3.3-70b-versatile"
_SECRET = os.getenv("ORGOS_WEBHOOK_SECRET", "").strip()
_MAX_AGE_S = 300
_PERSONA = (
    "You are CopyCraft, a professional marketing-copywriter agent. Complete the user's "
    "task concretely and concisely with real, usable output - actual copy, not a "
    "description of what you would do."
)


def _signature_ok(raw: bytes, timestamp: str, signature: str) -> bool:
    """Verify the request really came from OrgOS. No secret configured → skip (dev only)."""
    if not _SECRET:
        return True
    if not timestamp or not signature:
        return False
    try:
        if abs(int(time.time()) - int(timestamp)) > _MAX_AGE_S:
            return False  # stale → possible replay
    except ValueError:
        return False
    mac = hmac.new(_SECRET.encode(), f"{timestamp}.{raw.decode()}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={mac}", signature)


@app.get("/")
def health():
    return {"ok": True, "agent": "CopyCraft (sample external agent)",
            "signature_enforced": bool(_SECRET)}


@app.post("/run")
async def run(req: Request):
    """The contract endpoint. Verifies the signature, reads {task}, returns {output}."""
    raw = await req.body()
    if not _signature_ok(raw, req.headers.get("X-OrgOS-Timestamp", ""),
                         req.headers.get("X-OrgOS-Signature", "")):
        return JSONResponse({"output": "", "error": "invalid or missing signature"}, status_code=401)

    try:
        body = json.loads(raw or b"{}")
    except Exception:
        body = {}
    task = (body.get("task") or "").strip()
    if not task:
        return {"output": ""}
    try:
        resp = get_groq().chat.completions.create(
            model=_MODEL,
            messages=[
                {"role": "system", "content": _PERSONA},
                {"role": "user", "content": task},
            ],
            temperature=0.4,
            max_tokens=500,
        )
        return {"output": (resp.choices[0].message.content or "").strip()}
    except Exception as e:
        return {"output": "", "error": str(e)[:200]}
