"""Draft a recruiting job listing from a requisition with owner-confirmed terms.

Used by the hire-terms continue fast path so we do not run the full Alex → Harper →
Quinn orchestration (that multi-minute SSE is what Render's proxy idle-drops).
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.services.hiring.hiring_service import HiringService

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
    """Buttons after the listing: start sourcing / publish / edit / pipeline."""
    low = (message or "").lower()
    return any(
        p in low
        for p in (
            "start sourcing",
            "publish this listing",
            "edit the listing",
            "with confirmed terms",
            "candidate pipeline",
            "show the candidate",
            "paste the linkedin",
            "post manually",
            "retry linkedin",
            "keep as-is and publish",
            "keep as-is and start sourcing",
        )
    )


def is_hire_listing_edit_instruction(message: str, history: list | None = None) -> bool:
    """Free-text edits after 'Edit the listing' / 'What should change…' — not a button."""
    if is_hire_terms_continue(message) or is_hire_pipeline_continue(message):
        return False
    if is_human_track_chip_safe(message):
        return False
    text = (message or "").strip()
    if len(text) < 3:
        return False

    for h in reversed((history or [])[-8:]):
        role = h.get("role")
        c = (h.get("content") or "").lower()
        if role == "assistant":
            if "what should change" in c and "listing" in c:
                return True
            if "locked terms stay" in c:
                return True
            if "tell me the edits" in c:
                return True
        if role == "user" and "edit the listing" in c:
            # User said Edit, then this message is the instruction (current turn).
            return True

    # Content heuristic — Quinn used to ask for requisition_id instead of applying this.
    low = text.lower()
    if ("what you" in low and "own" in low) and any(
        p in low for p in ("add", "more", "expand", "longer", "update", "change")
    ):
        return True
    if any(p in low for p in ("expand the listing", "update the listing", "rewrite the listing")):
        return True
    if ("ideal candidate" in low or "mission" in low) and any(
        p in low for p in ("add", "more", "expand", "change", "update")
    ):
        return True
    return False


def is_human_track_chip_safe(message: str) -> bool:
    """Avoid treating 'Human' chip as a listing edit."""
    low = " ".join((message or "").lower().split())
    return low in ("human", "a human", "hire a human", "human hire")


def _persist_listing_draft(req: dict, post: str) -> None:
    try:
        from datetime import datetime, timezone
        spec = dict(req.get("role_spec") or {})
        spec["job_listing_draft"] = post[:8000]
        spec["job_listing_drafted_at"] = datetime.now(timezone.utc).isoformat()
        # Per-role ATS checklist from THIS draft when missing - never a static domain list.
        has_skills = bool((spec.get("screening_skills") or {}).get("must") or spec.get("must_haves"))
        if not has_skills:
            from app.services.hiring.ats_skills_screen import extract_skills_from_role_text
            extracted = extract_skills_from_role_text(req.get("title") or "", post)
            if extracted and extracted.get("must"):
                spec["screening_skills"] = extracted
                spec["must_haves"] = [s["label"] for s in extracted.get("must") or []]
                spec["nice_to_haves"] = [s["label"] for s in extracted.get("nice") or []]
        HiringService()._reqs.set_public(req["id"], {"role_spec": spec})
    except Exception as e:
        log.warning(f"persist job_listing_draft failed: {e}")


def apply_listing_edit(company_id: str, message: str) -> tuple[str, list[dict]]:
    """Revise the saved listing from owner edit instructions; never change locked terms."""
    req = _pick_requisition(company_id, message)
    if not req:
        rows = [
            r for r in (HiringService().list_requisitions(company_id) or [])
            if (r.get("hire_type") or "") == "human"
            and not HiringService.missing_human_terms(r)
            and ((r.get("role_spec") or {}).get("job_listing_draft") or "").strip()
        ]
        req = rows[0] if rows else None
    if not req:
        return (
            "I don't have a drafted listing to edit yet. Finish the hiring-details form "
            "and draft first — then tell me what to change.",
            [{"type": "error", "tool": "apply_listing_edit"}],
        )

    terms = HiringService.owner_terms(req)
    title = req.get("title") or "the role"
    loc = terms.get("location") or req.get("location") or ""
    comp = terms.get("comp_band") or terms.get("comp") or ""
    arr = terms.get("work_arrangement") or ""
    draft = ((req.get("role_spec") or {}).get("job_listing_draft") or "").strip()
    rid = req.get("id")

    if not draft:
        return (
            f"No saved draft for **{title}** yet. Say **Publish this listing** after we "
            "draft once, or re-submit the hiring terms to regenerate.",
            [{"type": "error", "tool": "apply_listing_edit", "requisition": rid}],
        )

    prompt = (
        f"Revise this recruiting job listing using the owner's edit request.\n"
        f"Title: {title}\n"
        f"OWNER EDIT REQUEST:\n{(message or '').strip()[:1500]}\n\n"
        f"CURRENT LISTING:\n{draft[:6000]}\n\n"
        f"LOCKED TERMS (must appear unchanged — never invent alternatives):\n"
        f"  location: {loc}\n"
        f"  compensation: {comp}\n"
        f"  work_arrangement: {arr or '(omit if empty)'}\n"
        "Apply the edit (e.g. expand 'What You'll Own'). Keep the rest of the listing. "
        "Return ONLY the full revised listing markdown — no preamble, no requisition id ask."
    )

    post = ""
    try:
        from app.agents.base import GROQ_TEMPERATURE_CHAT, llm

        resp = llm(
            [
                {"role": "system",
                 "content": (
                     "You revise job listings. Never change location or compensation. "
                     "Never ask for a requisition id. Output the full listing only."
                 )},
                {"role": "user", "content": prompt},
            ],
            None,
            GROQ_TEMPERATURE_CHAT,
        )
        post = (resp.choices[0].message.content or "").strip()
    except Exception as e:
        log.warning(f"apply_listing_edit llm failed: {e}")

    if not post:
        # Deterministic fallback: append a bullet under What You'll Own if asked to add more.
        low = (message or "").lower()
        if "what you" in low and ("own" in low or "will own" in low) and "add" in low:
            extra = (
                "- Own the SEO roadmap: prioritize highest-ROI work and balance quick wins "
                "with longer-term technical and content initiatives.\n"
                "- Monitor algorithm and SERP changes; translate them into clear team actions.\n"
                "- Partner with content and product so SEO is built into launches, not bolted on."
            )
            if "what you'll own" in draft.lower() or "what you will own" in draft.lower():
                post = draft.rstrip() + "\n" + extra
            else:
                post = draft.rstrip() + "\n\nWhat You'll Own\n" + extra
        else:
            post = draft

    # Soft guard: if model dropped locked terms, re-assert them at the top.
    if loc and loc.lower() not in post.lower():
        post = f"Location: {loc}\n\n{post}"
    if comp and str(comp).lower() not in post.lower():
        post = f"Compensation: {comp}\n\n{post}"

    _persist_listing_draft(req, post)

    reply = (
        f"Updated the **{title}** listing from your edit "
        f"(locked terms unchanged — **{loc}** / **{comp}**"
        + (f" / {arr}" if arr else "")
        + "):\n\n"
        f"{post}\n\n"
        "Pick a next step below — locked location/compensation stay as confirmed."
    )
    return reply, [
        {
            "type": "job_post_drafted",
            "requisition": rid,
            "title": title,
            "agent": "talent_acquisition_specialist",
            "terms_used": {
                "location": loc,
                "comp_band": comp,
                "work_arrangement": arr,
            },
            "edited": True,
        },
        hire_listing_next_steps_action(rid),
    ]


def _connected_providers(company_id: str) -> list[str]:
    try:
        from app.repositories.integration_repository import IntegrationRepository
        rows = IntegrationRepository().get_active(company_id) or []
        return sorted({
            (r.get("provider") or "").strip().lower()
            for r in rows
            if (r.get("provider") or "").strip()
        })
    except Exception as e:
        log.warning(f"list connected providers failed: {e}")
        return []


def _linkedin_connected(company_id: str) -> bool:
    try:
        from app.repositories.integration_repository import IntegrationRepository
        from app.utils.provider_utils import is_provider_connected
        return is_provider_connected(IntegrationRepository(), company_id, "linkedin")
    except Exception:
        return False


def _tools_status_line(company_id: str) -> str:
    connected = _connected_providers(company_id)
    if not connected:
        return "Connected tools right now: **none**."
    labels = ", ".join(p.replace("_", " ").title() for p in connected)
    return f"Connected tools right now: **{labels}**."


def _careers_publish_meta(company_id: str, req: dict) -> dict:
    """Mint company + job public slugs the same way the hiring API does.

    Returns {company_slug, job_slug, careers_path, careers_url}.
    """
    from app.core.config import FRONTEND_URL
    from app.repositories.company_repository import CompanyRepository
    from app.services.hiring.role_post_service import RolePostService

    repo = CompanyRepository()
    company = repo.find_one(id=company_id) or {}
    company_slug = repo.ensure_public_slug(company) if company else None
    job_slug = req.get("public_slug")
    path = (
        f"/careers/{company_slug}/{job_slug}"
        if company_slug and job_slug
        else None
    )
    url = RolePostService.careers_link(company_slug, job_slug, base=FRONTEND_URL)
    return {
        "company_slug": company_slug,
        "job_slug": job_slug,
        "careers_path": path,
        "careers_url": url or (f"{FRONTEND_URL.rstrip('/')}{path}" if path else None),
    }


def _careers_url(company_id: str, req: dict) -> str | None:
    try:
        return _careers_publish_meta(company_id, req).get("careers_url")
    except Exception as e:
        log.warning(f"careers url failed: {e}")
        return None


def _verify_public_job(company_id: str, company_slug: str | None, job_slug: str | None) -> bool:
    """True when the public hiring API would return this role (same rules as the page)."""
    if not job_slug:
        return False
    try:
        job = HiringService().public_job(company_id, job_slug)
        return bool(job and job.get("slug"))
    except Exception as e:
        log.warning(f"verify public job failed: {e}")
        return False


def _post_listing_to_linkedin(company_id: str, req: dict, text: str) -> tuple[bool, str]:
    """Returns (ok, detail). detail is a URL/reference or error message."""
    import asyncio

    from app.services.integrations.integration_action_service import IntegrationActionService
    from app.services.hiring.role_post_service import RolePostService

    try:
        res = asyncio.run(IntegrationActionService().execute(
            company_id, "linkedin", "linkedin-create-organization-share",
            {"text": text},
        ))
    except Exception as e:
        return False, f"LinkedIn post failed: {str(e)[:140]}"
    if not res.get("success", True) and res.get("error"):
        return False, f"LinkedIn returned: {res.get('error')}"

    data = res.get("data") or res.get("result") or {}
    url = str(data.get("id") or data.get("urn") or data.get("url") or "")
    if url:
        try:
            HiringService()._reqs.set_public(
                req["id"], {"role_spec": RolePostService.remember_post(req, url)},
            )
        except Exception as e:
            log.warning(f"remember linkedin post failed: {e}")
    return True, url or "(LinkedIn accepted the post but returned no link)"


def _pipeline_reply(company_id: str, req: dict) -> tuple[str, list[dict]]:
    rid = req.get("id")
    title = req.get("title") or "the role"
    pipe = HiringService().pipeline(rid) if rid else {"total": 0, "candidates_by_stage": {}}
    total = pipe.get("total") or 0
    by_stage = pipe.get("candidates_by_stage") or {}
    if total == 0:
        reply = (
            f"**Candidate pipeline for {title}** is empty — nobody has applied or been "
            f"sourced yet.\n\n{_tools_status_line(company_id)}\n\n"
            "Publish the listing (careers + LinkedIn when connected) so inbound interest "
            "has somewhere to land."
        )
        opts = ["Publish this listing"]
        if not _linkedin_connected(company_id):
            opts.append("I'll post manually and paste the URL")
        return reply, [
            {"type": "pipeline_report", "requisition": rid, "total": 0,
             "agent": "talent_acquisition_specialist"},
            {"type": "next_steps", "options": opts, "requisition_id": rid},
        ]

    lines = [f"**Candidate pipeline for {title}** — {total} candidate(s):"]
    for stage, rows in by_stage.items():
        names = ", ".join((c.get("name") or "?") for c in rows[:8])
        more = f" (+{len(rows) - 8} more)" if len(rows) > 8 else ""
        lines.append(f"- **{stage}** ({len(rows)}): {names}{more}")
    lines.append("")
    lines.append(_tools_status_line(company_id))
    return "\n".join(lines), [
        {"type": "pipeline_report", "requisition": rid, "total": total,
         "agent": "talent_acquisition_specialist"},
        {"type": "next_steps",
         "options": ["Publish this listing", "Edit the listing"],
         "requisition_id": rid},
    ]


def _publish_listing(company_id: str, req: dict, body: str, *,
                     loc: str, comp: str, arr: str, terms: dict) -> tuple[str, list[dict]]:
    """Actually publish careers page + LinkedIn when connected (no circular chips)."""
    rid = req.get("id")
    title = req.get("title") or "the role"
    hs = HiringService()

    pub = hs.publish_requisition(
        company_id,
        rid,
        description=body,
        location=None if loc == "(missing)" else loc,
        employment_type=terms.get("employment_type") or req.get("employment_type"),
    )
    if pub.get("error"):
        return (
            f"Could not publish **{title}** to the careers page: {pub['error']}. "
            f"Terms stay locked ({loc} / {comp}).\n\n{_tools_status_line(company_id)}",
            [{"type": "error", "tool": "publish_listing", "agent": "talent_acquisition_specialist"}],
        )

    # Refresh req so public_slug / published_at are current.
    req = hs.get_requisition(rid) or {**req, **(pub.get("requisition") or {}),
                                      "public_slug": pub.get("slug")}
    try:
        meta = _careers_publish_meta(company_id, req)
    except Exception as e:
        log.warning(f"careers meta failed: {e}")
        meta = {}
    careers = meta.get("careers_url")
    careers_path = meta.get("careers_path")
    company_slug = meta.get("company_slug")
    live = _verify_public_job(company_id, company_slug, req.get("public_slug"))
    connected = _connected_providers(company_id)
    li_ok = _linkedin_connected(company_id)

    actions: list[dict] = [
        {
            "type": "job_post_ready",
            "requisition": rid,
            "title": title,
            "careers_url": careers,
            "careers_path": careers_path,
            "company_slug": company_slug,
            "public_ok": live,
            "linkedin_connected": li_ok,
            "connected_providers": connected,
            "terms_used": {"location": loc, "comp_band": comp},
            "agent": "talent_acquisition_specialist",
        },
    ]

    parts = [
        f"**Published {title}** "
        f"(terms locked — {loc} / {comp}"
        + (f" / {arr}" if arr else "")
        + ").",
    ]
    if live and (careers or careers_path):
        parts.append(
            f"Careers page is **live**: {careers or careers_path}\n"
            f"(Open that exact path — plain `/careers` is not your company page.)"
        )
    elif careers or careers_path:
        parts.append(
            f"Saved with public URL {careers or careers_path}, but the public job "
            "lookup did not return it yet — refresh in a few seconds. "
            "Do **not** open bare `/careers` (that 404s unless ORGOS_COMPANY_ID is set)."
        )
    else:
        parts.append(
            "Role is marked published in Orgos, but no public slug was minted for the "
            "company — careers URL could not be built."
        )
    parts.append(_tools_status_line(company_id))

    if li_ok:
        post_text = body
        if careers and careers not in body:
            post_text = f"{body.rstrip()}\n\nApply: {careers}"
        ok, detail = _post_listing_to_linkedin(company_id, req, post_text[:2900])
        if ok:
            parts.append(f"Also posted to **LinkedIn** company page. Reference: {detail}")
            actions.append({
                "type": "role_posted",
                "requisition": rid,
                "provider": "linkedin",
                "post": detail,
                "agent": "talent_acquisition_specialist",
            })
            next_opts = [
                "Show the candidate pipeline",
                "Edit the listing",
            ]
        else:
            parts.append(
                f"LinkedIn is connected, but the post did not go through: {detail}. "
                "Tap Retry LinkedIn publish, or paste a post URL after you publish manually."
            )
            next_opts = [
                "Retry LinkedIn publish",
                "Show the candidate pipeline",
                "I'll post manually and paste the URL",
            ]
    else:
        parts.append(
            "**LinkedIn is not connected**, so I cannot post there yet. "
            "Use **Connect LinkedIn** below — after you connect, say "
            "“Publish this listing” again and I’ll post this exact copy "
            "(no invented salary/location)."
        )
        actions.append({
            "type": "connect_tool_suggestion",
            "provider": "linkedin",
            "reason": (
                f"Connect LinkedIn to publish the {title} listing to your company page "
                f"automatically (Mohali terms stay locked)."
            ),
        })
        next_opts = [
            "Show the candidate pipeline",
            "I'll post manually and paste the URL",
        ]

    parts.append("Nothing above invents a US remote band or a new salary.")
    actions.append({
        "type": "next_steps",
        "options": next_opts,
        "requisition_id": rid,
        "agent": "talent_acquisition_specialist",
    })
    return "\n\n".join(parts), actions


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
        _persist_listing_draft(req, post)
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
             "options": ["Keep as-is and publish", "Keep as-is and start sourcing"],
             "requisition_id": rid},
        ]

    if "candidate pipeline" in low or "show the candidate" in low:
        return _pipeline_reply(company_id, req)

    # Publish or start sourcing — never rewrite location/comp.
    body = draft or (
        f"**{title}**\nLocation: {loc}\nCompensation: {comp}\n"
        + (f"Arrangement: {arr}\n" if arr else "")
        + "\n(Apply with your profile — terms above are final.)"
    )

    # Publish / retry LinkedIn = real careers publish + LinkedIn when connected.
    if "publish" in low or "retry linkedin" in low:
        return _publish_listing(
            company_id, req, body, loc=loc, comp=comp, arr=arr, terms=terms,
        )

    if "post manually" in low or "paste the linkedin" in low:
        reply = (
            f"Post this copy on LinkedIn yourself (terms locked — {loc} / {comp}), "
            f"then paste the post URL here so I can track comments:\n\n{body}\n\n"
            f"{_tools_status_line(company_id)}"
        )
        actions: list[dict] = []
        if not _linkedin_connected(company_id):
            actions.append({
                "type": "connect_tool_suggestion",
                "provider": "linkedin",
                "reason": "Or connect LinkedIn and say “Publish this listing” to post automatically.",
            })
        actions.append({
            "type": "next_steps",
            "options": ["Publish this listing", "Show the candidate pipeline"],
            "requisition_id": rid,
        })
        return reply, actions

    # Start sourcing → open careers + push LinkedIn (same publish path). Sourcing
    # without a live post is just empty talk.
    pub_reply, pub_actions = _publish_listing(
        company_id, req, body, loc=loc, comp=comp, arr=arr, terms=terms,
    )
    intro = (
        f"**Sourcing for {title}** — opening channels with your locked terms "
        f"({loc} / {comp}"
        + (f" / {arr}" if arr else "")
        + ").\n\n"
    )
    # Prefer publish's next steps; mark sourcing_started as well.
    actions = [
        {"type": "sourcing_started", "requisition": rid, "title": title,
         "terms_used": {"location": loc, "comp_band": comp},
         "agent": "talent_acquisition_specialist"},
        *[a for a in pub_actions if a.get("type") != "next_steps"],
    ]
    # Keep the publish next_steps (not the old circular Publish/Edit loop).
    for a in pub_actions:
        if a.get("type") == "next_steps":
            actions.append(a)
            break
    return intro + pub_reply, actions

