"""Draft a recruiting job listing from a requisition with owner-confirmed terms.

Used by the hire-terms continue fast path so we do not run the full Alex → Harper →
Quinn orchestration (that multi-minute SSE is what Render's proxy idle-drops).
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.services.hiring_service import HiringService

log = get_logger(__name__)


def is_hire_terms_continue(message: str) -> bool:
    low = (message or "").lower()
    if "hiring terms confirmed" not in low:
        return False
    return any(
        p in low
        for p in (
            "continue the human hire",
            "continue the hire",
            "job listing",
            "job post",
            "draft the recruiting",
        )
    )


def is_hire_pipeline_continue(message: str) -> bool:
    """Buttons after the listing: start sourcing / publish / edit."""
    low = (message or "").lower()
    return any(
        p in low
        for p in (
            "start sourcing",
            "publish this listing",
            "edit the listing",
            "with confirmed terms",
        )
    )


# Shown as chat buttons under the drafted listing (same ClarifyOptions UI).
HIRE_LISTING_NEXT_STEPS = [
    "Start sourcing with confirmed terms",
    "Publish this listing",
    "Edit the listing",
]


def hire_listing_next_steps_action(requisition_id: str | None = None) -> dict:
    return {
        "type": "next_steps",
        "options": list(HIRE_LISTING_NEXT_STEPS),
        "requisition_id": requisition_id,
        "agent": "talent_acquisition_specialist",
    }


def _pick_requisition(company_id: str, message: str) -> dict | None:
    import re

    hs = HiringService()
    # Prefer an explicit id from the form-continue message.
    m = re.search(
        r"requisition_id\s*=\s*([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
        message or "",
        re.I,
    )
    if m:
        req = hs.get_requisition(m.group(1))
        if req and req.get("company_id") == company_id and not HiringService.missing_human_terms(req):
            return req

    rows = hs.list_requisitions(company_id) or []
    ready = [
        r for r in rows
        if (r.get("hire_type") or "") == "human"
        and not HiringService.missing_human_terms(r)
    ]
    if not ready:
        return None
    msg = (message or "").lower()
    for r in ready:
        title = (r.get("title") or "").lower()
        if not title:
            continue
        # Match "SEO Analyst – Marketing" / "SEO Analyst" against the continue text.
        head = title.split("–")[0].split("-")[0].strip()
        if head and head in msg:
            return r
        if all(tok in msg for tok in head.split()[:2] if len(tok) > 2):
            return r
    return ready[0]


def draft_job_listing(company_id: str, message: str) -> tuple[str, dict]:
    """Return (assistant_reply, action) for a hire-terms continue message."""
    req = _pick_requisition(company_id, message)
    if not req:
        reply = (
            "Location and compensation are saved, but I couldn't find an open human "
            "requisition with those terms to draft from. Re-open the hire or tell me "
            "the requisition title and I'll draft the listing."
        )
        return reply, {"type": "error", "tool": "draft_job_listing", "agent": "hr"}

    terms = HiringService.owner_terms(req)
    spec = req.get("role_spec") or {}
    title = req.get("title") or "the role"
    channel = "LinkedIn"

    prompt = (
        f"Write a {channel} recruiting job listing for this role.\n"
        f"Title: {title}\nHire type: {req.get('hire_type')}\n"
        f"Role spec: {spec}\n"
        f"OWNER-CONFIRMED TERMS (use ONLY these; never invent others):\n"
        f"  location: {terms.get('location') or req.get('location')}\n"
        f"  comp_band: {terms.get('comp_band') or terms.get('comp')}\n"
        f"  work_arrangement: {terms.get('work_arrangement') or '(not stated - omit)'}\n"
        f"  employment_type: {terms.get('employment_type') or '(not stated - omit)'}\n"
        f"  seniority: {terms.get('seniority') or '(not stated - omit)'}\n"
        f"  start_date: {terms.get('start_date') or '(not stated - omit)'}\n"
        f"  timezone: {terms.get('timezone') or '(not stated - omit)'}\n"
        "Short, specific, human. State what they'll own and what makes a great fit. "
        "Include location and comp ONLY as given above. Do NOT invent benefits, "
        "401(k), visa, country, or a salary number that is not in OWNER-CONFIRMED TERMS."
    )

    post = ""
    try:
        from app.agents.base import GROQ_TEMPERATURE_CHAT, llm

        resp = llm(
            [
                {"role": "system",
                 "content": "You are a recruiter. Write concise, grounded job listings only."},
                {"role": "user", "content": prompt},
            ],
            None,
            GROQ_TEMPERATURE_CHAT,
        )
        post = (resp.choices[0].message.content or "").strip()
    except Exception as e:
        log.warning(f"draft_job_listing llm failed: {e}")

    if not post:
        loc = terms.get("location") or ""
        comp = terms.get("comp_band") or terms.get("comp") or ""
        arr = terms.get("work_arrangement") or ""
        post = (
            f"**{title}**\n\n"
            f"We're hiring for {title}."
            + (f" Location: {loc}." if loc else "")
            + (f" Compensation: {comp}." if comp else "")
            + (f" Arrangement: {arr}." if arr else "")
            + "\n\nApply if this matches your experience — details above are final."
        )

    reply = (
        f"Here's the recruiting job listing for **{title}**, using only the terms you "
        f"confirmed (location / compensation unchanged):\n\n{post}\n\n"
        "Pick a next step below — we will not invent a different location or salary."
    )
    # Remember the grounded draft so "start sourcing" / publish cannot rewrite it
    # into Remote US / $70k.
    try:
        from datetime import datetime, timezone
        spec = dict(req.get("role_spec") or {})
        spec["job_listing_draft"] = post[:8000]
        spec["job_listing_drafted_at"] = datetime.now(timezone.utc).isoformat()
        HiringService()._reqs.set_public(req["id"], {"role_spec": spec})
    except Exception as e:
        log.warning(f"persist job_listing_draft failed: {e}")

    action = {
        "type": "job_post_drafted",
        "requisition": req.get("id"),
        "title": title,
        "agent": "talent_acquisition_specialist",
        "terms_used": {
            "location": terms.get("location"),
            "comp_band": terms.get("comp_band") or terms.get("comp"),
            "work_arrangement": terms.get("work_arrangement"),
        },
    }
    return reply, action


def start_sourcing_grounded(company_id: str, message: str) -> tuple[str, list[dict]]:
    """After the listing: publish/source using ONLY recorded owner terms + saved draft."""
    low = (message or "").lower()
    req = _pick_requisition(company_id, message)
    if not req:
        rows = [
            r for r in (HiringService().list_requisitions(company_id) or [])
            if (r.get("hire_type") or "") == "human"
            and not HiringService.missing_human_terms(r)
        ]
        req = rows[0] if rows else None
    if not req:
        return (
            "I don't have an open human requisition with location + compensation yet. "
            "Finish the hiring-details form first.",
            [{"type": "error", "tool": "start_sourcing"}],
        )

    terms = HiringService.owner_terms(req)
    title = req.get("title") or "the role"
    loc = terms.get("location") or req.get("location") or "(missing)"
    comp = terms.get("comp_band") or terms.get("comp") or "(missing)"
    arr = terms.get("work_arrangement") or ""
    draft = ((req.get("role_spec") or {}).get("job_listing_draft") or "").strip()
    rid = req.get("id")

    if "edit the listing" in low:
        reply = (
            f"What should change in the **{title}** listing? "
            f"Locked terms stay: location **{loc}**, compensation **{comp}**"
            + (f", arrangement **{arr}**" if arr else "")
            + ". Tell me the edits in one message."
        )
        return reply, [
            {"type": "needs_clarification",
             "question": "What should we change in the listing?",
             "options": ["Keep as-is and start sourcing", "Keep as-is and publish"],
             "requisition_id": rid},
        ]

    # Publish or start sourcing — never rewrite location/comp.
    body = draft or (
        f"**{title}**\nLocation: {loc}\nCompensation: {comp}\n"
        + (f"Arrangement: {arr}\n" if arr else "")
        + "\n(Apply with your profile — terms above are final.)"
    )

    if "publish" in low:
        reply = (
            f"**Publish-ready listing for {title}** (terms locked — "
            f"{loc} / {comp}"
            + (f" / {arr}" if arr else "")
            + "):\n\n"
            f"{body}\n\n"
            "LinkedIn publish runs only if LinkedIn is connected; otherwise copy this "
            "text to your page and paste the post URL back so we can track interest. "
            "Nothing above invents a US remote band or a new salary."
        )
        return reply, [
            {"type": "job_post_ready", "requisition": rid, "title": title,
             "terms_used": {"location": loc, "comp_band": comp},
             "agent": "talent_acquisition_specialist"},
            hire_listing_next_steps_action(rid),
        ]

    # Start sourcing
    reply = (
        f"**Sourcing started for {title}** using only your confirmed terms:\n"
        f"- Location: **{loc}**\n"
        f"- Compensation: **{comp}**\n"
        + (f"- Arrangement: **{arr}**\n" if arr else "")
        + "\n"
        f"Listing we'll use (unchanged):\n\n{body}\n\n"
        "**Channels:** LinkedIn / niche boards / referrals — posting only with this copy. "
        "Pipeline is empty until inbound replies land; I'll capture them as candidates.\n\n"
        "I will **not** rewrite this into Remote US or a $70–90k band."
    )
    return reply, [
        {"type": "sourcing_started", "requisition": rid, "title": title,
         "terms_used": {"location": loc, "comp_band": comp},
         "agent": "talent_acquisition_specialist"},
        {
            "type": "next_steps",
            "options": [
                "Publish this listing",
                "Show the candidate pipeline",
                "Edit the listing",
            ],
            "requisition_id": rid,
        },
    ]
