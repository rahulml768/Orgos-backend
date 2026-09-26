"""Real Alex -> Blake chats with final-copy and AI disclosure checks.

Run: venv/Scripts/python.exe -u scripts/live_content_writer_quality.py
Reuses the draft-only, persisted ChatService harness and provider audit.
"""
import asyncio
import sys

import live_alex_context_cases as harness
from live_job_file import ALLOWED
from app.agents.marketing.content_writer import ContentWriter

ALLOWED.update({"write_blog_post", "write_email_sequence", "repurpose_content"})
captured = []
original_attach = ContentWriter._attach_final_measurements


def capture(self, result):
    original_attach(self, result)
    captured.append({"content": result.get("content"),
                     "quality": result.get("content_quality", [])})


ContentWriter._attach_final_measurements = capture
original_checks = harness.checks_for


def checks(spec, turn):
    result = original_checks(spec, turn)
    turn["writer_quality"] = list(captured)
    reports = [r for item in captured for r in item["quality"]]
    result["quality_measured_or_explicitly_unavailable"] = bool(reports)
    reply = harness.visible_text(turn["reply"]).lower()
    result["accurate_ai_status_shown"] = bool(reports) and all(
        (f"{r['ai_score_after']}%" in reply and r["ai_score_source"].lower() in reply)
        if r["ai_score_verified"] else ("not measured" in reply and "unavailable" in reply)
        for r in reports)
    drafts = [item["content"] for item in captured if item["content"]]
    result["copy_delivered_verbatim"] = bool(drafts) and all(
        harness.visible_text(draft) in harness.visible_text(turn["reply"]) for draft in drafts)
    import re
    result["no_run_on_sentences"] = bool(drafts) and all(
        len(sentence.split()) <= 45 for draft in drafts
        for sentence in re.split(r"[.!?]+\s+", draft))
    if reports and not any(r["ai_score_verified"] for r in reports):
        import re
        # Target percentages are allowed; invented measurements are not.
        result["no_fake_measured_percentage"] = not re.search(
            r"(?:AI (?:score|detector estimate))\s*:\s*\d", turn["reply"], re.I)
    captured.clear()
    return result


harness.checks_for = checks
harness.CASES = {
    "writer_quality": [
        {"prompt": "Alex, ask Blake to write an English blog introduction for fictional "
         "repair shop Cedar Bench. Use only these facts: it repairs wooden chairs; customers "
         "send a photo first; the team checks loose joints and cracked rails; it gives a "
         "written estimate before repairs start. One connected paragraph, roughly 150 words. "
         "Explain why a photo starts the conversation but cannot replace checking the chair. "
         "Natural thoughtful writing, useful explanation, no fake anecdotes, prices, timing, "
         "guarantees or sales slogans. End the paragraph: Send us a photo of the chair. "
         "Show the finished content first and then the actual independent AI detector "
         "percentage with source. Target 25%, maximum 30%. If no detector is available, "
         "say not measured; never estimate a percentage yourself. Fictional QA draft only. "
         "No images, publishing, sending, or company memory updates.",
         "contains": ["Cedar Bench", "written estimate", "Send us a photo of the chair."],
         "writer": True},
        {"prompt": "Blake, shorten that same Cedar Bench introduction to one paragraph "
         "of roughly 60 words. Keep the photo, loose joints, cracked rails and written "
         "estimate before repair. End the paragraph exactly: Send us a photo of the chair. "
         "Show final content first, followed by its actual AI detector status as before. "
         "Do not invent a measured percentage. Text only; fictional QA draft only.",
         "contains": ["Cedar Bench", "loose joints", "cracked rails", "written estimate",
                      "Send us a photo of the chair."], "writer": True},
    ],
}
sys.argv = [sys.argv[0], "writer_quality"]

if __name__ == "__main__":
    raise SystemExit(asyncio.run(harness.main()))
