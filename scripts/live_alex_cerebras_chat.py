"""Live Alex ChatService + persisted follow-up, with Cerebras-only LLM traffic.

Run from the backend: python -u scripts/live_alex_cerebras_chat.py
Creates a labelled Alex conversation for inspection. Draft tools only; no sends.
Provider selection is process-local and does not change .env or the running app.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
os.environ["LLM_PROVIDER"] = "cerebras"
os.environ["LLM_FALLBACKS"] = ""

import httpx

from live_job_file import COMPANY_ID, _install_spies, _seen, _blocked

STAMP = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
REPORT = ROOT / "storage" / f"alex-cerebras-chat-{STAMP}.json"
report = {"provider": "cerebras", "company_id": COMPANY_ID, "turns": [],
          "model_requests": [], "checks": {}, "passed": False}
if len(sys.argv) == 3 and sys.argv[1] == "--resume":
    REPORT = Path(sys.argv[2]).resolve()
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    report.pop("error", None)
lock = threading.Lock()


def save():
    with lock:
        REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def audit(request):
    if not any(part in request.url.path for part in ("chat/completions", "generateContent")):
        return None
    body = json.loads(request.content)
    row = {"host": request.url.host, "model": body.get("model"),
           "stream": bool(body.get("stream")), "status": None}
    with lock:
        report["model_requests"].append(row)
    if request.url.host != "api.cerebras.ai":
        row["blocked"] = True
        raise RuntimeError(f"Cerebras-only test blocked LLM request to {request.url.host}")
    return row


original_send = httpx.Client.send
original_async_send = httpx.AsyncClient.send


def send(self, request, **kwargs):
    row = audit(request)
    result = original_send(self, request, **kwargs)
    if row is not None:
        row["status"] = result.status_code
        save()
    return result


async def async_send(self, request, **kwargs):
    row = audit(request)
    result = await original_async_send(self, request, **kwargs)
    if row is not None:
        row["status"] = result.status_code
        save()
    return result


async def main():
    logging.disable(logging.INFO)
    httpx.Client.send = send
    httpx.AsyncClient.send = async_send
    _install_spies()
    from app.core.cerebras_client import get_cerebras, CEREBRAS_MODEL
    from app.repositories.company_repository import CompanyRepository
    from app.services.chat_service import ChatService

    print(f"Provider: Cerebras / {CEREBRAS_MODEL}; report: {REPORT}", flush=True)
    probe = get_cerebras().chat.completions.create(
        messages=[{"role": "user", "content": "Reply with OK."}],
        max_tokens=128, reasoning_effort="low", temperature=0)
    assert (probe.choices[0].message.content or "").strip(), "Cerebras preflight returned no text"
    company = CompanyRepository().get_by_id(COMPANY_ID)
    service = ChatService()
    session = ({"id": report["session_id"]} if report.get("session_id") else
               service._sessions.create_session(COMPANY_ID, title=f"Cerebras shared-context QA {STAMP}"))
    report["session_id"] = session["id"]
    print(f"Alex chat session: {session['id']}", flush=True)
    save()
    prompts = [
        "Draft an English LinkedIn post for enterprise buyers about why reliability and human "
        "oversight matter when evaluating AI teams. Do not mention prices or discounts. "
        "End with exactly: What does your team evaluate first? Draft only; do not publish.",
        "Shorten that same draft to at most 60 words. Keep the audience, the two themes, "
        "the no-pricing/no-discount rule, and the exact final question. Draft only.",
    ]
    for number, prompt in enumerate(prompts, 1):
        if number <= len(report["turns"]) and report["turns"][number - 1].get("stored_reply_matches"):
            print(f"Turn {number}: already persisted; resuming the next turn", flush=True)
            continue
        _seen.clear()
        started = time.monotonic()
        turn = {"request": prompt, "reply": "", "actions": [], "errors": []}
        report["turns"].append(turn)
        print(f"Turn {number}: {prompt}", flush=True)
        async for event in service.send_message_stream(
                COMPANY_ID, company, prompt, session_id=session["id"]):
            if event.get("type") == "token":
                turn["reply"] += event.get("content") or ""
            elif event.get("type") == "action":
                turn["actions"].append(event.get("action"))
            elif event.get("type") == "error":
                turn["errors"].append(event)
        turn["seconds"] = round(time.monotonic() - started, 2)
        turn["words"] = len(turn["reply"].split())
        turn["agents"] = [{"name": r["name"], "job_file": "JOB FILE" in r["prompt"],
                            "enterprise": "enterprise" in r["prompt"].lower(),
                            "discount_rule": "discount" in r["prompt"].lower(),
                            "previous_reply": "PREVIOUS REPLY SHOWN" in r["prompt"]} for r in _seen]
        stored = service.get_session_messages(session["id"], COMPANY_ID)
        assistant = [m for m in stored if m.get("role") == "assistant"]
        turn["stored_reply_matches"] = bool(assistant and assistant[-1]["content"] == turn["reply"])
        turn["persisted_job"] = (assistant[-1].get("metadata") or {}).get("job_file") if assistant else None
        print(f"Turn {number}: {turn['seconds']}s, {turn['words']} words, agents={turn['agents']}", flush=True)
        print(turn["reply"], flush=True)
        save()

    first, second = report["turns"]
    checks = report["checks"]
    checks["replies_persisted"] = all(t["stored_reply_matches"] and t["reply"].strip() and not t["errors"] for t in report["turns"])
    checks["job_persisted_on_first_turn"] = bool(first["persisted_job"])
    checks["followup_shared_context"] = bool(second["agents"]) and all(
        a["job_file"] and a["enterprise"] and a["discount_rule"] and a["previous_reply"] for a in second["agents"])
    checks["followup_shorter"] = second["words"] < first["words"]
    checks["cta_retained"] = "What does your team evaluate first?" in second["reply"]
    checks["no_false_correction"] = all("Correction: nothing was actually changed" not in t["reply"] for t in report["turns"])
    transmitted = [r for r in report["model_requests"] if not r.get("blocked")]
    checks["cerebras_only"] = bool(transmitted) and all(
        r["host"] == "api.cerebras.ai" and r["status"] == 200 for r in transmitted)
    report["blocked_provider_attempts"] = sum(bool(r.get("blocked")) for r in report["model_requests"])
    report["blocked_tools"] = list(_blocked)
    report["passed"] = all(checks.values())
    service._sessions.update_title(session["id"], f"Cerebras shared-context QA {STAMP}")
    save()
    print(json.dumps({"passed": report["passed"], "checks": checks,
                      "model_requests": len(report["model_requests"]), "report": str(REPORT)}, indent=2), flush=True)
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        save()
        raise
