"""Exercise compiled briefs through real persisted Alex -> Blake conversations."""
import asyncio
import json
import sys

import live_alex_context_cases as harness
from live_job_file import ALLOWED, _seen

MODEL_ONLY = "--model-only" in sys.argv

ALLOWED.update({"write_blog_post", "repurpose_content", "write_email_sequence", "write_case_study"})
original_audit = harness.audit.audit


def trace_audit(request):
    row = original_audit(request)
    if row is not None:
        messages = json.loads(request.content).get("messages", [])
        row["auto_brief_in_provider_messages"] = any(
            "AUTO BRIEF" in str(message.get("content") or "") for message in messages)
    return row


harness.audit.audit = trace_audit
original_checks = harness.checks_for


def checks(spec, turn):
    result = original_checks(spec, turn)
    brief = (turn.get("job_file") or {}).get("auto_brief") or {}
    result["brief_persisted"] = bool(brief)
    result["expected_brief_mode"] = brief.get("mode") == spec["mode"]
    result["writer_sees_auto_brief"] = any(
        r["role"].replace("_", " ") == "content writer" and "AUTO BRIEF" in r["prompt"]
        for r in _seen)
    result["internal_brief_not_shown_to_user"] = "AUTO BRIEF" not in turn["reply"]
    if spec["mode"] == "revision":
        result["cta_inherited"] = brief.get("fields", {}).get("cta", {}).get("value") == "Send us a photo of the chair."
        result["facts_inherited"] = "wooden chairs" in brief.get("fields", {}).get("facts", {}).get("value", "")
    if spec["mode"] == "new task":
        result["old_facts_discarded"] = "Cedar Bench" not in json.dumps(brief)
    return result


harness.checks_for = checks
harness.CASES = {"auto_brief": [
    {"prompt": "Alex, ask Blake to write one connected paragraph for fictional shop Cedar Bench. "
     "Audience: people considering chair repairs. Tone: plain, helpful. Language: English. "
     "Use only these facts: Cedar Bench repairs wooden chairs; customers send a photo first; "
     "the team checks loose joints and cracked rails; it gives a written estimate before repair. "
     "Write 80 to 100 words. End exactly: Send us a photo of the chair. "
     "No invented price, timing, guarantee or customer story. Only the finished paragraph, "
     "no title or extra notes. Fictional QA draft only; no images, sending, publishing or memory updates.",
     "contains": ["Cedar Bench", "written estimate", "Send us a photo of the chair."],
     "min_words": 80, "max_words": 100, "one_paragraph": True, "writer": True, "mode": "request"},
    {"prompt": "Isko short kar, 40 to 60 words. Same facts, tone and exact ending. "
     "Sirf final paragraph. Draft only, no images or extra notes.",
     "contains": ["Cedar Bench", "loose joints", "cracked rails", "written estimate", "Send us a photo of the chair."],
     "min_words": 40, "max_words": 60, "one_paragraph": True, "writer": True, "mode": "revision"},
    {"prompt": "New unrelated task. Ask Blake for one paragraph for fictional garden Moss Corner. "
     "Facts: volunteers meet on Saturday; they bring their own gloves. Audience: new volunteers. "
     "Tone: friendly. Language: English. At most 45 words. End exactly: See you in the garden! "
     "Return only the finished paragraph. Fictional QA draft only, no images, sending, publishing or memory updates.",
     "contains": ["Moss Corner", "Saturday", "gloves", "See you in the garden!"],
     "absent": ["Cedar Bench", "chair", "written estimate", "Send us a photo"],
     "max_words": 45, "writer": True, "mode": "new task"},
]}
sys.argv = [sys.argv[0], "auto_brief"]


def run_model_only():
    """Validate actual nested writer prompts when no DB workspace is available.

    This is explicitly not a ChatService/Alex run. No DB writes or mocked provider
    responses: real Cerebras writing calls consume the production compiled job file.
    """
    from app.agents.job_file import JobFile
    from app.agents.marketing.content_writer import ContentWriter
    harness.audit.REPORT = harness.audit.ROOT / "storage" / f"auto-brief-model-{harness.audit.STAMP}.json"
    harness.audit.report = {"mode": "model-only", "model_requests": [], "turns": [], "passed": False}
    harness.audit.httpx.Client.send = harness.audit.send
    harness.audit.httpx.AsyncClient.send = harness.audit.async_send
    history, prior = [], None
    for spec in harness.CASES["auto_brief"]:
        job = JobFile.open(spec["prompt"], history=history, prior=prior)
        writer = object.__new__(ContentWriter)
        writer.node = {"name": "Blake", "role": "content_writer"}
        writer._job = job
        data = writer.llm_json(
            "Write the requested finished paragraph from the shared job file. "
            "For revisions use the previous displayed draft, preserving facts and the exact "
            "ending unless the current request changes them. Count the words. "
            'Return JSON with one key: paragraph. No extra notes.', max_tokens=2200)
        reply = str(data.get("paragraph") or "").strip()
        normalized = harness.visible_text(reply)
        checks = {"nonempty": bool(reply), "brief_mode": job.to_persist()["auto_brief"]["mode"] == spec["mode"],
                  "word_limit": len(reply.split()) <= spec["max_words"],
                  "minimum_words": len(reply.split()) >= spec.get("min_words", 1),
                  "no_internal_brief": "AUTO BRIEF" not in reply}
        for text in spec.get("contains", []):
            checks[f"contains:{text}"] = text.casefold() in normalized.casefold()
        for text in spec.get("absent", []):
            checks[f"absent:{text}"] = text.casefold() not in normalized.casefold()
        checks["exact_ending"] = reply.endswith(job.brief_value("cta"))
        prior = job.to_persist()
        history += [{"role": "user", "content": spec["prompt"]},
                    {"role": "assistant", "content": reply, "metadata": {"job_file": prior}}]
        turn = {"request": spec["prompt"], "reply": reply, "auto_brief": prior["auto_brief"],
                "checks": checks, "passed": all(checks.values())}
        harness.audit.report["turns"].append(turn)
        harness.audit.save()
        print(f"MODEL TURN: passed={turn['passed']}, words={len(reply.split())}", flush=True)
        print(reply, flush=True)
        print("FAILED: " + str([key for key, value in checks.items() if not value]), flush=True)
    transmitted = [r for r in harness.audit.report["model_requests"] if not r.get("blocked")]
    harness.audit.report["provider_brief_verified"] = bool(transmitted) and all(
        r["host"] == "api.cerebras.ai" and r["status"] == 200
        and r.get("auto_brief_in_provider_messages") for r in transmitted)
    harness.audit.report["passed"] = harness.audit.report["provider_brief_verified"] and all(
        turn["passed"] for turn in harness.audit.report["turns"])
    harness.audit.save()
    print(f"PASSED={harness.audit.report['passed']}; report={harness.audit.REPORT}", flush=True)
    return 0 if harness.audit.report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(run_model_only() if MODEL_ONLY else asyncio.run(harness.main()))
