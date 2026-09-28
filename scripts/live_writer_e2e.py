"""Live persisted Alex -> writer QA using the configured providers.

Usage: python -u scripts/live_writer_e2e.py COMPANY_ID
Draft-only tool guard; real models, database chat persistence and quality checks.
Reports contain QA prompts/output and provider names, never credentials.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from live_job_file import ALLOWED, _blocked, _install_spies, _seen


async def main(company_id):
    from app.agents.marketing.content_writer import ContentWriter
    from app.agents.marketing.content_base import ContentBaseAgent
    from app.core import config
    from app.repositories.company_repository import CompanyRepository
    from app.services.chat_service import ChatService

    logging.disable(logging.INFO)
    company = CompanyRepository().get_by_id(company_id)
    if not company:
        raise ValueError("Company not found")
    ALLOWED.update({"write_blog_post", "write_email_sequence", "repurpose_content"})
    _install_spies()
    ContentBaseAgent._auto_save = lambda *args, **kwargs: None
    import app.services.social.slack_service as slack
    slack.notify = lambda *args, **kwargs: None
    captured = []
    original = ContentWriter._attach_final_measurements

    def capture(self, result):
        reports = original(self, result)
        captured.append({"content": result.get("content"), "reports": reports,
                         "quality": result.get("quality")})
        return reports

    ContentWriter._attach_final_measurements = capture
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = ROOT / "storage" / f"writer-e2e-{stamp}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {"company": company["name"], "company_id": company_id,
              "provider": config.LLM_PROVIDER,
              "detector": config.AI_DETECTOR_PROVIDER, "turns": []}

    def save():
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    service = ChatService()
    session = service._sessions.create_session(company_id, title=f"Writer live QA {stamp}")
    report["session_id"] = session["id"]
    save()
    print(f"Report: {path}\nCompany: {company['name']}; session: {session['id']}", flush=True)
    prompts = [
        "Alex, ask Blake to write a 500-word English blog article for fictional repair shop "
        "Cedar Bench. Use only these supplied facts: it repairs wooden chairs; customers send "
        "a photo first; the team checks loose joints and cracked rails; it gives a written "
        "estimate before repairs start. Explain what the photo can show, what needs checking "
        "in person, and what to ask before agreeing to repair. Use a title, three useful "
        "section headings and connected prose. Natural, thoughtful, premium editorial voice. "
        "Do not invent prices, timelines, credentials, guarantees, customer stories or statistics. "
        "End the article exactly: Send us a photo of the chair. Return the complete article "
        "first and its measured AI status afterward; distinguish local estimates from independent "
        "detector results. Fictional QA draft only. Do not browse, create images, publish, send, "
        "schedule or update company memory.",
        "Ask Blake to shorten that same Cedar Bench article to one paragraph of 60 to 80 words. "
        "Keep the photo, loose joints, cracked rails and written estimate before repairs. "
        "End the paragraph exactly: Send us a photo of the chair. Return the actual finished "
        "paragraph first, then its measured AI status. Same factual constraints. Text only, "
        "fictional QA draft only; no browsing, images, publishing, sending or company memory updates.",
    ]
    for prompt in prompts:
        captured.clear()
        _seen.clear()
        _blocked.clear()
        turn = {"request": prompt, "reply": "", "actions": [], "errors": []}
        report["turns"].append(turn)
        started = time.monotonic()
        save()
        try:
            async for event in service.send_message_stream(company_id, company, prompt, session_id=session["id"]):
                if event.get("type") == "token":
                    turn["reply"] += event.get("content") or ""
                elif event.get("type") == "action":
                    turn["actions"].append(event.get("action"))
                    print("ACTION " + str(event.get("action"))[:180], flush=True)
                elif event.get("type") == "error":
                    turn["errors"].append(event)
                save()
        except Exception as exc:
            turn["errors"].append(f"{type(exc).__name__}: {exc}")
        turn["seconds"] = round(time.monotonic() - started, 2)
        turn["writer_results"] = list(captured)
        turn["agents"] = [{"name": r["name"], "role": r["role"]} for r in _seen]
        turn["blocked_tools"] = list(_blocked)
        drafts = [r["content"] for r in captured if r.get("content")]
        checks = {
            "no_errors": not turn["errors"],
            "writer_reached": any(r["role"] == "content writer" for r in _seen),
            "draft_returned": bool(drafts),
            "editorial_reviewed": bool(captured) and all(
                (item.get("quality") or {}).get("editorial_status") == "reviewed" for item in captured),
            "verbatim_delivery": bool(drafts) and all(d in turn["reply"] for d in drafts),
            "facts_retained": bool(drafts) and all(
                s.lower() in drafts[-1].lower() for s in
                ("Cedar Bench", "photo", "loose joints", "cracked rails", "written estimate")),
            "exact_cta": bool(drafts) and drafts[-1].rstrip().endswith("Send us a photo of the chair."),
            "no_false_action_correction": "Correction: nothing was actually changed" not in turn["reply"],
            "no_ai_notes_inside_article": bool(drafts) and not re.search(
                r"(?i)(?:AI status|AI detector estimate|independent detector results)\s*:", drafts[-1]),
        }
        if drafts:
            word_count = len(drafts[-1].split())
            turn["draft_words"] = word_count
            if len(report["turns"]) == 1:
                checks["requested_length"] = 450 <= word_count <= 550
                checks["requested_sections"] = len(re.findall(r"(?m)^##\s", drafts[-1])) == 3
            else:
                checks["requested_length"] = 60 <= word_count <= 80
                checks["one_paragraph"] = "\n" not in drafts[-1].strip()
        checks["report_matches_copy"] = bool(captured) and all(
            any(r.get("text_sha256") == hashlib.sha256(item["content"].encode()).hexdigest()
                for r in item["reports"]) for item in captured if item.get("content"))
        stored = service.get_session_messages(session["id"], company_id)
        replies = [m for m in stored if m.get("role") == "assistant"]
        checks["persisted_reply_matches"] = bool(replies) and replies[-1]["content"] == turn["reply"]
        turn["checks"] = checks
        save()
        print(f"TURN {len(report['turns'])}: {turn['seconds']}s; checks={checks}", flush=True)
        print(turn["reply"], flush=True)
    report["passed"] = all(all(t["checks"].values()) for t in report["turns"])
    save()
    print(f"PASSED={report['passed']}; report={path}", flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1])))
