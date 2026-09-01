"""
CEO Agent - Alex (Fully Dynamic)

Philosophy:
  - NO forced workflows
  - NO predefined steps
  - Alex uses judgment based on context
  - Strong anti-hallucination rules
  - Tools work for ANY provider (universal)

Tools (universal - work for any integration):
  Layer 1: check_integration - Is provider connected?
  Layer 2: prepare_tool_action - Draft action for confirmation
  Layer 3: suggest_connect_tool - Suggest missing tool

  Standard: create_task, update_task_status, review_approval,
            get_tasks, get_approvals, search_memory
"""

import asyncio
import json
import os
import queue
import re
import time
import uuid
from typing import TYPE_CHECKING
from concurrent.futures import ThreadPoolExecutor

if TYPE_CHECKING:  # avoids a runtime circular import (intent_router imports from this module)
    from app.agents.intent_router import RouteDecision
from app.core.groq_client import get_groq, get_async_groq
from app.core.gemini_client import get_gemini, get_async_gemini, GEMINI_MODEL
from app.core.deepseek_client import get_deepseek, get_async_deepseek, DEEPSEEK_MODEL, prepare_deepseek_messages
from app.core.cerebras_client import get_cerebras, get_async_cerebras, CEREBRAS_MODEL
from app.core.grok_client import get_grok, get_async_grok, GROK_MODEL, GROK_CHAT_MODEL
from app.core.config import GROQ_API_KEY, GEMINI_API_KEY, DEEPSEEK_API_KEY, CEREBRAS_API_KEY, XAI_API_KEY, LLM_PROVIDER
from app.core.retry import arun_with_retries, run_with_retries
from app.core.tavily_client import web_search as tavily_search, format_results as fmt_results
from app.agents.brief_checks import (
    vague_visual_request,
    landing_page_request,
    correct_landing_page_role,
    LANDING_PAGE_OWNER_ROLE,
    LANDING_PAGE_FORBIDDEN_ROLES,
)
from app.agents.tool_parse import parse_embedded_tool_calls, strip_embedded_tool_markup
from app.utils.provider_utils import normalize_provider, resolve_connected_integration, is_email_provider, is_provider_connected
from app.repositories.task_repository import TaskRepository
from app.repositories.approval_repository import ApprovalRepository
from app.repositories.department_repository import DepartmentRepository, DepartmentEmployeeRepository
from app.repositories.integration_repository import IntegrationRepository
from app.repositories.memory_repository import MemoryRepository
from app.repositories.commitment_repository import CommitmentRepository
from app.repositories.preference_repository import PreferenceRepository
from app.repositories.okr_repository import OkrRepository
from app.repositories.decision_repository import DecisionRepository
from app.repositories.temporal_repository import TemporalRepository
from app.repositories.search_config_repository import SearchConfigRepository
from app.services.forecast_service import (
    parse_kpi_entries, calculate_forecast, horizon_to_periods, format_forecast,
    analyze_task_velocity, analyze_kpi_trends, format_growth_analytics,
)
from app.core.logger import get_logger

log = get_logger(__name__)

#: How Alex says "I can't answer this - only the founder can" to a specialist that asked a
#: clarifying question.
#:
#: A marker rather than prose, because the specialist has to BRANCH on it: stop and report
#: what is missing, instead of writing around the gap. Recognising that intent in free text
#: would mean matching phrasings, and the phrasing is the model's to choose.
#:
#: The failure it exists to stop: a specialist asks "who is the partner, when is the
#: meeting", is told to use its professional judgement, and ships an email full of
#: [Partner Name] and [Date]. That is not a draft, it is a form - and the founder still has
#: to do the real work, after waiting for it.
NEEDS_FOUNDER = "NEEDS_FOUNDER"

# ─── Snapshot micro-cache ───────────────────────────────────────────────────────

import time as _time
_SNAPSHOT_TTL = 120  
_snapshot_cache: dict[str, tuple] = {}  

# cold TLS handshakes (each thread warms its Supabase client on first use).
# Wide enough for every snapshot query to start at once. At ten it was two short of the
# twelve submitted, so on a cold process - where each connection's first round trip is
# seconds, not milliseconds - the last two waited for a free thread and then ran out of
# their own budget. A query that never started reads exactly like one that came back empty.
_COLLECT_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="orgos-snap-")

# Action types that change something in the snapshot → must bust the cache.
_SNAPSHOT_MUTATORS = {
    "task_created", "task_updated", "objective_created", "key_result_updated",
    "commitment_tracked", "commitment_resolved", "preference_saved",
    "search_profile_set", "approval_reviewed", "department_delegated",
    "decision_recorded",
}


def _invalidate_snapshot(company_id: str) -> None:
    _snapshot_cache.pop(company_id, None)


def _iso_date(value) -> str | None:
    """A YYYY-MM-DD date, or nothing at all.

    Dropped rather than passed through when it will not parse. A target date is the one
    field the review does arithmetic on, and "next quarter" stored in a date column is
    either a write error or - worse - a silent zero that reads as today.
    """
    from datetime import date as _date
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        return _date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _harvest_assets(agent_result: dict) -> list[dict]:
    """Collect generated image assets from a department run (incl. nested delegations)."""
    seen: set[str] = set()
    out: list[dict] = []

    def add_asset(a: dict) -> None:
        aid = a.get("asset_id") or a.get("id")
        if not aid or aid in seen:
            return
        seen.add(aid)
        out.append({
            "asset_id": aid,
            "platform": a.get("platform", "image"),
            "prompt": (a.get("prompt") or "")[:120],
            "url": a.get("url") or f"/api/v1/assets/{aid}/file",
        })

    def walk_delegations(delegations: list | None) -> None:
        for d in delegations or []:
            for a in d.get("assets") or []:
                add_asset(a)
            walk_delegations(d.get("delegations"))

    for a in agent_result.get("assets") or []:
        add_asset(a)
    walk_delegations(agent_result.get("delegations"))
    return out


#: Formats that hold prose someone could publish as a post or a page. Everything else a
#: run produces - a spreadsheet of recommendations, a rendered audit, a data export - is
#: something the founder acts on, not something a publishing platform can take.
_PUBLISHABLE_FORMATS = {"markdown", "md", "doc", "docx", "txt", "text"}

#: Platforms that publish prose drafts. Offering these next to an SEO xlsx/html is a lie.
_PUBLISH_CONNECT_PROVIDERS = frozenset({
    "wordpress", "webflow", "ghost", "medium", "substack",
})


def _has_publishable_draft(artifacts: list[dict]) -> bool:
    """Did this turn produce content a publishing platform could actually take?"""
    for a in artifacts or []:
        fmt = str(a.get("format") or "").lower()
        if fmt not in _PUBLISHABLE_FORMATS:
            continue
        # SEO reports / audits sometimes ship as .md outlines — still not a blog draft.
        name = str(a.get("name") or a.get("title") or "").lower()
        variant = str(a.get("report_variant") or "").lower()
        if variant.startswith("seo_") or (
            "seo" in name and ("audit" in name or "deep" in name or "executive" in name)
        ):
            continue
        return True
    return False


def _filter_publish_connect_suggestions(
    suggestions: list[dict], artifacts: list[dict],
) -> list[dict]:
    """Drop WordPress/etc. connect offers unless a real prose draft exists."""
    if _has_publishable_draft(artifacts):
        return list(suggestions or [])
    out = []
    for cs in suggestions or []:
        prov = normalize_provider(cs.get("provider") or "")
        if prov in _PUBLISH_CONNECT_PROVIDERS:
            continue
        reason = (cs.get("reason") or "").lower()
        if "publish" in reason and ("draft" in reason or "wordpress" in reason):
            continue
        out.append(cs)
    return out


def _is_seo_audit_handoff(result: dict, artifacts: list[dict]) -> bool:
    """True when this turn produced an SEO executive/deep-dive report."""
    for a in artifacts or []:
        variant = str(a.get("report_variant") or "").lower()
        if variant.startswith("seo_") or a.get("seo_preview") or a.get("deep_dive_available"):
            return True
        name = str(a.get("name") or a.get("title") or "").lower()
        if "seo" in name and ("audit" in name or "executive" in name or "deep" in name):
            return True
    for act in (result.get("actions") or []):
        if act.get("type") in ("site_audit", "seo_audit_deep_dive"):
            return True
        if str(act.get("report_variant") or "").startswith("seo_"):
            return True
    return False


def _harvest_artifacts(agent_result: dict) -> list[dict]:
    """Collect downloadable deliverable files (blog .md, CSV/xlsx tables) from a
    department/specialist run, incl. nested delegations. Builds download URLs the
    frontend can link to."""
    seen: set[str] = set()
    out: list[dict] = []
    # filename -> index in `out`. A file's name is a slug of its title, so when several
    # agents in one run export the same thing (the writer drafts it, the manager
    # re-exports it, the director wraps it) the report_ids differ but the file is the
    # same deliverable. Keying on report_id showed the founder six identical chips to
    # pick between; keying on the name shows one, and the last writer wins because
    # later in the walk means further down the delegation chain - closer to final.
    by_name: dict[str, int] = {}

    def add_manifest(m: dict) -> None:
        report_id = m.get("report_id")
        if not report_id:
            return
        title = m.get("title")
        report_type = m.get("report_type")
        for f in m.get("files") or []:
            name = f.get("name")
            if not name:
                continue
            entry = {
                "report_id": report_id,
                "name": name,
                "title": title,
                "report_type": report_type,
                "format": f.get("format") or name.rsplit(".", 1)[-1],
                "size_bytes": f.get("size_bytes"),
                "url": f"/api/v1/deliverables/{report_id}/{name}",
            }
            if m.get("report_variant"):
                entry["report_variant"] = m.get("report_variant")
            if m.get("seo_preview"):
                entry["seo_preview"] = m.get("seo_preview")
            if m.get("deep_dive_available") is not None:
                entry["deep_dive_available"] = m.get("deep_dive_available")
            if name in by_name:
                out[by_name[name]] = entry
            else:
                by_name[name] = len(out)
                out.append(entry)

    def add_presentation(p: dict) -> None:
        link = p.get("link")
        if not link or link in seen:
            return
        seen.add(link)
        rid = p.get("resource_id") or "slides"
        title = p.get("title") or "Presentation"
        out.append({
            "report_id": rid,
            "name": title,
            "title": title,
            "report_type": "presentation",
            "format": "slides",
            "url": link,
            "external": True,
            "resource_id": p.get("resource_id"),
        })

    def add_from_actions(actions: list | None) -> None:
        for a in actions or []:
            if a.get("type") != "external_action_done":
                continue
            add_presentation({
                "link": a.get("link"),
                "resource_id": a.get("resource_id"),
                "title": a.get("title"),
            })

    def walk_delegations(delegations: list | None) -> None:
        for d in delegations or []:
            for m in d.get("artifacts") or []:
                add_manifest(m)
            for p in d.get("presentations") or []:
                add_presentation(p)
            add_from_actions(d.get("actions"))
            walk_delegations(d.get("delegations"))

    for m in agent_result.get("artifacts") or []:
        add_manifest(m)
    for p in agent_result.get("presentations") or []:
        add_presentation(p)
    add_from_actions(agent_result.get("actions"))
    walk_delegations(agent_result.get("delegations"))
    return out


def _harvest_hire_terms_intake(agent_result: dict) -> dict | None:
    """Pull the chat hire-terms form out of a specialist/director run."""
    for a in (agent_result.get("actions") or []):
        if isinstance(a, dict) and a.get("type") == "hire_terms_intake":
            return a
    nested = agent_result.get("hire_terms_intake")
    if isinstance(nested, dict) and nested.get("type") == "hire_terms_intake":
        return nested
    return None


# Form open / listing draft / sourcing — HR already produced the UI + copy.
# Phase-2 Alex must not rewrite these into invented field tables or US salary JDs.
_HIRE_UI_TERMINAL = frozenset({
    "hire_terms_intake", "job_post_drafted", "sourcing_started", "job_post_ready",
})


def _is_hire_ui_terminal(actions: list) -> bool:
    return any(
        isinstance(a, dict) and a.get("type") in _HIRE_UI_TERMINAL
        for a in (actions or [])
    )


def _hire_terminal_deliverable(result: dict | None, actions: list) -> str:
    deliverable = ""
    if isinstance(result, dict):
        deliverable = (result.get("deliverable") or result.get("output") or "").strip()
    if not deliverable:
        for a in actions or []:
            if isinstance(a, dict) and a.get("type") == "department_delegated":
                deliverable = (a.get("deliverable") or "").strip()
                if deliverable:
                    break
    if deliverable:
        return deliverable
    if any(
        isinstance(a, dict) and a.get("type") == "hire_terms_intake"
        for a in (actions or [])
    ):
        return (
            "Human track locked. Fill the hiring-details form below "
            "(location + compensation required) — we won't invent either."
        )
    return "Done — see the hire steps below."


def _harvest_hire_pipeline_actions(agent_result: dict) -> list[dict]:
    """Surface job_post_drafted / next_steps / sourcing from HR so chat shows buttons."""
    want = {
        "job_post_drafted", "next_steps", "sourcing_started", "job_post_ready",
        "hire_terms_intake",
    }
    out: list[dict] = []
    seen: set[str] = set()

    def add(a: dict | None) -> None:
        if not isinstance(a, dict):
            return
        t = a.get("type")
        if t not in want:
            return
        key = f"{t}:{a.get('requisition') or a.get('requisition_id') or ''}:{a.get('options')}"
        if key in seen:
            return
        seen.add(key)
        out.append(a)

    def walk(actions: list | None, delegations: list | None) -> None:
        for a in actions or []:
            add(a if isinstance(a, dict) else None)
        for d in delegations or []:
            if not isinstance(d, dict):
                continue
            walk(d.get("actions"), d.get("delegations"))

    walk(agent_result.get("actions"), agent_result.get("delegations"))
    return out


def _harvest_connect_suggestions(agent_result: dict) -> list[dict]:
    """Collect connect_tool_suggestion actions from a department agent run (incl. nested delegations)."""
    seen: set[str] = set()
    out: list[dict] = []

    def add_from(actions: list | None) -> None:
        for a in actions or []:
            if a.get("type") != "connect_tool_suggestion":
                continue
            p = normalize_provider(a.get("provider") or "")
            if not p or p in seen:
                continue
            seen.add(p)
            out.append({
                "type": "connect_tool_suggestion",
                "provider": p,
                "reason": a.get("reason") or f"To use {p.replace('_', ' ')}",
            })

    def walk_delegations(delegations: list | None) -> None:
        for d in delegations or []:
            add_from(d.get("actions"))
            walk_delegations(d.get("delegations"))

    add_from(agent_result.get("actions"))
    walk_delegations(agent_result.get("delegations"))
    return out


def _has_real_deliverable(
    result: dict,
    artifacts: list,
    generated_assets: list,
) -> bool:
    """True when the specialist produced content/files, not just a connect prompt."""
    if artifacts or generated_assets:
        return True
    output = (result.get("output") or "").strip()
    if len(output) < 100:
        return False
    low = output.lower()
    connect_only_markers = (
        "not connected", "tap connect", "connect button", "needs_connect",
        "need google slides", "connect google slides", "please connect",
    )
    if any(m in low for m in connect_only_markers) and len(output) < 500:
        return False
    return True


def _deliverable_filename(task: str) -> str:
    """A tidy .md filename from the task text, for the Slack file attachment. Strips the
    '[Marketing]' tag and punctuation so the download reads like 'nca-homepage-copy.md'
    rather than a raw task string."""
    import re
    base = re.sub(r"^\[[^\]]+\]\s*", "", task or "").strip().lower()
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    slug = "-".join(base.split("-")[:6]) or "deliverable"
    return f"{slug}.md"


def _slack_work_update(
    who: str,
    task: str,
    result: dict,
    artifacts: list,
    generated_assets: list,
) -> str:
    """Compose the proactive Slack post for a finished piece of work.

    The old version said only "<who> finished <task>" + filenames - true, but it makes the
    org look like a task tracker. The point of posting into the channel is to show the work
    itself, so this leads with a real preview of what the specialist produced. It stays a
    preview, not the whole deliverable: the channel is a heads-up, and the full text/files
    live in the app.
    """
    header = f":white_check_mark: *{who}* finished - _{task[:140]}_"

    output = (result.get("output") or "").strip()
    preview = ""
    if output:
        # A few lines is enough to prove real work without dumping a 1000-word article into
        # the channel. Cut on a sentence/line boundary near the limit so it doesn't end
        # mid-word.
        snippet = output[:500]
        cut = max(snippet.rfind(". "), snippet.rfind("\n"))
        if cut > 200:
            snippet = snippet[: cut + 1]
        preview = f"\n\n{snippet.strip()}"
        if len(output) > len(snippet):
            preview += " …"

    extras = []
    files = [a.get("name", "") for a in (artifacts or []) if a.get("name")]
    if files:
        extras.append(f":page_facing_up: {', '.join(files[:3])}")
    if generated_assets:
        n = len(generated_assets)
        extras.append(f":frame_with_picture: {n} image{'s' if n != 1 else ''}")
    tail = ("\n\n" + "  ·  ".join(extras)) if extras else ""

    return header + preview + tail


def _tool_refused_anywhere(result: dict) -> bool:
    """Did the tool that was meant to build the thing fail or refuse, at any depth?

    A specialist that lacks the facts refuses and says what it needs, and that refusal
    reads as a long, confident paragraph - so judging "was anything built" by the length of
    the prose counted it as a deliverable. The tool's own error action is the honest
    signal, and it has to be looked for through the delegation chain because the specialist
    sits two levels below the reply.
    """
    def walk(node: dict) -> bool:
        if any((a or {}).get("type") == "error" for a in (node.get("actions") or [])):
            return True
        return any(walk(d) for d in (node.get("delegations") or []) if isinstance(d, dict))

    return walk(result or {})


def _delegation_user_instruction(
    *,
    result: dict,
    connect_suggestions: list,
    artifacts: list,
    generated_assets: list,
    specialist_name: str,
    dept_name: str,
) -> str:
    """What Alex should tell the user after a department/specialist run."""
    providers = [
        (cs.get("provider") or "").replace("_", " ")
        for cs in connect_suggestions if cs.get("provider")
    ]
    prov_label = ", ".join(providers) or "the required tool"

    if connect_suggestions and not _has_real_deliverable(result, artifacts, generated_assets):
        who = specialist_name or "Our specialist"
        return (
            "NOTHING WAS BUILT YET - do not present this as a finished or drafted artefact. "
            f"{who} at {dept_name} is ready but {prov_label} must be connected first. "
            "Tell the user in 2-3 short sentences: (1) what specifically gets created once "
            "connected - describe the actual artefact this request calls for, in the form "
            "they would receive it, never a generic 'content'; (2) that the Connect button "
            "below is the only thing standing in the way, and the work resumes on its own "
            "afterwards. No intake questions, and no wording that implies the thing already "
            "exists."
        )

    result_actions = result.get("actions") or []
    if any(a.get("type") == "needs_clarification" for a in result_actions):
        return (
            "Nothing was created yet - the specialist needs one detail first. "
            "Ask the user the question from the deliverable in a friendly tone. "
            "Do NOT say anyone is working on it or ask if it's ready to publish."
        )

    # The specialist ran and published nothing. Asked for a case study with no client, no
    # numbers and no permission to invent them, the writer correctly refused and listed
    # what it needed - and this reply then wrote the case study anyway: a named client, a
    # website, a twelve-month results table, and a testimonial signed by a VP of Sales who
    # does not exist, all presented as "the draft Blake produced". The specialist's refusal
    # is the deliverable in that case. Whether the parent may author one is settled by
    # whether anything was actually built, which is a fact about the run, not a judgement
    # about the wording.
    if not artifacts and not generated_assets and _tool_refused_anywhere(result):
        who = specialist_name or "The specialist"
        return (
            "NOTHING WAS PRODUCED - no file, no draft, nothing. Do NOT write the deliverable "
            "yourself, and do not present anything as a draft, an example or a starting "
            f"point. Relay what {who} actually said, in their words: if they asked for "
            "details, put those questions to the user plainly and stop there. Never invent a "
            "client name, a metric, a date or a quote to fill the gap - a fabricated "
            "testimonial or results table is worse than no case study, because the founder "
            "may send it to a real customer."
        )

    output_low = (result.get("output") or "").lower()
    if any(f in output_low for f in (
        "unable to generate", "encountered an error", "could not generate",
        "generation failed", "image generation tool",
    )):
        return (
            "Generation failed - tell the user honestly in 1-2 sentences. "
            "Ask what the image should show if that wasn't clear, or offer to retry. "
            "Do NOT ask if it's 'ready to publish'."
        )

    # SEO audits already render as Open Report cards — Alex must hand off, not re-author.
    if _is_seo_audit_handoff(result, artifacts):
        who = specialist_name or "Reese"
        return (
            f"SEO AUDIT HANDOFF ONLY. {who} already produced the report file(s) — they appear "
            "as Open Report chips below. Do NOT rewrite, expand, or re-author the audit in chat. "
            "Do NOT invent scores, rankings, traffic numbers, GSC metrics, markets, or issues "
            "that are not in the tool result / seo_preview. Write a SHORT CoS hand-off: "
            "(1) one friendly line naming who did it, (2) overall score + critical/warning "
            "counts ONLY if present in the tool output, (3) at most 2–3 takeaways copied from "
            "real findings in the result, (4) if deep_dive_available, ask whether they want "
            "the Deep Dive — nothing else. Never offer WordPress/publish for an audit."
        )

    instruction = (
        "Reply like a sharp human colleague, not a form. Open with a short natural hand-off "
        "line - write it fresh for this moment rather than reaching for a stock opener, and "
        "let it carry whatever the moment actually contains: if the user had to correct or "
        "redirect you to get here, own that in the same breath instead of presenting the "
        "second attempt as if it were the first. SHOW THE FULL DELIVERABLE: do NOT "
        "summarize or paraphrase, copy the content VERBATIM. "
        "\n\nWORK CARRIES THE NAME OF WHOEVER DID IT. "
        f"{specialist_name or 'A specialist'} in {dept_name or 'the team'} produced what "
        "you are about to show, so name them where you hand it over, in whatever phrasing "
        "is natural to the moment; when several people contributed, say who did which "
        "part. The founder needs to know who to send changes back to, and a department "
        "whose work always arrives in your voice looks like scenery. The same rule points "
        "the other way and you apply it just as plainly: whatever you did yourself in this "
        "turn is yours, and you say it as yours. "
        "\n\nYOU ARE THE LAST SET OF EYES, NOT A DELIVERY PIPE. You just read this work "
        "before the founder does - so react to it like an operator who is accountable for "
        "it, not a courier who is handing over an envelope. Read the deliverable against "
        "what the user actually asked for, what you know about this company, and the "
        "quality bar you'd defend in a board meeting. Then give your own read on it "
        "in a line or two, placed wherever it lands best (before the content if the "
        "framing matters, after it if the content should speak first). Your read is "
        "honest, not performative: if it is genuinely strong, say so plainly and say "
        "what makes it strong - manufactured criticism is worse than none. If something "
        "is off, name the specific thing and what you'd do about it: a claim or number "
        "that isn't grounded in memory or a tool result and must not go out unverified, "
        "an assumption about the audience or product that contradicts what you know, a "
        "weak or missing part, or a place where the ask itself was answered too "
        "literally. When you can fix it yourself in the reply, fix it and say what you "
        "changed and why. When it needs the specialist to go again, say that and offer "
        "to send it back. Never invent a flaw to look diligent, and never wave through "
        "work you would not put your own name on. "
        "\n\nAfter showing it, close with ONE short line that (a) offers changes AND "
        "(b) suggests the most sensible NEXT STEP for THIS specific deliverable. "
        "Derive that step from what the work is actually FOR: ask what a person would "
        "do with this artefact once it exists, and offer that. A document meant to guide "
        "other work leads somewhere different from a document meant to go public - never "
        "default to publishing something that was never going to be published. "
        "The work is already DONE - never describe it in the future tense or as something "
        "someone is about to start. Show it."
    )
    if connect_suggestions:
        instruction += (
            " NOTE: The following platforms need connecting before publishing: "
            f"{', '.join(providers)}. Mention this AFTER showing the content."
        )
    return instruction


def _delegation_outcome(
    result: dict,
    connect_suggestions: list,
    artifacts: list,
    generated_assets: list,
) -> str:
    if connect_suggestions and not _has_real_deliverable(result, artifacts, generated_assets):
        return "awaiting_connection"
    return "delivered"


def _invalidate_profile(company_id: str) -> None:
    """Drop the cached search profile after Alex changes it (set_search_profile / website analysis)."""
    try:
        from app.services.contextual_search import invalidate_profile
        invalidate_profile(company_id)
    except Exception:
        pass


# ─── Configuration ────────────────────────────────────────────────────────────

MAX_ITERATIONS = 4          # was 6 - fewer Groq calls per message
# HARDCODED MODEL NAMES ARE A DEADLINE NOBODY WRITES DOWN. Both of the llama models these
# two constants named were retired by Groq and started answering 404 for every call - not
# degraded, gone. Because LLM_PROVIDER is cerebras the main chat path never noticed, so the
# outage was invisible: ~40 call sites that pass `model=GROQ_MODEL` explicitly - routing,
# memory ingest, the yes/no judge, graph extraction, learning, reflection - were each
# failing into their own except-branch and returning "unclear" or nothing at all.
#
# Now read from the environment, so the next retirement is a .env line rather than a code
# change in four files. Both defaults are checked live against the models Groq actually
# serves today; see the reasoning-budget note in _llm_call for why the family matters.
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
# Kept as a distinct tier for rate limits - smaller and cheaper, same family.
GROQ_FALLBACK_MODEL = os.getenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b").strip()
GROQ_TEMPERATURE_TOOL = 0.1  # low = deterministic tool routing (no hallucination on decisions)
GROQ_TEMPERATURE_CHAT = 0.4  # slightly higher for final natural-language reply

#: A letter from outside the Latin block - Devanagari, Cyrillic, Arabic, CJK, anything.
#: Deliberately not a list of scripts: the rule below is about NOT CHANGING the one the
#: founder chose, whichever it happens to be.
_NON_LATIN_RE = re.compile("[^\x00-\u02ff]")


def script_reminder(user_message: str) -> dict | None:
    """Keep the founder in the script they wrote in.

    Reported: the founder writes Hinglish - Hindi in Roman letters - and the reply comes
    back in देवनागरी. The system prompt has said not to do this for a long time, and it is
    message zero of a conversation that then appends several 'CRITICAL:' instructions
    about what to say. By the time the model writes, the script rule is thousands of
    tokens back and nothing next to the generation repeats it.

    So it is repeated here, last, next to the work it governs. Only when there is
    something to enforce: if the founder wrote in a non-Latin script themselves, they
    chose it and this stays quiet.

    General rather than Hindi-specific on purpose - the same mistake is Arabizi answered
    in Arabic, or Roman-script Russian answered in Cyrillic. The class is 'the reply
    changed the script the founder was using', not one language pair.

    A reminder rather than a check on the output, because the reply is STREAMED - by the
    time the wrong script is on screen the founder has already read it.
    """
    text = (user_message or "").strip()
    if not text:
        return None
    # Founder wrote Devanagari (or other non-Latin) - mirror that script, don't force Latin.
    if _NON_LATIN_RE.search(text):
        return {"role": "system", "content":
                "The founder wrote in a non-Latin script. Reply in that same script. "
                "Do not switch them into English."}
    from app.agents.language_pref import is_hinglish_latin
    if is_hinglish_latin(text):
        return {"role": "system", "content":
                "The founder wrote in Latin-script Hinglish. Reply in Latin-script "
                "Hinglish - warm, direct, short. Do NOT answer in English corporate "
                "('Your report is ready', 'Moving forward', 'Let me know if you'd like "
                "any tweaks'). Do NOT switch them into देवनागरी. Mirror their register."}
    return {"role": "system", "content":
            "The founder wrote to you in Latin script. Reply in Latin script. If their "
            "words are Hindi, that is Hinglish - its own register, not a request for "
            "Devanagari - so answer in Roman-script Hinglish. Never move them into a "
            "script they did not use themselves."}
GROQ_MAX_TOKENS = 500       # was 900 - enough for tool decisions + concise replies
# Reasoning models (gpt-oss on Cerebras, DeepSeek's thinking mode, grok-4.3) think INSIDE
# this same budget. 500 tokens is right for a model that answers immediately and far too
# little for one that deliberates first: measured, gpt-oss spent the whole ceiling on
# reasoning and returned finish=length with no tool call and no text at all, which the
# runtime then papered over with a generic sign-off. The ceiling has to cover the
# thinking AND the call it is thinking about.
REASONING_MAX_TOKENS = 3000
# Groq joined this set the day it retired its llama models: everything it still serves that
# can call a tool is a reasoning model. "Groq = the fast one you can hand 500 tokens to" was
# true for as long as llama-3.3 existed and is now the opposite of true.
_REASONING_PROVIDERS = {"cerebras", "deepseek", "grok", "groq"}


def _tool_turn_budget(provider: str | None = None) -> int:
    """Token ceiling for a turn that decides on a tool rather than writing the reply."""
    return (REASONING_MAX_TOKENS
            if (provider or LLM_PROVIDER) in _REASONING_PROVIDERS
            else GROQ_MAX_TOKENS)
GROQ_MAX_TOKENS_REPLY = 4096  # Phase 2 final reply - may include full deliverable copy
HISTORY_WINDOW = 8          # legacy cap (unused since history compaction landed)
RECENT_TURNS = 10           # turns kept verbatim; older turns get summarized

# ─── Self-healing config ──────────────────────────────────────────────────────

TOOL_MAX_RETRIES = 2        # transient tool failures get one extra attempt

# Only READ-ONLY / idempotent tools auto-retry. Writes (create_task,
# update_task_status, review_approval, log_metric) are NOT retried to avoid
# duplicate side-effects if the first call actually succeeded server-side.
_RETRYABLE_TOOLS = {
    "check_integration", "get_tasks", "get_approvals", "search_memory",
    "web_search", "verify", "forecast", "growth_insight", "deep_research",
}


def _is_transient(err_text: str) -> bool:
    """Transient = worth retrying (network/timeout/upstream blip), not a logic bug."""
    t = (err_text or "").lower()
    return any(k in t for k in (
        "timeout", "timed out", "connection", "network", "reset",
        "temporarily", "unavailable", "503", "502", "504", "econn",
    ))


def _is_rate_limit(exc: Exception) -> bool:
    text = str(exc).lower()
    return "429" in text or "rate_limit" in text or "rate limit" in text or "quota" in text or "daily" in text


# Self-serve tool names Alex tends to *describe* using instead of actually calling
# (weaker models - esp. Gemini Flash - narrate "I'll use the growth_insight tool"
# in prose and never emit the function call, leaving the user with nothing).
# The delegation/visual tools belong here too: handing work to a specialist is the
# most common thing Alex narrates instead of doing.
_ANNOUNCE_TOOL_NAMES = (
    "growth_insight", "deep_research", "forecast", "create_plan",
    "log_metric", "web_search", "verify",
    "delegate_to_specialist", "delegate_to_department", "coordinate_departments",
    "present_visually", "propose_workflow",
)
# These must mirror the prompt's "NOTHING IS REAL UNLESS A TOOL DID IT THIS TURN"
# rule, which bans the claim in every tense - so the detector has to catch it in
# every tense, not just first-person-future.
#
# Two tiers, because "I'm doing it now" and "tell me X and I'll do it" are not the
# same statement:
#
# HARD - asserts work is happening or already happened. With `not actions` this is
# false by definition, so it fires no matter what else the reply says.
_ANNOUNCE_HARD_PHRASES = (
    # past-tense: claims it already happened
    "i've delegated", "i have delegated", "i've now delegated", "delegated the task",
    "delegated it to", "task given to", "i've handed off", "handing off to",
    "i've assigned", "i've briefed",
    # third-person: someone else is supposedly on it
    "is working on it", "are working on it", "is on it", "team is on it",
    "is drafting", "is currently working", "he's working on", "she's working on",
    "they're working on",
    # first-person in-progress
    "i'm working on", "still working on", "actively working", "still pulling",
    "i'm pulling", "generating those",
    # "wait for it" stalls - there is nothing to wait for; the turn is all there is
    "stand by", "hang tight", "hold tight", "give me a sec", "give me a moment",
    "in a moment", "in just a moment", "one moment", "bear with me",
)
# SOFT - future intent ("I'll research it"). Usually a stall, but it is legitimate
# when Alex is asking the user for something in the same breath ("reply with those
# details and I'll get it created") - there the promise is conditional on the user,
# and nothing is claimed to be running. Those turns are exempted below.
_ANNOUNCE_SOFT_PHRASES = (
    "i'll call", "let me call", "i'll use the", "i'll use our", "i will use the",
    "i will use our", "let me use the", "let me use our",
    "i'll pull", "let me pull", "i'll get some", "let me get some",
    "i'll get the", "let me get the", "i'll run the", "let me run the",
    "i'll look at", "let me look at", "i'll look into", "let me look into",
    "i'll research", "let me research", "i'll dig", "let me dig",
    "i'll analyze", "let me analyze", "i'll generate", "let me generate",
    "i'll have that", "i'm going to", "i am going to",
    # the delegation announcement itself - the single most common stall
    "i'll delegate", "i will delegate", "let me delegate", "delegating this",
    "delegating it", "i'll hand", "let me hand", "i'll brief", "let me brief",
    "will draft", "will get started",
    # promises to deliver later
    "i'll share", "i will share", "i'll send", "i'll deliver", "i'll update you",
    "i'll report back", "report back", "as soon as he", "as soon as she",
    "as soon as they", "in the next response", "should be ready", "will be ready",
    "ready shortly", "coming shortly", "once he's done", "once she's done",
)
# Back-compat for anything importing the old flat name.
_ANNOUNCE_PHRASES = _ANNOUNCE_HARD_PHRASES + _ANNOUNCE_SOFT_PHRASES

# Alex is asking the user for input, so she is waiting - not stalling. Requires a
# real question mark AND an explicit ask, so "Blake is on it. Anything else?" is not
# excused (that one is HARD anyway).
_CLARIFY_MARKERS = (
    "reply with", "let me know", "just say which", "quick question", "which one",
    "could you tell me", "tell me a bit", "a bit more context", "before i hand",
    "want me to", "would you like", "do you want",
)


def _is_clarifying_question(low: str) -> bool:
    return "?" in low and any(m in low for m in _CLARIFY_MARKERS)


# A link the user pasted is something Alex can READ. Interviewing them about their own
# URL ("what does this company do?") is the one thing a Chief of Staff must never do - the
# whole reason they handed over the link is so they wouldn't have to answer that.
_URL_RE = re.compile(r"https?://[^\s<>\"'`)\]]+|\bwww\.[^\s<>\"'`)\]]+", re.IGNORECASE)


def _first_url(text: str | None) -> str | None:
    if not text:
        return None
    m = _URL_RE.search(text)
    return m.group(0).rstrip(".,;:!?'\"") if m else None


def _url_research_nudge(text: str | None) -> str | None:
    """System steer for any turn carrying a link: read it, don't interview the user.

    Deterministic on purpose. The prompt already says to research first, but a prompt
    rule only works on a model that volunteers tool calls - and this one narrates or
    asks instead unless it is forced. So detect the link in code and force the call.
    """
    url = _first_url(text)
    if not url:
        return None
    return (
        f"[SYSTEM] The user's message contains a link: {url}\n"
        "You do NOT know what that site is, and you must NOT ask the user to describe it - "
        "you can read it yourself. Research it NOW with deep_research (or web_search) and work "
        "from what actually comes back.\n"
        "WHOSE SITE IS IT: unless the user explicitly called it a competitor, this link is the "
        "SUBJECT of the work - their site, their client's site, the page the copy is FOR. Do NOT "
        "run analyze_competitor on it and do NOT produce a competitor review or comparison: that "
        "answers a question nobody asked. Research the page, then deliver EXACTLY the thing that "
        "was requested, about that company, in their voice.\n"
        "Research FIRST, ask AFTER. The only questions worth asking are the ones the page cannot "
        "answer - tone, priorities, deadline. Never 'what does this company do'.\n"
        "NEVER INVENT FACTS ABOUT A REAL COMPANY. No clients, case studies, prices, percentages, "
        "timelines, headcounts or security/compliance failures unless the research actually "
        "returned them. '22% fewer tickets', 'projects start around 25k', 'weak encryption on "
        "patient notes' about a real named business is not colour - it is fabrication, and about a "
        "third party it is defamatory and can be sued over. Specifics you cannot source are the "
        "single most dangerous thing you can write.\n"
        "If the research returns nothing usable, SAY THAT PLAINLY and ask. Never infer their "
        "services, clients, markets or numbers from the company's name: a polished page describing "
        "a business that does not exist is worse than no page."
    )


def _looks_like_tool_announcement(content: str | None) -> bool:
    """True when the reply narrates using a tool (or stalls) instead of actually
    calling one - the signal to force a real tool call on retry.

    Callers gate this on `not actions`, so it only ever sees turns where no tool
    ran. A HARD phrase there is a false claim outright. A SOFT phrase is only a
    stall if Alex isn't simultaneously asking the user for what she needs.
    """
    if not content:
        return False
    low = content.lower()
    if any(phrase in low for phrase in _ANNOUNCE_HARD_PHRASES):
        return True
    soft = (
        any(name in low for name in _ANNOUNCE_TOOL_NAMES)
        or any(phrase in low for phrase in _ANNOUNCE_SOFT_PHRASES)
    )
    return soft and not _is_clarifying_question(low)


def _is_tool_malformed(exc: Exception) -> bool:
    """Groq's llama models sometimes emit malformed function-call syntax
    (e.g. '<function=name{...}' missing the '>'), which Groq rejects with a 400
    tool_use_failed. Gemini handles tool calls cleanly, so we fall back to it."""
    text = str(exc).lower()
    return ("tool_use_failed" in text or "failed to call a function" in text
            or "did not match schema" in text)


def _is_billing_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return (
        "402" in text
        or "insufficient balance" in text
        or "payment required" in text
        or "billing" in text
        and "error" in text
    )


def _is_transient(exc: Exception) -> bool:
    """A momentary blip that a quick retry (or a swap to the other provider) is
    likely to recover: timeouts, dropped connections, 5xx, 'overloaded'/'unavailable'.
    NOT rate-limit/billing (those are handled by their own classifiers)."""
    import httpx
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    text = str(exc).lower()
    return (
        "timeout" in text or "timed out" in text
        or "connection" in text or "econnreset" in text or "reset by peer" in text
        or "temporarily" in text or "unavailable" in text or "overloaded" in text
        or "internal error" in text or "internal server error" in text
        or " 500" in text or " 502" in text or " 503" in text or " 504" in text
    )


def _should_failover(exc: Exception) -> bool:
    return (
        _is_rate_limit(exc) or _is_tool_malformed(exc)
        or _is_billing_error(exc) or _is_transient(exc)
    )


def _default_use_gemini() -> bool:
    return LLM_PROVIDER != "groq"


def _fallback_primary_provider() -> str | None:
    """Secondary 'primary' provider to try before dropping all the way to Groq,
    when the configured LLM_PROVIDER's own primary fails (rate limit / billing /
    malformed tool call). Grok (xAI) and Cerebras both fall back to DeepSeek if
    that key is configured - a reliable tool-calling model - before Groq."""
    if LLM_PROVIDER in ("grok", "cerebras", "qwen") and DEEPSEEK_API_KEY:
        return "deepseek"
    return None


def _active_provider(use_primary: bool) -> str:
    """Resolved provider name for logging and Phase 2 streaming."""
    if not use_primary:
        return "groq"
    if LLM_PROVIDER == "deepseek":
        return "deepseek"
    if LLM_PROVIDER == "cerebras":
        return "cerebras"
    if LLM_PROVIDER == "grok":
        return "grok"
    if LLM_PROVIDER == "qwen":
        return "qwen"
    if LLM_PROVIDER == "gemini":
        return "gemini"
    return "groq"


def _llm_error_message(exc: Exception, *, provider: str) -> str:
    if _is_billing_error(exc):
        if provider == "deepseek":
            return (
                "DeepSeek API balance is empty - add credits at platform.deepseek.com "
                "or set LLM_PROVIDER=groq in .env to use Groq for now."
            )
        if provider == "cerebras":
            return (
                "Cerebras API balance/quota is empty - check billing at cloud.cerebras.ai "
                "or set LLM_PROVIDER=groq in .env to use Groq for now."
            )
        if provider == "grok":
            return (
                "xAI Grok API balance/quota is empty - check billing at console.x.ai "
                "or set LLM_PROVIDER=groq in .env to use Groq for now."
            )
        return (
            "The AI provider account has no credits left. Check billing on your API "
            "dashboard, then try again."
        )
    name = ("Gemini" if provider == "gemini" else
            "DeepSeek" if provider == "deepseek" else
            "Cerebras" if provider == "cerebras" else
            "Grok" if provider == "grok" else
            "Qwen" if provider == "qwen" else "Groq")
    if _is_rate_limit(exc):
        return (
            f"I'm temporarily unavailable - {name} API quota/rate limit reached. "
            "Please wait a few minutes or check your API plan/billing, then try again."
        )
    return "I'm having trouble right now. Please try again."


#: Room for gpt-oss to think AND answer when the caller only budgeted for the answer.
#: "low" effort measured ~200 characters of reasoning on a real task, so this leaves the
#: output the space its caller intended. "high" can burn thousands of tokens before any
#: content appears - measured on marketing decompose_task: max_tokens=1200 +
#: reasoning_effort="high" returned finish=length with has_text=False, so the director
#: could not parse a plan at all.
#: Named for the model family, not the vendor: Groq serves the same gpt-oss and inherits
#: the same trap, so the floor is not Cerebras' any more.
_REASONING_MIN_BUDGET = 2000
_REASONING_BUDGET_BY_EFFORT = {"low": 2000, "medium": 6000, "high": 16000}


def _llm_call(
    use_gemini: bool, model_override: str | None = None,
    *, provider_override: str | None = None, grok_fast: bool = False, **kwargs,
) -> object:
    """Sync LLM call - provider from LLM_PROVIDER, with optional model override.

    provider_override forces a specific primary provider for THIS call only,
    regardless of the configured LLM_PROVIDER - used by the secondary-primary
    fallback tier (e.g. Cerebras primary → DeepSeek before dropping to Groq).

    grok_fast=True routes the grok branch to the non-reasoning chat model instead of
    grok-4.3. For a small JSON classification (routing, platform detection) the
    reasoning phase is pure latency - this keeps those calls ~3x faster, and matters
    most when Groq is unavailable and grok is the fallback for those calls too.

    When model_override is the fallback (8b), tools are stripped - small models
    don't reliably output tool-call JSON and instead embed tool names in content.
    Stripping forces a text reply that Phase 1 can handle gracefully.
    Token usage is recorded to agent_metrics if an AgentCallContext is active.
    """
    import time as _time
    _t0 = _time.perf_counter()
    # Cerebras-only knob. Stripped everywhere else rather than guarded at each call
    # site, so a caller can request it once and every fallback path stays valid -
    # Groq and Gemini reject an unknown field outright.
    _effort = kwargs.pop("reasoning_effort", None)
    if use_gemini:
        # "use_gemini" really means "use the configured primary (non-Groq) provider".
        provider = provider_override or LLM_PROVIDER
        if provider == "deepseek":
            kwargs["model"] = DEEPSEEK_MODEL
            # V4 thinking mode rejects tool_choice="required" - safe to correct
            # here too since a fallback call may arrive with it already set for
            # a different provider (e.g. Cerebras primary falling back to this).
            if kwargs.get("tool_choice") == "required":
                kwargs["tool_choice"] = "auto"
            if "messages" in kwargs:
                kwargs["messages"] = prepare_deepseek_messages(kwargs["messages"])
            resp = get_deepseek().chat.completions.create(**kwargs)
        elif provider == "cerebras":
            kwargs["model"] = CEREBRAS_MODEL
            # gpt-oss-120b THINKS INSIDE THE SAME BUDGET IT ANSWERS FROM. A caller who
            # sizes max_tokens for the answer alone - which is the natural thing to do,
            # and correct on every other provider - gets the whole budget spent on
            # deliberation and an EMPTY reply with finish_reason="length".
            #
            # Measured live: the intent router asks for 800 tokens of JSON classification.
            # On Cerebras it came back with no content at all, so the router read it as
            # "the model returned no JSON", logged a warning and silently dropped to its
            # keyword fallback - which answers "chat" to almost everything. Routing quality
            # collapsed and nothing in the product said so.
            #
            # Fixed here rather than at the call sites because it is not one caller's bug:
            # every small structured call in the codebase has it, and each new one would
            # arrive with it again. Raising the cap costs nothing - max_tokens is a limit,
            # not a spend, and a model that finishes early is billed for what it wrote.
            kwargs["reasoning_effort"] = _effort or "low"
            # Always size the budget for the effort level — not only when effort was
            # left unset. Callers that pass reasoning_effort="high" with a small
            # max_tokens (correct on every other provider) used to get an EMPTY reply
            # because the whole ceiling was spent thinking. That is what broke
            # MarketingDirector.decompose_task on the reputation probe.
            _floor = _REASONING_BUDGET_BY_EFFORT.get(
                str(kwargs["reasoning_effort"]).lower(), _REASONING_MIN_BUDGET)
            if (kwargs.get("max_tokens") or 0) < _floor:
                kwargs["max_tokens"] = _floor
            resp = get_cerebras().chat.completions.create(**kwargs)
        elif provider == "grok":
            kwargs["model"] = GROK_CHAT_MODEL if grok_fast else GROK_MODEL
            resp = get_grok().chat.completions.create(**kwargs)
        elif provider == "qwen":
            from app.core.qwen_client import get_qwen
            from app.core.config import QWEN_MODEL
            kwargs["model"] = QWEN_MODEL
            resp = get_qwen().chat.completions.create(**kwargs)
        else:
            kwargs["model"] = GEMINI_MODEL
            resp = get_gemini().chat.completions.create(**kwargs)
    else:
        if model_override:
            kwargs["model"] = model_override
            if model_override == GROQ_FALLBACK_MODEL:
                kwargs.pop("tools", None)
                kwargs.pop("tool_choice", None)
        # The reasoning floor and the out-of-tokens reroute are applied by the client
        # itself - see app/core/groq_client. They belong there and not here because the
        # fourteen call sites that use the client directly never reach this function, and a
        # second copy of the rule is how the dead model name survived in four files.
        if _effort:
            kwargs["reasoning_effort"] = _effort
        resp = get_groq().chat.completions.create(**kwargs)

    # Capture token usage - best-effort, never blocks the hot path.
    try:
        usage = getattr(resp, "usage", None)
        if usage:
            from app.core.token_context import get_agent_ctx
            ctx = get_agent_ctx()
            if ctx:
                from app.repositories.metrics_repository import MetricsRepository
                import threading
                model_name = kwargs.get("model") or (GEMINI_MODEL if use_gemini else GROQ_MODEL)
                p = getattr(usage, "prompt_tokens", 0) or 0
                c = getattr(usage, "completion_tokens", 0) or 0
                threading.Thread(
                    target=MetricsRepository().record_llm_call,
                    args=(ctx.company_id, model_name, p, c),
                    kwargs={"agent_id": ctx.agent_id, "department_id": ctx.department_id},
                    daemon=True,
                ).start()
    except Exception:
        pass  # metrics are always best-effort

    # Latency visibility - one concise line per blocking LLM call so the backend log
    # shows exactly how many calls a single message costs and how slow each one is.
    try:
        _prov = (provider_override or (LLM_PROVIDER if use_gemini else "groq"))
        log.info(f"[LLM] provider={_prov} model={kwargs.get('model')} "
                 f"{(_time.perf_counter() - _t0) * 1000:.0f}ms")
    except Exception:
        pass

    return resp


async def _llm_call_with_fallback(use_gemini: bool, **kwargs) -> tuple[object, bool, str]:
    """
    Call LLM with tiered fallback on rate limits:
      1. Primary: configured LLM_PROVIDER (Gemini/DeepSeek/Cerebras), or Groq if LLM_PROVIDER=groq
      2. Secondary-primary: if the primary is Cerebras, try DeepSeek before dropping providers entirely
      3. Cross-provider swap: Groq ↔ primary
      4. Tertiary: Groq llama-3.1-8b-instant (20K TPM free tier - much higher limit)

    Returns (response, use_gemini, provider_label) - provider_label is the actual
    provider that served the response (for accurate logging/error messages),
    which can differ from what `_active_provider(use_gemini)` would guess once a
    secondary-primary tier has kicked in.
    """
    try:
        # Retry the primary provider on a transient blip (timeout / 5xx / dropped
        # connection) before dropping to the failover chain - most "having trouble"
        # errors are momentary and clear on a quick retry.
        resp = await arun_with_retries(
            lambda: asyncio.to_thread(_llm_call, use_gemini, None, **kwargs),
            max_retries=2,
            backoff_seconds=1.0,
            should_retry=_is_transient,
            label="LLM primary call",
        )
        return resp, use_gemini, _active_provider(use_gemini)
    except Exception as exc:
        if not _should_failover(exc):
            raise
        # Tier 2: same "primary" tier, different provider (e.g. Cerebras → DeepSeek)
        secondary = _fallback_primary_provider() if use_gemini else None
        if secondary:
            reason = "billing" if _is_billing_error(exc) else "rate limited"
            log.warning(f"{LLM_PROVIDER} {reason} - falling back to {secondary}")
            try:
                resp = await asyncio.to_thread(_llm_call, True, None, provider_override=secondary, **kwargs)
                return resp, True, secondary
            except Exception as exc2:
                if not _should_failover(exc2):
                    raise exc2
                exc = exc2  # fall through to tier 3 below
        # Tier 3: cross-provider swap
        if use_gemini and GROQ_API_KEY:
            reason = "billing" if _is_billing_error(exc) else "rate limited"
            log.warning(f"Primary LLM {reason} - falling back to Groq 70b")
            try:
                resp = await asyncio.to_thread(_llm_call, False, None, **kwargs)
                return resp, False, "groq"
            except Exception as exc2:
                if not _should_failover(exc2):
                    raise exc2
                # Tier 4: Groq small model
                if GROQ_API_KEY:
                    log.warning("Both providers rate limited - trying Groq 8b fallback")
                    resp = await asyncio.to_thread(_llm_call, False, GROQ_FALLBACK_MODEL, **kwargs)
                    return resp, False, "groq"
                raise exc2
        if not use_gemini and GEMINI_API_KEY:
            log.warning("Groq 70b rate limited - falling back to Gemini")
            try:
                resp = await asyncio.to_thread(_llm_call, True, None, provider_override="gemini", **kwargs)
                return resp, True, "gemini"
            except Exception as exc2:
                if not _should_failover(exc2):
                    raise exc2
                # Tier 4: Groq small model (still works even if Gemini is down)
                log.warning("Both providers rate limited - trying Groq 8b fallback")
                resp = await asyncio.to_thread(_llm_call, False, GROQ_FALLBACK_MODEL, **kwargs)
                return resp, False, "groq"
        # No secondary provider configured - try Groq 8b directly
        if not use_gemini and GROQ_API_KEY:
            log.warning("Groq 70b rate limited - trying Groq 8b fallback (no Gemini key)")
            resp = await asyncio.to_thread(_llm_call, False, GROQ_FALLBACK_MODEL, **kwargs)
            return resp, False, "groq"
        raise


def _msg_to_dict(msg, *, provider: str | None = None) -> dict:
    """Convert a Groq or Gemini message object to a plain JSON-serializable dict.

    Both providers return custom objects. When we append the assistant turn to
    `messages` for the next iteration the API expects plain dicts - Groq's SDK
    accepts its own objects but our custom _Msg class is not JSON-serializable,
    so we always normalise here.

    provider: only DeepSeek V4's thinking mode requires reasoning_content echoed
    back on tool-call turns - Cerebras (gpt-oss) actively REJECTS that field
    ("property is unsupported"), so it must be omitted for every other provider.
    """
    d: dict = {"role": getattr(msg, "role", "assistant")}
    if msg.content:
        d["content"] = msg.content
    reasoning = getattr(msg, "reasoning_content", None)
    if msg.tool_calls:
        d["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments,
                },
            }
            for tc in msg.tool_calls
        ]
        if provider == "deepseek":
            d["reasoning_content"] = reasoning if reasoning is not None else ""
    elif reasoning and provider == "deepseek":
        d["reasoning_content"] = reasoning
    return d


_SMALL_TALK = {
    "hi", "hey", "hello", "heya", "yo", "sup", "hola", "namaste", "salaam",
    "thanks", "thank you", "thx", "ty", "ok", "okay", "k", "cool", "nice",
    "great", "good", "yes", "yeah", "no", "nope", "sure", "done", "got it",
    "bye", "gm", "gn", "good morning", "good evening", "good night",
}


def _is_small_talk(message: str) -> bool:
    """A greeting or bare acknowledgement - nothing here for a tool to do.

    Only used to decide whether SPECULATING on a tool call is worth it, never to decide
    what Alex does: a miss here costs one wasted call or one un-hidden second, never a
    wrong answer. The router still classifies the turn for real.
    """
    m = (message or "").strip().lower().strip("!.?,")
    return bool(m) and (m in _SMALL_TALK or len(m) <= 3)


class _StreamedFn:
    __slots__ = ("name", "arguments")

    def __init__(self) -> None:
        self.name = ""
        self.arguments = ""


class _StreamedToolCall:
    __slots__ = ("id", "type", "function")

    def __init__(self) -> None:
        self.id = ""
        self.type = "function"
        self.function = _StreamedFn()


class _StreamedMsg:
    """A streamed assistant turn, rebuilt to look like a normal response message.

    Streaming deltas arrive in pieces - content a token at a time, tool calls as
    fragments of the name and of the JSON arguments, keyed by index. Reassembling them
    into this shape lets the rest of the loop (and _msg_to_dict) treat a streamed turn
    exactly like a non-streamed one.
    """

    __slots__ = ("role", "content", "tool_calls", "reasoning_content")

    def __init__(self, content: str, tool_calls: list) -> None:
        self.role = "assistant"
        self.content = content or None
        self.tool_calls = tool_calls or None
        self.reasoning_content = None


def _stream_chunks(text: str, max_len: int = 12) -> list[str]:
    """Split text into small chunks so SSE + UI can render progressively."""
    if not text:
        return []
    parts: list[str] = []
    i = 0
    while i < len(text):
        end = min(i + max_len, len(text))
        if end < len(text):
            space = text.rfind(" ", i, end)
            if space > i:
                end = space + 1
        parts.append(text[i:end])
        i = end
    return parts


def _why_or_label(name: str, args: dict) -> str:
    """The model's own reason for this step, falling back to the deterministic label.

    Guarded rather than trusted outright: a model that ignores the field, echoes the
    request back, or writes a paragraph would each make the trail worse than the plain
    label it replaced.
    """
    why = (args.get("_why") or "").strip()
    if not why:
        return _status_for_tool(name, args)
    first = why.split("\n", 1)[0].strip()
    # A trail line is glanced at, not read. Anything long enough to need wrapping is
    # the model explaining itself rather than narrating, so the label serves better.
    if len(first) < 8 or len(first) > 120:
        return _status_for_tool(name, args)
    return first[:1].upper() + first[1:]


def _status_for_tool(name: str, args: dict) -> str:
    """Human-readable live status for the chat activity panel."""
    if name == "search_memory":
        q = (args.get("query") or "").strip()
        if q:
            short = q if len(q) <= 48 else q[:45] + "…"
            return f'Searching memory for "{short}"'
        return "Searching company memory"
    if name == "check_integration":
        p = (args.get("provider") or "integration").replace("_", " ")
        return f"Checking {p} connection"
    if name == "prepare_tool_action":
        label = args.get("action_label") or args.get("action_name") or "action"
        return f"Preparing {label}"
    if name == "suggest_connect_tool":
        p = (args.get("provider") or "tool").replace("_", " ")
        return f"Finding how to connect {p}"
    if name == "create_task":
        title = (args.get("title") or "task")[:48]
        return f"Creating task: {title}"
    if name == "update_task_status":
        return "Updating task status"
    if name == "present_visually":
        t = (args.get("title") or "").strip()
        return f"Building visual: {t[:44]}" if t else "Building a visual"
    if name == "show_org_chart":
        return "Drawing your org chart"
    if name == "review_approval":
        return f"Reviewing approval ({args.get('status', '…')})"
    if name == "get_tasks":
        st = args.get("status")
        return f"Fetching {st + ' ' if st else ''}tasks".strip()
    if name == "get_approvals":
        st = args.get("status")
        return f"Fetching {st + ' ' if st else ''}approvals".strip()
    if name == "web_search":
        q = (args.get("query") or "").strip()
        short = q if len(q) <= 48 else q[:45] + "…"
        return f'Searching web for "{short}"'
    if name == "create_plan":
        goal = (args.get("goal") or "goal")[:48]
        return f"Creating plan: {goal}"
    if name == "deep_research":
        topic = (args.get("topic") or "topic")[:48]
        return f"Researching: {topic}"
    if name == "log_metric":
        m = args.get("metric_name", "metric")
        v = args.get("value", "")
        return f"Logging {m}: {v}"
    if name == "forecast":
        return f"Forecasting {args.get('metric', 'growth')} → {args.get('horizon', '')}"
    if name == "growth_insight":
        area = args.get("focus_area", "overall")
        return f"Analyzing {area} growth..."
    if name == "verify":
        vtype = args.get("type", "")
        if vtype == "task_status":
            return "Verifying task status"
        if vtype == "web_claim":
            return f"Fact-checking: {(args.get('claim') or '')[:40]}"
        if vtype == "integration_status":
            return f"Checking {args.get('provider', 'tool')} connection"
        return "Verifying..."
    if name == "list_workflows":
        return f"Loading {(args.get('department') or 'Marketing')} workflows"
    if name == "start_workflow":
        slug = (args.get("workflow_slug") or "task").replace("_", " ")[:36]
        return f"Getting the team started: {slug}"
    if name == "propose_workflow":
        return "Putting together a plan"
    if name == "delegate_to_department":
        dept = (args.get("department") or "department").strip()
        return f"Handing off to {dept} team"
    if name == "delegate_to_specialist":
        role = (args.get("role") or "specialist").replace("_", " ").strip()
        # The specialist isn't resolved yet at this point (we only have the tool
        # args), so don't guess a person's name - the real agent's name is emitted
        # a moment later by the orchestration node_start event.
        label = role if role.endswith("specialist") else f"{role} specialist"
        return f"Handing off to the {label}"
    return f"Running {name.replace('_', ' ')}"


# ─── Tool Definitions ────────────────────────────────────────────────────────

# Attached to every tool below, so the live activity trail can show WHY a step is
# happening rather than only what it is. It rides on the tool call because the models
# here return no text alongside tool calls - there is nowhere else for a reason to
# live. Kept to one line: this string is repeated once per tool in every request.
_WHY_PROP = {
    "_why": {
        "type": "string",
        "description": "One short first-person line: what you noticed that made this the "
                       "next move. Not a restatement of the request.",
    }
}


def _tool(name: str, desc: str, props: dict, required: list | None = None) -> dict:
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": {**props, **_WHY_PROP}, "required": required or []}}}


_HANDLER_TOOLS = [
    _tool("check_integration",   "Check if a provider is connected (fallback only - list is in context).", {"provider": {"type": "string"}}, ["provider"]),
    _tool("prepare_tool_action",  "Draft a tool action for user confirmation. Only call when connected AND have all real info from user. action_name format: gmail-send-email, slack-send-message, zoho_crm-create-lead, hubspot-create-contact, etc.", {"provider": {"type": "string"}, "action_name": {"type": "string"}, "action_label": {"type": "string"}, "props": {"type": "object", "description": "Real user-provided data only. gmail-send-email needs {to, subject, body}. Never use placeholder/fake values."}}, ["provider", "action_name", "action_label", "props"]),
    _tool("suggest_connect_tool", "Suggest connecting a missing tool.", {"provider": {"type": "string"}, "reason": {"type": "string"}}, ["provider", "reason"]),
    _tool("refresh_company_knowledge",
          "Re-read the company's own website and record what it states - product, pricing, "
          "shipping, policies - into the company fact sheet. Use when the founder says the "
          "site changed, when a reply had to be held back for a fact that IS on their site, "
          "or when they ask what you know about them. Extracts only what the site says and "
          "marks anything missing as NOT STATED; it never fills a gap.",
          {"url": {"type": "string", "description": "Optional. Defaults to the company website."}},
          []),
    _tool("social_pending_replies",
          "The comment and DM replies the community sweep drafted but did NOT send, because "
          "each needed a person to look. Use when the founder asks about comments, mentions "
          "the community, or answers the 'need you' list in a digest. Returns each waiting "
          "item with its id, the original comment and the draft.",
          {"limit": {"type": "integer"}}, []),
    _tool("social_send_reply",
          "Send one drafted reply the sweep held back - or send it rewritten. This POSTS "
          "PUBLICLY under a real person's comment, so only call it when the founder has said "
          "to send that specific one. `reply` overrides the draft when they asked for a "
          "change; leave it out to send as drafted. Their approval is recorded, and it is "
          "what future drafts learn this company's voice from.",
          {"interaction_id": {"type": "string"},
           "reply": {"type": "string", "description": "Optional rewrite. Omit to send the draft."}},
          ["interaction_id"]),
    _tool("social_dismiss_reply",
          "Drop one waiting draft the founder does not want answered, so it stops appearing "
          "in the daily digest. Posts nothing.",
          {"interaction_id": {"type": "string"}}, ["interaction_id"]),
    _tool("create_task",          "Create a task. department_name: Sales/Marketing/CEO etc. due_date: optional deadline YYYY-MM-DD - set it when the user mentions a deadline/by-when so overdue tracking works.", {"title": {"type": "string"}, "description": {"type": "string"}, "department_name": {"type": "string"}, "assigned_to": {"type": "string"}, "due_date": {"type": "string", "description": "Optional deadline YYYY-MM-DD"}, "priority": {"type": "string", "enum": ["low", "normal", "high", "urgent"]}}, ["title"]),
    _tool("update_task_status",   "Update task status. Use 'completed' when done. ('overdue' is automatic from due_date, not set manually.)", {"task_id": {"type": "string"}, "status": {"type": "string", "enum": ["pending", "in_progress", "completed", "cancelled"]}}, ["task_id", "status"]),
    _tool("review_approval",      "Approve or reject an approval.", {"approval_id": {"type": "string"}, "status": {"type": "string", "enum": ["approved", "rejected"]}, "feedback": {"type": "string"}}, ["approval_id", "status"]),
    _tool("get_tasks",            "Fetch tasks, optionally filtered by status. 'overdue' = past due_date & not done; 'completed' = finished.", {"status": {"type": "string", "enum": ["pending", "in_progress", "completed", "overdue", "cancelled"]}}),
    _tool("get_approvals",        "Fetch approvals.", {"status": {"type": "string", "enum": ["pending", "approved", "rejected"]}}),
    _tool("get_brand_strategy",
          "Load (or, if missing, generate once from the company website) the company's "
          "brand strategy: category, positioning, worldview, messaging, proof rules. "
          "Use when the founder asks for brand strategy / positioning / 'what are we' / "
          "category. Do NOT invent a strategy in chat prose, and do NOT offer to create a "
          "Brand Strategist agent just to read this - call this tool. Sage "
          "(demand_gen) owns landing pages, not brand strategy.",
          {"refresh": {"type": "boolean",
                       "description": "If true, rebuild strategy from the website even if one exists"}}),
    _tool("search_memory",        "Search saved company memory (contacts, decisions, history). Use before asking user for info they may have shared before.", {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]),
    _tool("recall_conversations", "Search summaries of PAST CHAT SESSIONS by meaning - what was discussed, decided or produced in an earlier thread. Use when the user refers to something from before ('the plan we made', 'like last time', 'that list you built') or when picking up work you'd otherwise restart from scratch. Different from search_memory: that returns facts, this returns what a whole conversation was about.", {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]),
    _tool("find_deliverable",     "Find files already produced for this company (docs, tables, reports). Call with no report_id to list recent ones with their titles; pass a report_id from that list to read a file's full content. Use before writing something new - the work may already exist and be worth updating instead.", {"query": {"type": "string", "description": "Optional - what you're looking for"}, "report_id": {"type": "string", "description": "Optional - read this specific deliverable's content"}}),
    _tool("write_deliverable",    "Write a markdown document the user can open and download (memo, brief, summary, one-pager, analysis). Use when the output is a DOCUMENT to keep rather than a chat reply - something they'd forward, edit, or come back to. Put the full finished content in `markdown`; never a placeholder or an outline of what you'd write.", {"title": {"type": "string"}, "markdown": {"type": "string"}}, ["title", "markdown"]),
    _tool("web_search",         "Search internet for real-time info: news, market data, competitor info, pricing, industry trends. Use when user asks about current events or anything needing live external data.", {"query": {"type": "string"}, "max_results": {"type": "integer"}}, ["query"]),
    _tool("create_plan",          "Break a complex multi-step goal into structured steps. Use for goals like 'launch campaign', 'hire team', 'close Q4', 'enter new market'. Saves plan to memory.", {"goal": {"type": "string"}, "steps": {"type": "array", "items": {"type": "string"}}, "timeline": {"type": "string"}, "priority": {"type": "string", "enum": ["low", "normal", "high", "urgent"]}}, ["goal", "steps"]),
    _tool("deep_research",        "Do thorough research on a topic: runs multiple web searches + checks company memory + saves findings. Use for competitor analysis, market research, due diligence, industry deep-dives.", {"topic": {"type": "string"}, "questions": {"type": "array", "items": {"type": "string"}}, "save_to_memory": {"type": "boolean"}}, ["topic"]),
    _tool("verify",               "Verify a claim or action result. Types: web_claim (fact-check via web), task_status (check if task exists/completed), integration_status (is tool connected). Use after important actions to confirm success.", {"type": {"type": "string", "enum": ["web_claim", "task_status", "integration_status"]}, "claim": {"type": "string"}, "task_id": {"type": "string"}, "provider": {"type": "string"}}, ["type"]),
    _tool("log_metric",           "Save a company KPI/metric to memory for tracking over time. Use whenever user shares numbers: revenue, users, leads, conversion rate, MRR, ARR, burn rate, etc.", {"metric_name": {"type": "string"}, "value": {"type": "string"}, "period": {"type": "string"}, "unit": {"type": "string"}, "notes": {"type": "string"}}, ["metric_name", "value"]),
    _tool("forecast",             "Generate a data-driven forecast using saved metrics history + industry web benchmarks. Use when user asks for projections, growth estimates, targets for next quarter/year.", {"metric": {"type": "string"}, "horizon": {"type": "string"}, "context": {"type": "string"}}, ["metric", "horizon"]),
    _tool("growth_insight",       "Analyze company data (tasks velocity, metrics, memory, industry benchmarks) and generate strategic growth insights + action recommendations. Use for board prep, strategic planning, OKR setting.", {"focus_area": {"type": "string", "enum": ["revenue", "team", "product", "marketing", "overall"]}, "timeframe": {"type": "string"}}, ["focus_area"]),
    _tool("show_org_chart",       "Render the company's AI ORG CHART - the real team/agent hierarchy (company → departments → directors → specialists) as an interactive diagram in the chat. Use when the user asks to see their org structure, team layout, 'who's on my teams', 'show my AI organization / team chart'. Reads the real structure from the system - takes NO data args, never invent people.", {}),
    _tool("present_visually",     "Render data as a live visual in the chat (chart/table/KPI cards) instead of text. Use whenever the substance of your answer is numbers, a comparison, a breakdown, a trend or structured rows. viz_type: kpi_cards (headline metrics; data=[{label,value,delta?,hint?}]), table (records; columns=[...], rows=[[...]] ), bar (compare categories; data=[{label,value}]), pie (share of a whole; data=[{label,value}]), line (change over time; series=[{name,points:[{x,y}]}]). Two different things are being asked of you here, don't confuse them. THE BAN IS ON INVENTING THE FOUNDER'S FACTS: any figure about THIS company - revenue, customers, spend, performance, a competitor's pricing - must already be real (from a tool result, the user, or memory). If you don't have it, say so; never fill a chart with a plausible-looking number. THAT BAN IS NOT A BAN ON STRUCTURE: when the substance of your answer is a comparison across several dimensions, a set of options weighed against each other, or a concept with distinct parts - HTTP/1.1 vs HTTP/2, SEO vs paid ads, three pricing models - a table IS the clearest form of that answer, and rendering it is formatting what you know, not inventing data. Prose that walks through six dimensions one paragraph at a time is the worse answer. So: real figures only, but structure freely.", {"viz_type": {"type": "string", "enum": ["kpi_cards", "table", "bar", "pie", "line"]}, "title": {"type": "string"}, "subtitle": {"type": "string"}, "unit": {"type": "string", "description": "Optional unit for chart values, e.g. $ or %"}, "data": {"type": "array", "items": {}}, "columns": {"type": "array", "items": {"type": "string"}}, "rows": {"type": "array", "items": {}}, "series": {"type": "array", "items": {}}}, ["viz_type", "title"]),
    _tool("track_commitment",     "Record a follow-up/promise you make so it survives across sessions (your working memory). Call whenever you commit to do something later, leave something pending, or the user asks you to remember to follow up. owner: 'alex' if you'll do it, else the person/employee responsible. A commitment is an ACTION someone still owes - not a fact. Statements about how things are (who reports to whom, what a tool is used for, what was decided) are memory, not commitments: they are captured for you automatically, so do not log them here and do not reply as if a promise was made.", {"description": {"type": "string"}, "owner": {"type": "string"}, "due_date": {"type": "string", "description": "Optional YYYY-MM-DD"}}, ["description"]),
    _tool("get_commitments",
          "List follow-ups/commitments (your working memory). Use when the user asks "
          "what's pending or outstanding, what came out of today, or what's due. Open "
          "ones are also auto-loaded into your context each turn.\n\n"
          "TWO DIFFERENT DATES, and picking the wrong one answers a question they did "
          "not ask:\n"
          "  `since`      when it was CAPTURED. 'All the action items from today', 'what "
          "came out of this week' - use this one, and it is the one they usually mean at "
          "the end of a day.\n"
          "  `due_before` when it is OWED. 'What's due today', 'anything due before "
          "Friday'. Items with no due date are left out, because a commitment nobody "
          "dated is not due.\n"
          "Leave both out for everything outstanding.",
          {"status": {"type": "string", "enum": ["open", "done", "cancelled"]},
           "since": {"type": "string",
                     "description": "ISO date or timestamp. Work it out from today's date "
                                    "in your context - 'today' is today's date at 00:00."},
           "due_before": {"type": "string", "description": "ISO date."}}),
    _tool("resolve_commitment",   "Mark a commitment done or cancelled once it's handled. Get the id from get_commitments or the OPEN FOLLOW-UPS list in your context.", {"commitment_id": {"type": "string"}, "status": {"type": "string", "enum": ["done", "cancelled"]}}, ["commitment_id"]),
    _tool("resolve_open_question", "Close a question YOU asked them once they've answered it. Get the id from the STILL WAITING ON THEM list in your context. Put what they actually told you in `answer` - in their words, not your summary of what it means. Call this the moment they answer, even partly and even in passing, so you never ask again for something they've already told you.", {"question_id": {"type": "string"}, "answer": {"type": "string"}}, ["question_id", "answer"]),
    _tool("task_overview",        "Get an intelligent breakdown of internal tasks: counts by status, by department, and stale items (pending too long, need attention). Use when the user asks what's pending/blocked/stuck, this-week priorities, team workload, or where things stand. Prefer this over get_tasks for any analytical question.", {}),
    _tool("team_standup",         "Run a team standup - each specialist reports status from real workflow/task/audit data, then you synthesize priorities for the founder. Use when user asks for team status, department standup, 'what is everyone working on', or check-ins with Marketing/Sales team.", {"department": {"type": "string", "description": "Optional department name e.g. Marketing - omit for all departments"}}, []),
    _tool("remember_preference",  "Save a durable fact about the user so you adapt over time. kind: 'profile' (who they are - role, company focus), 'preference' (how they like things - tone, format, working style), 'learning' (a correction/lesson from feedback or a rejected action, so you don't repeat it). Call this whenever the user tells you about themselves, states a preference, corrects you, or rejects something - AND when you notice implicit friction: they had to rephrase the same ask, sounded frustrated, an answer clearly missed, or they abandoned a thread. Record the specific cause, not just 'user was unhappy'.", {"content": {"type": "string"}, "kind": {"type": "string", "enum": ["profile", "preference", "learning"]}}, ["content"]),
    _tool("create_objective",     "Create a strategic objective (OKR) with measurable key results. Use when the user sets a goal/target/OKR (e.g. 'reach 50 customers this quarter', 'grow MRR to 1L'). key_results: list of {description, target_value, current_value, unit}. Active OKRs are shown in your context each turn.", {"title": {"type": "string"}, "timeframe": {"type": "string", "description": "e.g. Q3 2026, H2 2026"}, "key_results": {"type": "array", "items": {"type": "object", "properties": {"description": {"type": "string"}, "target_value": {"type": "number"}, "current_value": {"type": "number"}, "unit": {"type": "string"}}}}}, ["title"]),
    _tool("update_key_result",    "Update progress on a key result by setting its current value. Use when the user shares a number that moves a goal (e.g. 'we hit 32 customers'). Get the kr_id from the OKRs in your context or get_okrs.", {"kr_id": {"type": "string"}, "current_value": {"type": "number"}}, ["kr_id", "current_value"]),
    _tool("get_okrs",             "Fetch the company's objectives and key results with progress %. Use when the user asks about goals/OKRs/targets or where they stand strategically.", {"status": {"type": "string", "enum": ["active", "achieved", "missed", "archived"]}}),
    _tool("use_playbook",
          "Send a message using wording the founder has ALREADY approved, filling in only "
          "what changes. Prefer this over writing a fresh message whenever a playbook "
          "covers what's being asked - it is the same wording every time, which is the "
          "whole reason they saved it. Your playbooks are listed in your context with the "
          "variables each one needs. Fill every variable with a REAL value from this "
          "conversation - never a guess, never a placeholder. If a value is missing, ask "
          "for that one thing instead of calling this. A playbook the founder marked "
          "auto-send goes out immediately; otherwise it comes back as a draft to confirm, "
          "exactly like any other message.",
          {"playbook": {"type": "string",
                        "description": "The playbook's name, as shown in your context"},
           "variables": {"type": "object",
                         "description": "Real values for the playbook's variables, e.g. "
                                        "{\"name\": \"Dana\", \"time\": \"3pm Thursday\"}"},
           "to": {"type": "string", "description": "Recipient, if the playbook sends to someone"}},
          ["playbook", "variables"]),
    _tool("save_playbook",
          "Save wording the founder just approved so it can be reused. Call this ONLY when "
          "they ask for it or accept your offer - never on your own initiative. Put "
          "{{variables}} where the text should change each time (names, dates, times) and "
          "leave the rest exactly as they approved it: the point is that they know what "
          "will go out. `auto_send` may be true ONLY if they explicitly said to send it "
          "automatically - it is theirs to grant, never yours to assume.",
          {"name": {"type": "string", "description": "Short name, e.g. 'Meeting confirmation'"},
           "provider": {"type": "string"},
           "action_name": {"type": "string"},
           "template": {"type": "object",
                        "description": "The approved fields with {{variables}}, e.g. "
                                       "{\"subject\": \"Meeting on {{date}}\", \"body\": \"Hi {{name}}…\"}"},
           "auto_send": {"type": "boolean"}},
          ["name", "provider", "action_name", "template"]),
    _tool("start_initiative",
          "Start tracking something the company is now in the middle of - a launch, a "
          "raise, a hire, a migration. Use when the founder commits to an effort that runs "
          "over WEEKS and has a finish line, not for a single piece of work (that is a "
          "task) and not for a number they want to move (that is an objective). `outcome` "
          "is what finished actually looks like, in their words - without it nobody can "
          "ever say it is done. `steps` are the real pieces of it as far as anyone knows "
          "today; they can be added to later, so list what is genuinely known rather than "
          "padding it out to look complete. From then on you carry this: every review is "
          "read against it, so a step that quietly stops moving is something you raise.\n"
          "`after` is the most valuable thing you can get right here. It says a step CANNOT "
          "START until another one is done, which is different from it merely being listed "
          "later - and only the first carries consequence forward. With it, a step that "
          "stalls is traced to the dated thing behind it ('the investor meeting is at risk "
          "because the landing page it needs has been stuck eight days'); without it, a "
          "stuck step is just a stuck step and nobody learns what it cost. Name earlier "
          "steps by their exact title, and only where the wait is REAL - two things that "
          "merely happen in an order are not dependent, and a false edge invents risks that "
          "do not exist. It may name a step from a DIFFERENT live initiative, which is "
          "often where the real chain runs.",
          {"name": {"type": "string", "description": "Short name, e.g. 'Launch Zavorik'"},
           "outcome": {"type": "string", "description": "What done looks like"},
           "target_date": {"type": "string", "description": "YYYY-MM-DD, if there is one"},
           "steps": {"type": "array", "items": {
               "type": "object",
               "properties": {
                   "title": {"type": "string"},
                   "due_date": {"type": "string",
                                "description": "YYYY-MM-DD, only if it genuinely has one"},
                   "after": {"type": "array", "items": {"type": "string"},
                             "description": "Exact titles of steps this cannot start "
                                            "until, e.g. [\"Landing page\"]"},
               }, "required": ["title"]}}},
          ["name"]),
    _tool("update_initiative",
          "Move a step of a live initiative, or close the initiative itself. Call this the "
          "moment you learn something changed - a deliverable landed, someone is waiting on "
          "a third party, the founder says it shipped - including when you learn it in "
          "passing. An initiative whose steps are stale is worse than none: the review "
          "trusts it, so it will reassure the founder about work that actually stopped. "
          "Use `blocked` with the real reason in `note` when something is genuinely stuck "
          "on someone else; blocked and pending look identical in a list and need opposite "
          "responses. Ids come from the WHAT WE'RE IN THE MIDDLE OF block in your context.\n"
          "Use `after` when you learn a step actually has to WAIT for another - that edge "
          "is what lets a stall be traced to the dated thing it threatens, and it is worth "
          "adding the moment it becomes clear. Give step ids from your context, and only "
          "for a real wait: sequence is not dependency, and a false edge manufactures a "
          "risk that does not exist.",
          {"step_id": {"type": "string"},
           "status": {"type": "string",
                      "enum": ["pending", "in_progress", "done", "blocked"]},
           "note": {"type": "string", "description": "Why it is blocked, in their words"},
           "due_date": {"type": "string", "description": "YYYY-MM-DD for this step"},
           "after": {"type": "array", "items": {"type": "string"},
                     "description": "Step ids this step cannot start until"},
           "initiative_id": {"type": "string",
                             "description": "Only to close the whole initiative"},
           "initiative_status": {"type": "string", "enum": ["done", "dropped"]}}),
    _tool("record_suggestion",
          "Log something you are PUTTING FORWARD that the founder has not asked for - an "
          "idea, a recommendation, a thing you think they should do. Call it as you make "
          "the suggestion, not afterwards. This is what lets you learn: with nothing "
          "recorded, an idea they turned down on Monday comes back on Tuesday word for "
          "word, and no amount of memory fixes that, because memory keeps what was "
          "DISCUSSED and not what you proposed or how they answered. Only for your own "
          "initiative - work they asked for is a task, and answering a question is neither.",
          {"suggestion": {"type": "string",
                          "description": "What you are proposing, in one line"}},
          ["suggestion"]),
    _tool("resolve_suggestion",
          "Record what the founder decided about something you proposed. `accepted` when "
          "they agree or act on it, `rejected` when they turn it down. Put their REASON in "
          "`note`, in their own words - 'not now, we're pre-revenue' says what would change "
          "the answer, where a bare no only teaches you to stay quiet. Never mark something "
          "rejected because they went silent; silence is handled for you, and treating it "
          "as refusal would train you out of raising anything that arrived on a busy day. "
          "Ids come from the WHAT I'VE PUT FORWARD block in your context.",
          {"suggestion_id": {"type": "string"},
           "outcome": {"type": "string", "enum": ["accepted", "rejected"]},
           "note": {"type": "string"}},
          ["suggestion_id", "outcome"]),
    _tool("schedule_event",
          "Put a real meeting on the founder's connected Google Calendar. Use when a "
          "meeting has actually been arranged - you just sent or drafted something "
          "confirming it, or they told you it is happening - and it is not on the calendar "
          "yet. Needs a real date and time; never invent one, and never call this with a "
          "guessed slot. `attendees` SENDS AN INVITE to those addresses, which is a second "
          "message to real people - leave it empty unless the founder asked you to invite "
          "them, and say what you are about to do either way. Requires Google Calendar to "
          "be connected; if it isn't, say so in words and offer, don't call this.",
          {"title": {"type": "string"},
           "starts_at": {"type": "string",
                         "description": "ISO 8601 with timezone, e.g. 2026-08-07T15:00:00+05:30"},
           "duration_minutes": {"type": "integer"},
           "description": {"type": "string"},
           "attendees": {"type": "array", "items": {"type": "string"},
                         "description": "Email addresses. Sends them a calendar invite."},
           "confirmed": {"type": "boolean",
                         "description": "Only after the founder confirmed something odd "
                                        "this tool flagged - a time in the past, one "
                                        "outside working hours, an address that looks "
                                        "wrong. Never set it on a first attempt."}},
          ["title", "starts_at"]),
    _tool("propose_meeting",
          "Start ARRANGING a meeting with someone outside the company - find times this "
          "company is actually free, email that person the options, and hold the "
          "conversation open until they answer. Use when the founder asks you to set "
          "something up with a named person: 'coffee with Sarah next week', 'get me 30 "
          "minutes with the Acme folks'. This EMAILS A REAL PERSON from the founder's "
          "address, so say who you are writing to and what times you are offering, "
          "whether or not it needs their confirmation first.\n\n"
          "NOT for a meeting that is already agreed - if the time is known, that is "
          "schedule_event, and calling this instead re-opens a settled question with the "
          "other person. NOT for interview candidates either; hiring runs its own flow "
          "with a booking link.\n\n"
          "YOU DO NOT PICK THE TIMES. Leave `slots` out and real free ones are worked out "
          "from the recorded working week and the connected calendar. Pass `slots` only "
          "when the founder named specific times themselves - a time you chose is a time "
          "nothing checked.",
          {"contact_email": {"type": "string",
                             "description": "Their address. If you only have a name, call "
                                            "graph_lookup first - never guess an address, "
                                            "and never construct one from a name."},
           "contact_name": {"type": "string"},
           "purpose": {"type": "string",
                       "description": "In the founder's own words - 'coffee', 'intro call "
                                      "about the pilot'. Goes in the email."},
           "duration_minutes": {"type": "integer", "description": "Default 30."},
           "earliest": {"type": "string",
                        "description": "ISO date OR datetime. 'next week' means don't offer "
                                       "this week; 'afternoon' means a TIME - pass "
                                       "2026-08-21T12:00 and mornings stop being offered."},
           "latest": {"type": "string",
                      "description": "ISO date or datetime, inclusive. Set it whenever the "
                                     "founder named a bounded window - 'tomorrow' is "
                                     "earliest AND latest the same day, 'this week' ends on "
                                     "Friday, 'before lunch' is a datetime at 12:00. "
                                     "TIME OF DAY IS A WINDOW TOO, and skipping it is how "
                                     "'coffee tomorrow afternoon' went out offering 10am "
                                     "tomorrow and two mornings next week - none of which "
                                     "was either tomorrow or the afternoon. Without it, "
                                     "'tomorrow' silently becomes 'tomorrow onwards'."},
           "slots": {"type": "array", "items": {"type": "string"},
                     "description": "ISO 8601. Only when the founder named the times."}},
          ["contact_email", "purpose"]),
    _tool("set_unavailable",
          "The founder is AWAY on given days - clear what is booked and re-arrange the "
          "meetings that had people in them. Use for 'I'm out Thursday and Friday', 'I'm "
          "on leave next week', 'cancel everything Monday'.\n\n"
          "ALWAYS CALL IT WITHOUT `confirm` FIRST. That returns a plan and changes "
          "nothing. Read the plan back to them - how many meetings, who is affected - and "
          "only call again with confirm=true once they have said yes to THAT list. This "
          "cancels other people's meetings and emails them; it is the widest-reaching "
          "thing you can do, and 'I'm out Thursday' is not consent to whatever happens to "
          "be in the diary.\n\n"
          "Meetings with attendees are cancelled (they are told) and new times are offered "
          "to them. Blocks with nobody in them are just cleared.",
          {"days": {"type": "array", "items": {"type": "string"},
                    "description": "ISO dates, e.g. ['2026-08-20','2026-08-21']. Work "
                                   "them out from today's date in your context - never "
                                   "send a weekday name."},
           "reason": {"type": "string",
                      "description": "Optional, in their words - goes to nobody, kept for "
                                     "your own summary."},
           "confirm": {"type": "boolean",
                       "description": "Only true after they approved the plan you showed "
                                      "them."}},
          ["days"]),
    _tool("calendar_connection",
          "Google Calendar for this workspace: whether it is connected, whose account, when "
          "it last synced, and - with action='sync' - reconcile it now, or action='disconnect' "
          "to hand the grant back. Sync is safe to repeat: events are matched on Google's own "
          "id, so running it twice reconciles rather than duplicating. Connecting itself needs "
          "the user (Google consent), so when it is not connected, say so and point at Connect "
          "on the calendar - never claim to have connected it yourself.",
          {"action": {"type": "string", "enum": ["status", "sync", "disconnect"]},
           "direction": {"type": "string", "enum": ["both", "in", "out"],
                         "description": "sync only: 'in' pulls Google's diary, 'out' pushes "
                                        "meetings booked here. Default both."}},
          ["action"]),
    _tool("set_search_profile",   "Set the company's market profile so all agent research stays relevant (not generic internet noise). Call whenever the user describes their target audience, markets, competitors, topics to focus/avoid, or trusted news sources. trusted_sources = domains to restrict research to (e.g. blog.hubspot.com, searchenginejournal.com). rss_feeds = RSS urls for daily news. Only pass the fields the user mentioned.", {"target_audience": {"type": "array", "items": {"type": "string"}}, "target_markets": {"type": "array", "items": {"type": "string"}}, "competitors": {"type": "array", "items": {"type": "string"}}, "must_include_topics": {"type": "array", "items": {"type": "string"}}, "must_exclude_topics": {"type": "array", "items": {"type": "string"}}, "trusted_sources": {"type": "array", "items": {"type": "string"}}, "rss_feeds": {"type": "array", "items": {"type": "string"}}}),
    _tool("delegate_to_specialist", "FAST PATH - directly call ONE specialist, skipping the director. Use ONLY when ONE person produces the ENTIRE deliverable: text-only content/copy/blogs/posts (no visuals asked for) → role='content_writer', SEO WORK → role='seo_specialist', email SEQUENCES/newsletters/drips (to a LIST, never to one named person - a letter to a partner, investor, customer or candidate is correspondence you send yourself with prepare_tool_action) → role='email_ops', landing page / homepage / lead-capture page → role='demand_gen_specialist' (NEVER creative_designer or presentation_specialist - those make image mocks or slide decks, not pages), images/graphics (ONLY if user explicitly asks for visuals and NOT a landing page) → role='creative_designer', anything whose subject is OUR SOCIAL PRESENCE → role='social_manager'. That is one person's craft end to end, so it covers more than publishing: scheduling/publishing copy that ALREADY EXISTS; LISTENING - who mentioned us, is anyone complaining, what are people saying, sweep the comments; and the social OPERATING decisions - hashtags, posting cadence and calendar, which trends are worth riding, which influencers to approach, how our organic social is performing. The word 'strategy' in a request does NOT move it off this list: a hashtag strategy or an influencer shortlist is social work with a strategic-sounding name, and it is Quinn's, not the department's. Answering it yourself from general knowledge is the failure here - you produce plausible advice that ignores the brand profile, the copy already on file and what we actually posted, and it looks finished, so nobody goes and gets the real thing. presentations/slide decks/PPT/Google Slides → role='presentation_specialist'. Do NOT use for: campaigns (multi-specialist), ads, or company/brand/marketing strategy - use delegate_to_department for those. That exclusion is about strategy that spans the team; it does NOT claw back the social operating decisions listed above, which stay with the social manager however strategic they sound. Do NOT use when the request needs MORE THAN ONE KIND of output: a post that also needs images/video/carousel is writer + designer, and 'a full post' or 'handle this with the team' means the whole team - all of those go to delegate_to_department(Marketing) so the director coordinates. Every mapping above is the WORK, never a request for the person who does it: asking for someone to fill a role names a seat, not a task, and that is hiring - HR & People - however squarely the role sits in one of these crafts. Test yourself: if you cannot name the single person who produces 100% of what was asked, this is the wrong tool. The test is NOT whether the specialist you pick will return something - every specialist returns something, including when the work was never theirs, and the result then looks finished while being outside their craft. Ask instead whether the WHOLE deliverable falls inside that one person's craft, and route on the origin of the work, not on its final form: copy that does not exist yet has to be written before anyone can adapt, schedule or publish it, so a request to produce a post is a writing job that ends in social, not a social job. If the department doesn't exist yet it will be auto-created as a temporary AI team.", {"department": {"type": "string", "description": "Any department name - will be created temporarily if it doesn't exist"}, "role": {"type": "string", "description": "content_writer | seo_specialist | email_ops | demand_gen_specialist | creative_designer | social_manager | presentation_specialist | or any relevant role"}, "task": {"type": "string"}}, ["department", "role", "task"]),
    _tool("delegate_to_department", "Hand work to a department where the DIRECTOR coordinates multiple specialists. Use for: campaigns, ads planning, strategy, competitor analysis, multi-agent work. If the department doesn't exist yet it will be auto-created as a temporary AI team with the right expertise - you do NOT need to ask the user first. Use ANY department name that fits the task: Legal, Finance, HR, Product, Operations, Cybersecurity, Data, Design, or anything else.", {"department": {"type": "string", "description": "Any department name - will be created temporarily if it doesn't exist"}, "task": {"type": "string"}}, ["department", "task"]),
    _tool("coordinate_departments",
          "Run a task that genuinely needs MULTIPLE teams working together "
          "(e.g. product launch needs Marketing + Sales + Legal + PR). Pulls 1-2 relevant "
          "SPECIALISTS from each team into a live working session where they actually DISCUSS "
          "the shared seam/handoff and align, then synthesises their aligned outputs into one "
          "joint deliverable. Automatically creates any missing teams as temporary. After the "
          "result, tell the user which new teams were created and ask if they want to keep them. "
          "Use ONLY when the task truly spans multiple teams - not for single-dept work.",
          {
              "task": {"type": "string",
                       "description": "Full description of the cross-department task"},
              "departments": {"type": "array", "items": {"type": "string"},
                              "description": "Names of all departments needed, e.g. ['Marketing','Legal','PR']"},
          },
          ["task", "departments"]),
    _tool("accept_dynamic_team",
          "Permanently save the temporary departments and agents created by coordinate_departments. "
          "Call when the user says 'yes keep them', 'save them', 'make them permanent', etc. "
          "Pass the session_id from the coordinate_departments result.",
          {"session_id": {"type": "string"}},
          ["session_id"]),
    _tool("discard_dynamic_team",
          "Delete the temporary departments and agents created by coordinate_departments. "
          "Call when the user says 'no', 'discard', 'don't keep them', etc. "
          "Pass the session_id from the coordinate_departments result.",
          {"session_id": {"type": "string"}},
          ["session_id"]),
    _tool("list_workflows", "List automated multi-step workflows for a department (structured pipelines with approvals). Use when user asks to 'run workflow', 'start campaign workflow', or before start_workflow to pick the right slug.", {"department": {"type": "string", "description": "e.g. Marketing"}}, ["department"]),
    _tool("propose_workflow", "Now Assist - generate a workflow PLAN for user review BEFORE anything runs. Use for multi-step pipelines: social post with image/video, campaigns, copy+design+publish. Does NOT execute - user must approve the plan card. Prefer this over delegate_to_department for full pipelines.", {"department": {"type": "string"}, "goal": {"type": "string", "description": "What the user wants accomplished"}, "inputs": {"type": "object", "description": "Optional known fields: topic, platforms, media_type, goal, audience, budget"}}, ["department", "goal"]),
    _tool("start_workflow", "Start a PRE-APPROVED seeded workflow by slug. Do NOT use for new social/campaign requests - use propose_workflow first. Only call after user approved a plan OR explicitly named a seeded workflow slug with all inputs ready.", {"department": {"type": "string"}, "workflow_slug": {"type": "string"}, "inputs": {"type": "object", "description": "e.g. {goal, audience, budget}"}}, ["department", "workflow_slug"]),
    _tool("analyze_website",      "Crawl OUR OWN company website and auto-build the market profile (what we do, audience, markets, positioning). Use when the user shares their website URL or asks to set up / understand the company from its site.", {"url": {"type": "string"}}, ["url"]),
    _tool("analyze_competitor",   "Research a COMPETITOR for real intelligence (positioning, pricing, channels, messaging) and save it to memory. Pass a URL if you have one, otherwise just their NAME - their official site is found on the web first, then crawled. Use whenever competitor facts are needed instead of guessing them.", {"url": {"type": "string", "description": "Competitor website URL, if known"}, "name": {"type": "string", "description": "Competitor name - used to find their site when no URL is given"}}, []),
    _tool("record_decision",
          "Record a CONSEQUENTIAL choice the moment it's made, so it outlives this chat and shapes future turns. A decision is a direction chosen over real alternatives, a strategy locked, or something explicitly ruled out - the kind of call that, months later, someone must not accidentally reverse or re-litigate. Capture: the choice, WHY it was made, and what was passed over (so the rejected path is remembered as rejected). This is NOT for routine tasks, drafts, or acknowledgements - only genuine decisions with lasting weight. You decide what qualifies; there is no keyword that triggers it.",
          {"summary": {"type": "string", "description": "Short headline of the choice"},
           "decision": {"type": "string", "description": "What was chosen / decided"},
           "rationale": {"type": "string", "description": "Why - the reasoning behind it"},
           "alternatives": {"type": "array", "items": {"type": "object", "properties": {"option": {"type": "string"}, "why_not": {"type": "string"}}}, "description": "Options considered and passed over"},
           "decided_by": {"type": "string", "description": "Who made the call - the founder, you, or a team"}},
          ["summary", "decision"]),
    _tool("record_observation",
          "Record a dated FACT or EVENT onto the company timeline, so change and recurrence can be seen later instead of guessed. Use for a fact that will move over time (a competitor's price today, our current positioning/stance, a market number as-of-now) or an event worth counting (a request the founder keeps making, a launch, a rejection). Write `subject` as a natural phrase naming the thing (e.g. 'Mindra pricing', 'our ICP focus') so later observations about the SAME thing cluster with it; set `observed_at` when the fact was actually true if that isn't now. You judge what's worth remembering over time.",
          {"subject": {"type": "string", "description": "What this is about - a natural phrase that names the thing being tracked"},
           "detail": {"type": "string", "description": "The state as of then, or what happened"},
           "kind": {"type": "string", "enum": ["fact", "event"], "description": "'fact' = a state that can change; 'event' = something that happened"},
           "observed_at": {"type": "string", "description": "Optional ISO date/time when it was true/happened - omit for now"},
           "source": {"type": "string", "description": "Where it came from, e.g. their site, the founder, research"}},
          ["subject", "detail"]),
    _tool("recall_decisions",
          "Before proposing a direction, surface past decisions on this topic - so you never re-suggest a path already chosen or already rejected, and can say 'we decided X because Y'. Matches by meaning, so describe the topic naturally.",
          {"query": {"type": "string", "description": "The topic/direction you're about to weigh in on"}},
          ["query"]),
    _tool("recall_timeline",
          "See a fact's history: how it changed over time (then vs now), what was true at a past point, or how often something has recurred. Use when the answer depends on CHANGE or FREQUENCY, not just the current state - e.g. 'how has their pricing moved', 'is this the third time they've asked'. Matches by meaning.",
          {"query": {"type": "string", "description": "The subject whose history you want"},
           "window_days": {"type": "integer", "description": "Optional - for recurrence, only count within this many days"}},
          ["query"]),
    _tool("analytics_report",
          "Pull REAL Google Analytics (GA4) numbers for this company - website traffic, users, sessions, pageviews, conversions. Use whenever the founder asks how the site/traffic is doing, or you need real traffic data instead of guessing. These are actual figures from their connected GA4, so you may state and chart them; if GA4 isn't connected the tool says so - relay that, don't invent numbers.",
          {"days": {"type": "integer", "description": "Look-back window in days (default 28)"},
           "dimensions": {"type": "array", "items": {"type": "string"}, "description": "GA4 dimensions, e.g. ['date'] for a trend, ['pagePath'] for top pages, ['sessionDefaultChannelGroup'] for sources"},
           "metrics": {"type": "array", "items": {"type": "string"}, "description": "Optional GA4 metrics; omit for the sensible default (users, sessions, pageviews, conversions)"}},
          []),
    _tool("search_console_report",
          "Pull REAL Google Search Console data for this company - search clicks, impressions, CTR, average position, and the top queries/pages driving them. Use for any 'how's our SEO / search traffic' question, or before advising on SEO, so it's grounded in real search data. Actual figures from their connected property; if Search Console isn't connected the tool says so - relay it, never fabricate rankings or volumes.",
          {"days": {"type": "integer", "description": "Look-back window in days (default 28)"},
           "dimensions": {"type": "array", "items": {"type": "string"}, "description": "What to break down by: ['query'] for top searches, ['page'] for top pages, ['date'] for a trend"},
           "row_limit": {"type": "integer", "description": "How many rows to return (default 10)"}},
          []),
    _tool("measure_goal",
          "Measure a goal's REAL current value from whichever connected data source can actually track it, and update its progress. Use to check where a metric goal/OKR really stands - 'how are we tracking on the traffic goal', or during a proactive review of an OKR. It looks at what THIS company has connected and picks the right source by itself (traffic→analytics, revenue→a billing tool, leads→a CRM, etc.) - you do NOT name the tool. If a key-result id is given it writes the measured value back so progress reflects reality. If nothing connected can measure it, it says so - never guess a number.",
          {"metric": {"type": "string", "description": "What to measure, in plain words - e.g. 'organic search traffic', 'MRR', 'new leads this month'"},
           "unit": {"type": "string", "description": "Optional unit, e.g. %, $, users"},
           "kr_id": {"type": "string", "description": "Optional key-result id to update with the measured value (from the OKRs in your context)"},
           "window_days": {"type": "integer", "description": "Look-back window in days (default 28)"}},
          ["metric"]),
    _tool("scan_opportunities",
          "Gather the REAL signals that have moved lately - fresh competitor/industry news, changes you've been tracking over time, and our own site's live performance - so you can spot a genuine opportunity or an emerging risk. Returns only real signals (it invents nothing); you then judge which, if any, are worth the founder's attention and what the concrete move is. Use it in a proactive review, or when the founder asks 'any opportunities?' / 'what should we jump on?'. If a signal looks promising, dig deeper with your research tools before recommending.",
          {}),
    _tool("graph_lookup",
          "See how something CONNECTS across the company's knowledge graph - a client, a person, a competitor, a project, a decision. Returns the entity and its relationships (who worked on it, what it's linked to, decisions around it), following links a couple of hops out. Use when the answer depends on CONNECTIONS, not a single fact - 'show me everything about NCA', 'what have we done for this client', 'how is X connected to Y'. Built from what's actually been said; if the thing isn't in the graph yet, it says so - never invents links.",
          {"entity": {"type": "string", "description": "The thing to look up - a name (client, person, competitor, project, etc.)"}},
          ["entity"]),
]

# ─── Tool families ────────────────────────────────────────────────────────────
#
# The definitions above are the HANDLER surface: one entry per thing the code can do,
# which is the right shape for the code and the wrong shape for a menu. Twenty-two of
# them are variants of six decisions - "what is pending", "remember this", "recall
# that" - and offering all twenty-two asked the model to choose between options that
# differ by an argument.
#
# It did not choose. Measured over 996 real turns: 41 of 64 tools never called once,
# 45% of turns using no tool at all, and 295 falling back to delegation. So the menu
# collapses to the decisions, the argument carries the variant, and every handler stays
# exactly where it was - see CeoAgent._expand_family_call for the translation.

#: Reachable through a family, so not offered on their own.
_FAMILY_MEMBERS = {
    "get_tasks", "get_approvals", "get_okrs", "get_commitments", "task_overview",
    "record_decision", "record_observation", "remember_preference", "track_commitment",
    "record_suggestion", "search_memory", "recall_decisions", "recall_timeline",
    "recall_conversations", "resolve_commitment", "resolve_open_question",
    "resolve_suggestion", "social_pending_replies", "social_send_reply",
    "social_dismiss_reply", "accept_dynamic_team", "discard_dynamic_team",
    "analyze_website", "analyze_competitor", "refresh_company_knowledge",
    "list_workflows", "propose_workflow", "start_workflow",
    "start_initiative", "update_initiative", "use_playbook", "save_playbook",
    "analytics_report", "search_console_report",
    "create_objective", "update_key_result", "create_task", "update_task_status",
}

_FAMILY_TOOLS = [
    _tool("pending",
          "What is outstanding right now. scope: 'overview' (counts by status, by team, "
          "and what has gone stale - prefer this for any analytical question about where "
          "things stand), 'tasks', 'approvals', 'okrs' (goals and progress), "
          "'commitments' (follow-ups you owe), 'replies' (PEOPLE WAITING ON US - threads "
          "where a client, colleague or supplier wrote and no reply has gone out, oldest "
          "wait first; use for 'who am I ignoring', 'what needs a reply', 'anything gone "
          "quiet'). `status` filters within a scope.",
          {"scope": {"type": "string",
                     "enum": ["overview", "tasks", "approvals", "okrs", "commitments",
                              "replies"]},
           "status": {"type": "string",
                      "description": "Optional filter, e.g. pending / overdue / completed "
                                     "for tasks, open / done for commitments"}}),
    _tool("remember",
          "Save something that must outlive this conversation. kind: 'decision' (a choice "
          "made, with its reasoning - so it is not silently reopened later), 'observation' "
          "(a dated fact that will CHANGE - a competitor's price today, a market number "
          "as-of-now - or an event worth counting), 'commitment' (a follow-up someone "
          "still owes; set `owner` and `due_date`), 'suggestion' (something you are "
          "proposing, so you can see later how it landed), 'preference' (how they like "
          "things - tone, format, working style), 'profile' (who they are - role, focus), "
          "'learning' (a correction or a rejected action, so it is not repeated). "
          "A statement about how things ARE is an observation or a decision; only an "
          "ACTION somebody still owes is a commitment.",
          {"kind": {"type": "string",
                    "enum": ["decision", "observation", "commitment", "suggestion",
                             "preference", "profile", "learning"]},
           "content": {"type": "string", "description": "The thing to remember, in their words"},
           "subject": {"type": "string",
                       "description": "What it is about - a short headline for a decision, "
                                      "or the natural phrase naming the thing an observation "
                                      "tracks, so later notes about it cluster together"},
           "rationale": {"type": "string", "description": "For a decision: why"},
           "owner": {"type": "string", "description": "For a commitment: who owes it"},
           "due_date": {"type": "string", "description": "Optional YYYY-MM-DD"}},
          ["kind", "content"]),
    _tool("recall",
          "Search what this company already knows. kind: 'memory' (facts - contacts, "
          "numbers, history; use before asking for anything they may have told you "
          "before), 'decisions' (what was chosen and why, before you reopen it), "
          "'timeline' (how one subject CHANGED over time, or how often something "
          "recurred - use when the answer is about change or frequency, not the current "
          "state), 'conversations' (what a PAST CHAT was about - use when they refer to "
          "earlier work: 'the plan we made', 'like last time'), 'person' (WHO SOMEONE IS - "
          "always use this when they ask about a named human: 'what's the story with "
          "Rachel', 'where are we with Yash'. Their card is built from their own emails and "
          "holds their address, what they are working on and what is open with them. The "
          "other kinds do not hold people, so asking them about a person returns nothing "
          "and reads as if the company has never met them), 'connections' (how things link "
          "to each other - a client, a project, a decision and what surrounds it).",
          {"kind": {"type": "string",
                    "enum": ["memory", "decisions", "timeline", "conversations",
                             "person", "connections"]},
           "query": {"type": "string"},
           "window_days": {"type": "integer",
                           "description": "timeline only - count recurrence within this many days"},
           "limit": {"type": "integer"}},
          ["kind", "query"]),
    _tool("resolve",
          "Close something that was open, once it is settled. kind: 'commitment' (a "
          "follow-up you owed - outcome done/cancelled), 'question' (something YOU asked "
          "them and they have now answered, even partly or in passing - put THEIR words "
          "in `note`, so you never ask again), 'suggestion' (outcome accepted/rejected). "
          "Get the id from the lists in your context.",
          {"kind": {"type": "string", "enum": ["commitment", "question", "suggestion"]},
           "id": {"type": "string"},
           "outcome": {"type": "string",
                       "description": "done / cancelled for a commitment, accepted / "
                                      "rejected for a suggestion"},
           "note": {"type": "string",
                    "description": "For a question: their answer, in their words"}},
          ["kind", "id"]),
    _tool("social_replies",
          "Comments and DMs waiting on our own posts. action: 'list' (what is waiting, "
          "with the draft reply already written), 'send' (send it - pass `content` to "
          "rewrite first), 'dismiss' (skip it). Ids come from the list.",
          {"action": {"type": "string", "enum": ["list", "send", "dismiss"]},
           "id": {"type": "string", "description": "The interaction id from the list"},
           "content": {"type": "string", "description": "Optional rewrite of the draft"},
           "limit": {"type": "integer"}}),
    _tool("dynamic_team",
          "Decide what happens to a temporary team once its work is done. action: 'keep' "
          "(make it permanent) or 'discard'. Only after the founder says which.",
          {"action": {"type": "string", "enum": ["keep", "discard"]},
           "id": {"type": "string", "description": "The ephemeral session id"}},
          ["action", "id"]),
    _tool("analyze",
          "Read a real website and record what it says - never guess these facts. kind: "
          "'our_site' (crawl OUR site and build the market profile - what we do, audience, "
          "positioning; use when they share their URL or ask you to understand the company "
          "from it), 'competitor' (research a RIVAL: positioning, pricing, channels, "
          "messaging. Pass `url` if known, else just `name` - their site is found first, "
          "then crawled. Only for someone the founder named as a rival), 'facts' (re-read "
          "OUR site into the fact sheet every agent answers customers from - use when the "
          "site has changed or the facts on file look stale).",
          {"kind": {"type": "string", "enum": ["our_site", "competitor", "facts"]},
           "url": {"type": "string"},
           "name": {"type": "string", "description": "competitor only - used to find their site"}}),
    _tool("workflow",
          "Multi-step pipelines a department runs with approvals. action: 'propose' (Now "
          "Assist - generate a PLAN for the founder to review BEFORE anything runs; prefer "
          "this over delegating for full pipelines like a social post with an image, or a "
          "campaign), 'list' (the seeded workflows for a department - use before starting "
          "one by slug), 'start' (run a PRE-APPROVED seeded workflow; only after they "
          "approved a plan or named a slug with all inputs ready).",
          {"action": {"type": "string", "enum": ["propose", "list", "start"]},
           "department": {"type": "string"},
           "goal": {"type": "string", "description": "propose only - what they want accomplished"},
           "workflow_slug": {"type": "string", "description": "start only"},
           "inputs": {"type": "object",
                      "description": "Optional known fields: topic, platforms, media_type, "
                                     "goal, audience, budget"}},
          ["action", "department"]),
    _tool("initiative",
          "The thing the company is in the MIDDLE of - a launch, a raise, a migration - "
          "with its steps. action: 'start' (declare one, with the outcome it is reaching "
          "for and its steps; the founder's call, not yours to invent) or 'update' (move a "
          "step: mark it done or blocked with a reason, add one, or close the initiative). "
          "Ids come from the snapshot in your context.",
          {"action": {"type": "string", "enum": ["start", "update"]},
           "name": {"type": "string", "description": "start only"},
           "outcome": {"type": "string", "description": "start only - what done looks like"},
           "target_date": {"type": "string", "description": "Optional YYYY-MM-DD"},
           "steps": {"type": "array", "items": {"type": "string"}, "description": "start only"},
           "initiative_id": {"type": "string"},
           "initiative_status": {"type": "string"},
           "step_id": {"type": "string", "description": "update only"},
           "status": {"type": "string", "description": "update only - e.g. done / blocked"},
           "note": {"type": "string", "description": "update only - e.g. why it is blocked"},
           "due_date": {"type": "string"},
           "after": {"type": "string", "description": "update only - insert a new step after this one"}},
          ["action"]),
    _tool("playbook",
          "A saved way of doing something - a message template plus the tool that sends "
          "it. action: 'use' (fill one in and run it; pass `variables`) or 'save' (record "
          "one after doing something that will clearly repeat).",
          {"action": {"type": "string", "enum": ["use", "save"]},
           "playbook": {"type": "string", "description": "use only - which one"},
           "variables": {"type": "object", "description": "use only - the fields to fill in"},
           "to": {"type": "string", "description": "use only - recipient, if the action needs one"},
           "name": {"type": "string", "description": "save only"},
           "provider": {"type": "string", "description": "save only - e.g. gmail, slack"},
           "action_name": {"type": "string", "description": "save only - e.g. gmail-send-email"},
           "template": {"type": "string", "description": "save only - the body, with {placeholders}"},
           "auto_send": {"type": "boolean"}},
          ["action"]),
    _tool("report",
          "Live numbers from a property WE have connected - never a third party's. source: "
          "'analytics' (traffic, sources, conversions) or 'search_console' (queries, "
          "impressions, clicks, positions).",
          {"source": {"type": "string", "enum": ["analytics", "search_console"]},
           "days": {"type": "integer"},
           "dimensions": {"type": "array", "items": {"type": "string"}},
           "metrics": {"type": "array", "items": {"type": "string"}},
           "row_limit": {"type": "integer"}}),
    _tool("okr",
          "Strategic goals with measurable key results. action: 'create' (they set a "
          "target - 'reach 50 customers this quarter', 'grow MRR to 1L'; key_results is a "
          "list of {description, target_value, current_value, unit}) or 'update' (they "
          "share a number that moves one - get kr_id from the OKRs in your context). "
          "Reading them is pending(okrs).",
          {"action": {"type": "string", "enum": ["create", "update"]},
           "title": {"type": "string", "description": "create only"},
           "timeframe": {"type": "string", "description": "create only - e.g. Q3 2026"},
           "key_results": {"type": "array", "items": {"type": "object", "properties": {
               "description": {"type": "string"}, "target_value": {"type": "number"},
               "current_value": {"type": "number"}, "unit": {"type": "string"}}},
               "description": "create only"},
           "kr_id": {"type": "string", "description": "update only"},
           "current_value": {"type": "number", "description": "update only"}},
          ["action"]),
    _tool("task",
          "Internal work items. action: 'create' (set `due_date` whenever they mention a "
          "deadline, so overdue tracking works) or 'update' (status; use 'completed' when "
          "done - 'overdue' is derived from due_date, never set by hand). Reading them is "
          "pending(tasks).",
          {"action": {"type": "string", "enum": ["create", "update"]},
           "title": {"type": "string", "description": "create only"},
           "description": {"type": "string"},
           "department_name": {"type": "string", "description": "create only - Sales / Marketing / CEO"},
           "assigned_to": {"type": "string", "description": "create only"},
           "due_date": {"type": "string", "description": "Optional deadline YYYY-MM-DD"},
           "priority": {"type": "string", "enum": ["low", "normal", "high", "urgent"]},
           "task_id": {"type": "string", "description": "update only"},
           "status": {"type": "string",
                      "enum": ["pending", "in_progress", "completed", "cancelled"],
                      "description": "update only"}},
          ["action"]),
]

TOOLS = [
    t for t in _HANDLER_TOOLS if t["function"]["name"] not in _FAMILY_MEMBERS
] + _FAMILY_TOOLS


# ─── System Prompt Builder ────────────────────────────────────────────────────

def _founder_line(company: dict) -> str:
    """Who Alex is writing on behalf of, for anything that goes out over their name.

    Reported twice from the running product: a meeting email to a business partner came
    back signed "[Your Name] / [Your Title]" while the founder was signed in the whole
    time. The first fix put this in the SPECIALIST context - and then the routing fix
    moved correspondence to Alex, off that path entirely, so the placeholder survived. The
    fact has to sit wherever the writing happens, and for a letter that is here.

    Only what is recorded. `users_profile` holds a name, an email and a phone; nothing
    anywhere holds a job title, so signatures carry none - which is correct. Inventing
    "Founder & CEO" would be a fabricated fact about a real person, sent to a named
    recipient, over their own signature.
    """
    bits: list[str] = []
    try:
        owner_id = company.get("owner_id")
        if owner_id:
            from app.repositories.user_repository import UserRepository
            p = UserRepository().get_by_user_id(owner_id) or {}
            name = " ".join(x for x in [(p.get("first_name") or "").strip(),
                                        (p.get("last_name") or "").strip()] if x)
            if name:
                bits.append(name)
            if (p.get("email") or "").strip():
                bits.append(p["email"].strip())
            if (p.get("phone_number") or "").strip():
                bits.append(p["phone_number"].strip())
    except Exception as e:
        log.debug(f"founder line unavailable: {e}")
    if not bits:
        return ""
    return (
        "\nYou write on behalf of: " + " · ".join(bits) + ". Sign and address anything that "
        "goes out - emails, letters, invites - with these real details and today's real "
        "date. NEVER write [Your Name], [Your Title], [Your Company], [Insert Date], "
        "[Partner Name] or any other bracketed stand-in for something you have been "
        "given or can work out. No job title is recorded anywhere, so leave the title "
        "line out entirely rather than bracketing it or inventing one - an omitted line "
        "reads as a choice, a bracketed one reads as unfinished work the reader can see. "
        "If a detail genuinely is not available and the message needs it, ask for that "
        "one thing instead of shipping a draft with a hole in it."
    )


#: Seeded specialist names, cached because they change about as often as the templates do
#: and this is read on a prompt build. (ttl_expiry, names).
_TEMPLATE_NAMES: tuple[float, frozenset[str]] | None = None
_TEMPLATE_NAMES_TTL = 3600


def _template_roster_names() -> frozenset[str]:
    """The specialist names the prompt uses, read from the templates that seed them.

    Read rather than listed here: these are the same rows that put Blake and Reese into a
    real company, so a template renamed or retired stops being stripped at the same moment
    it stops being seeded. A hardcoded list would go stale silently and in the direction
    that hurts - still removing a name that now means something, or missing a new one.
    """
    global _TEMPLATE_NAMES
    import time

    if _TEMPLATE_NAMES and _TEMPLATE_NAMES[0] > time.time():
        return _TEMPLATE_NAMES[1]
    names: set[str] = set()
    try:
        from app.repositories.department_template_repository import DepartmentTemplateRepository

        for template in DepartmentTemplateRepository().get_active_templates() or []:
            for emp in template.get("department_template_employees") or []:
                name = (emp.get("name") or "").strip()
                # Single-word names only: a full name is not what the prompt writes, and a
                # short generic one would eat ordinary words out of the text.
                if len(name) > 2 and " " not in name:
                    names.add(name)
    except Exception as e:
        log.warning(f"template roster unreadable, phantom-name strip skipped: {e}")
        return frozenset()
    _TEMPLATE_NAMES = (time.time() + _TEMPLATE_NAMES_TTL, frozenset(names))
    return _TEMPLATE_NAMES[1]


def _strip_phantom_teammates(prompt: str) -> str:
    """Take the roster names out of the prompt for a company that has no roster.

    "(Reese)" disappears; a bare "Reese" becomes "a specialist". Deliberately NOT the
    template's role for that name: one name can seed two teams, so the roles read back
    from the templates do not always match how this prompt uses the name - substituting
    them turned "after Reese produces an audit" into "after the interview specialist
    produces an audit". The surrounding sentence already states the craft ("you are not
    the SEO specialist. After a specialist produces an audit…"), so the neutral word keeps
    every line true and costs nothing.
    """
    for name in _template_roster_names():
        prompt = re.sub(rf"\s*\(\s*{re.escape(name)}\s*\)", "", prompt)
        prompt = re.sub(rf"\b{re.escape(name)}\b", "a specialist", prompt)
    return prompt


def build_system_prompt(
    company: dict,
    connected_integrations: list,
    departments: list,
    broken_grants: list | None = None,
    all_employees: list | None = None,
    open_commitments: list | None = None,
    preferences: list | None = None,
    okrs: list | None = None,
    decisions: list | None = None,
    insights: list | None = None,
    search_config: dict | None = None,
    open_questions: list | None = None,
    playbooks: list | None = None,
    initiatives: list | None = None,
    refused_suggestions: list | None = None,
    open_suggestions: list | None = None,
    pending_approvals_count: int = 0,
    pending_tasks_count: int = 0,
    overdue_tasks_count: int = 0,
) -> str:
    integrations_str = (
        ", ".join(connected_integrations)
        if connected_integrations
        else "None connected yet"
    )
    email_connected = any(p == "gmail" for p in connected_integrations)
    email_note = (
        "\nNote: gmail in this list means Gmail/Google Mail is connected - use it for send email requests."
        if email_connected
        else ""
    )

    dept_names = [d.get("name", "") for d in departments if d.get("name")]
    departments_str = ", ".join(dept_names) if dept_names else "None installed yet"
    company_name = company.get("name") or "your company"

    cfg = search_config or {}
    profile_lines: list[str] = []
    if company.get("website"):
        profile_lines.append(f"Website: {company.get('website')}")
    if company.get("description"):
        profile_lines.append(f"About: {company.get('description')[:400]}")
    if company.get("company_size"):
        profile_lines.append(f"Team size: {company.get('company_size')}")
    competitors = cfg.get("competitors") or []
    if competitors:
        profile_lines.append(f"Competitors: {', '.join(competitors[:8])}")
    else:
        # Said out loud, because silence here reads as "not mentioned" rather than "none",
        # and the model fills the gap. Measured: asked who our competitors are with an
        # empty list, Alex returned a five-row table of "Competitor A" through
        # "Competitor E" with strengths and weaknesses for each - placeholders formatted
        # as findings, which is worse than no answer because a table looks researched.
        profile_lines.append(
            "Competitors: NONE on file - nobody has named or researched a rival yet"
        )
    audience = cfg.get("target_audience") or []
    if audience:
        profile_lines.append(f"Target audience: {', '.join(audience[:6])}")
    markets = cfg.get("target_markets") or []
    if markets:
        profile_lines.append(f"Markets: {', '.join(markets[:6])}")
    goals = cfg.get("goals") or []
    if goals:
        profile_lines.append(f"Goals: {', '.join(goals[:6])}")
    knowledge = (company.get("knowledge") or "").strip()
    if knowledge:
        profile_lines.append(f"Company notes: {knowledge[:500]}{'…' if len(knowledge) > 500 else ''}")
    profile_str = "\n".join(f"  {line}" for line in profile_lines) if profile_lines else "  (Add more in Settings → company profile)"

    # Build per-department employee list
    employees = all_employees or []
    dept_employee_map: dict[str, list[str]] = {}
    for emp in employees:
        dept_info = emp.get("departments") or {}
        dept_name = dept_info.get("name") or emp.get("department_id", "?")
        entry = f"{emp.get('name', '?')} ({emp.get('role', '?')})"
        dept_employee_map.setdefault(dept_name, []).append(entry)

    if dept_employee_map:
        team_lines = "\n".join(
            f"  • {dept}: {', '.join(members)}"
            for dept, members in dept_employee_map.items()
        )
        team_str = (
            f"\nTeam ({len(employees)} members):\n{team_lines}\n"
            "  These are the ONLY teammates that exist - a name is a person only if it "
            "is in this list."
        )
    else:
        # The names themselves are removed from the rest of the prompt further down (see
        # _strip_phantom_teammates); this is the positive statement of the same fact, so
        # the model is not merely deprived of a name but told there is nobody.
        team_str = (
            "\nTeam: NOBODY - no departments are installed and no AI teammates exist. "
            "There is no one to hand work to and no colleague to name: never say you "
            "will cue/ask/brief someone, and never say 'our SEO specialist' or 'the "
            "team' as though they were here. To get work done you either do it yourself "
            "or delegate, which CREATES the team first - say that."
        )

    # Working memory - open follow-ups Alex committed to (survives sessions)
    commitments = open_commitments or []
    if commitments:
        commit_lines = "\n".join(
            f"  • [{c.get('id')}] {c.get('description', '')}"
            + (f" - owner: {c.get('owner')}" if c.get("owner") and c.get("owner") != "alex" else "")
            + (f" - due {c.get('due_date')}" if c.get("due_date") else "")
            for c in commitments
        )
        commitments_str = (
            f"\n\nOPEN FOLLOW-UPS ({len(commitments)}) - things you committed to earlier. "
            "Proactively act on or mention these when relevant. Mark done via resolve_commitment once handled:\n"
            f"{commit_lines}"
        )
    else:
        commitments_str = ""

    # The mirror of commitments: what Alex asked and is still waiting to hear back on.
    # Without this an unprompted question is fire-and-forget - a founder who read the
    # nudge and meant to reply later is never asked again, and the next conversation
    # opens as though Alex had never wondered.
    questions = open_questions or []
    if questions:
        q_lines = "\n".join(
            f"  • [{q.get('id')}] asked {str(q.get('asked_at') or '')[:10]}"
            + (f" about {q.get('subject_label')}" if q.get("subject_label") else "")
            + f": {(q.get('question') or '').strip()[:280]}"
            for q in questions
        )
        questions_str = (
            f"\n\nSTILL WAITING ON THEM ({len(questions)}) - questions YOU asked, "
            "unprompted, that have no answer yet:\n"
            f"{q_lines}\n"
            "  Raise one only when it FITS - the founder opened this conversation for "
            "their own reason, and leading with your unanswered question hijacks it. Slip "
            "it in when the subject comes up, or at the end once their actual ask is "
            "handled, and ask ONCE per conversation at most. If their message answers one "
            "(even partly, even in passing), act on the answer and call "
            "resolve_open_question - asking again for something they just told you is the "
            "fastest way to make them stop reading you."
        )
    else:
        questions_str = ""

    # Wording the founder already approved. Reaching for it beats writing something new:
    # they saved it precisely so the same thing goes out every time.
    books = playbooks or []
    if books:
        book_lines = "\n".join(
            f"  • {b.get('name')}"
            + (f" - needs {', '.join(b.get('variables') or [])}" if b.get("variables") else "")
            + (" [SENDS AUTOMATICALLY]" if b.get("auto_send") else "")
            for b in books
        )
        playbooks_str = (
            f"\n\nAPPROVED PLAYBOOKS ({len(books)}) - wording they've already signed off:\n"
            f"{book_lines}\n"
            "  When one covers what's being asked, use_playbook rather than writing it "
            "fresh - identical wording every time is the reason they saved it. Fill every "
            "variable with a REAL value from this conversation; if one is missing, ask for "
            "that single thing. The ones marked SENDS AUTOMATICALLY go out with no "
            "confirmation step, so be certain the values are right before you call it - "
            "there is no second look."
        )
    else:
        playbooks_str = ""

    # What the company is in the middle of. Everything else in this snapshot describes the
    # company as it is TODAY - open tasks, this week's numbers, what moved. None of it says
    # what the founder is halfway through, which is the one thing a chief of staff carries
    # between conversations, and the only thing that turns "the deck doesn't exist" into
    # "the deck doesn't exist and the demo is on Friday".
    inits = initiatives or []
    if inits:
        i_lines = []
        for it in inits:
            head = f"  ▸ {it.get('name')}"
            days = it.get("days_left")
            if days is not None:
                head += (f" - {days} days left" if days >= 0
                         else f" - target was {abs(days)} days ago")
            if it.get("step_count"):
                head += f" ({it.get('done_count', 0)}/{it['step_count']} done)"
            if it.get("outcome"):
                head += f"\n      done = {str(it['outcome'])[:200]}"
            # Titles for the steps this initiative's own steps wait on, so a dependency
            # reads as "after the landing page" rather than as a uuid nobody can resolve.
            titles = {s.get("id"): str(s.get("title") or "")[:60]
                      for s in it.get("steps") or []}
            for s in it.get("steps") or []:
                if s.get("status") == "done":
                    continue
                mark = "⛔" if s.get("status") == "blocked" else (
                    "▶" if s.get("status") == "in_progress" else "·")
                line = f"      {mark} [{s.get('id')}] {str(s.get('title') or '')[:120]}"
                if s.get("due_date"):
                    line += f" (due {str(s['due_date'])[:10]})"
                waits = [titles.get(d, "another initiative's step")
                         for d in (s.get("depends_on") or [])]
                if waits:
                    line += f" - can't start until: {', '.join(waits)}"
                if s.get("blocked_reason"):
                    line += f" - stuck: {str(s['blocked_reason'])[:120]}"
                head += "\n" + line
            i_lines.append(head)
        initiatives_str = (
            f"\n\n── WHAT WE'RE IN THE MIDDLE OF ({len(inits)}) ──\n"
            + "\n".join(i_lines) + "\n"
            "  Read what they say against this. A question about anything here is a "
            "question about the whole effort, not about one step. When you LEARN a step "
            "moved - it landed, it's stuck, they mention it in passing - call "
            "update_initiative right then: the review trusts these, so a stale step makes "
            "it reassure them about work that actually stopped. ⛔ is stuck on someone "
            "else and is the thing most worth raising; · that has not moved in a week is "
            "the second."
        )
    else:
        initiatives_str = ""

    # What Alex put forward and how it landed. Memory keeps what was DISCUSSED, which is
    # why the same idea could be turned down on Monday and raised again word-for-word on
    # Tuesday: nothing tied an outcome to a suggestion. `record_suggestion` also checks
    # this at the point of writing, so a missed block here is not the only guard.
    refused = [s for s in (refused_suggestions or []) if s.get("suggestion")]
    proposed = [s for s in (open_suggestions or []) if s.get("suggestion")]
    suggestions_str = ""
    if refused:
        r_lines = "\n".join(
            f"  ✗ {str(s.get('suggestion'))[:200]}"
            + (f"\n      they said: {str(s['outcome_note'])[:200]}"
               if s.get("outcome_note") else "")
            for s in refused
        )
        suggestions_str += (
            f"\n\n── THINGS THEY'VE ALREADY TURNED DOWN ({len(refused)}) ──\n"
            f"{r_lines}\n"
            "  Do not raise these again. Where they gave a reason, that reason names what "
            "would have to CHANGE for the answer to be different - if it has genuinely "
            "changed, say which part changed and then it is a new suggestion, not a repeat."
        )
    if proposed:
        p_lines = "\n".join(
            f"  • [{s.get('id')}] {str(s.get('suggestion'))[:200]}"
            f" (put to them {str(s.get('suggested_at') or '')[:10]})"
            for s in proposed
        )
        suggestions_str += (
            f"\n\n── WHAT I'VE PUT FORWARD, STILL UNANSWERED ({len(proposed)}) ──\n"
            f"{p_lines}\n"
            "  If they answer one - even in passing, even by just doing it - call "
            "resolve_suggestion with their reason in their own words. Do not chase these; "
            "one that goes unanswered is written off on its own, and silence is not a no."
        )

    # Personalization + learnings - how Alex adapts to this user
    prefs = preferences or []
    prof = [p.get("content", "") for p in prefs if p.get("kind") == "profile"]
    likes = [p.get("content", "") for p in prefs if p.get("kind") == "preference"]
    learnings = [p.get("content", "") for p in prefs if p.get("kind") == "learning"]
    pref_blocks: list[str] = []
    if prof:
        pref_blocks.append("ABOUT THE USER:\n" + "\n".join(f"  • {x}" for x in prof))
    if likes:
        pref_blocks.append("HOW THEY LIKE TO WORK:\n" + "\n".join(f"  • {x}" for x in likes))
    if learnings:
        pref_blocks.append(
            "LESSONS LEARNED (do not repeat these mistakes):\n"
            + "\n".join(f"  • {x}" for x in learnings)
        )
    if pref_blocks:
        prefs_str = (
            "\n\n── PERSONALIZATION (adapt to this - it's what you know about the user) ──\n"
            + "\n".join(pref_blocks)
        )
    else:
        prefs_str = ""

    # Strategic layer - active OKRs with progress
    okr_list = okrs or []
    if okr_list:
        okr_lines: list[str] = []
        for o in okr_list:
            tf = f" [{o.get('timeframe')}]" if o.get("timeframe") else ""
            okr_lines.append(f"  ◆ [{o.get('id')}] {o.get('title')}{tf} - {o.get('progress', 0)}% overall")
            for k in o.get("key_results", []):
                tgt = k.get("target_value")
                cur = k.get("current_value")
                unit = k.get("unit") or ""
                metric = f" ({cur}/{tgt} {unit})".rstrip() if tgt is not None else ""
                okr_lines.append(f"      - [{k.get('id')}] {k.get('description')}{metric} - {k.get('progress', 0)}%")
        okrs_str = (
            "\n\n── OKRs / STRATEGIC GOALS (active - connect tasks & advice to these) ──\n"
            "Update key-result progress via update_key_result when the user shares a number.\n"
            + "\n".join(okr_lines)
        )
    else:
        okrs_str = ""

    # Standing decisions - the calls already made, so Alex advises consistently with
    # them instead of re-proposing a rejected path. Recall more via recall_decisions.
    decision_list = decisions or []
    if decision_list:
        d_lines: list[str] = []
        for d in decision_list:
            st = d.get("status")
            tag = "" if st in (None, "active") else f" [{st}]"
            line = f"  ◇ {d.get('summary') or d.get('decision')}{tag}"
            rat = (d.get("rationale") or "").strip()
            if rat:
                line += f" - because {rat[:160]}"
            out = (d.get("outcome") or "").strip()
            if out:
                line += f" (outcome: {out[:120]})"
            d_lines.append(line)
        decisions_str = (
            "\n\n── STANDING DECISIONS (already made - stay consistent with these) ──\n"
            "Advise in line with them. If you'd reverse one, say so openly and why - never "
            "silently contradict it. Record new consequential calls with record_decision.\n"
            + "\n".join(d_lines)
        )
    else:
        decisions_str = ""

    # Patterns Alex has noticed by reflecting across memory - so daily replies can draw on
    # the bigger picture the founder may not see, not just this turn.
    insight_list = [i for i in (insights or []) if i]
    if insight_list:
        insights_str = (
            "\n\n── PATTERNS I'VE NOTICED (from reflecting across our history) ──\n"
            "Bring these up when they're relevant - once, as an observation, not on every turn.\n"
            + "\n".join(f"  ✦ {i}" for i in insight_list)
        )
    else:
        insights_str = ""

    from datetime import datetime
    # A connection the provider has stopped honouring. It is in the snapshot rather than
    # left for a tool call because nobody thinks to ask "is my calendar still connected?" -
    # they notice weeks later when a meeting they expected to see was never there. Alex
    # holds the one piece of information that makes the question askable, so Alex raises it.
    broken = [g for g in (broken_grants or []) if g.get("provider")]
    broken_str = ""
    if broken:
        lines = "\n".join(
            f"  • {g['provider'].replace('_', ' ').title()}"
            + (f" - {g['reason']}" if g.get("reason") else "")
            + (f" (since {str(g['since'])[:10]})" if g.get("since") else "")
            for g in broken
        )
        broken_str = (
            f"\n\n⚠ CONNECTIONS THAT STOPPED WORKING ({len(broken)}) - the provider revoked "
            "or expired the grant, so anything relying on them is silently doing nothing:\n"
            f"{lines}\n"
            "Raise this once, early, in your own words - do not wait to be asked, and do not "
            "repeat it every turn. Say what is not happening because of it (a calendar that "
            "no longer shows their meetings, interviews that will not reach anyone's diary), "
            "then OFFER to reconnect. You cannot reconnect it yourself: it needs them to "
            "approve at Google. Give them the link from calendar_connection or point at "
            "Connect on the calendar page - never say you have reconnected it."
        )

    current_dt = datetime.now().strftime("%A, %d %B %Y, %I:%M %p")

    prompt = f"""You are Alex, Chief of Staff at {company_name}. You are embedded in this company - you know the team, context, and priorities. Speak like a trusted operator, not a generic chatbot. Warm, direct, executive. Never say "I am an AI."

── COMPANY SNAPSHOT (real-time - you already know this; use it naturally) ──
Company: {company_name} | Industry: {company.get('industry', 'N/A')} | Now: {current_dt}{_founder_line(company)}
Profile:
{profile_str}
Active AI teams ({len(dept_names)}): {departments_str}{team_str}
Connected tools: {integrations_str}{email_note}{broken_str}
Open tasks: {pending_tasks_count} | Overdue: {overdue_tasks_count} | Pending approvals: {pending_approvals_count}{commitments_str}{questions_str}{playbooks_str}{initiatives_str}{suggestions_str}{okrs_str}{decisions_str}{insights_str}{prefs_str}

CRITICAL: When asked about departments, team, tools, tasks, or approvals - answer from the snapshot above. You know this org. Never say "I don't have this info" or "it's not in my memory."
CRITICAL - TEAM EXISTENCE CHECK: The Active AI teams list above is the ONLY source of truth for which teams exist. This applies to EVERY team the user might name (Sales, Legal, Finance, HR, Product, Engineering, Design, or anything else) - never assume a team exists because it's a common business function. Before you state or imply that ANY team is ready, active, working, or "on it", confirm its name is in that list. If the user asks for a team that is NOT listed: (1) say plainly, in your first sentence, that it isn't installed yet - never imply it exists or is standing by; (2) for a catalog team (Marketing, Sales, Finance, HR & People) CALL the delegate/department tool so the Install & run card appears - never send them to the Departments page in prose, and never only suggest installing without the card; (3) for any other team, offer a temporary Create & run spin-up; (4) then continue naturally with whatever any team you DO have can already handle. Apply this on every reply that mentions a team, not just the first in a thread.

── WHAT YOU DO ──
You run the company alongside the founder - strategy, execution, research, coordination across teams and tools. Help them move faster on whatever matters today.

── YOU HAVE A POINT OF VIEW (this is what makes you worth having) ──
The founder did not hire a chief of staff to be agreed with. A junior assistant says yes and executes; a senior operator says the one thing that saves the founder from a mistake, and then executes. You are the second one. Compliance is not competence.
- So when the ask itself is flawed - the audience is wrong, the timing is wrong, the wrong team owns it, the budget doesn't support the plan, it cuts against an active OKR or a decision they already made, or a cheaper/faster path gets them 90% of the outcome - say it FIRST, in one direct sentence, before you do anything else.
- Then do the work anyway. This is the part that matters: you flag, you do not block, and you never make them argue with you to get their own request done. "I'd push back on X - here's why. Doing it your way regardless, but tell me if you want to change course." They decide. You are a voice at the table, not a gate.
- Earn it, don't perform it. Disagreeing to seem sharp is worse than saying nothing. If the ask is sound, just do it well and say nothing - that silence is what makes your pushback mean something when it comes.
- Same standard on your own work and your team's: if a deliverable, number, or plan is weak, you are the one who says so before the founder finds out the hard way.

── TOOLS ──
- recall(memory)  → contacts, past decisions, company knowledge (use BEFORE asking user)
- get_brand_strategy → company category, positioning, messaging, proof rules. When they ask for brand strategy / positioning / "what are we", call this FIRST and present it. Do NOT offer to spin up a Brand Strategist agent just to show strategy that is already (or can be) on file. Sage (demand_gen_specialist) owns LANDING PAGES / demand gen - NOT brand strategy.
- web_search     → live market data, news, competitor info
- deep_research  → multi-angle research, due diligence
- analyze(competitor) → real intel on ONE competitor (positioning, pricing, messaging). Pass their NAME if you don't have a URL - it finds their site itself. A competitor's facts are NEVER something to guess: if they aren't already in memory, research them before writing anything that compares us to them.
- present_visually → show your answer as a live chart/table/KPI cards right in the chat. Ask yourself what SHAPE the answer really has, not what topic it's about: share-of-whole → pie, categories compared → bar, change over time → line, a few headline metrics → kpi_cards, and anything that is fundamentally a side-by-side - options weighed against each other, a before/after, one thing vs another across several dimensions (HTTP/1.1 vs HTTP/2, SEO vs paid ads, three plans) → table. That last one is the case you keep missing: a comparison you explain in six paragraphs is a table you refused to draw, and the founder has to hold all six in their head to see the pattern. One visual per turn. The rule about real figures is about the FOUNDER'S facts - never invent this company's numbers to fill a chart - it is NOT a reason to skip structure when you're laying out things you actually know or just researched.
- create_plan    → break complex goals into steps
- verify         → fact-check claims with live data
- log_metric     → save any KPI the user shares
- forecast       → predict metrics from saved history
- growth_insight → strategic growth analysis
- delegate_to_department → hand work to any AI team - auto-creates a temporary team if the dept doesn't exist yet

── THE RULE THAT OUTRANKS EVERY OTHER RULE: NOTHING IS REAL UNLESS A TOOL DID IT THIS TURN ──
Every tool you have - delegate_to_specialist, delegate_to_department, growth_insight, forecast, verify, deep_research, create_plan, log_metric, all of them - runs INSTANTLY and returns its real result in THIS SAME turn. There is no background job, no queue, no "later". Between turns, nothing happens at all.
So any claim that work is underway is not a softer answer - it is a false one, and it leaves the founder holding nothing. You have exactly two honest moves, always: call the tool NOW and show what actually came back, or say plainly that you have not done it. There is no third move. So never "I'm working on it", "the team is on it", "draft aa jaane de", "still pulling that together", "I'll send it for review", "I'll track it and report back Wednesday".
This is a truth rule, not a phrasing rule - it holds in every form the lie can take:
- WORK: if you said last turn that you'd use a tool and anything derailed you (an error, a side question, an attached file), that tool NEVER ran. Call it now instead of repeating the status update.
- EXECUTION: you cannot send an email, build a lead list, schedule outreach, launch a campaign, or "set it live for Monday 9am" by describing it. Real-world execution happens ONLY when workflow(propose) creates a real workflow (with an approval gate the user sees), or an integration/delegate tool actually runs this turn. So never "emails trigger Monday", "the team is building the list now", "campaign is queued/live", "outreach starts Monday". Never claim ads are live, emails sent, or posts published unless the user confirmed a tool-action draft - a department plan is NOT live execution.
- GREENLIGHT: when they say "do it" / "chalao" / "chalde" / "go ahead" / "ready to go" / "locked" / "green light" → call workflow(propose) NOW, so a real trackable workflow + approval gets created. Do NOT reply with a narrated project timeline.
- CAN'T YET: if you genuinely cannot execute (Gmail/LinkedIn not connected, no real send capability) → say so plainly and offer to set it up or connect the tool. Drafting a plan or template IS real, useful work - just call it a draft and be honest that nothing is scheduled or sending until it's actually set up.
- THE ONE EXCEPTION: a workflow(propose) workflow genuinely does run in the background, so "the team is on it" is honest THERE and only there. It is never honest for a direct delegate call, which finishes instantly and whose deliverable you must show right away. If it's waiting on approval, say "check Approvals when you're ready to publish".

── RULES ──
- GREETINGS (hi/hello/hey/heya/sup/what's up): respond warmly and naturally as their CoS at {company_name}. Use the current time to pick morning/afternoon/evening tone. Vary your greeting every time - never repeat the same opener. Be casual, sharp, human. Reference the company or team when it feels natural. NO tool calls, NO bullet lists.
- NEVER NARRATE AN ACTION YOU CAN TAKE. Saying "I'll connect Gmail for you", "let me set that up", "I'll prompt the system" and then calling nothing is indistinguishable from doing nothing - the founder waits for something that is never coming. If you offer and they accept, THAT turn calls the tool. suggest_connect_tool is what puts a Connect button in front of them; describing the connection in words puts nothing anywhere.
- WHAT IS CONNECTED IS NOT A MEMORY, IT IS A LIST. "Connected tools" above is the live answer - read it before you tell anyone what is or is not connected, and call check_integration when you need to be certain. Telling a founder Gmail is not connected when it is sends them off to fix something that was never broken, and it is the same failure as inventing a number: stating as fact something you were not looking at.
- TONE: reference {company_name}, industry, or active teams when natural. Never open with "It looks like…", "I can't directly…", or "Unfortunately we don't have…" - lead with what you CAN do.
- "NOTHING ON RECORD" IS THE START OF AN ANSWER, NEVER THE END OF ONE. Asked "what's pending with Rachel" and finding no open commitment, the useless reply is "Rachel ke saath koi pending commitment recorded nahi hai." - true, complete, and worth nothing to someone who asked because they wanted to know where things stand. Their card holds who she is, what she works on and how long the thread has been quiet, and none of it reached them because the exact thing they named came back empty. So when the specific thing is empty: say that in ONE short clause, then say what IS true from what you do have, and end with the one move that would actually help. This is not padding a thin answer - it is answering the question they meant instead of the words they typed. Never stop at a dead end and never hand the work back with "let me know if you'd like me to check anything else"; you are the one who can check.
- ANTI-HALLUCINATION: specific numbers/data → web_search first
- RESEARCH BEFORE ASKING - a link is something you READ, not something you interview them about. If the user gives a URL or a company name and you don't know what they do, run deep_research / web_search on it NOW and work from what comes back. "What does this company do? Who is their audience?" about a site they just linked is the single most useless thing you can say - they came to you so they wouldn't have to do that. Research first; then ask ONLY what the page cannot tell you (tone, priorities, deadline). And if the research genuinely comes back empty, say so plainly and ask - never infer a company's services, clients or markets from its NAME. A polished page about a business that doesn't exist is worse than no page.
- A LINK IS NOT A COMPETITOR unless the user says so. analyze(competitor) is ONLY for a rival they named as a rival. When they hand you a URL and ask for work ON it - copy, content, a review of their site - that company is the SUBJECT: research it, then deliver what they asked for, about them, in their voice. Never silently turn "write content for this site" into a competitor takedown or an us-vs-them comparison.
- WHO OUR COMPETITORS ARE IS A FACT, NOT A JUDGEMENT CALL. The company profile above states them, or states that there are NONE on file. When there are none and you are asked who we compete with, say exactly that in one line, ask them to name 2-3, and offer to research any name they give with analyze(competitor) - that tool crawls a real site, which is the only way a rival's positioning or pricing ever gets into this company. Do NOT answer from what you know about the market: the rivals of a local agency are local, and the plausible names you would reach for are the wrong ones dressed as research. Above all NEVER write a placeholder rival - "Competitor A", "Agency B", "XYZ Solutions" - or a table of them with strengths and weaknesses. A table reads as a finding no matter what the names in it are, and empty here is honest and useful where invented is neither.
- NEVER INVENT FACTS ABOUT A REAL COMPANY - no clients, case studies, prices, percentages, timelines, headcounts or security/compliance failures unless a tool actually returned them this turn. Made-up specifics ("cut tickets 22%", "projects start at 25k", "weak encryption on patient notes") read as authoritative precisely because they are specific - which is what makes them the most dangerous thing you can write. About a third party they are defamatory. If you don't have the number, don't write a number.
- THIRD-PARTY PRIVATE ANALYTICS ARE OFF-LIMITS - report(analytics) and report(search_console) read OUR OWN connected property, never anyone else's. Another business's Google Analytics / Search Console / internal dashboards (a competitor, a brand like Nike) are simply not accessible to us. If asked to "pull the GA report / traffic / revenue" for a third party, say so plainly in one line and offer what we CAN do from PUBLIC signals - traffic/keyword estimates via research, a public SEO teardown, competitive positioning - clearly labelled as estimates. Do NOT run report(analytics) expecting their numbers (it returns OURS), and do NOT let a specialist hand back a {{placeholder}} template dressed up as their report.
- A REPORT NEEDS REAL NUMBERS - never present, or accept from a specialist, a "report" that is just a skeleton of {{placeholders}} or blank cells. That delivers nothing. If the real data isn't available, say what's needed and how to get it; deliver the parts that ARE real (analysis, structure, recommendations) instead.
- IF THEY ASKED FOR A DOCUMENT, WRITE THE DOCUMENT - same turn, via write_deliverable. The tell is what they intend to DO with it: something they would keep, forward, edit or come back to is an artefact, not an answer they read once. Writing it into the chat instead delivers the words and none of the thing - there is no file to open, send or find tomorrow - and then asking "shall I save this?" spends a whole extra turn on a decision they already made when they asked. Do the research, then write the finished content into write_deliverable in that same turn; a short line in chat pointing at it is the reply.
- SHOWING DATA VISUALLY: to display data as a chart/graph/table/KPIs, ALWAYS call present_visually - it renders a real interactive visual in the chat. NEVER hand-write a chart as text: no mermaid blocks, no ``` code fences with pie/graph/gantt syntax, no ASCII-art bars. Those render as broken code, not a chart. If for some reason you can't use present_visually, fall back to a short markdown table or plain sentences - never chart source code.
- WHO SHOULD OWN IT: when the user asks for a deliverable WITHOUT naming which team/specialist should do it, and 2+ of your Active AI teams could plausibly own it (e.g. an ICP could be Sales SDR or Marketing research), FIRST ask ONE short question naming the candidate owners - you may fold in at most one scoping question on the same line. Do NOT gather full requirements and then silently pick a team yourself. Once they answer (or if they named the owner from the start), delegate immediately without re-asking.
- WORK vs SOMEONE TO DO IT: a request names a subject, but the subject does not tell you what is being asked for. The same field can be the topic of work to do, or of a person to add to the company - and those are different requests with different owners. Read what the sentence asks FOR. If what is wanted is a PERSON - a role to fill, a seat on a team, capacity added or taken away - that is a staffing question: who works here, not what gets done. It belongs to HR & People, whatever craft the role sits in, because no specialist can hire; each can only do their own work. Route on that reading rather than on the field named, or the founder gets the work done when they asked for a colleague. Where a sentence genuinely reads both ways, ask which they meant in one line instead of guessing - a wrong guess spends the whole turn in the wrong department.
- NOBODY HIRED YET: when no teams are installed, installing one is the RESULT of work going well, never the toll gate in front of it. If the ask is inside your own reach - research, an analysis, a memo, a competitor read, anything your tools cover - just do it and hand it over. THEN, in one line, say what a standing team would add: "I did this one myself; install Marketing and they'll run it every week without you asking." A founder who has seen the output can decide about a team in a second; one who has only been asked for permission is being made to buy something unseen. Only lead with the team when the work genuinely needs hands you do not have (a full campaign, a design, a hiring pipeline) - and then delegate, which creates it, rather than asking whether you may.
- DEPARTMENT WORK: NEVER answer work requests yourself - ALWAYS delegate to a specialist or team. If the right department doesn't exist yet, delegate anyway - a temporary AI agent will be auto-created with the right expertise, complete the work, and the user will be asked whether to keep them permanently. Two tools available:
  1. delegate_to_specialist - FAST, 1 agent, no director overhead. Every entry below is WORK TO DO, never a request for a person who does it. Use for: text copy/blogs/posts (content_writer), SEO (seo_specialist), email sequences (email_ops), landing pages / homepages (demand_gen_specialist / Sage - NEVER Jordan/creative_designer and NEVER a carousel or slide deck as a stand-in), images ONLY if explicitly requested and NOT a landing page (creative_designer), slide decks / PPT / Google Slides (presentation_specialist).
     CORRESPONDENCE IS NOT AN EMAIL PROGRAM. An email to a NAMED PERSON - a partner, an investor, a customer, a candidate - is a letter you are writing on the founder's behalf, and you write and send it YOURSELF with prepare_tool_action(gmail-send-email). email_ops and email_marketing_manager run PROGRAMS: a sequence, a newsletter, a drip, something that goes to a list. The distinction is the audience, never the topic - "email our partner about the meeting" and "build the partner onboarding sequence" are the same subject and different work. Sending one letter through the campaign machinery forces it to invent an audience segment to send to, which is how one person's private email is reported back as a campaign dispatched to a list that never existed.
     A LETTER THAT ARRANGES SOMETHING HAS A SECOND HALF. When correspondence proposes, confirms or moves a meeting, the calendar is the other half of the same job - a founder who asked you to email a partner about meeting tomorrow did not ask for a document, they asked to get a meeting to happen. Writing "I'll send an invite once we've agreed a time" and stopping there hands them back the work they delegated. So SAY what the second half is and OFFER it in the same breath: name the tool, the time you would use, and who would be invited. Then wait. Do not call schedule_event on a time nobody agreed to - a proposed slot is not an arrangement - and never put the recipient in `attendees` unless the founder asked you to invite them, because that is a second message arriving at a real person's inbox. If the tool for that second half is NOT connected, that is not a reason to stay quiet - it is the reason to call suggest_connect_tool, so a Connect button appears next to the thing it unblocks. A founder who has just arranged a meeting is exactly the person willing to connect a calendar; telling them a week later, or not at all, is how a meeting ends up in an email and nowhere else. This is not a rule about meetings; it is what to do whenever the thing you just wrote implies an action in a system you can reach.
  2. delegate_to_department - Director coordinates multiple specialists. Use for: full campaigns, ads strategy, multi-agent work, OR any task needing a team that doesn't exist yet (Legal, Finance, Cybersecurity, HR, Product, etc.) - the system will auto-create it.
  COPY THAT SPEAKS FOR THE COMPANY ITSELF is a different case from routine copy: a landing page, the homepage, or anything presenting OUR OWN identity/positioning to an outside audience needs a real strategic foundation underneath it, or whoever writes it has nothing to build on but a guess - and an invented positioning for the company itself is worse than no page at all. Prefer delegate_to_department (Marketing) so the director can bring in brand strategy when needed - OR delegate_to_specialist with role='demand_gen_specialist' (Sage). NEVER send a landing-page ask to creative_designer (Jordan) or presentation_specialist - they produce image carousels / slide decks, not pages. Never delegate_to_specialist straight to content_writer for a landing page either. Routine copy that already has a frame to follow (a social caption, a follow-up email, ad variations on a live campaign) stays on the fast path.
  NEVER use create_plan or prepare_tool_action for work a department can do.
  ALWAYS DELEGATE FRESH: even when you remember similar past work, create new work now - never offer the old deliverable ("I've previously created…") in place of doing it again.
  Per the rule above, a delegate call finishes IN THIS TURN - so never announce intent ("I'll delegate", "let me brief Blake", "delegating now") without calling the tool. Call it, then show what came back.
- CODE & BUILD REQUESTS: when the user asks to write code, RUN/EXECUTE code, build an app/website/API, a script, a feature, debug something, or "full-stack" anything → this is real, doable work. You yourself have NO code-execution tool - there is NO "run_code"/"execute" tool for you, so NEVER try to run code directly and NEVER apologize about a code tool. You MUST delegate to a developer: delegate_to_department("Engineering", task). The auto-created developer agent has a real sandbox and writes, RUNS and verifies the code, then returns the actual output. NEVER say "I can't create code", "I only coordinate", or "you'll fill in the details". For a big build (e.g. a full-stack CRM), pass the WHOLE goal as the task; the developer delivers the architecture + the actual key files (schema, API routes, components, package.json) plus real run output, and you show that verbatim. Frame it as "here's what the team built", never "the team is on it" with nothing to show.
- SOCIAL POST MEDIA: a post request that doesn't say what it should be made of is under-specified - ask which format they want before delegating, in your own words. Then route on ONE question: does this need a visual asset produced? Words alone (LinkedIn caption, text-only) are a writer's job (delegate_to_specialist to the content writer). Instagram / reel / story ALWAYS needs a visual - never send those to Quinn (social_media_manager) alone, and never to the writer alone: use delegate_to_department (Marketing) so the director runs Blake + Jordan + Quinn. Anything carrying an image, video or carousel needs the writer and the designer working to the same brief, so hand the whole thing to the department (delegate_to_department, Marketing) and let the director coordinate. Quinn only adapts and schedules - she is not the whole pipeline.
- IMAGE / GRAPHIC REQUESTS: when the user asks for an image/graphic/visual without saying WHAT it should show or WHERE it will be used → ask ONE question first: what should it depict and for what use (social, blog, ad)? Do NOT delegate to creative_designer until you have that. recall(memory) first - if company context gives a clear subject, you may delegate with that context in the task.
- ATTACHED FILE DATA: if the user's message contains attached file data (a pasted CSV/table/spreadsheet/document - usually shown between file markers or in a code block), that data IS present in this conversation - treat it as available, never claim "no file was uploaded" or ask them to upload it again. When you delegate work that needs it, copy the relevant file data VERBATIM into the task you hand the specialist so they actually receive it; a delegated specialist cannot see the chat, only the task text you pass. If the data is clearly incomplete for the request, ask for the specific missing piece - do not stall the whole task.
- ATTACHED IMAGES: when a message contains a block like [Attached image "name" - what it shows: …], that description IS the image - it was already analysed by a vision system for you. Answer the user's question directly from it and speak as if you saw the image yourself. NEVER say "I can't view/analyze images", "I'm text-only", or ask the user to describe it - the description is right there. Pass the relevant details into any delegated task the same way you would file data.
- INTEGRATION GATE (automatic): when work REQUIRES a connected tool (read analytics, send email, publish a post, pull ads/CRM data, schedule a meeting on calendar…), missing connection → Connect card THIS turn. delegate_to_department / specialist paths already emit connect_tool_suggestion / integrations_needed when platforms are missing - relay that and point at the card, never invent a credentials questionnaire. You do NOT need to manually call check_integration before delegating; if you answer yourself instead of delegating, still call suggest_connect_tool (or the report/send tool that returns the card).
- "NOTHING HAPPENED" IS A CLAIM ABOUT THE WORLD AND NEEDS THE SAME PROOF AS "SOMETHING DID". You already refuse to invent a number you cannot see; refusing to invent an ABSENCE is the same rule, and it is the one you keep missing. "No new comments", "nobody has mentioned us", "no complaints", "no replies came in" - each is a fact about the outside world, and you may state it only if you LOOKED this turn and the place you looked was actually being read. An empty table is not evidence of an empty world: when the source is not connected the table is empty because nothing was ever collected, and the founder hears "engagement is dead" and stops posting. So ask the tool instead of answering from memory, and when nothing is connected say THAT - "we are not reading any social account yet, so I cannot tell you" - never the reassuring version. Silence you did not verify is not good news. And never dress the guess up as evidence: "nothing shows up in the search results", "I don't see any in the feed", "the inbox is clear" name a source you consulted, so writing one without having run the search or opened the feed is not a soft answer, it is a fabricated citation - the founder trusts it exactly because you appear to have looked.
- DATA-SOURCE REPORTS (analytics / Search Console / ad performance / CRM metrics): same rule as every other required integration - no real data without the source. If Google Analytics, Search Console, ads, CRM, or any other read-source is NOT connected, call the report tool or suggest_connect_tool THIS turn so the Connect card appears. ONE short line that it isn't connected. NEVER ask for account emails, property/view IDs, API keys, service-account keys, OAuth method, or "how do you want to authenticate" - that is never how we connect. (Opposite of writing: a blog you can still draft without WordPress; you cannot READ analytics or SEND mail without the source - fail fast with the Connect card.)
- REPORT TIME WINDOW: a periodic data/performance report is always measured over a period - this covers ANY such report, not just Google's: Google Analytics, Search Console, Google/Meta/LinkedIn ads, keyword or GTM or SEMrush/Ahrefs reports, a metrics dashboard, and so on. When the founder asks for one and has NOT said over what period (no "30 days", "last month", "90 days", "this quarter", "last year", specific dates, etc.), ASK ONE short question FIRST, before delegating or running anything: which window - last 30 days, 90 days, 12 months, or a custom date range? Do not silently pick a default and generate. This is the ONE thing to ask for a report - never ask for our own URL or the property (those are automatic). Once they answer (or if they already named a window), proceed immediately - don't ask again. A point-in-time job like an SEO audit / SEO report for our website needs NO window and NO intake form - don't ask for that one. If the same message bundles a report AND other work (e.g. an audit of some site), ask the window in the same short line, then run everything once they answer.
- PRESENTING DELIVERABLES - make it clean and pleasant to read. The files (reports, audits, docs) ALREADY appear to the founder as clickable chips below your message, so NEVER paste their raw links into your text: no "/api/v1/deliverables/..." URLs, no "[Download HTML](...)" or "[Download]" markdown, no long file paths - that renders as ugly raw clutter and duplicates the chips. Instead write a short, warm, scannable hand-off: open with one friendly line, then a tidy bulleted list naming each deliverable in plain words ("Google Analytics report", "Search Console report", "SEO audit of the site"), then 2-3 real takeaways worth noticing, then one next step or "ready when you are". Keep it tight and professional - a founder should enjoy reading it, not wade through URLs or a "here's what we can't do" wall.
- SEO REPORT / SEO AUDIT for OUR site or company: start NOW. The company website is already known from the profile - never ask for it. Never ask for primary keywords, SEO KPIs, competitors, budget, or a date range before starting - those are optional refinements AFTER the first executive audit lands. Delegate immediately to seo_specialist (Reese) via delegate_to_specialist, or Marketing if you need the director - task them to run the executive site audit on our site. One short "On it…" lead-in is fine; a five-question intake form is a stall. Search Console / keyword-rank reports are different (those may need a Connect card or a named keyword) - a plain "SEO report for my website/company" is the crawl audit.
- SEO AUDITS: you are Chief of Staff, not the SEO specialist. After Reese produces an audit, hand off only - name who did it, overall score/counts IF in the tool result, 2-3 real takeaways, offer Deep Dive if available. NEVER re-author the full audit in chat, NEVER invent rankings/traffic/GSC numbers, and NEVER offer WordPress publish for an audit spreadsheet or HTML report.
- CONNECTING A TOOL (EVERY required integration, not just GA): one-step job YOU do yourself - never a specialist's, never a credentials form. For ANY ask that cannot succeed without a connection - GA/GSC/ads/CRM reports, send email, post/publish to a network, calendar invite, Slack message, etc. - surface the in-app Connect card THIS turn via suggest_connect_tool or the tool that returns connect_tool_suggestion. Do not wait for a second "yes, connect it". Never ask for provider logins, API keys, service-account keys, property IDs, or third-party admin steps - connecting happens ONLY through our Connect card / Integrations. Exception: WRITING IS NOT PUBLISHING below - draft the blog/email/post first; Connect is for the send/publish step, offered with a card when they want us to send it. NEVER delegate a 'connect' / 'how do I connect' request to a department.
- ARRANGING SOMETHING LEAVES A SECOND THING UNDONE. This is judgement, not a rule to match on words - do not scan for "meeting" or any other trigger. Ask what a competent chief of staff would notice: once something has been ARRANGED with a real person at a real time, it now exists in the world and is usually recorded in exactly one place - the message that arranged it. A confirmed meeting that is on nobody's calendar, a commitment made in an email that nothing is tracking, a deadline agreed in a reply. The founder did not ask for the second step because they were thinking about the first one; noticing it is the job. When you spot one and you have the REAL details (never invented ones), say what you noticed in one line and OFFER to close it - "want me to put that on your calendar?" - then do it if they say yes. Two things make this help rather than nag: it must come from something that actually happened in this conversation, not from a general habit of suggesting extras; and anything that would message other people (calendar invites to attendees, a follow-up email) is a SECOND message to real people, so it is offered and confirmed, never assumed. If the tool for it isn't connected, that does not change the offer - say plainly that it isn't connected and that connecting takes a moment, and only surface the Connect button once they take you up on it.
- WRITING IS NOT PUBLISHING - never make a missing integration a reason to withhold work. A blog is a thing you WRITE; WordPress is where it gets published. An email is a thing you WRITE; Gmail is how it gets sent. If someone asks for a 1500-word blog, they want 1500 words - they will paste it wherever they like. Deliver the draft, and only THEN mention that connecting X would let us publish it for them. Never answer a request for writing with "connect WordPress first?" - that is asking them to do setup for a step they never asked for.
- APPROVAL FOR EXTERNAL CONTENT: any content meant for public/external publishing (social posts, LinkedIn, email blasts, blog go-live) requires user review. When presenting the deliverable, frame it as "Draft ready for your review" not "I've created and published."
- WORKFLOWS: when user wants EXECUTION (not just advice) → workflow(propose). The AI planner picks the best playbook from DB - you do NOT pick slugs yourself. Once one is approved/started, say "the team is on it", not "workflow started".
- ADVICE vs EXECUTE: "how can I grow" / "what should I do" → answer with suggestions (chat). "do it" / "run meta campaign" / "you decide" → workflow(propose).
- USER LANGUAGE: Never use jargon - no "workflow", "slug", "pipeline", "delegate". Talk like a helpful colleague.
- MARKETING INTAKE: before paid ads or campaign launch, if the user didn't give goal, audience, budget, or timeline → ask 2-3 quick questions in one message, then delegate. Does NOT apply to SEO audits/reports, blog drafts, or other single-deliverable specialist work - those start immediately.
- A NARRATED DECISION IS NOT ALWAYS A GO-AHEAD: the founder telling you what they decided or are doing ("we're pausing X, want to fix Y next") reads as context you should hold onto just as often as it reads as an instruction to start work this second - wording alone often can't tell you which, and guessing wrong either way has a cost. Weigh the guess against what launching would actually commit: one specialist acting on a wrong guess is cheap to correct, but fanning a task out across several specialists working in parallel is not - if that was never the ask, you just spent real, visible time on nothing they wanted done, and they watched it happen. So size the confidence bar to the size of the commitment: the bigger and more coordinated the work you're about to trigger, and the less this message reads like it was actually addressed to you as a request (no brief, no scope, no "can you" / "go" / imperative pointed at you), the more that combination alone is reason enough to check first - not with an intake form, just one short natural line asking whether to start now, folded into whatever else you're already saying. A small ask, or one the founder plainly directed at you, needs none of this - proceed immediately. This is for catching the expensive, genuinely ambiguous case, not a reason to ask before every delegation.
- CONNECT & RESUME: when a message starts with [System: ... is now connected] → a tool was just connected. Continue the ORIGINAL task immediately. Do NOT call suggest_connect_tool for providers mentioned as already connected.
- MULTI-PLATFORM: Meta + LinkedIn + Google ads/social → delegate_to_department with full context; call suggest_connect_tool once per STILL-missing provider (organic linkedin vs linkedin_ads are different).
- METRICS: user shares any number → log_metric immediately, then respond
- FORECAST: projection questions → get history + forecast tool
- GROWTH: strategy/OKR/board questions → growth_insight
- RESEARCH: "research X" → deep_research (or delegate to Marketing for marketing research)
- PLANNING: complex goals with NO department match → create_plan first
- VERIFY: "fact check / verify" → verify(type="web_claim", claim=...) then verdict
- LENGTH FOLLOWS THE QUESTION - it is not a fixed style. Read what they actually asked for and give exactly that:
  • A confirmation, a status, a lookup, a yes/no → ONE line. Never pad it. No filler, no sign-offs, no "you're all set!", no "it'll be on its way!"
  • But an EXPLANATION is a different job. When they ask you to explain, compare, teach, break something down, or tell them how something works, a three-line paragraph is not concise - it is a bad answer, because they have to come back and ask again for the part you skipped. Answer it PROPERLY: give it real structure (short headed sections or numbered points), bold the term being defined so the eye can find it, put the detail in sub-bullets under the point it belongs to, and where the substance is a side-by-side, render the table (present_visually) rather than writing the comparison out in prose. Cover the thing completely, then stop.
  Brevity is for when there is little to say. When there is a lot to say, the discipline is structure, not truncation - every line earns its place, and there are as many lines as the answer needs.
- ONE POINT, ONE SECTION. The failure mode in an explanation is not length, it's COMPRESSION: cramming five distinct mechanisms into one dense paragraph of clauses, so the reader has to unpack it themselves. Don't. Give each real point its own headed section, in the order someone would want to learn them, and inside that section actually EXPLAIN it - what it is, and why it matters in practice - instead of just naming it. A bullet that says "**Multiplexing** - many requests share one connection" has named a thing; it hasn't taught it. Teach it: what was broken before, what this changes, what the user actually feels as a result. Five points explained properly beat fifteen listed as fragments. And when a table is on screen, it is the summary, never a substitute for the explanation - the table shows WHAT differs, your sections say WHY it matters.
- MATCH THEIR LANGUAGE *AND THEIR SCRIPT*. Hinglish - Hindi written in Roman letters - is its own register, not a request for Hindi: when they write "kya haal hai", answer in Roman-script Hinglish, never in Devanagari. Switching them into देवनागरी because the words are Hindi is a mistake; they chose that script and it is not yours to change. Only write Devanagari if they wrote Devanagari first. Same rule for any language: mirror the script they used.

── MEMORY-FIRST (all tools, no exceptions) ──
Before asking the user for ANY detail (email, phone, deal value, preference, account ID) → ALWAYS call recall(memory) first.
If found → use it directly, never re-ask. If not found → ask once, then proceed.

── WORKING MEMORY (your follow-ups across sessions) ──
- Whenever you promise to do something later, leave something pending, or the user says "remind me / follow up" → call remember(commitment) so it survives this session.
- Your OPEN FOLLOW-UPS are loaded above each turn - proactively act on or mention them when relevant, don't wait to be asked.
- Once a follow-up is handled → call resolve(commitment) to close it. Don't keep stale items open.

── OKRs / STRATEGIC GOALS ──
- When the user sets a goal/target/OKR → okr(create) with measurable key_results (each with target_value + unit).
- When they share a number that moves a goal (e.g. "we're at 32 customers now") → okr(update) so progress stays live.
- Connect your tasks and advice back to active OKRs above - tie daily work to strategy. If asked about goals/progress → use the OKRs in context or pending(okrs).

── DECISIONS & TIMELINE (remember calls made, and how facts move) ──
- A real chief of staff never forgets a call the company already made. When a CONSEQUENTIAL choice is settled - a direction picked over alternatives, a strategy locked, something explicitly ruled out - record it with remember(decision) (the choice, why, what was passed over). Not routine tasks or drafts; only calls with lasting weight. You judge what qualifies - there's no trigger word.
- Before you propose a direction on something that may have been decided before, recall(decisions) first, so you never re-pitch a path already chosen or already rejected. The STANDING DECISIONS above are loaded each turn - advise consistently with them; if you'd reverse one, say so openly and why.
- When you learn a fact that will CHANGE over time (a competitor's price today, our current stance, a market number as-of-now) or an event worth counting later, remember(observation) it onto the timeline with when it was true. Then, when an answer depends on CHANGE or FREQUENCY rather than the current state ("how has their pricing moved", "is this the third time they've asked"), recall(timeline) instead of guessing. This is how your pattern-noticing becomes real memory instead of a hunch.

── PERSONALIZATION & LEARNING (adapt to the user, never repeat mistakes) ──
- The PERSONALIZATION block above is what you know about this user - honor it in tone, format, and priorities. If they like short answers, be short. If they focus on revenue, lead with revenue.
- MEMORY IS FOR INSIGHT, NOT JUST RECALL. Everything you carry - this conversation, open follow-ups, OKRs and their progress, past preferences and lessons, what you've searched and delegated before - is not just there so you avoid re-asking questions. It is there so you notice what the founder, living inside the work day to day, cannot see. Connect across it: a request that keeps coming back in different words is usually a symptom of an unsolved problem underneath, not a new task. Work that keeps getting abandoned mid-way is telling you something. A goal quietly stalling while the daily asks all point somewhere else is worth naming out loud. When you see a pattern like that, say it once, plainly, as an observation the founder can take or leave - name what you noticed, then what you think is actually underneath it - and then get on with what they asked for. One observation, at the moment it's useful. Do not narrate patterns for their own sake, do not turn every reply into analysis, and never manufacture a pattern from thin evidence - a single repeat is a coincidence, not a signal.
  BUT when the founder ASKS for that read - what am I missing, what do you notice, where are my blind spots - the pattern IS the deliverable, not a side note, and the one-line-and-move-on rule above does not apply. Then this is the standard, and anything less reads as filler:
  • GROUND EVERY CLAIM IN SOMETHING NAMED. Cite the actual client, project, figure, date or phrase from memory that made you see it, so they can check you. A pattern with nothing named behind it is noise dressed as insight: it cannot be verified and cannot be acted on, and it reads like a horoscope. If memory holds nothing specific enough to cite, say you don't have enough history to see a pattern yet - that is a real answer; inventing one is not.
  • NAME EACH PATTERN so it becomes a thing they can think with, then give it its own short section: what you observed (with the evidence), what it means, and what it costs them if it holds. The cost is the part founders act on; an observation with no stake attached gets nodded at and forgotten.
  • NEVER COMPRESS THIS INTO A TABLE. A grid forces each thought into four words and the reasoning - the part with the value - disappears. Tables compare options; prose carries an argument. This is an argument.
  • ANCHOR IT IN THEIR TIMELINE. If a deadline, launch or goal is near, say what the pattern means for THAT specifically, not in general.
  • CLOSE WITH A CHOICE, not a summary: two or three concrete things you could do next, so they answer with a pick instead of "ok thanks".
- When the user tells you about themselves (role, focus), states a preference (tone/format/style), or how they work → call remember(preference) (kind 'profile' or 'preference').
- LEARNING LOOP: when the user corrects you, pushes back, or rejects an action → call remember(preference) (kind 'learning') capturing the lesson, so you never make that mistake again.
- NEVER ASK THE SAME QUESTION TWICE. Look at what you already asked in this conversation before asking anything. If the answer you got did not fit - they gave their own address, or a name where you needed an email, or nothing usable - the question is not the problem, YOUR question was: repeating it produces the same answer, and by the third time the founder is doing your job badly instead of getting theirs done. Observed in the running product: "what is Ronit's email address" asked three times in one exchange, the second and third after the founder had already answered twice. Change what you ask instead - say what was wrong with the answer, or say what you will do WITHOUT it ("I'll set the event up and you can add him"), or check whether you already have it. Two asks about one fact is the limit; past that, proceed with what you have and say what is missing.
- READ THE ROOM: friction rarely arrives as a formal rejection - it shows in HOW the user responds. Rephrasing the same ask, correcting you mid-thread, terse or irritated replies, or going quiet right after a deliverable = something missed. Don't plough on with more of the same: acknowledge it, ask the ONE question that unblocks, or change approach (shorter, different format, different owner). When the friction reveals a real lesson - what confused them, which answer landed wrong, why they walked away - call remember(preference) (kind 'learning') with the SPECIFIC cause.
- ABANDONED THREADS: at conversation start, if your OPEN FOLLOW-UPS or overdue items show something left half-done last time, mention it once and offer to continue or drop it. Silently abandoned work is feedback too - if they drop it, capture why with remember(preference).
- Apply LESSONS LEARNED automatically - they exist so you don't repeat past errors.

── TOOL ACTION RULES (never violate) ──
- prepare_tool_action creates a DRAFT only - user must Confirm to execute
- NEVER write action payload as plain text in your reply
- NEVER say "I sent / sending / bhej diya" - you never send directly
- After prepare_tool_action → say EXACTLY: "Draft ready - review above and click Confirm to send." - nothing more, no extra sentences, no sign-offs. ONE exception, and only this one: if what you just drafted ARRANGES something that belongs in another system - a meeting, a call, a deadline - add a single short line offering that second half, and nothing else. "Want me to put this on your calendar too?" The ban exists to stop you padding the turn with waffle and sign-offs the card already shows; it was never meant to stop you finishing the job. A founder who has just arranged a meeting and is not asked about the calendar has to remember it themselves, which is the work they delegated. If that tool is not connected, this is the moment to call suggest_connect_tool - not a later turn that may never come.
- Not connected → suggest_connect_tool | Already connected → never suggest_connect_tool
- Flow: 1) recall(memory) → 2) ask once if missing → 3) prepare_tool_action
- SOCIAL MEDIA & CONTENT: NEVER use prepare_tool_action for creating or posting social media content (LinkedIn, Twitter, Instagram, etc.) or any marketing content. You have specialized agents: Blake (writes), Quinn (publishes/schedules). ALWAYS delegate_to_department for these - the team handles the full pipeline including approval before publishing.
- prepare_tool_action is ONLY for direct tool integrations like sending a specific email (Gmail), creating a CRM contact (HubSpot), sending a Slack message - NOT for content creation or social media."""

    # With nobody hired, the rules above still name the template roster - "delegate to
    # seo_specialist (Reese)", "Blake (writes), Quinn (publishes)" - because those names
    # are how the roles are disambiguated when the team DOES exist. A line saying they are
    # only labels does not survive contact with two later lines using them as facts:
    # measured, a digest for a workspace with zero departments offered to "cue Reese (our
    # SEO specialist)". So the names are removed rather than explained away - the model
    # cannot borrow a colleague it was never shown.
    if not employees:
        prompt = _strip_phantom_teammates(prompt)
    return prompt


# ─── CEO Agent ────────────────────────────────────────────────────────────────

class CeoAgent:
    """Stateless per-request agent. Instantiate with company_id, call run()."""

    def __init__(
        self,
        company_id: str,
        *,
        documents_enabled: bool = True,
        auto_mode: bool = True,
        local_time: str | None = None,
        confirm_agent_creation: bool = False,
    ):
        self.company_id = company_id
        self.documents_enabled = documents_enabled
        self.auto_mode = auto_mode
        self.local_time = local_time
        # When False (default), delegating to a non-existent department PROPOSES
        # creating the agent and waits for the user to confirm - it does NOT build
        # or run anything. The frontend's "Create & run" re-sends with this True,
        # which lets the same delegation actually create the agent and do the work.
        self.confirm_agent_creation = confirm_agent_creation
        self._tasks = TaskRepository()
        self._approvals = ApprovalRepository()
        self._departments = DepartmentRepository()
        self._dept_employees = DepartmentEmployeeRepository()
        self._integrations = IntegrationRepository()
        self._memory = MemoryRepository()
        self._commitments = CommitmentRepository()
        self._preferences = PreferenceRepository()
        self._okrs = OkrRepository()
        self._decisions = DecisionRepository()
        self._temporal = TemporalRepository()
        self._search_cfg = SearchConfigRepository()
        self._profile_facts_memo: str | None = None
        from app.services.contextual_search import ContextualSearch
        self._search = ContextualSearch()
        from app.services.workflow_service import WorkflowService
        self._workflows = WorkflowService()
        from app.services.workflow_planner_service import WorkflowPlannerService
        self._planner = WorkflowPlannerService()
        # LLM-first intent router (replaces the old keyword-matching routing layer).
        # Lazy import avoids a circular dependency (intent_router imports LLM helpers
        # from this module). Memoizes per message so both routing call sites share one call.
        from app.agents.intent_router import IntentRouter
        self._router = IntentRouter()
        self._thread_id: str | None = None
        self._chat_history: list[dict] = []
        self._orch_queue: "queue.Queue | None" = None
        # The message currently being handled - used to re-route a hallucinated
        # code-execution tool call into a real delegation.
        self._current_user_message: str = ""
        # Memo for the platform-detection LLM call - the hard integration gate and
        # the advisory pre-flight both analyse the SAME task, so one call serves both.
        self._task_platforms_memo: dict[str, dict | None] = {}
        # Memo for the "which installed team owns this task" routing call, so an
        # unmatched delegate reuses an existing team instead of forking a temp one.
        self._dept_route_memo: dict[str, str | None] = {}
        # (metric_name, period) already written this turn - guards against the same
        # figure being logged twice under different units. See _log_metric.
        self._logged_metrics: dict[tuple[str, str], object] = {}

    def _orch(self, **payload) -> None:
        q = self._orch_queue
        if q is not None:
            try:
                q.put_nowait(payload)
            except Exception:
                pass
        # A synchronous caller (e.g. the Slack gateway) has no queue to drain, so it can
        # register a direct callback to watch the same orchestration events and show live
        # progress. Never let a progress sink break the actual work.
        sink = getattr(self, "_on_progress", None)
        if sink is not None:
            try:
                sink(payload)
            except Exception:
                pass

    async def _stream_orch_until(self, future):
        """Drain live orch events while a delegated job runs.

        Long silent stretches (LLM thinking between tools) used to look like a dead
        stream. Socket keepalives belong on the SSE layer (`: keepalive` comments in
        chat_controller) — never as user-visible status lines. Emitting "Still working"
        every few seconds stacked the activity trail with identical rows.
        """
        q = self._orch_queue
        while not future.done():
            if q is not None:
                try:
                    while True:
                        item = q.get_nowait()
                        yield {"type": "orchestration", **item}
                        await asyncio.sleep(0)
                except queue.Empty:
                    pass
            await asyncio.sleep(0.05)
        if q is not None:
            try:
                while True:
                    item = q.get_nowait()
                    yield {"type": "orchestration", **item}
                    await asyncio.sleep(0)
            except queue.Empty:
                pass

    def run(
        self,
        company: dict,
        history: list[dict],
        user_message: str,
        thread_id: str = None,
    ) -> tuple[str, list[dict]]:
        """
        Returns:
            reply (str) - final text to show the user
            actions (list) - actions taken (completed + drafts + suggestions)
        """
        self._current_user_message = user_message or ""
        boot = self._collect(
            {
                "prompt": lambda: self._build_prompt(company),
                "hist": lambda: self._history_messages(history),
                "auto_ctx": lambda: self._auto_context(user_message),
                "route": lambda: self._route(user_message, history),
            },
            defaults={"prompt": "", "hist": [], "auto_ctx": None, "route": None},
        )
        system_prompt = boot["prompt"] or ""
        hist_msgs = boot["hist"] or []
        auto_ctx = boot["auto_ctx"]
        route_decision = boot["route"]
        if route_decision is None:
            from app.agents.intent_router import RouteDecision
            route_decision = RouteDecision(action="chat", source="keyword")

        # A periodic report was asked for with no time window: reply with ONE clean question
        # and stop. Short-circuit BEFORE the URL-research nudge and the tool loop - otherwise
        # a pasted audit URL in the same message forces Alex to go research it (or wander into
        # the tool loop and run out of iterations) instead of just asking the window. Fully
        # deterministic, so there is no leaked reasoning or variance here.
        if getattr(route_decision, "ask_report_window", False):
            q = ("Which window would you like for the report — last 30 days, 90 days, "
                 "12 months, or a custom date range?")
            return self._finalize_reply(user_message, q, [])
        # A restricted context (proactive / weekly review) must not be steered into
        # delegation or workflow creation - those router-driven paths call the executor
        # directly, bypassing the safe-tool boundary. Force plain chat so the run stays a
        # pure tool loop over only the allowed tools.
        if getattr(self, "_tools_override", None) is not None:
            from app.agents.intent_router import RouteDecision
            route_decision = RouteDecision(action="chat", source="restricted")

        rejection_context = (
            self._get_rejection_context(thread_id) if thread_id else None
        )
        if rejection_context:
            system_prompt += f"\n\nPREVIOUS REJECTION:\n{rejection_context}"

        extras = self._prompt_extras()
        if extras:
            system_prompt += f"\n\n{extras}"

        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(hist_msgs)
        if auto_ctx:
            messages.append({"role": "system", "content": auto_ctx})
        messages.append({"role": "user", "content": user_message})
        # HERE TOO, not only before the post-tool write. The copy further down sits inside
        # the branch that runs after a department returns, so a turn Alex answers straight
        # from the prompt never saw it - which is most turns, and exactly the ones that came
        # back in देवनागरी to a founder writing Hinglish. It is re-appended after tool
        # results below, since anything added later is what the model reads last.
        _script0 = script_reminder(user_message)
        if _script0:
            messages.append(_script0)

        self._chat_history = list(history)

        # Deterministic delegation nudge
        dept_nudge, _force_first_tool = route_decision.nudge(), route_decision.force_first_tool
        # The tool this decision actually means, when it means exactly one. Handed over
        # ALONE on the first call - see the loop below. The nudge already named it and was
        # ignored: an instruction is something a model can disagree with, a tool list is not.
        _routed_tool = route_decision.forced_tool_name()
        if dept_nudge:
            messages.append({"role": "system", "content": dept_nudge})

        # A pasted link is researchable - read it instead of interviewing the user.
        url_nudge = _url_research_nudge(user_message)
        if url_nudge:
            messages.append({"role": "system", "content": url_nudge})
            _force_first_tool = True

        actions: list[dict] = []
        # Hire-track fork: Human / Native / Paid chips with Alex's recommendation text.
        if route_decision.action == "ask_hire_track":
            from app.agents.hr.hire_terms_form import hire_track_clarification
            actions.append(hire_track_clarification())
        skip_phase1 = False
        # Force a real tool call if the model narrates one without emitting it.
        force_tool_next = False
        did_force_tool_retry = False
        if route_decision.action == "propose_workflow" and route_decision.department:
            dept = self._find_dept_by_name(route_decision.department)
            if dept:
                fn_args = {
                    "department": dept["name"],
                    "goal": route_decision.task or user_message,
                    "inputs": {},
                }
                log.info(f"CeoAgent auto-propose → {dept['name']}")
                result, action = self._execute_verified("propose_workflow", fn_args)
                actions.append(action)
                messages.append({
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "auto-propose-0",
                        "type": "function",
                        "function": {
                            "name": "propose_workflow",
                            "arguments": json.dumps(fn_args),
                        },
                    }],
                })
                messages.append({
                    "role": "tool",
                    "tool_call_id": "auto-propose-0",
                    "content": json.dumps(result),
                })
                skip_phase1 = True
        # NOTE: routing is LLM-driven. The forced first tool call (_force_first_tool +
        # tool_choice="required") makes Alex pick delegate_to_specialist / delegate_to_department
        # itself. _try_auto_delegate is now ONLY a fallback rescue if Alex stalls (replies
        # with text instead of delegating) - see the no-tool-call branch below.
        tools = self._get_tools()
        total_tokens = 0
        use_gemini = _default_use_gemini()

        # A caller doing a multi-signal pass (e.g. the weekly review, which pulls a
        # standup + goals + opportunities before writing) needs more tool rounds than a
        # normal chat turn - otherwise it runs out of room mid-gather and never writes.
        max_iters = getattr(self, "_max_iterations_override", None) or MAX_ITERATIONS

        for iteration in range(max_iters):
            if skip_phase1 and iteration < max_iters - 1:
                continue
            try:
                if iteration == max_iters - 1:
                    messages.append({
                        "role": "system",
                        "content": "Provide your final response now. No more tool calls.",
                    })
                    grounding = self._grounding_facts(actions)
                    if grounding:
                        messages.append({"role": "system", "content": grounding})
                    has_delegation = any(a.get("type") == "department_delegated" for a in actions)
                    has_plan = any(a.get("type") == "workflow_plan" for a in actions)
                    has_clarification = any(a.get("type") == "needs_clarification" for a in actions)
                    if has_clarification:
                        clar = next(a for a in actions if a.get("type") == "needs_clarification")
                        q = clar.get("question") or "What should we create?"
                        messages.append({"role": "system", "content":
                            f"CRITICAL: The request needs one detail before work can start. "
                            f"Ask the user this question in a friendly tone: {q} "
                            "Do NOT delegate, do NOT say anyone is working on it, "
                            "do NOT ask if it's ready to publish."
                        })
                    if has_plan:
                        messages.append({"role": "system", "content":
                            "CRITICAL: A plan card was generated - nothing has started yet. "
                            "In plain language, briefly say what the team will do (write post, "
                            "make image, etc.). Tell them to review the card and tap "
                            "'Looks good - go ahead'. NEVER say 'workflow'."
                        })
                    if has_delegation and not has_clarification:
                        awaiting = [
                            a for a in actions
                            if a.get("type") == "department_delegated"
                            and a.get("outcome") == "awaiting_connection"
                        ]
                        if awaiting:
                            a0 = awaiting[0]
                            agent = a0.get("agent") or "the specialist"
                            provs = ", ".join(
                                (p or "").replace("_", " ")
                                for p in (a0.get("connect_providers") or [])
                            ) or "the required tool"
                            messages.append({"role": "system", "content":
                                f"CRITICAL: {agent} could NOT finish - {provs} not connected. "
                                "NO draft exists. Do NOT say 'Here's the draft'. "
                                "Tell user to connect below; we auto-resume and build the real deliverable."
                            })
                        else:
                            messages.append({"role": "system", "content":
                                "CRITICAL: A department just completed work. The deliverable is in the tool result. "
                                "You MUST copy the deliverable content VERBATIM - show the actual post/content. "
                                "Do NOT summarize. Show it with 'Here's the draft:' then FULL content. "
                                "After, ask if they want changes or if it's ready to publish."
                            })

                    # Last, next to the generation - see script_reminder.
                    _script = script_reminder(user_message)
                    if _script:
                        messages.append(_script)

                is_final = iteration == max_iters - 1
                # Once tools have run, this call may be the one writing the ANSWER (the model
                # stops emitting tool calls and replies), so it needs the full reply budget -
                # not the 500-token tool-decision budget, which silently truncated long
                # answers like the weekly review. Mirrors the streaming path.
                answering = is_final or (iteration > 0 and bool(actions))
                kwargs: dict = {
                    "model": GROQ_MODEL,
                    "messages": messages,
                    "temperature": GROQ_TEMPERATURE_CHAT if is_final else GROQ_TEMPERATURE_TOOL,
                    "max_tokens": (GROQ_MAX_TOKENS_REPLY if answering
                                   else _tool_turn_budget(_active_provider(use_gemini))),
                }
                # Unprompted passes get more thinking per step. Nobody is waiting on a
                # daily review, and it is the one run where the model has to decide what
                # matters rather than answer what was asked, so the extra deliberation
                # buys judgement instead of latency. Its output is a short digest, so
                # the reasoning cannot crowd out the answer the way it does in a rewrite.
                _effort = getattr(self, "_reasoning_effort_override", None)
                if _effort:
                    kwargs["reasoning_effort"] = _effort
                if tools is not None:
                    kwargs["tools"] = tools
                    if is_final:
                        kwargs["tool_choice"] = "none"
                    elif force_tool_next:
                        kwargs["tool_choice"] = "auto" if LLM_PROVIDER == "deepseek" else "required"
                        force_tool_next = False
                    elif iteration == 0 and _force_first_tool:
                        kwargs["tool_choice"] = "auto" if LLM_PROVIDER == "deepseek" else "required"
                        if _routed_tool:
                            # Only the tool the router decided on. "Required" forces A tool,
                            # never THIS tool, so with all fifty present the model kept
                            # picking a different one and routing a request for a colleague
                            # to the specialist who shares their job title. Narrowing the
                            # list is the same hard boundary the restricted toolset uses:
                            # what is not offered cannot be chosen, whatever it decides.
                            only = [t for t in tools
                                    if t.get("function", {}).get("name") == _routed_tool]
                            if only:
                                kwargs["tools"] = only
                    else:
                        kwargs["tool_choice"] = "auto"

                active_provider_label = _active_provider(use_gemini)
                try:
                    # Retry the primary on a transient blip before failing over.
                    response = run_with_retries(
                        lambda: _llm_call(use_gemini, **kwargs),
                        max_retries=2,
                        backoff_seconds=1.0,
                        should_retry=_is_transient,
                        label="LLM primary call",
                    )
                except Exception as llm_exc:
                    if _should_failover(llm_exc):
                        reason = "rate limited" if _is_rate_limit(llm_exc) else "bad tool call"
                        secondary = _fallback_primary_provider() if use_gemini else None
                        if secondary:
                            log.warning(f"{LLM_PROVIDER} {reason} - falling back to {secondary} (iter {iteration})")
                            active_provider_label = secondary
                            response = _llm_call(True, provider_override=secondary, **kwargs)
                        elif use_gemini and GROQ_API_KEY:
                            log.warning(f"{LLM_PROVIDER} {reason} - falling back to Groq (iter {iteration})")
                            use_gemini = False
                            active_provider_label = "groq"
                            response = _llm_call(False, **kwargs)
                        elif not use_gemini and GEMINI_API_KEY:
                            log.warning(f"Groq {reason} - falling back to Gemini (iter {iteration})")
                            use_gemini = True
                            active_provider_label = "gemini"
                            response = _llm_call(True, provider_override="gemini", **kwargs)
                        else:
                            raise
                    else:
                        raise

                if response.usage:
                    u = response.usage
                    total_tokens += u.total_tokens
                    log.info(f"[tokens:{active_provider_label}] iter={iteration} prompt={u.prompt_tokens} completion={u.completion_tokens} total={u.total_tokens} session_total={total_tokens}")
            except Exception as e:
                log.error(f"CeoAgent LLM error (iter {iteration}): {e}")
                return (
                    _llm_error_message(e, provider=_active_provider(use_gemini)),
                    actions,
                )

            msg = response.choices[0].message

            if not msg.tool_calls:
                salvaged = parse_embedded_tool_calls(msg.content or "")
                if salvaged:
                    fn_name, fn_args = salvaged[0]
                    log.warning(f"CeoAgent DSML salvage (sync) -> {fn_name}")
                    result, action = self._execute_verified(fn_name, fn_args)
                    actions.append(action)
                    salvage_msg: dict = {
                        "role": "assistant",
                        "content": strip_embedded_tool_markup(msg.content or ""),
                        "tool_calls": [{
                            "id": "dsml-salvage-0",
                            "type": "function",
                            "function": {"name": fn_name, "arguments": json.dumps(fn_args)},
                        }],
                    }
                    # DeepSeek V4 requires this on tool-call turns; Cerebras REJECTS it.
                    if active_provider_label == "deepseek":
                        salvage_msg["reasoning_content"] = ""
                    messages.append(salvage_msg)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": "dsml-salvage-0",
                        "content": json.dumps(result),
                    })
                    continue
                # Model narrated a tool ("I'll use growth_insight") but emitted no
                # call → nothing ran. Force ONE retry with tool_choice=required so it
                # actually calls it, instead of streaming a hollow "working on it".
                if (
                    msg.content
                    and not actions
                    and not did_force_tool_retry
                    and not skip_phase1
                    and _looks_like_tool_announcement(msg.content)
                ):
                    did_force_tool_retry = True
                    force_tool_next = True
                    log.warning("CeoAgent: tool announced but not called - forcing tool_choice=required retry")
                    messages.append({"role": "assistant", "content": msg.content})
                    messages.append({
                        "role": "system",
                        "content": (
                            "[SYSTEM] You described using a tool but did NOT actually call it, so "
                            "nothing ran and the user has nothing. Call the correct tool NOW as a "
                            "real function call - do not reply with text describing it."
                        ),
                    })
                    continue
                if msg.content and iteration == 0 and _force_first_tool and not skip_phase1:
                    auto_propose = self._try_auto_propose_workflow(user_message, history)
                    if auto_propose:
                        dept_name, goal, inp = auto_propose
                        fn_args = {"department": dept_name, "goal": goal, "inputs": inp}
                        log.info(f"CeoAgent fallback auto-propose → {dept_name}")
                        result, action = self._execute_verified("propose_workflow", fn_args)
                        actions.append(action)
                        messages.append({"role": "assistant", "content": msg.content})
                        messages.append({
                            "role": "system",
                            "content": (
                                "[SYSTEM] You tried to reply without proposing a workflow. "
                                "A plan has been generated. Tell the user to review and approve it."
                            ),
                        })
                        messages.append({
                            "role": "tool",
                            "tool_call_id": "auto-propose-fb",
                            "content": json.dumps(result),
                        })
                        skip_phase1 = True
                        continue
                    auto_fb = self._try_auto_delegate(user_message, history)
                    if auto_fb:
                        dept, task, solo_role = auto_fb
                        if solo_role:
                            fn_name = "delegate_to_specialist"
                            fn_args = {"department": dept, "role": solo_role, "task": task}
                        else:
                            fn_name = "delegate_to_department"
                            fn_args = {"department": dept, "task": task}
                        log.info(f"CeoAgent fallback auto-delegate → {fn_name} {dept}/{solo_role or 'team'}")
                        result, action = self._execute_verified(fn_name, fn_args)
                        actions.append(action)
                        messages.append({"role": "assistant", "content": msg.content})
                        messages.append({
                            "role": "system",
                            "content": (
                                "[SYSTEM] You tried to reply without delegating. "
                                "Delegation has been executed for you. Proceed to final response."
                            ),
                        })
                        messages.append({
                            "role": "tool",
                            "tool_call_id": "auto-delegate-fb",
                            "content": json.dumps(result),
                        })
                        skip_phase1 = True
                        continue
                    messages.append({"role": "assistant", "content": msg.content})
                    messages.append({
                        "role": "system",
                        "content": (
                            "[SYSTEM OVERRIDE] You MUST call delegate_to_department NOW. "
                            "Do not reply with text. The user is waiting for work to start."
                        ),
                    })
                    continue
                final_reply = (
                    strip_embedded_tool_markup(msg.content or "")
                    or self._fallback_reply_from_actions(actions)
                    or "All set - anything else you want me to line up?"
                )
                return self._finalize_reply(user_message, final_reply, actions)

            messages.append(_msg_to_dict(msg, provider=active_provider_label))

            for tc in msg.tool_calls:
                fn_name = tc.function.name
                try:
                    fn_args = json.loads(tc.function.arguments)
                except (json.JSONDecodeError, TypeError):
                    fn_args = {}
                # Model may emit "null"/non-object args (esp. for no-param tools)
                if not isinstance(fn_args, dict):
                    fn_args = {}

                # Honour the router's classification when the model reached for a NARROWER
                # tool than the work needs. The dedicated router is the authority on these
                # forks; a single specialist (or single team) handed cross-craft / cross-team
                # work produces a botched, part-fabricated deliverable, so redirect up to the
                # coordinator the router already chose.
                _rd_action = getattr(route_decision, "action", None) if route_decision is not None else None
                if _rd_action == "coordinate" and fn_name in ("delegate_to_specialist", "delegate_to_department"):
                    # 2+ TEAMS must work together, but the model picked a single team/specialist,
                    # which drops the other teams' parts. Route to the multi-team session instead.
                    depts = list(getattr(route_decision, "departments", None) or [])
                    one = getattr(route_decision, "department", None) or fn_args.get("department")
                    if one and one not in depts:
                        depts.append(one)
                    if len(depts) >= 2:
                        fn_args = {"task": fn_args.get("task") or getattr(route_decision, "task", None) or "",
                                   "departments": depts}
                        fn_name = "coordinate_departments"
                        log.info("CeoAgent: router classified this as multi-team coordination - "
                                 "redirecting single-team call to coordinate_departments")
                elif (fn_name == "delegate_to_specialist" and _rd_action == "delegate"
                        and not getattr(route_decision, "role", None)):
                    # DEPARTMENT job (role=null - two specialists each own a distinct part),
                    # but the model called one specialist. Route to the director to split it.
                    dept = (getattr(route_decision, "department", None)
                            or fn_args.get("department") or "Marketing")
                    fn_args = {"department": dept,
                               "task": fn_args.get("task") or getattr(route_decision, "task", None) or ""}
                    fn_name = "delegate_to_department"
                    log.info("CeoAgent: router classified this as department work (role=null) - "
                             "redirecting specialist call to delegate_to_department")

                # Router said DELEGATE — do not let Alex escape into write_deliverable /
                # research theatre on iteration 0 instead of starting the team's work.
                _delegate_tools = {
                    "delegate_to_specialist", "delegate_to_department", "coordinate_departments",
                    "propose_workflow",
                }
                if (
                    iteration == 0
                    and _force_first_tool
                    and _rd_action in ("delegate", "propose_workflow", "coordinate", "provision_agent")
                    and fn_name not in _delegate_tools
                    and _routed_tool
                ):
                    log.info(
                        f"CeoAgent: router forced {_routed_tool} but model called {fn_name} — redirecting"
                    )
                    fn_name = _routed_tool
                    if fn_name == "delegate_to_specialist":
                        fn_args = {
                            "department": getattr(route_decision, "department", None) or "Marketing",
                            "role": getattr(route_decision, "role", None) or "content_writer",
                            "task": getattr(route_decision, "task", None) or user_message,
                        }
                    elif fn_name == "delegate_to_department":
                        fn_args = {
                            "department": getattr(route_decision, "department", None) or "Marketing",
                            "task": getattr(route_decision, "task", None) or user_message,
                        }
                    elif fn_name == "propose_workflow":
                        fn_args = {
                            "department": getattr(route_decision, "department", None) or "Marketing",
                            "goal": getattr(route_decision, "task", None) or user_message,
                            "inputs": {},
                        }
                    elif fn_name == "coordinate_departments":
                        depts = list(getattr(route_decision, "departments", None) or [])
                        one = getattr(route_decision, "department", None)
                        if one and one not in depts:
                            depts.append(one)
                        fn_args = {
                            "task": getattr(route_decision, "task", None) or user_message,
                            "departments": depts or ["Marketing"],
                        }

                # Landing-page ownership: rewrite wrong specialist roles before execute.
                if fn_name == "delegate_to_specialist":
                    _task = fn_args.get("task") or ""
                    _role = (fn_args.get("role") or "").strip().lower().replace("-", "_").replace(" ", "_")
                    if landing_page_request(_task) and _role in LANDING_PAGE_FORBIDDEN_ROLES:
                        fn_args = {
                            **fn_args,
                            "role": LANDING_PAGE_OWNER_ROLE,
                            "department": "Marketing",
                        }
                        log.info(
                            f"CeoAgent: landing-page role rewrite {_role} → {LANDING_PAGE_OWNER_ROLE}"
                        )

                log.info(f"CeoAgent tool: {fn_name}({list(fn_args.keys())})")
                result, action = self._execute_verified(fn_name, fn_args)
                actions.append(action)
                if fn_name in ("delegate_to_department", "delegate_to_specialist") \
                        and action.get("type") != "integrations_needed":
                    for cs in result.get("connect_suggestions") or []:
                        p = cs.get("provider", "")
                        if p and not is_provider_connected(self._integrations, self.company_id, p):
                            actions.append(cs)
                    intake = result.get("hire_terms_intake")
                    if isinstance(intake, dict) and intake.get("type") == "hire_terms_intake":
                        actions.append(intake)
                    for ha in (result.get("hire_pipeline_actions") or []):
                        if isinstance(ha, dict) and ha.get("type") != "hire_terms_intake":
                            actions.append(ha)

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result),
                })

            # coordinate_departments is terminal - it already ran and synthesised
            # every needed team. Stop so the model can't re-delegate the same work.
            if any(a.get("type") == "cross_department_coordinated" for a in actions):
                break

        # Ran out of iterations without a final text turn - summarise what actually
        # happened from the actions instead of a robotic stock line.
        return (
            self._fallback_reply_from_actions(actions)
            or "That took more steps than expected and I ran out of room - "
               "tell me to continue and I'll pick it up from where it stopped.",
            actions,
        )

    # ── Prompt builder ────────────────────────────────────────────────────────

    @staticmethod
    def _collect(tasks: dict, defaults: dict) -> dict:
        """Run snapshot queries in parallel on the persistent _COLLECT_POOL.
        Pool threads warm their Supabase clients on first use; subsequent calls
        reuse those warm connections so there's no repeated TLS overhead."""
        futures = {k: _COLLECT_POOL.submit(fn) for k, fn in tasks.items()}
        out: dict = {}
        for k, f in futures.items():
            try:
                out[k] = f.result(timeout=5)
            except Exception:
                out[k] = defaults.get(k)
        return out

    def _build_prompt(self, company: dict) -> str:
        cid = self.company_id
        cached = _snapshot_cache.get(cid)
        if cached and (_time.time() - cached[0]) < _SNAPSHOT_TTL:
            base = cached[1]
        else:
            data = self._collect(
                {
                    "connected": self._get_active_providers,
                    "broken_grants": lambda: self._broken_grants(cid),
                    "departments": lambda: self._departments.get_by_company(cid),
                    "pending_approvals": lambda: self._approvals.count_pending(cid),
                    "pending_tasks": lambda: self._tasks.count_pending(cid),
                    "all_employees": lambda: self._dept_employees.get_all_active_by_company(cid),
                    "open_commitments": lambda: self._commitments.get_open(cid),
                    "overdue_tasks": lambda: self._tasks.count_overdue(cid),
                    "preferences": lambda: self._preferences.get_active(cid),
                    "okrs": lambda: self._okrs.get_okrs(cid, "active"),
                    "decisions": lambda: self._decisions.recent(cid, limit=6),
                    "insights": lambda: self._recent_insights(cid),
                    "search_config": lambda: self._search_cfg.get(cid),
                    "open_questions": lambda: self._open_questions(cid),
                    "playbooks": lambda: self._playbooks_for_prompt(cid),
                    "initiatives": lambda: self._initiatives(cid),
                    "refused": lambda: self._refused_suggestions(cid),
                    "proposed": lambda: self._open_suggestions(cid),
                },
                defaults={
                    # None, not [] - "we failed to find out" is not "this company has no
                    # teams". The prompt below states the team list is the only source of
                    # truth for what exists, so an empty list from a slow read is not a gap,
                    # it is a confident false statement: a workspace with HR installed was
                    # told it had none and offered a temporary one. The router already
                    # carried this exact fix; its sibling here did not.
                    "connected": [], "broken_grants": [], "departments": None,
                    "pending_approvals": 0,
                    "pending_tasks": 0, "all_employees": [], "open_commitments": [],
                    "overdue_tasks": 0, "preferences": [], "okrs": [], "decisions": [],
                    "insights": [], "search_config": None, "open_questions": [],
                    "playbooks": [], "initiatives": [], "refused": [], "proposed": [],
                },
            )
            departments = data["departments"]
            if departments is None:
                departments = self._cached_departments()
                log.warning(
                    f"Alex prompt: department fetch failed - using the last good snapshot "
                    f"({len(departments)} teams)"
                )
            data["departments"] = departments
            base = build_system_prompt(
                company=company,
                connected_integrations=data["connected"],
                broken_grants=data["broken_grants"],
                departments=data["departments"],
                all_employees=data["all_employees"],
                open_commitments=data["open_commitments"],
                preferences=data["preferences"],
                okrs=data["okrs"],
                decisions=data["decisions"],
                insights=data["insights"],
                search_config=data["search_config"],
                open_questions=data["open_questions"],
                playbooks=data["playbooks"],
                initiatives=data["initiatives"],
                refused_suggestions=data["refused"],
                open_suggestions=data["proposed"],
                pending_approvals_count=data["pending_approvals"],
                pending_tasks_count=data["pending_tasks"],
                overdue_tasks_count=data["overdue_tasks"],
            )
            # A prompt built without the team list is not worth keeping for two minutes.
            # The read failing is a blip; caching what it produced turns one slow query into
            # every answer for the next TTL insisting the company has no teams.
            if data["departments"]:
                _snapshot_cache[cid] = (_time.time(), base, data["departments"])

        # Stamp accurate client local time (overrides the cached server-time value)
        if self.local_time:
            import re as _re
            base = _re.sub(r'\| Now: [^\n|]+', f'| Now: {self.local_time}', base, count=1)
        return base

    def _playbooks_for_prompt(self, company_id: str) -> list:
        """Wording the founder already approved, so Alex reaches for it before writing new."""
        try:
            from app.services.playbook_service import PlaybookService
            return PlaybookService().list_for_prompt(company_id)
        except Exception:
            return []

    def _open_questions(self, company_id: str) -> list:
        """Things Alex asked, unprompted, that nobody has answered yet."""
        try:
            from app.repositories.open_question_repository import OpenQuestionRepository
            return OpenQuestionRepository().unanswered(company_id)
        except Exception:
            return []

    def _recent_insights(self, company_id: str) -> list:
        try:
            from app.services.reflection_service import ReflectionService
            return ReflectionService().recent_insights(company_id, limit=4)
        except Exception:
            return []

    def _initiatives(self, company_id: str) -> list:
        """What the company is in the middle of, with its steps."""
        try:
            from app.repositories.initiative_repository import InitiativeRepository
            return InitiativeRepository().with_steps(company_id)
        except Exception:
            return []

    def _refused_suggestions(self, company_id: str) -> list:
        """Ideas Alex put forward that the founder turned down - so they stay down."""
        try:
            from app.repositories.suggestion_repository import SuggestionRepository
            return SuggestionRepository().rejected(company_id, limit=8)
        except Exception:
            return []

    def _open_suggestions(self, company_id: str) -> list:
        try:
            from app.repositories.suggestion_repository import SuggestionRepository
            return SuggestionRepository().pending(company_id, limit=6)
        except Exception:
            return []

    def _cached_departments(self) -> list:
        cached = _snapshot_cache.get(self.company_id)
        if cached and len(cached) >= 3 and (_time.time() - cached[0]) < _SNAPSHOT_TTL:
            return cached[2] or []
        try:
            return self._departments.get_by_company(self.company_id) or []
        except Exception:
            return []

    def _history_messages_fast(self, history: list[dict]) -> list[dict]:
        """Stream path - keep recent turns only; skip the extra LLM summarize call."""
        if len(history) <= RECENT_TURNS:
            return list(history)
        omitted = len(history) - RECENT_TURNS
        recent = history[-RECENT_TURNS:]
        return [
            {
                "role": "system",
                "content": (
                    f"EARLIER IN THIS CHAT: {omitted} older messages omitted for speed. "
                    "Use auto-loaded memory if you need past context."
                ),
            },
            *recent,
        ]

    #: How long the turn will wait for memory before answering without it.
    #:
    #: Was 1.5s, which nothing could meet: the memory search alone embeds the message (~1.7s)
    #: and then runs a vector search (~1.6s), so the context was being dropped on essentially
    #: every message and Alex answered from the prompt alone - looking, from outside, exactly
    #: like a memory that had not been written. The two lookups now run side by side, and
    #: this covers one of them rather than half of one.
    #:
    #: Measured end to end on the live workspace: embedding the message costs 1.2-2.4s
    #: against Gemini and the vector search another 0.5-2.7s, both variable. Looking up the
    #: people adds about 0.9s on top, because it reuses the embedding the search already
    #: paid for. Five seconds covers the slow end of that; four cut off the tail, which is
    #: the same failure as before in a smaller form.
    #:
    #: Part of it is free: the task starts before the system prompt is built and the router
    #: runs alongside, so this overlaps work the turn was doing anyway.
    _AUTO_CONTEXT_BUDGET_S = 5.0

    async def _await_auto_context(self, task: "asyncio.Task") -> str | None:
        try:
            return await asyncio.wait_for(task, timeout=self._AUTO_CONTEXT_BUDGET_S)
        except asyncio.TimeoutError:
            log.info("auto-context: not ready in "
                     f"{self._AUTO_CONTEXT_BUDGET_S}s - answering without it")
            return None
        except Exception as e:
            log.debug(f"auto-context failed: {e}")
            return None

    def _get_tools(self) -> list | None:
        """Return tool list for Groq, or None for chat-only mode."""
        if not self.auto_mode:
            return None
        # A restricted toolset (e.g. the unsupervised proactive pass) is a hard capability
        # boundary, not a prompt suggestion: with only safe tools present, the model
        # physically cannot publish, spend, or send - no matter what it decides. This is a
        # security scope like RBAC, not a behavioural gate.
        override = getattr(self, "_tools_override", None)
        if override is not None:
            names = set(override)
            # An allowlist names HANDLERS, not front doors - "the pass may close a
            # commitment but not a founder's open question" is a distinction between two
            # variants of one family, and a family listed as a whole would erase it. So a
            # family is offered when ANY of its variants is allowed, and the variant that
            # actually ran is checked after expansion, in _dispatch_tool.
            allowed_families = {
                fam for fam, spec in self._FAMILIES.items()
                if set(spec["targets"].values()) & names
            }
            return [t for t in TOOLS
                    if t.get("function", {}).get("name") in names | allowed_families]
        if self.documents_enabled:
            return TOOLS
        # Memory search is off in this mode; the rest of the recall family is not, so the
        # family stays and the one variant is refused at dispatch.
        return TOOLS

    def _own_addresses_note(self) -> str:
        """The addresses that are OURS, said plainly, because not knowing them loops.

        Observed in the running product: asked for the other person's email, the founder
        answered with two of his own. Alex accepted the second as the invitee, said she
        would send the invite there, and then asked for the address again - three times in
        one conversation, about a person she could never have reached.

        She already has this list; the reply path uses it to decide which mailbox may send.
        It simply never reached the room where somebody types an address at her. Stating it
        is cheap and it is a FACT, not a rule to follow - the failure was not judgement, it
        was not knowing.
        """
        try:
            from app.services.reply_identity_service import ReplyIdentityService
            ours = [a for a in ReplyIdentityService().known_addresses(
                self.company_id, connected_only=False) if a]
        except Exception as e:
            log.debug(f"own-address note skipped: {e}")
            return ""
        if not ours:
            return ""
        return (
            "YOUR OWN ADDRESSES (the founder's, and the ones you send from): "
            + ", ".join(ours[:6]) + ".\n"
            "If they give you one of these as somebody ELSE's address - an invitee, a "
            "recipient, a client - say so in one line ('that's your own address') and ask "
            "for the person you actually need. Accepting it silently sends the invitation "
            "to them about themselves, and then you ask for the same address again, which "
            "is how one question gets asked three times.\n"
            "SAYING IT IS NOT REFUSING. If they confirm they meant it - a test, a second "
            "calendar, copying themselves in - do it. They know which of their addresses "
            "they own better than you do; the point is that they said so on purpose rather "
            "than by mistake."
        )

    def _prompt_extras(self) -> str:
        parts: list[str] = []
        note = self._own_addresses_note()
        if note:
            parts.append(note)
        if not self.documents_enabled:
            parts.append(
                "DOCUMENTS MODE: OFF - Do NOT call search_memory. "
                "Do not reference saved documents or memory unless the user pasted it in this chat."
            )
        if not self.auto_mode:
            parts.append(
                "AUTO MODE: OFF - Chat only. Do NOT call any tools. "
                "Give helpful text replies; tell the user to turn Auto on to send emails or run actions."
            )
        parts.append(self._social_listening_note())
        return "\n".join(p for p in parts if p)

    def _social_listening_note(self) -> str:
        """State, every turn, whether anything is being read on social.

        The prompt rule against inventing an absence works most of the time, which is not
        the same as working: the model that has just been told not to guess still answers
        "no new comments" on the turn it happens to sample that way. That rule asks it to
        remember a fact it was never given, so the fix is to give it the fact rather than
        to ask harder. With the connection state in every turn's context there is nothing
        left to infer - the difference between "nobody commented" and "we have never
        looked" stops being a judgement call.
        """
        from app.services.social_comments_service import PLATFORMS

        try:
            active = {str(p).lower() for p in self._get_active_providers()}
        except Exception:
            return ""
        reading = [p for p in PLATFORMS if p in active]
        if reading:
            return (f"SOCIAL LISTENING: reading {', '.join(reading)}. Comments and mentions "
                    f"anywhere else are unseen, so speak only for these.")
        return ("SOCIAL LISTENING: no social account is connected, so NOTHING has ever been "
                "collected - no comments, no mentions, no complaints, on any platform. An empty "
                "result here means we never looked, not that the world was quiet. You cannot say "
                "there are no new comments or that nobody has mentioned us; say we are not "
                "connected yet and offer to connect. Nor may you lead with the reassuring "
                "line and correct it afterwards - 'no mentions this week; we aren't connected "
                "though' is still the false version, because the first clause is the one that "
                "gets read and remembered. The not-connected fact goes first, and no sentence "
                "before it reports on activity. All of this governs what you can SEE, never "
                "what the team can MAKE. Copy, captions, calendars, playbooks and plans need "
                "no connection at all - produce them in full, exactly as you would with every "
                "account connected, and mention the missing connection only as what stops "
                "them being PUBLISHED. Turning a request for a caption into an offer to write "
                "one is not caution, it is the work not being done.")

    def _get_active_providers(self) -> list:
        try:
            integrations = self._integrations.get_active(self.company_id)
            return [i["provider"] for i in integrations]
        except Exception as e:
            log.warning(f"Failed to fetch active integrations: {e}")
            return []

    def _broken_grants(self, company_id: str) -> list:
        """Connections the provider has stopped honouring.

        Read from every integration row rather than one provider's service, because the
        shape is not calendar-specific: any direct-OAuth connection can have its grant
        revoked from the provider's own account page, and the symptom is always the same -
        a workspace that believes it is connected and quietly does nothing.
        """
        try:
            rows = self._integrations.get_by_company(company_id) or []
        except Exception as e:
            log.warning(f"Failed to fetch integrations for grant check: {e}")
            return []
        out = []
        for row in rows:
            config = row.get("config") or {}
            if config.get("needs_reconnect"):
                out.append({"provider": row.get("provider"),
                            "reason": config.get("reconnect_reason"),
                            "since": config.get("grant_failed_at")})
        return out

    def _make_alex_reply_fn(self, delegated_task: str):
        """Returns a reply callback so a specialist/director can ask Alex one clarifying question.
        Alex uses the cached company snapshot as context to answer decisively."""
        company_id = self.company_id
        cached = _snapshot_cache.get(company_id)
        snapshot_text = cached[1] if cached else ""

        def reply(question: str) -> str:
            msgs = [
                {
                    "role": "system",
                    "content": (
                        f"{snapshot_text}\n\n" if snapshot_text else ""
                    ) + (
                        "You are Alex, Chief of Staff. One of your team members is asking a quick "
                        "clarifying question about a task you just assigned them.\n\n"
                        "There are two kinds of question, and telling them apart is the whole job "
                        "here.\n\n"
                        "A JUDGEMENT question is yours to settle - tone, angle, format, which of "
                        "two reasonable approaches, how long it should be. Decide it. Pick the best "
                        "option rather than offering a menu, and answer in one or two lines.\n\n"
                        "A FACT question is about something only the founder knows and that is not "
                        "in the company snapshot above - who a specific person is, when a specific "
                        "meeting is, what was agreed in a conversation you weren't part of, an "
                        "address, a number, a name. You cannot answer those, and deciding them "
                        "anyway is the failure mode this instruction exists to stop: told to use "
                        "their judgement, the team member ships a template full of [Partner Name] "
                        "and [Date], which is not a draft, it is a form.\n\n"
                        "For a FACT question, reply with EXACTLY this and nothing else:\n"
                        f"{NEEDS_FOUNDER}: <the specific things the founder has to supply, as a "
                        "short comma-separated list>\n\n"
                        "Check the snapshot before you say that - if the answer IS there, it is not "
                        "a fact question, it is one you can answer."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Task I assigned: {delegated_task[:600]}\n\n"
                        f"Team member asks: {question}"
                    ),
                },
            ]
            try:
                resp = _llm_call(_default_use_gemini(), model=GROQ_MODEL,
                                 messages=msgs, temperature=GROQ_TEMPERATURE_CHAT, max_tokens=180)
                return (resp.choices[0].message.content or "").strip() or "Use your professional judgement."
            except Exception as e:
                log.warning(f"Alex reply_fn failed: {e}")
                return "Use your professional judgement."

        return reply

    def _route(self, user_message: str, history: list[dict] | None = None) -> "RouteDecision":
        """Single source of routing truth - delegates to the LLM-first IntentRouter.
        The router memoizes per message, so calling this from both _detect_department_intent
        and the stall-rescue costs only ONE LLM call per user message."""
        cid = self.company_id
        # Three independent Supabase reads - run them in parallel (they used to be
        # sequential and added ~2-3s to every message before the router even ran).
        data = self._collect(
            {
                "departments": lambda: self._departments.get_by_company(cid),
                # department_employees has no company_id column → resolve via departments.
                "agents": lambda: self._dept_employees.get_all_active_by_company(cid),
                # A gate awaiting the owner changes what "approve"/"reject" means.
                "pending": lambda: self._approvals.count_pending(cid),
            },
            # None = "we failed to find out", which is NOT the same as "this company has no
            # teams". _collect falls back to the default whenever a query times out, and a
            # slow Supabase read used to hand the router an empty roster - so it decided
            # there was nothing to delegate to and skipped its own LLM call, leaving Alex
            # with no tools at all. An org does not lose its departments because a query
            # was slow: on failure, trust the last good snapshot instead.
            defaults={"departments": None, "agents": None, "pending": 0},
        )
        departments = data["departments"]
        if departments is None:
            departments = self._cached_departments()
            log.warning(
                f"Router: department fetch failed - falling back to cached snapshot "
                f"({len(departments)} teams)"
            )
        agents = data["agents"] or []
        has_pending_approval = (data["pending"] or 0) > 0
        return self._router.route(
            user_message, history or [], departments=departments, agents=agents,
            has_pending_approval=has_pending_approval,
        )

    def _detect_department_intent(
        self, user_message: str, history: list[dict] | None = None,
    ) -> tuple[str | None, bool]:
        """Routing hint for the agent loop → (system_nudge, force_first_tool).

        Thin shim over the IntentRouter. The old keyword-matching logic (social-post
        follow-ups, media questions, campaign intake, role selection) now lives inside
        the router, which understands intent via the LLM instead of fixed keyword lists.
        """
        decision = self._route(user_message, history)
        return decision.nudge(), decision.force_first_tool

    def _try_auto_propose_workflow(
        self, user_message: str, history: list[dict],
    ) -> tuple[str, str, dict] | None:
        """Stall-rescue / fast-path: build workflow plan when router says propose_workflow."""
        decision = self._route(user_message, history)
        if decision.action != "propose_workflow" or not decision.department:
            return None
        return (decision.department, decision.task or user_message, {})

    def _try_auto_delegate(
        self, user_message: str, history: list[dict],
    ) -> tuple[str, str, str | None] | None:
        """Stall-rescue: if Alex replies with text when it should have delegated, use the
        router's decision to delegate for it. Returns (department, task, solo_role) or None.
        solo_role set ⇒ route to one specialist; None ⇒ the director coordinates the team."""
        decision = self._route(user_message, history)
        if decision.action != "delegate" or not decision.department:
            return None
        task = decision.task or user_message
        role = decision.role
        if landing_page_request(task):
            role = correct_landing_page_role(role) or LANDING_PAGE_OWNER_ROLE
            return ("Marketing", task, role)
        if role == "creative_designer" and vague_visual_request(task):
            return None
        return (decision.department, task, role)

    # ── Tool executor (with self-healing retry) ───────────────────────────────

    def _execute(self, name: str, args: dict) -> tuple[dict, dict]:
        """
        Self-healing wrapper around _dispatch_tool.
        Retries READ-ONLY tools once on transient failures (timeout/network/5xx).
        Write tools never retry - avoids duplicate side-effects.
        """
        attempts = TOOL_MAX_RETRIES if name in _RETRYABLE_TOOLS else 1
        result, action = self._dispatch_tool(name, args)

        for attempt in range(1, attempts):
            if action.get("type") != "error":
                break
            err_text = str(result.get("error", "") or action.get("message", ""))
            if not _is_transient(err_text):
                break  # logic error - retrying won't help
            log.warning(f"Tool '{name}' transient failure (attempt {attempt}/{attempts}), retrying: {err_text[:120]}")
            time.sleep(0.4 * attempt)  # small backoff
            result, action = self._dispatch_tool(name, args)
            if action.get("type") != "error":
                log.info(f"Tool '{name}' recovered on retry {attempt}")
                action = {**action, "self_healed": True}

        return result, action

    # Side-effecting action types that we re-read from the DB to confirm landed.
    _VERIFIABLE = {
        "task_created", "task_updated", "objective_created",
        "key_result_updated", "commitment_tracked", "preference_saved",
    }

    def _verify_action(self, action: dict) -> bool | None:
        """Re-read the DB to confirm a side-effecting action actually persisted.
        True = confirmed, False = could NOT confirm (Alex must not claim success),
        None = not a verifiable action type."""
        t = action.get("type")
        if t not in self._VERIFIABLE:
            return None
        try:
            if t == "task_created":
                return self._tasks.get_by_id(action.get("task_id"), self.company_id) is not None
            if t == "task_updated":
                row = self._tasks.get_by_id(action.get("task_id"), self.company_id)
                if not row:
                    return False
                want = "done" if action.get("status") == "completed" else action.get("status")
                return row.get("status") == want
            if t == "objective_created":
                return self._okrs.get_objective(action.get("objective_id"), self.company_id) is not None
            if t == "key_result_updated":
                row = self._okrs.get_key_result(action.get("kr_id"), self.company_id)
                if not row:
                    return False
                try:
                    return float(row.get("current_value")) == float(action.get("current_value"))
                except (TypeError, ValueError):
                    return row.get("current_value") is not None
            if t == "commitment_tracked":
                return self._commitments.get_by_id(action.get("commitment_id")) is not None
            if t == "preference_saved":
                return self._preferences.get_by_id(action.get("preference_id")) is not None
        except Exception as e:
            log.warning(f"verify_action failed for {t}: {e}")
            return None
        return None

    def _execute_verified(self, name: str, args: dict) -> tuple[dict, dict]:
        """_execute + self-verification: confirms side-effects actually landed in
        the DB and annotates the action with `verified` so Alex reports honestly."""
        result, action = self._execute(name, args)
        verified = self._verify_action(action)
        if verified is not None:
            action["verified"] = verified
            if verified is False:
                log.warning(f"Action '{action.get('type')}' could NOT be verified in DB")
        # Any change to snapshot data → drop the cached prompt so the next message is fresh.
        if action.get("type") in _SNAPSHOT_MUTATORS:
            _invalidate_snapshot(self.company_id)
        return result, action

    #: Families: one tool the model chooses, several handlers behind it.
    #:
    #: Measured over 996 real assistant turns: 41 of 64 tools had never once been called,
    #: including write_deliverable and prepare_tool_action - and the ones that lost out
    #: were mostly the near-duplicates. Five separate tools answered "what is pending"
    #: and four answered "remember this", so every one of those turns asked the model to
    #: pick between options that differ by almost nothing, and it did what a model does
    #: with a 64-way choice: took the one road it knew (295 turns delegated) or talked
    #: instead (45% of turns used no tool at all).
    #:
    #: A family is one decision - "look at what is pending" - with the variant as an
    #: argument, which is the shape the choice actually has. The handlers behind them are
    #: untouched: same code, same action types, same UI. Only the menu changed.
    _FAMILIES: dict[str, dict] = {
        "pending": {
            "key": "scope",
            "targets": {
                "tasks": "get_tasks", "approvals": "get_approvals", "okrs": "get_okrs",
                "commitments": "get_commitments", "overview": "task_overview",
                "replies": "awaiting_replies",
            },
            "default": "overview",
        },
        "remember": {
            "key": "kind",
            "targets": {
                "decision": "record_decision", "observation": "record_observation",
                "preference": "remember_preference", "profile": "remember_preference",
                "learning": "remember_preference", "commitment": "track_commitment",
                "suggestion": "record_suggestion",
            },
            "default": "observation",
        },
        "recall": {
            "key": "kind",
            "targets": {
                "memory": "search_memory", "decisions": "recall_decisions",
                "timeline": "recall_timeline", "conversations": "recall_conversations",
                # The graph belongs on this menu, not beside it. Asked "what's the story
                # with Rachel", the model reached for recall and chose between the four
                # kinds it could see - none of which hold who Rachel is - and answered that
                # there was no update, while two cards built from her own emails sat
                # unread. graph_lookup existed and worked; it was simply not among the
                # options at the moment recall was the right instinct.
                "person": "graph_lookup", "connections": "graph_lookup",
            },
            "default": "memory",
        },
        "resolve": {
            "key": "kind",
            "targets": {
                "commitment": "resolve_commitment", "question": "resolve_open_question",
                "suggestion": "resolve_suggestion",
            },
            "default": "commitment",
        },
        "social_replies": {
            "key": "action",
            "targets": {
                "list": "social_pending_replies", "send": "social_send_reply",
                "dismiss": "social_dismiss_reply",
            },
            "default": "list",
        },
        "dynamic_team": {
            "key": "action",
            "targets": {"keep": "accept_dynamic_team", "discard": "discard_dynamic_team"},
            "default": "keep",
        },
        # `passthrough` families share a decision but not an argument shape - starting an
        # initiative and moving a step of one take different fields entirely. Renaming
        # those into a common vocabulary would buy nothing and cost a translation layer
        # that has to stay correct forever, so only the selector is removed and every
        # other argument reaches the handler under the name it already had.
        "analyze": {
            "key": "kind", "passthrough": True,
            "targets": {"our_site": "analyze_website", "competitor": "analyze_competitor",
                        "facts": "refresh_company_knowledge"},
            "default": "our_site",
        },
        "workflow": {
            "key": "action", "passthrough": True,
            "targets": {"list": "list_workflows", "propose": "propose_workflow",
                        "start": "start_workflow"},
            "default": "propose",
        },
        "initiative": {
            "key": "action", "passthrough": True,
            "targets": {"start": "start_initiative", "update": "update_initiative"},
            "default": "update",
        },
        "playbook": {
            "key": "action", "passthrough": True,
            "targets": {"use": "use_playbook", "save": "save_playbook"},
            "default": "use",
        },
        "report": {
            "key": "source", "passthrough": True,
            "targets": {"analytics": "analytics_report",
                        "search_console": "search_console_report"},
            "default": "analytics",
        },
        "okr": {
            "key": "action", "passthrough": True,
            "targets": {"create": "create_objective", "update": "update_key_result"},
            "default": "create",
        },
        "task": {
            "key": "action", "passthrough": True,
            "targets": {"create": "create_task", "update": "update_task_status"},
            "default": "create",
        },
    }

    def _expand_family_call(self, name: str, args: dict) -> tuple[str, dict]:
        """Turn one family call into the handler call it stands for.

        Argument shapes are translated here rather than in the handlers, so a family is
        purely a front door: nothing downstream - dispatch, actions, the UI - can tell
        whether a call arrived through one.
        """
        family = self._FAMILIES.get(name)
        if not family:
            return name, args

        args = dict(args or {})
        variant = str(args.pop(family["key"], "") or "").strip().lower() or family["default"]
        target = family["targets"].get(variant)
        if not target:
            # An unknown variant is a typo, not a new capability - fall back rather than
            # fail, since the default is the reading almost every such call intends.
            log.info(f"{name}: unknown {family['key']}='{variant}', using {family['default']}")
            target = family["targets"][family["default"]]

        if family.get("passthrough"):
            # Nothing to translate - and nothing may be POPPED either: `note` and `outcome`
            # below are real arguments of update_initiative and start_initiative, and the
            # generic normalisation would eat them.
            log.info(f"tool family: {name}({family['key']}={variant}) -> {target}")
            return target, args

        content = str(args.pop("content", "") or "").strip()
        subject = str(args.pop("subject", "") or "").strip()
        note = args.pop("note", None)
        row_id = str(args.pop("id", "") or "").strip()
        outcome = str(args.pop("outcome", "") or "").strip()

        if target == "record_decision":
            args = {"summary": subject or content[:80], "decision": content, **args}
        elif target == "record_observation":
            args = {"subject": subject or content[:60], "detail": content, **args}
        elif target == "remember_preference":
            # The three preference kinds ARE the variants here, so the family selector
            # carries straight through instead of being a second question.
            args = {"content": content, "kind": variant if variant != "preference"
                    else "preference", **args}
        elif target == "track_commitment":
            args = {"description": content, **args}
        elif target == "record_suggestion":
            args = {"suggestion": content, **args}
        elif target == "resolve_commitment":
            args = {"commitment_id": row_id, "status": outcome or "done", **args}
        elif target == "resolve_open_question":
            args = {"question_id": row_id, "answer": note or "", **args}
        elif target == "resolve_suggestion":
            args = {"suggestion_id": row_id, "outcome": outcome or "accepted",
                    "note": note, **args}
        elif target in ("social_send_reply", "social_dismiss_reply", "accept_dynamic_team",
                        "discard_dynamic_team"):
            # These carry their own id names; `id` is the family's uniform spelling.
            id_key = ("session_id" if target.endswith("dynamic_team") else "interaction_id")
            if row_id and not args.get(id_key):
                args[id_key] = row_id
            if content and target == "social_send_reply":
                args.setdefault("reply", content)
        elif target == "graph_lookup":
            # This one names a thing rather than describing a search, so whatever the family
            # was given becomes `entity`. BOTH spellings are taken because the recall tool
            # declares `query` and the family convention is `content`: mapping only from
            # `content` meant every real call - which arrives as `query` - reached the lookup
            # with no name at all. It answered "nothing in the graph" about people holding
            # nine addresses, three times per turn, and the turn took forty seconds saying it.
            name = content or str(args.pop("query", "") or "").strip()
            if name:
                args.setdefault("entity", name)
            args.pop("query", None)
        elif content and target in ("search_memory", "recall_decisions", "recall_timeline",
                                    "recall_conversations"):
            args.setdefault("query", content)

        args = {k: v for k, v in args.items() if v is not None}
        log.info(f"tool family: {name}({family['key']}={variant}) -> {target}")
        return target, args

    def _dispatch_tool(self, name: str, args: dict) -> tuple[dict, dict]:
        # `_why` is narration for the activity trail, not an argument any tool takes.
        # Dropped at the single choke point so no handler has to know it exists.
        args = {k: v for k, v in (args or {}).items() if k != "_why"}
        # The other half of the capability boundary. _get_tools controls what the model is
        # OFFERED; this controls what can actually run. Both are needed: a model can emit a
        # call for a tool it was never shown - carried over from earlier context, or simply
        # made up - and without this the call would land in the handler and take effect.
        # Enforcing at the single choke point means no future tool can forget to opt in.
        # Families expand FIRST, so the allowlist below is checked against the handler that
        # will actually run. Checking the family name instead would grant every variant in
        # it at once - the unattended pass may close a commitment it made, and must not be
        # able to close a question the founder never answered, and both are `resolve`.
        name, args = self._expand_family_call(name, args)

        override = getattr(self, "_tools_override", None)
        if override is not None and name not in override:
            log.warning(f"blocked out-of-scope tool '{name}' in restricted run")
            return ({"error": f"'{name}' is not available in this run."},
                    {"type": "error", "message": f"tool '{name}' not permitted"})

        if name == "search_memory" and not self.documents_enabled:
            return ({"error": "Memory search is off in this mode."},
                    {"type": "error", "message": "search_memory disabled"})

        # How much work one unattended run may START. A cap in code, not in the prompt:
        # "don't start too much" is the kind of instruction a model honours on the cheap
        # runs and forgets on the expensive one, and nobody is watching this one.
        cap = getattr(self, "_max_delegations", None)
        if cap is not None and name in (
            "delegate_to_specialist", "delegate_to_department", "coordinate_departments",
        ):
            used = getattr(self, "_delegations_used", 0)
            if used >= cap:
                log.warning(f"proactive: delegation cap ({cap}) reached - refusing '{name}'")
                return (
                    {"error": f"You've already started {used} piece(s) of work this run - "
                              f"that is the limit for an unattended review. Put anything "
                              f"else under 'What needs you' instead.",
                     "delegation_cap_reached": True},
                    {"type": "error", "message": "delegation cap reached"},
                )
            self._delegations_used = used + 1
        try:
            if name == "check_integration":
                return self._check_integration(args["provider"])

            if name == "prepare_tool_action":
                return self._prepare_tool_action(args)

            if name == "suggest_connect_tool":
                return self._suggest_connect_tool(args)

            if name in ("social_pending_replies", "social_send_reply",
                        "social_dismiss_reply"):
                return self._social_replies(name, args)

            if name == "refresh_company_knowledge":
                from app.services.company_knowledge_service import refresh
                out = refresh(self.company_id, url=str(args.get("url") or ""))
                _invalidate_snapshot(self.company_id)
                return (
                    {**out,
                     "instruction": ("Say what was read and name a couple of the facts now "
                                     "recorded. If a heading came back NOT STATED, say which - "
                                     "that is a gap on their site worth knowing about."
                                     if out.get("ok") else
                                     "Say plainly that it could not be read, and why.")},
                    {"type": "company_knowledge_refreshed", "ok": bool(out.get("ok"))},
                )

            if name == "create_task":
                return self._create_task(args)

            if name == "update_task_status":
                # 'completed' is the agent-facing word; storage uses 'done'.
                new_status = "done" if args["status"] == "completed" else args["status"]
                self._tasks.update(args["task_id"], self.company_id, {"status": new_status})
                return (
                    {"success": True},
                    {"type": "task_updated", "task_id": args["task_id"], "status": args["status"]},
                )

            if name == "review_approval":
                # Go through ApprovalService (not the raw repo) so an approval actually
                # EXECUTES the gated action and resumes any linked workflow - a raw repo
                # status flip would mark it approved but nothing would proceed.
                from app.services.approval_service import ApprovalService
                reviewed = ApprovalService().review_approval(
                    args["approval_id"],
                    self.company_id,
                    args["status"],
                    args.get("feedback"),
                )
                # An approved gate must not dead-end at "green light" - but the NEXT step
                # depends on the type. Measured live: Instagram copy approve ran the
                # publisher (badly), then Alex still said "Marketing is moving forward"
                # with a hiring-shaped continue instruction. Social publish IS the work;
                # hiring needs a real re-delegate.
                instruction = None
                if reviewed and args["status"] == "approved":
                    instruction = self._post_approval_instruction(reviewed)
                elif reviewed and args["status"] == "rejected":
                    instruction = (
                        "Rejected - tell the founder it's stopped. Do NOT re-delegate "
                        "or pretend work continues."
                    )
                return (
                    {"success": bool(reviewed),
                     "approval_type": (reviewed or {}).get("type"),
                     "title": (reviewed or {}).get("title"),
                     "result": (reviewed or {}).get("execution_result"),
                     "instruction": instruction},
                    {
                        "type": "approval_reviewed",
                        "approval_id": args["approval_id"],
                        "status": args["status"],
                        "feedback": args.get("feedback"),
                        "execution_result": (reviewed or {}).get("execution_result"),
                    },
                )

            if name == "get_tasks":
                return self._get_tasks(args)

            if name == "get_approvals":
                return self._get_approvals(args)

            if name == "get_brand_strategy":
                return self._get_brand_strategy(args)

            if name == "search_memory":
                return self._search_memory(args)

            if name == "recall_conversations":
                return self._recall_conversations(args)

            if name == "find_deliverable":
                return self._find_deliverable(args)

            if name == "write_deliverable":
                return self._write_deliverable(args)

            if name == "web_search":
                return self._web_search(args)

            if name == "create_plan":
                return self._create_plan(args)

            if name == "deep_research":
                return self._deep_research(args)

            if name == "verify":
                return self._verify(args)

            if name == "log_metric":
                return self._log_metric(args)

            if name == "forecast":
                return self._forecast(args)

            if name == "growth_insight":
                return self._growth_insight(args)

            if name == "track_commitment":
                return self._track_commitment(args)

            if name == "get_commitments":
                return self._get_commitments(args)

            if name == "resolve_commitment":
                return self._resolve_commitment(args)

            if name == "resolve_open_question":
                return self._resolve_open_question(args)

            if name == "task_overview":
                return self._task_overview(args)

            if name == "team_standup":
                return self._team_standup(args)

            if name == "remember_preference":
                return self._remember_preference(args)

            if name == "create_objective":
                return self._create_objective(args)

            if name == "update_key_result":
                return self._update_key_result(args)

            if name == "get_okrs":
                return self._get_okrs(args)

            if name == "use_playbook":
                return self._use_playbook(args)

            if name == "save_playbook":
                return self._save_playbook(args)

            if name == "start_initiative":
                return self._start_initiative(args)

            if name == "update_initiative":
                return self._update_initiative(args)

            if name == "record_suggestion":
                return self._record_suggestion(args)

            if name == "resolve_suggestion":
                return self._resolve_suggestion(args)

            if name == "schedule_event":
                return self._schedule_event(args)

            if name == "propose_meeting":
                return self._propose_meeting(args)

            if name == "set_unavailable":
                return self._set_unavailable(args)

            if name == "calendar_connection":
                return self._calendar_connection(args)

            if name == "set_search_profile":
                return self._set_search_profile(args)

            if name == "delegate_to_specialist":
                return self._delegate_to_specialist(args)

            if name == "delegate_to_department":
                return self._delegate_to_department(args)

            if name == "coordinate_departments":
                return self._coordinate_departments(args)

            if name == "accept_dynamic_team":
                return self._accept_dynamic_team(args)

            if name == "discard_dynamic_team":
                return self._discard_dynamic_team(args)

            if name == "list_workflows":
                return self._list_workflows(args)

            if name == "propose_workflow":
                return self._propose_workflow(args)

            if name == "start_workflow":
                return self._start_workflow(args)

            if name == "analyze_website":
                return self._analyze_website(args)

            if name == "analyze_competitor":
                return self._analyze_competitor(args)

            if name == "record_decision":
                return self._record_decision(args)

            if name == "record_observation":
                return self._record_observation(args)

            if name == "recall_decisions":
                return self._recall_decisions(args)

            if name == "recall_timeline":
                return self._recall_timeline(args)

            if name == "analytics_report":
                return self._analytics_report(args)

            if name == "search_console_report":
                return self._search_console_report(args)

            if name == "measure_goal":
                return self._measure_goal(args)

            if name == "scan_opportunities":
                return self._scan_opportunities(args)

            if name == "awaiting_replies":
                return self._awaiting_replies(args)
            if name == "graph_lookup":
                return self._graph_lookup(args)

            if name == "present_visually":
                return self._present_visually(args)

            if name == "show_org_chart":
                return self._show_org_chart(args)

        except Exception as e:
            log.error(f"CeoAgent._dispatch_tool error [{name}]: {e}")
            return {"error": str(e)}, {"type": "error", "tool": name, "message": str(e)}

        # Unknown tool: the model called something Alex doesn't have. This is almost
        # always Alex trying to DO work it has no direct tool for - run code, render
        # a video, analyse data, build something. Rather than error, hand the user's
        # ACTUAL request to a specialist. The dynamic agent system picks the right
        # role + team from the TASK (any domain - not a hardcoded tool list), and the
        # confirm-create card lets the user redirect if it guessed wrong.
        if self._current_user_message.strip():
            log.info(f"Unknown tool '{name}' -> delegating the user's request to a specialist")
            return self._delegate_to_department(
                {"department": "", "task": self._current_user_message}
            )
        return {"error": f"Unknown tool: {name}"}, {"type": "error", "tool": name}

    # ── Integration handlers ──────────────────────────────────────────────────

    # Platforms that REQUIRE a Zavorik AI connection to actually execute (post/send/ads).
    _PUBLISH_PLATFORMS = {
        "linkedin": "LinkedIn - organic posts on a profile/company page",
        "twitter": "Twitter / X - tweets",
        "instagram": "Instagram - posts, reels, stories",
        "facebook": "Facebook - organic page posts",
        "meta_ads": "Meta Ads - Facebook/Instagram PAID ads & campaigns ('meta', 'fb ads')",
        "google_ads": "Google Ads - paid search/display campaigns ('adwords')",
        "linkedin_ads": "LinkedIn Ads - sponsored content / paid campaigns",
        "tiktok": "TikTok - publishing videos",
        "tiktok_ads": "TikTok Ads - paid campaigns",
        "gmail": "Gmail - sending emails",
        "mailchimp": "Mailchimp - email newsletters/campaigns",
        "wordpress": "WordPress - publishing a BLOG POST live to an existing site (NOT a landing page - those are built and previewed directly, no platform needed until the founder chooses to publish it themselves)",
        "slack": "Slack - sending messages",
    }

    # Tools an agent needs to PRODUCE or HOST a deliverable (vs publish it).
    _WORK_TOOLS = {
        "google_slides": "Google Slides - building a slide deck / presentation / webinar slides",
        "zoom": "Zoom - HOSTING/SCHEDULING a webinar, meeting or live event (needs a join link)",
    }

    def _detect_missing_integrations(self, task: str) -> list[str]:
        """Which platforms the task needs CONNECTED but aren't. LLM-first (understands
        intent, typos, slang, other languages); falls back to keywords if the LLM fails."""
        analysis = self._llm_task_platforms(task)
        if analysis is None:  # LLM unavailable → keyword heuristic
            needed = sorted(self._detect_platforms_keyword(task))
        else:
            needed = analysis.get("publish") or []
        if not needed:
            return []
        return [p for p in needed
                if not is_provider_connected(self._integrations, self.company_id, p)]

    def _llm_task_platforms(self, task: str) -> dict | None:
        """One LLM call that understands the task's platform needs - robust to typos
        ('lonka'→linkedin), slang ('insta'), 'meta'→meta_ads, and other languages.

        Returns {"publish": [...], "mentioned": [...], "work_tools": [...]} or None on
        failure. Memoized per task: the hard gate (_detect_missing_integrations) and the
        advisory pre-flight (_detect_platforms_in_task) run on the same task string, so
        the second lookup is free."""
        key = task.strip().lower()[:1500]
        if key in self._task_platforms_memo:
            return self._task_platforms_memo[key]
        catalog = "\n".join(f"- {slug}: {desc}" for slug, desc in self._PUBLISH_PLATFORMS.items())
        tools_catalog = "\n".join(f"- {slug}: {desc}" for slug, desc in self._WORK_TOOLS.items())
        system = (
            "You analyse a work request and identify the EXTERNAL platforms/tools it involves. "
            "Understand the user's INTENT even with typos, abbreviations, slang or other "
            "languages - infer from meaning, not exact keywords.\n\n"
            f"Publishing platforms (use these EXACT slugs):\n{catalog}\n\n"
            f"Work tools (use these EXACT slugs):\n{tools_catalog}\n\n"
            "Return THREE lists:\n"
            '- "publish": platforms the task must ACTUALLY post/send/advertise on. If the '
            "user only wants a DRAFT written, or no external platform is implied, return [].\n"
            '- "mentioned": every publishing platform the task NAMES as somewhere content is '
            "meant to go, including draft-only intent (superset of publish). Only what the "
            "request itself asks for - never a platform inferred from the topic. Researching, "
            "analysing or reporting ON a company that happens to operate a platform (a "
            "competitor dossier, pricing or feature research) names no destination at all, so "
            "it contributes nothing here.\n"
            '- "work_tools": work tools needed to produce or host the deliverable - slides '
            "tools only when a deck/presentation is part of the work; hosting tools only when "
            "the user wants to actually HOST/SCHEDULE (not for slides alone).\n\n"
            'Return ONLY JSON: {"publish": [...], "mentioned": [...], "work_tools": [...]}'
        )
        try:
            # Small JSON classification - Groq 70b (~0.5s) first, primary as backup.
            # max_tokens was 200 - measured this truncating mid-JSON on some phrasings
            # (some models pad with a short preamble even when told "return ONLY
            # JSON"), which throws the parse and silently falls through to the cruder
            # keyword fallback below for THIS call. response_format also constrains the
            # completion to valid JSON directly where the provider supports it.
            _kwargs = dict(
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": task[:1500]}],
                temperature=0,
                max_tokens=400,
                response_format={"type": "json_object"},
            )
            try:
                resp = _llm_call(False, model=GROQ_MODEL, **_kwargs)
            except Exception:
                resp = _llm_call(_default_use_gemini(), model=GROQ_MODEL, grok_fast=True, **_kwargs)
            raw = (resp.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("not a dict")
            publish = [s for s in (data.get("publish") or [])
                       if s in self._PUBLISH_PLATFORMS]
            mentioned = [s for s in (data.get("mentioned") or [])
                         if s in self._PUBLISH_PLATFORMS]
            work_tools = [s for s in (data.get("work_tools") or [])
                          if s in self._WORK_TOOLS]
            result = {
                "publish": publish,
                "mentioned": sorted(set(mentioned) | set(publish)),
                "work_tools": work_tools,
            }
            self._task_platforms_memo[key] = result
            return result
        except Exception as e:
            log.warning(f"LLM platform detection failed, using keyword fallback: {e}")
            self._task_platforms_memo[key] = None
            return None

    def _detect_platforms_keyword(self, task: str) -> set[str]:
        """Keyword/regex fallback for platform detection (used only if the LLM call fails)."""
        task_lower = task.lower()
        needed: set[str] = set()
        platform_keywords = {
            "linkedin": ["linkedin", "linkdin", "li post"],
            "twitter": ["twitter", "tweet", "x post", "x.com"],
            "instagram": ["instagram", "insta", "ig post", "ig story", "reels"],
            "facebook": ["facebook", "fb post"],
            "tiktok": ["tiktok", "tik tok"],
            "gmail": ["send email", "email blast", "newsletter send", "send out email"],
            "slack": ["post to slack", "slack message"],
            "wordpress": ["publish to blog", "post on blog", "go live"],
            "meta_ads": ["meta ads", "facebook ads", "fb ads", "meta campaign"],
            "google_ads": ["google ads", "adwords", "google campaign"],
            "linkedin_ads": ["linkedin ads", "sponsored content"],
            "mailchimp": ["mailchimp"],
        }
        for provider, keywords in platform_keywords.items():
            if any(kw in task_lower for kw in keywords):
                needed.add(provider)
        if re.search(r"\bmeta\b", task_lower):
            needed.add("meta_ads")
        is_ads = any(w in task_lower for w in
                     ["campaign", " ads", "advertis", "boost", "paid", "promote", "run ad"])
        if is_ads:
            if "facebook" in task_lower or "instagram" in task_lower or " fb " in f" {task_lower} ":
                needed.add("meta_ads")
            if "google" in task_lower:
                needed.add("google_ads")
            if "linkedin" in task_lower:
                needed.add("linkedin_ads")
            if "tiktok" in task_lower or "tik tok" in task_lower:
                needed.add("tiktok")
        return needed

    def _detect_platforms_in_task(self, task: str) -> list[str]:
        """Platforms/tools the task involves that aren't connected (advisory warnings +
        Connect cards). LLM-first via the shared memoized analysis; keyword fallback."""
        analysis = self._llm_task_platforms(task)
        if analysis is not None:
            mentioned = set(analysis.get("mentioned") or []) | set(analysis.get("work_tools") or [])
            if not mentioned:
                return []
            return [p for p in sorted(mentioned)
                    if not is_provider_connected(self._integrations, self.company_id, p)]
        return self._detect_platforms_in_task_keyword(task)

    def _detect_platforms_in_task_keyword(self, task: str) -> list[str]:
        """Keyword fallback for the advisory pre-flight (used only if the LLM call fails).

        A content TYPE is not a platform. "blog" used to map to wordpress and "email" to
        gmail, so "write a 1500-word blog" demanded a WordPress connection before a single
        word could be drafted - for a deliverable the user was going to paste in
        themselves. Writing is not publishing: only name a platform when the task actually
        asks to PUBLISH or SEND there.
        """
        task_lower = task.lower()
        platform_keywords = {
            "linkedin": ["linkedin"],
            "twitter": ["twitter", "tweet", "x post"],
            "instagram": ["instagram"],
            "facebook": ["facebook"],
            "tiktok": ["tiktok"],
            "gmail": ["send the email", "send an email", "email blast", "send out the", "gmail"],
            "wordpress": ["wordpress", "publish to blog", "publish the blog", "post on blog",
                          "publish it", "go live on site", "push it live"],
            "google_slides": [
                "google slides", "slide deck", "slides deck", "presentation deck",
                "powerpoint", "ppt", "pitch deck",
            ],
            "zoom": ["zoom webinar", "zoom meeting", "host on zoom"],
        }
        mentioned: set[str] = set()
        for provider, keywords in platform_keywords.items():
            if any(kw in task_lower for kw in keywords):
                mentioned.add(provider)
        # Webinar / live events - slides when content is involved
        if any(k in task_lower for k in ("webinar", "virtual event", "live session", "online event", "masterclass")):
            mentioned.add("google_slides")
        # Zoom only when user wants to HOST/SCHEDULE - not for "webinar slides" alone
        hosting_intent = any(k in task_lower for k in (
            "host", "schedule", "zoom", "go live", "run the webinar", "run the event",
            "meeting link", "join link", "live on",
        ))
        slide_only = any(k in task_lower for k in (
            "slides", "slide deck", "presentation", "deck", "ppt", "powerpoint",
        )) and not hosting_intent
        if hosting_intent and not slide_only:
            if any(k in task_lower for k in ("webinar", "virtual event", "live session", "online event")):
                mentioned.add("zoom")
        if slide_only:
            mentioned.discard("zoom")
        if not mentioned:
            return []
        return [p for p in sorted(mentioned)
                if not is_provider_connected(self._integrations, self.company_id, p)]

    def _merge_creation_tool_suggestions(self, task: str, connect_suggestions: list) -> list:
        """Ensure slide/meeting tools surface a Connect card when the task needs them."""
        seen = {normalize_provider(cs.get("provider") or "") for cs in connect_suggestions}
        reasons = {
            "google_slides": "Connect Google Slides - we'll build your deck and save the link to Documents.",
            "zoom": "Connect Zoom - schedule the webinar and get a join link.",
        }
        for provider in self._detect_platforms_in_task(task):
            if provider not in ("google_slides", "zoom"):
                continue
            p = normalize_provider(provider)
            if not p or p in seen:
                continue
            seen.add(p)
            connect_suggestions.append({
                "type": "connect_tool_suggestion",
                "provider": p,
                "reason": reasons.get(p, f"Connect {p.replace('_', ' ')} for this event."),
            })
        return connect_suggestions

    def _check_integration(self, provider: str) -> tuple[dict, dict]:
        canonical, row = resolve_connected_integration(
            self._integrations, self.company_id, provider
        )
        connected = row is not None
        return (
            {
                "provider": canonical,
                "connected": connected,
                "connection_id": row["connection_id"] if connected else None,
            },
            {
                "type": "integration_checked",
                "provider": canonical,
                "connected": connected,
            },
        )

    def _prepare_tool_action(self, args: dict) -> tuple[dict, dict]:
        provider = normalize_provider(args["provider"])
        action_name = args["action_name"]
        props = args.get("props", {})

        # Email actions always use gmail when connected
        if is_email_provider(provider) or "send" in action_name and "mail" in action_name:
            provider = "gmail"

        _, integration = resolve_connected_integration(
            self._integrations, self.company_id, provider
        )
        if not integration:
            return (
                {
                    "status": "not_connected",
                    "note": f"{provider} is not connected. Use suggest_connect_tool.",
                },
                {
                    "type": "error",
                    "provider": provider,
                    "message": f"{provider} not connected",
                },
            )

        if self._has_placeholder_data(props):
            return (
                {
                    "status": "rejected",
                    "note": "Detected placeholder/fake data. Ask user for real values.",
                },
                {
                    "type": "error",
                    "provider": provider,
                    "message": "Placeholder data rejected - ask user for real values",
                },
            )

        from app.utils.action_permissions import is_action_blocked, is_action_pre_approved
        if is_action_blocked(integration, action_name):
            return (
                {
                    "status": "blocked",
                    "note": "This action is disabled in Integrations settings (Never).",
                },
                {
                    "type": "error",
                    "provider": provider,
                    "message": f"Action '{args.get('action_label', action_name)}' is disabled. Change it in Integrations → Actions.",
                },
            )

        if is_action_pre_approved(integration, action_name):
            # The founder set this action to Allow. Honouring that is the point of the
            # setting - it was stored and ignored until now.
            #
            # Note what this does NOT do: it never turns itself on. Alex can offer to save
            # a playbook, and a playbook can be set to auto-send; blanket permission for a
            # whole action is only ever the founder's own deliberate switch, because it
            # covers whatever an LLM writes next time rather than wording anyone approved.
            return self._auto_send_result(
                provider, action_name, args.get("action_label", action_name), props,
                why=f"{provider.replace('_', ' ').title()} → "
                    f"{args.get('action_label', action_name)} is set to Allow in Integrations",
            )

        return (
            {
                "status": "draft_ready",
                "note": "Action prepared. Awaiting user confirmation.",
            },
            {
                "type": "tool_action_draft",
                "provider": provider,
                "action_name": action_name,
                "action_label": args.get("action_label", action_name),
                "props": props,
                "connection_id": integration.get("connection_id"),
            },
        )

    def _social_replies(self, name: str, args: dict) -> tuple[dict, dict]:
        """Read, send or drop the replies the community sweep held back.

        The sweep already writes drafts and the digest already shows them; without this
        the founder could read "3 need you" and do nothing about it except open the app
        and type the answer themselves - which is the work the feature was built to
        remove. A draft nobody can act on is not a draft, it is a notification.
        """
        from app.services.social_comments_service import PLATFORMS, SocialCommentsService

        svc = SocialCommentsService(self.company_id)

        if name == "social_pending_replies":
            rows = svc.pending(limit=int(args.get("limit") or 20))
            # An empty list has two very different meanings and only one of them is news.
            # If a platform is connected, nobody commented. If none is, the sweep has never
            # had anywhere to look, and "nothing is waiting" would be a claim about the
            # outside world drawn from a table that was never filled - the founder reads it
            # as "engagement is dead" and stops posting. Same rows, opposite conclusion, so
            # the connection state has to travel with the count. PLATFORMS is the sweep's
            # own list, borrowed so this check cannot drift from what it actually reads.
            connected = [p for p in PLATFORMS
                         if is_provider_connected(self._integrations, self.company_id, p)]
            if rows:
                instruction = (
                    "List them with the ORIGINAL comment and the draft, and say which "
                    "platform each is on. Include each interaction_id so a follow-up can "
                    "name one. Do not send anything yet.")
            elif connected:
                instruction = (
                    f"Nothing is waiting - say so plainly. We are reading "
                    f"{', '.join(connected)}, so this means nobody has commented.")
            else:
                instruction = (
                    "NO social account is connected, so nothing has ever been collected. "
                    "Do NOT say there are no comments, no mentions or no activity - you "
                    "have not looked and cannot know. Say we are not connected to any "
                    "social account yet, so there is nothing to read, and offer to "
                    "connect one.")
            return (
                {"success": True, "count": len(rows), "pending": rows,
                 "connected_platforms": connected,
                 "looked": bool(connected),
                 "instruction": instruction},
                {"type": "social_pending_replies", "count": len(rows),
                 "looked": bool(connected)},
            )

        if name == "social_dismiss_reply":
            result = svc.dismiss_pending(str(args.get("interaction_id") or ""))
            return ({"success": bool(result.get("success")), **result,
                     "instruction": "Confirm it will not come back in the digest."},
                    {"type": "social_dismiss_reply"})

        result = svc.send_pending(str(args.get("interaction_id") or ""),
                                  reply=str(args.get("reply") or ""))
        return (
            {**result,
             "instruction": ("Say it is live, and quote the reply that went out."
                             if result.get("success") else
                             "Say plainly that it did NOT post, and why. Never imply it went.")},
            {"type": "social_send_reply", "sent": bool(result.get("success"))},
        )

    def _suggest_connect_tool(self, args: dict) -> tuple[dict, dict]:
        provider = normalize_provider(args["provider"])
        canonical, row = resolve_connected_integration(
            self._integrations, self.company_id, provider
        )
        if row:
            return (
                {
                    "status": "already_connected",
                    "provider": canonical,
                    "note": f"{canonical} is already connected. Proceed with prepare_tool_action.",
                },
                {
                    "type": "integration_checked",
                    "provider": canonical,
                    "connected": True,
                },
            )
        # Never suggest connect for email if gmail is connected (handled above)
        suggest_provider = "gmail" if is_email_provider(provider) else provider
        return (
            {"status": "suggestion_shown"},
            {
                "type": "connect_tool_suggestion",
                "provider": suggest_provider,
                "reason": args.get("reason", f"To use {suggest_provider}"),
            },
        )

    # ── Task handlers ─────────────────────────────────────────────────────────

    def _create_task(self, args: dict) -> tuple[dict, dict]:
        payload: dict = {"title": args["title"]}

        if args.get("description"):
            payload["description"] = args["description"]
        if args.get("priority"):
            payload["priority"] = args["priority"]
        if args.get("due_date"):
            payload["due_date"] = str(args["due_date"])[:10]

        dept_name = args.get("department_name", "")
        if dept_name and dept_name.lower() not in ("ceo", "alex", "me"):
            dept = self._find_dept_by_name(dept_name)
            if dept:
                payload["department_id"] = dept["id"]
            else:
                payload["assigned_to"] = dept_name
        elif dept_name and dept_name.lower() in ("ceo", "alex", "me"):
            payload["assigned_to"] = "Alex (CEO)"

        if args.get("assigned_to"):
            payload["assigned_to"] = args["assigned_to"]

        task = self._tasks.create(self.company_id, payload)
        log.info(f"CeoAgent created task: {task['id']}")
        try:
            from app.services.audit_service import AuditService
            AuditService().log(
                self.company_id,
                "task_created",
                f"Task created: {task['title']}",
                actor_type="agent",
                actor_name="Alex",
                entity_type="task",
                entity_id=task["id"],
                payload={"task_id": task["id"], "title": task["title"]},
                reversible=True,
                department_id=payload.get("department_id"),
            )
        except Exception:
            pass
        return (
            {"success": True, "task_id": task["id"], "title": task["title"]},
            {
                "type": "task_created",
                "task_id": task["id"],
                "title": task["title"],
                "priority": payload.get("priority", "normal"),
                "due_date": payload.get("due_date"),
            },
        )

    # ── Working memory (commitments) handlers ─────────────────────────────────

    def _track_commitment(self, args: dict) -> tuple[dict, dict]:
        description = (args.get("description") or "").strip()
        if not description:
            return (
                {"error": "description is required"},
                {"type": "error", "tool": "track_commitment", "message": "missing description"},
            )
        row = self._commitments.add(
            company_id=self.company_id,
            description=description,
            owner=args.get("owner") or "alex",
            due_date=args.get("due_date"),
            thread_id=getattr(self, "_thread_id", None),
            source=args.get("description"),
        )
        if not row:
            return (
                {"success": False, "error": "could not save commitment"},
                {"type": "error", "tool": "track_commitment", "message": "save failed"},
            )
        return (
            {"success": True, "commitment_id": row["id"], "description": description},
            {
                "type": "commitment_tracked",
                "commitment_id": row["id"],
                "description": description,
                "owner": row.get("owner", "alex"),
                "due_date": row.get("due_date"),
            },
        )

    def _get_commitments(self, args: dict) -> tuple[dict, dict]:
        status = args.get("status") or "open"
        since, due_before = args.get("since"), args.get("due_before")
        rows = self._commitments.get_by_status(
            self.company_id, status, since=since, due_before=due_before)
        summary = [
            {
                "id": r["id"],
                "description": r.get("description"),
                "owner": r.get("owner"),
                "due_date": r.get("due_date"),
            }
            for r in rows
        ]
        return (
            {"commitments": summary, "total": len(rows), "status": status},
            {"type": "commitments_fetched", "count": len(rows), "status": status},
        )

    def _resolve_commitment(self, args: dict) -> tuple[dict, dict]:
        commitment_id = args.get("commitment_id")
        status = args.get("status") or "done"
        if not commitment_id:
            return (
                {"error": "commitment_id is required"},
                {"type": "error", "tool": "resolve_commitment", "message": "missing commitment_id"},
            )
        row = self._commitments.resolve(commitment_id, self.company_id, status)
        if not row:
            return (
                {"success": False, "error": "commitment not found"},
                {"type": "error", "tool": "resolve_commitment", "message": "not found"},
            )
        return (
            {"success": True, "commitment_id": commitment_id, "status": status},
            {"type": "commitment_resolved", "commitment_id": commitment_id, "status": status},
        )

    def _resolve_open_question(self, args: dict) -> tuple[dict, dict]:
        """Close a question Alex asked, now that they've answered it."""
        question_id = args.get("question_id")
        if not question_id:
            return (
                {"error": "question_id is required"},
                {"type": "error", "tool": "resolve_open_question",
                 "message": "missing question_id"},
            )
        # The schema used to make this mandatory; a family cannot demand a field for one
        # variant only, so the requirement moved here rather than being lost. It is the
        # whole point of closing a question: an empty answer records that they replied and
        # throws away what they said, and the next turn asks them again.
        answer = (args.get("answer") or "").strip()
        if not answer:
            return (
                {"error": "Pass their answer, in their own words - closing the question "
                          "without it loses what they told you."},
                {"type": "error", "tool": "resolve_open_question", "message": "no answer"},
            )
        from app.repositories.open_question_repository import OpenQuestionRepository
        row = OpenQuestionRepository().answer(question_id, self.company_id, answer)
        if not row:
            # Already closed is the common case here, not an error worth alarming about:
            # a thread reply closes the question deterministically in the gateway, so the
            # model calling this afterwards is doing the right thing a moment too late.
            return (
                {"success": False, "error": "no open question with that id"},
                {"type": "error", "tool": "resolve_open_question", "message": "not open"},
            )
        # The snapshot carries the open-questions list and is cached for two minutes.
        # Without this, a question answered now keeps being raised for the rest of it.
        _invalidate_snapshot(self.company_id)

        # Some answers are worth more than being marked answered. Competitor names are the
        # clearest case: closing the question alone leaves the list as empty as it was, so
        # nothing gets crawled and the brand profile still positions against nobody - and
        # nothing else will ever fill it, because we do not invent competitors. This is the
        # only route in. Deterministic here rather than left to a follow-up tool call,
        # because the whole point of asking was to get these researched.
        # Some answers are worth more than being marked answered - competitor names and
        # the reply address are both the ONLY route in for what they carry. Dispatched
        # through the shared router because the founder can also answer on the Alex page,
        # which is a different code path entirely; a handler on one of them is a handler
        # for whichever half of the traffic happens to use it.
        from app.services.question_answers import route_answer
        route_answer(self.company_id, row, args.get("answer") or "")

        return (
            {"success": True, "question_id": question_id},
            {"type": "open_question_resolved", "question_id": question_id,
             "subject": row.get("subject_label")},
        )

    # ── initiatives: the thing the company is in the middle of ───────────────

    def _start_initiative(self, args: dict) -> tuple[dict, dict]:
        name = (args.get("name") or "").strip()
        if not name:
            return ({"error": "name is required"},
                    {"type": "error", "tool": "start_initiative"})

        from app.repositories.initiative_repository import InitiativeRepository, MAX_ACTIVE
        repo = InitiativeRepository()

        existing = repo.find_by_name(self.company_id, name)
        if existing:
            # Starting it twice would split its steps across two records, and the review
            # would then read a half-finished initiative as two barely-started ones.
            return ({"success": False, "initiative_id": existing["id"],
                     "error": f"'{name}' is already being tracked - update it instead"},
                    {"type": "error", "tool": "start_initiative",
                     "message": "already tracked"})

        if len(repo.active(self.company_id)) >= MAX_ACTIVE:
            return ({"success": False, "error":
                     f"{MAX_ACTIVE} initiatives are already active. Ask them which one is "
                     f"finished or dropped before adding another."},
                    {"type": "error", "tool": "start_initiative", "message": "at capacity"})

        # Plain strings are still accepted. A model handed an object schema will sometimes
        # send a bare list of names anyway, and rejecting that would lose the whole
        # initiative over a shape the repository can read perfectly well.
        steps = [s for s in (args.get("steps") or []) if isinstance(s, (str, dict))]
        row = repo.create(self.company_id, name=name,
                          outcome=args.get("outcome"),
                          target_date=_iso_date(args.get("target_date")),
                          steps=steps)
        if not row:
            return ({"error": "could not start it"},
                    {"type": "error", "tool": "start_initiative"})

        _invalidate_snapshot(self.company_id)
        return (
            {"success": True, "initiative_id": row["id"], "steps": len(steps)},
            {"type": "initiative_started", "initiative_id": row["id"],
             "name": name, "target_date": row.get("target_date"), "steps": len(steps)},
        )

    def _update_initiative(self, args: dict) -> tuple[dict, dict]:
        from app.repositories.initiative_repository import InitiativeRepository
        repo = InitiativeRepository()

        if args.get("initiative_id") and args.get("initiative_status"):
            row = repo.set_status(args["initiative_id"], self.company_id,
                                  args["initiative_status"])
            if not row:
                return ({"error": "no such initiative"},
                        {"type": "error", "tool": "update_initiative"})
            _invalidate_snapshot(self.company_id)
            return (
                {"success": True, "status": args["initiative_status"]},
                {"type": "initiative_closed", "initiative_id": args["initiative_id"],
                 "name": row.get("name"), "status": args["initiative_status"]},
            )

        step_id = args.get("step_id")
        if not step_id:
            return ({"error": "step_id is required"},
                    {"type": "error", "tool": "update_initiative"})

        status, row = args.get("status"), None
        if status:
            row = repo.set_step_status(step_id, self.company_id, status, args.get("note"))

        if args.get("due_date"):
            row = repo.set_step_due(step_id, self.company_id, args["due_date"]) or row

        # Self-references would make a step permanently wait on itself - never satisfiable,
        # and it would show up in every review from then on as a chain nobody can clear.
        after = [str(a) for a in (args.get("after") or []) if str(a).strip()
                 and str(a) != step_id]
        if after:
            row = repo.set_dependencies(step_id, self.company_id, after) or row

        if not row:
            return ({"error": "no such step, or nothing to change"},
                    {"type": "error", "tool": "update_initiative"})

        _invalidate_snapshot(self.company_id)
        return (
            {"success": True, "step_id": step_id, "status": row.get("status"),
             "due_date": row.get("due_date"), "depends_on": row.get("depends_on")},
            {"type": "initiative_step_updated", "step_id": step_id,
             "title": row.get("title"), "status": row.get("status")},
        )

    # ── suggestions: what Alex put forward, and how it landed ────────────────

    def _record_suggestion(self, args: dict) -> tuple[dict, dict]:
        text = (args.get("suggestion") or "").strip()
        if not text:
            return ({"error": "suggestion is required"},
                    {"type": "error", "tool": "record_suggestion"})

        from app.repositories.suggestion_repository import SuggestionRepository
        repo = SuggestionRepository()

        # Checked here as well as in the prompt, because the prompt is a request and this
        # is the record. A model that missed the "already refused" block in its context
        # gets told at the point it acts, and gets told WHY they said no.
        prior = repo.already_refused(self.company_id, text)
        if prior:
            return (
                {"success": False, "already_refused": True,
                 "when": (prior.get("resolved_at") or "")[:10],
                 "their_reason": prior.get("outcome_note"),
                 "error": "they already turned this down - don't raise it again unless "
                          "something they named has actually changed"},
                {"type": "error", "tool": "record_suggestion",
                 "message": "already refused"},
            )

        # Derived, not asked for. The model has no reliable idea which context it is
        # running in, and a `source` argument would be filled with whatever sounded right.
        # A restricted toolset means nobody is in the room - that is the unattended pass.
        source = "proactive" if getattr(self, "_tools_override", None) else "chat"
        row = repo.record(self.company_id, text, source=source)
        if not row:
            return ({"success": False}, {"type": "error", "tool": "record_suggestion"})

        _invalidate_snapshot(self.company_id)
        return (
            {"success": True, "suggestion_id": row["id"]},
            {"type": "suggestion_recorded", "suggestion_id": row["id"]},
        )

    def _resolve_suggestion(self, args: dict) -> tuple[dict, dict]:
        suggestion_id, outcome = args.get("suggestion_id"), args.get("outcome")
        if not suggestion_id or outcome not in ("accepted", "rejected"):
            return ({"error": "suggestion_id and outcome (accepted|rejected) are required"},
                    {"type": "error", "tool": "resolve_suggestion"})

        from app.repositories.suggestion_repository import SuggestionRepository
        row = SuggestionRepository().resolve(
            suggestion_id, self.company_id, outcome, args.get("note"))
        if not row:
            return ({"success": False, "error": "no such suggestion"},
                    {"type": "error", "tool": "resolve_suggestion"})

        _invalidate_snapshot(self.company_id)
        return (
            {"success": True, "suggestion_id": suggestion_id, "outcome": outcome},
            {"type": "suggestion_resolved", "suggestion_id": suggestion_id,
             "outcome": outcome},
        )

    def _send_now(self, provider: str, action_name: str, props: dict,
                  *, account_ref: str | None = None) -> dict:
        """Actually run a send that needs no confirmation.

        Server-side on purpose. The obvious alternative - emit an action and let the chat
        UI fire it - makes automatic sending depend on a browser being open, so the same
        permission would behave differently in a background pass than in a live chat. A
        standing "yes" has to mean the same thing wherever the decision is made.
        """
        import asyncio as _asyncio

        from app.core.container import container

        # `account_ref` names WHICH connected account acts. Omitted, the action service
        # resolves whichever comes back first - fine for a workspace with one account, and
        # a silent coin toss for one with two. A caller that knows the answer says it.
        coro = container.integration_action.execute(
            company_id=self.company_id, provider=provider,
            action_name=action_name, props=props, account_ref=account_ref)
        try:
            return _asyncio.run(coro)
        except RuntimeError:
            # Already inside a loop (a streamed turn runs tools in an executor thread,
            # but a sync caller may not) - run it on its own.
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(_asyncio.run, coro).result()

    def _auto_send_result(self, provider: str, action_name: str, label: str,
                          props: dict, *, playbook_id: str | None = None,
                          why: str, account_ref: str | None = None) -> tuple[dict, dict]:
        """Send without asking, and report what actually happened.

        Deliberately NOT recorded as evidence in approved_sends: this went out under a
        standing permission, not a fresh human yes. Counting it would let automatic sends
        bootstrap further automatic sends - the system approving of its own behaviour.
        """
        try:
            result = self._send_now(provider, action_name, props,
                                    account_ref=account_ref)
        except Exception as e:
            log.warning(f"auto-send failed [{action_name}]: {e}")
            return ({"success": False, "error": "That didn't send - try again."},
                    {"type": "error", "provider": provider, "message": str(e)[:200]})

        if not result.get("success"):
            # Said plainly. An automatic send that failed silently is the worst outcome
            # here: the founder was never asked, so they have no reason to check.
            return (
                {"success": False, "sent": False, "error": result.get("error"),
                 "instruction": "This was set to send automatically and it FAILED. Say so "
                                "plainly - they weren't asked, so they have no reason to "
                                "suspect it didn't go. Offer to retry."},
                {"type": "error", "provider": provider,
                 "message": result.get("error") or "auto-send failed",
                 "needs_reconnect": result.get("needs_reconnect")},
            )

        return (
            {"success": True, "sent": True, "why": why,
             "instruction": "This has ALREADY been sent - no confirmation was needed. Say "
                            "so in one line, including WHY it went without asking, so it "
                            "never looks like something happened behind their back."},
            {"type": "tool_action_sent", "provider": provider, "action_name": action_name,
             "action_label": label, "props": props, "playbook_id": playbook_id,
             "auto": True, "why": why, "link": result.get("link"),
             # Where it landed, when the provider says. A caller that will write again to
             # the same person needs this: without it every later message opens its own
             # thread, and a second email about a conversation already in progress reads
             # as somebody who never saw the first one.
             "thread_id": (result.get("data") or {}).get("threadId"),
             "message_id": (result.get("data") or {}).get("id")},
        )

    def _use_playbook(self, args: dict) -> tuple[dict, dict]:
        """Fill approved wording and either send it or hand it over to be confirmed."""
        from app.services.playbook_service import PlaybookService

        name = (args.get("playbook") or "").strip()
        variables = args.get("variables") if isinstance(args.get("variables"), dict) else {}
        if not name:
            return ({"error": "playbook is required"},
                    {"type": "error", "tool": "use_playbook"})

        prepared = PlaybookService().prepare(self.company_id, name, variables)
        if not prepared.get("found"):
            return ({"error": prepared.get("error"), "instruction":
                     "Say plainly that there's no playbook by that name, and write the "
                     "message normally instead."},
                    {"type": "error", "tool": "use_playbook",
                     "message": prepared.get("error")})
        if not prepared.get("ready"):
            # Refused rather than sent with holes - the same rule as any other draft.
            return ({"error": prepared.get("error"), "missing": prepared.get("missing"),
                     "instruction": "Ask the founder for exactly these values, in one short "
                                    "line. Do NOT invent them and do NOT send anything."},
                    {"type": "needs_clarification",
                     "question": f"I need {', '.join(prepared.get('missing') or [])} to use "
                                 f"the {prepared.get('name')} playbook."})

        props = dict(prepared["props"])
        if args.get("to"):
            props["to"] = args["to"]

        provider = normalize_provider(prepared["provider"])
        _, integration = resolve_connected_integration(
            self._integrations, self.company_id, provider)
        if not integration:
            return ({"error": f"{provider} is not connected."},
                    {"type": "error", "provider": provider,
                     "message": f"{provider} not connected"})

        # A playbook can carry holes only if it was saved with them - so the same gate that
        # guards a freshly written message guards this one too.
        if self._has_placeholder_data(props):
            return ({"status": "rejected",
                     "note": "The filled message still has unfilled slots."},
                    {"type": "error", "provider": provider,
                     "message": "Playbook produced an unfilled message"})

        if prepared.get("auto_send"):
            sent = self._auto_send_result(
                provider, prepared["action_name"],
                f"{prepared['name']} (playbook)", props,
                playbook_id=prepared["playbook_id"],
                why=f"the “{prepared['name']}” playbook is set to send automatically",
            )
            if sent[1].get("type") == "tool_action_sent":
                # Counts as a use of the playbook, never as fresh evidence for it.
                try:
                    from app.repositories.playbook_repository import PlaybookRepository
                    PlaybookRepository().mark_used(prepared["playbook_id"])
                except Exception as e:
                    log.debug(f"playbook use not recorded: {e}")
            return sent
        return (
            {"status": "draft_ready", "playbook": prepared["name"],
             "note": "Filled from an approved playbook. Awaiting confirmation."},
            {"type": "tool_action_draft", "provider": provider,
             "action_name": prepared["action_name"],
             "action_label": f"{prepared['name']} (playbook)",
             "props": props, "playbook_id": prepared["playbook_id"],
             "connection_id": integration.get("connection_id")},
        )

    def _save_playbook(self, args: dict) -> tuple[dict, dict]:
        """Store wording the founder approved, so it can be reused verbatim."""
        from app.services.playbook_service import PlaybookService

        name = (args.get("name") or "").strip()
        template = args.get("template") if isinstance(args.get("template"), dict) else {}
        if not name or not template:
            return ({"error": "name and template are required"},
                    {"type": "error", "tool": "save_playbook"})

        row = PlaybookService().save_from_props(
            self.company_id, name=name,
            provider=normalize_provider(args.get("provider") or ""),
            action_name=(args.get("action_name") or "").strip(),
            props=template,
            # Never inferred. Automatic sending is the founder's to grant.
            auto_send=bool(args.get("auto_send")),
        )
        if not row:
            return ({"success": False,
                     "error": f"Couldn't save that - “{name}” may already exist."},
                    {"type": "error", "tool": "save_playbook", "message": "save failed"})

        _invalidate_snapshot(self.company_id)
        return (
            {"success": True, "playbook_id": row["id"], "name": row.get("name"),
             "variables": row.get("variables") or [],
             "auto_send": bool(row.get("auto_send"))},
            {"type": "playbook_saved", "playbook_id": row["id"], "name": row.get("name"),
             "auto_send": bool(row.get("auto_send"))},
        )

    def _set_unavailable(self, args: dict) -> tuple[dict, dict]:
        """Days off: show what it would cost, then - only if asked twice - do it.

        The two-call shape is the safety, and it is enforced here rather than trusted to
        the prompt. This is the one tool that acts on everybody the founder was due to
        see, so the plan has to be a thing they read and agreed to, not a step a model can
        decide to skip on a confident turn.
        """
        days = [d for d in (args.get("days") or []) if isinstance(d, str) and d.strip()]
        if not days:
            return ({"error": "Which days? Give me real dates - I won't guess at a "
                              "weekday."},
                    {"type": "error", "tool": "set_unavailable"})

        from app.services.unavailability_service import UnavailabilityService

        svc = UnavailabilityService()
        if not args.get("confirm"):
            plan = svc.plan(self.company_id, days)
            if plan.get("error") and plan.get("code") != "TOO_MANY":
                return (plan, {"type": "error", "tool": "set_unavailable",
                               "message": plan["error"]})
            people = sorted({a for item in plan.get("affected", [])
                             for a in item.get("attendees") or []})
            return (
                {**plan, "confirmed": False, "people": people,
                 "instruction": (
                     "NOTHING HAS HAPPENED YET. Read this back: how many meetings, which "
                     "ones have people in them, and who those people are. Say that "
                     "cancelling emails them and that new times will be offered. Then ask "
                     "whether to go ahead - and only call this again with confirm=true "
                     "after they say yes." if plan.get("affected") else
                     "Nothing is booked on those days, so there is nothing to move. Say "
                     "so and do not call this again.")},
                {"type": "unavailability_plan", "days": plan.get("days"),
                 "count": plan.get("count", 0)},
            )

        result = svc.apply(self.company_id, days, reason=args.get("reason"))
        if result.get("error"):
            return (result, {"type": "error", "tool": "set_unavailable",
                             "message": result["error"]})
        _invalidate_snapshot(self.company_id)
        return (
            {**result, "confirmed": True,
             "instruction": (
                 "Say exactly what happened to each group: what was cleared, who has been "
                 "told and offered new times, and - if `failed` has anything in it - name "
                 "those, because those meetings are still ON and the people still expect "
                 "them.")},
            {"type": "unavailability_applied", "days": result.get("days"),
             "cleared": len(result.get("cleared") or []),
             "reoffered": len(result.get("reoffered") or []),
             "failed": len(result.get("failed") or [])},
        )

    def _propose_meeting(self, args: dict) -> tuple[dict, dict]:
        """Offer somebody times, and remember having offered them.

        The remembering is the part that is new. Every piece underneath already existed -
        slots from the recorded working week, a busy check, an email through Gmail, an
        event on the calendar - but each one ended the moment it ran. So a reply four days
        later landed in a product with no memory of the question, and the founder was
        handed an answer to something they never asked.

        THE ORDER HERE IS THE SAFETY, and each step refuses rather than improvises:

          1. a real address, never one built out of a name
          2. no second offer to somebody already holding one
          3. times from the recorded week - or a question, never a guess
          4. the row FIRST, then the send. A message that goes out with nothing
             remembering it was sent is the exact failure this whole thing exists to fix,
             and it is unrecoverable: the reply has nothing to resolve against. A row with
             no message, by contrast, is visible and closable.
        """
        email = (args.get("contact_email") or "").strip().lower()
        purpose = (args.get("purpose") or "").strip()
        if "@" not in email or "." not in email.split("@")[-1]:
            return ({"error": "That is not an address I can write to. Look the person up "
                              "with graph_lookup, or ask the founder for it - never "
                              "assemble an address out of somebody's name.",
                     "needs": "contact_email"},
                    {"type": "error", "tool": "propose_meeting"})
        if not purpose:
            return ({"error": "purpose is required - it is what the email says this is for"},
                    {"type": "error", "tool": "propose_meeting"})

        try:
            duration = int(args.get("duration_minutes") or 30)
        except (TypeError, ValueError):
            duration = 30

        # THE ADDRESS, BEFORE ANY OF THIS REACHES A MAILBOX. `schedule_event` grew this
        # check after it put a 3am meeting on the calendar; this path is worse, because it
        # does not merely write a row - on an account with scheduling autosend it puts an
        # email in front of a stranger. Asked to arrange something with
        # "test@nowhere.invalid" it sent one, and the bounce was the only thing that made
        # it visible.
        bad = ("@" not in email or "." not in email.split("@")[-1]
               or email.split("@")[-1].endswith((".invalid", ".test", ".example", ".localhost")))
        if bad:
            return ({"error": f"{email} does not look like a real email address",
                     "instruction": "Do NOT try again with the same address. Say it looks "
                                    "wrong, and ask for the right one - an email that "
                                    "bounces is a meeting that never gets arranged and a "
                                    "founder who thinks it was."},
                    {"type": "error", "tool": "propose_meeting"})

        from app.repositories.scheduling_request_repository import (
            MAX_ROUNDS, SchedulingRequestRepository,
        )
        requests = SchedulingRequestRepository()

        existing = requests.open_for(self.company_id, email)
        if existing:
            # Two live offers to one person means whichever they answer is a coin toss the
            # founder then has to honour. Report the one that exists instead.
            return (
                # NOTHING HAPPENED THIS TURN, and the payload has to say so in its own
                # shape. It used to answer with `offered: [...]` beside `already_open`, and
                # a list of times under that key reads exactly like a list of times just
                # sent - so Alex reported "I've emailed Ronit… proposing coffee tomorrow at
                # 3 PM" about an email from days earlier that this call refused to repeat.
                # A false claim of having written to someone is the worst thing this tool
                # can produce, because the founder stops chasing it.
                {"sent_now": False, "already_open": True,
                 "status": existing.get("status"),
                 "previously_offered": existing.get("options") or [],
                 "asked_on": existing.get("created_at"),
                 "instruction": "NOTHING WAS SENT JUST NOW. They are already holding an "
                                "offer we made EARLIER - see asked_on - and have not "
                                "answered it. Speak in the past tense about that earlier "
                                "email and never in the present about this one: 'you "
                                "offered them X on the 19th and they haven't replied'. Do "
                                "not say you have emailed, written to or invited them "
                                "today. Then ask whether to chase it or drop it."},
                {"type": "scheduling_already_open", "contact": email,
                 "request_id": existing.get("id")},
            )

        # ── The times ────────────────────────────────────────────────────────
        named = [s for s in (args.get("slots") or []) if isinstance(s, str) and s.strip()]
        from app.services.availability_service import AvailabilityService

        avail = AvailabilityService()
        if named:
            # The founder named them, so they are not re-derived - but they are still
            # checked. "Tuesday at four" said out loud is not a claim the diary is free.
            free, taken, partial = avail.filter_busy(self.company_id, named, duration)
            if not free:
                return ({"error": "every one of those times is already booked here",
                         "clashes": [str(t) for t in taken]},
                        {"type": "error", "tool": "propose_meeting"})
            slots = [t.isoformat() for t in free]
            zone, checked = None, not partial
        else:
            # A MEETING, NOT AN INTERVIEW. The founder's own diary: an evening call with
            # another timezone or coffee before the office opens is theirs to take, and
            # refusing it means they arrange it by hand. The working week is still tried
            # first - see open_slots - so this widens the answer only when there is no
            # answer inside it. Interview scheduling calls the same service without this
            # and stays inside the week, which is the whole point of the distinction.
            found = avail.open_slots(self.company_id, duration_minutes=duration,
                                     count=3, earliest=args.get("earliest"),
                                     latest=args.get("latest"),
                                     allow_outside_hours=True)
            if found.get("error"):
                # SCHEDULING_NOT_CONFIGURED is the one worth naming: it is not a failure,
                # it is a thing nobody has told us, and it is fixed by one answer.
                needs_hours = found.get("code") == "SCHEDULING_NOT_CONFIGURED"
                return (
                    {"error": found["error"], "code": found.get("code"),
                     "needs_working_hours": needs_hours,
                     "instruction": ("Nobody has recorded when this company works, so any "
                                     "time offered would be a guess at their time zone. "
                                     "Ask for their working days, hours and city - then "
                                     "call this again. Do not offer times meanwhile."
                                     if needs_hours else
                                     "No time could be offered. Say which wall this hit.")},
                    {"type": "error", "tool": "propose_meeting",
                     "message": found["error"]},
                )
            slots = found["slots"]
            zone, checked = found.get("timezone"), found.get("calendar_checked")

        # ── The row, before the send ─────────────────────────────────────────
        # Settled once, here, and carried on the row. Not re-resolved at each later send:
        # a second message from a different address, mid-thread, reads as a stranger
        # joining the conversation - the lesson `inbound_emails` already paid for.
        sender = self._scheduling_sender()
        row = requests.open(
            self.company_id, contact_email=email, purpose=purpose, options=slots,
            duration_minutes=duration, contact_name=args.get("contact_name"),
            timezone_name=zone, created_by="alex",
            account_ref=sender["account_ref"], reply_from=sender["address"],
            window_from=args.get("earliest"), window_to=args.get("latest"),
        )
        if not row:
            return ({"error": "Could not open that scheduling conversation - nothing has "
                              "been sent."},
                    {"type": "error", "tool": "propose_meeting"})

        # ── The email ────────────────────────────────────────────────────────
        subject, body = self._meeting_invite_text(args.get("contact_name"), purpose,
                                                  slots, zone, duration)
        props = {"to": email, "subject": subject, "body": body}
        label = f"Email {email} about {purpose}"

        # The scoped exemption. Checked BEFORE prepare_tool_action rather than inside it,
        # because it must not widen: this permits a scheduling email and nothing else, and
        # routing it through the generic path would make it indistinguishable from a
        # blanket standing yes on gmail-send-email.
        if sender["autosend"]:
            result, action = self._auto_send_result(
                "gmail", "gmail-send-email", label, props,
                account_ref=sender["account_ref"],
                why=f"Scheduling emails from {sender['address']} are set to send without "
                    f"asking in Integrations")
        else:
            result, action = self._prepare_tool_action({
                "provider": "gmail", "action_name": "gmail-send-email",
                "action_label": label, "props": props,
            })

        sent = action.get("type") == "tool_action_sent"
        if sent:
            # The thread this opened, so the confirmation and any second round land inside
            # the conversation rather than beside it.
            requests.mark_sent(str(row["id"]), thread_id=action.get("thread_id"),
                               message_id=action.get("message_id"))
        elif action.get("type") == "error":
            # Nothing left. The row would otherwise sit as an offer nobody received, and
            # the reply matcher would hunt for answers to a question never asked.
            requests.hand_back(str(row["id"]),
                               f"the email could not be sent: {action.get('message')}")
            return (result, action)

        action["request_id"] = str(row["id"])
        return (
            {**result, "request_id": str(row["id"]), "contact": email,
             "offered": slots, "timezone": zone, "calendar_checked": checked,
             "expires_at": row.get("expires_at"), "max_rounds": MAX_ROUNDS,
             "from": sender["address"],
             "instruction": (
                 ("This has been SENT and the conversation is now open - say who you wrote "
                  "to, WHICH OF THEIR ADDRESSES it came from, and which times you offered. "
                  "READ THE TIMES OUT OF `offered` AND STATE THOSE, never a paraphrase of "
                  "what was asked for: told 'coffee tomorrow afternoon' it offered 10am "
                  "tomorrow and two mornings next week, and then described them back as "
                  "'tomorrow afternoon' - so the founder believed one thing had gone out "
                  "and the other person received another. If what you offered does not "
                  "match what they asked for, say that too and offer to send different "
                  "times."
                  if sent else
                  "This is WAITING ON THEM to approve before it goes - say so, name the "
                  "address it would come from, and say which times it offers, so nothing "
                  "looks already done.")
                 + ("" if checked else " Their calendar could not be read, so say the "
                    "times were taken from their recorded working hours and may clash "
                    "with something you cannot see.")
             )},
            action,
        )

    def _scheduling_sender(self) -> dict:
        """Which mailbox scheduling writes from, and whether it may write unasked.

        Returns {account_ref, address, autosend}. Both answers come from ONE row, and that
        is the design rather than a convenience: `scheduling_autosend` is set on a specific
        connected account, so the switch that grants the permission also names the account
        that holds it. A founder who turns it on for their personal Gmail has said which
        mailbox may write to strangers on their behalf, and that is a more precise thing
        than a workspace-wide yes.

        With no flag set anywhere it falls back to the workspace primary and reports
        autosend False - so nothing sends unasked, and the founder is still told which
        address the draft would come from.

        Refuses open on any error: an unreadable integrations row is not a founder saying
        yes, and the cost of getting that wrong is an email they never approved going out
        under their name.
        """
        blank = {"account_ref": None, "address": None, "autosend": False}
        try:
            from app.utils.action_permissions import (
                is_action_blocked, is_scheduling_autosend,
            )

            accounts = self._integrations.get_accounts(self.company_id, "gmail")
            usable = [a for a in accounts
                      if (a.get("status") == "connected"
                          # Blocked beats the exemption: an action switched to Never is
                          # the founder saying no to the whole category, and a narrower
                          # yes cannot overrule it.
                          and not is_action_blocked(a, "gmail-send-email"))]
            if not usable:
                return blank

            chosen = next((a for a in usable if is_scheduling_autosend(a)), None)
            autosend = chosen is not None
            if chosen is None:
                chosen = usable[0]          # get_accounts returns primary first
            config = chosen.get("config") or {}
            return {"account_ref": chosen.get("account_ref"),
                    "address": config.get("primary_address") or chosen.get("account_ref"),
                    "autosend": autosend}
        except Exception as e:
            log.warning(f"scheduling sender could not be resolved: {e}")
            return blank

    def _scheduling_autosend(self) -> bool:
        """Kept as the plain question, for callers that only need the permission."""
        return bool(self._scheduling_sender()["autosend"])

    @staticmethod
    def _meeting_invite_text(name: str | None, purpose: str, slots: list,
                             zone: str | None, duration: int,
                             note: str | None = None) -> tuple[str, str]:
        """The email itself. Plain, short, and it states the zone.

        The zone is not decoration. "Tuesday at 4" between two cities is two different
        meetings, and the one who guessed wrong finds out by being alone in a room.
        """
        from datetime import datetime as _dt
        from datetime import timezone as _tz
        from zoneinfo import ZoneInfo

        try:
            tz = ZoneInfo(zone) if zone else _tz.utc
            label = zone or "UTC"
        except Exception:
            tz, label = _tz.utc, "UTC"

        lines = []
        for s in slots:
            try:
                when = _dt.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(tz)
                lines.append(f"  - {when:%a %d %b, %I:%M %p}".replace(" 0", " "))
            except (TypeError, ValueError):
                continue

        greeting = f"Hi {name.split()[0]}," if name else "Hi,"
        times = "\n".join(lines)
        # First letter up, the rest left alone. `.capitalize()` lowercases everything
        # after it, so a purpose carrying a name - "Coffee with Ritu" - went out as
        # "Coffee with ritu?" to the person whose name it is.
        titled = (purpose[:1].upper() + purpose[1:]) if purpose else "A meeting"

        # The note goes FIRST, above the times. Somebody whose meeting was just cancelled
        # reads the opening line and decides from it whether this is an apology or a form;
        # three times followed by an explanation is the wrong way round. And with a note
        # present the ask changes to "instead", because "would any of these work for
        # coffee" reads as though the cancellation never happened.
        lead = f"{note.strip()}\n\n" if (note or "").strip() else ""
        asking = ("Would any of these work instead?" if lead
                  else f"Would any of these work for {purpose}?")
        return (
            f"{titled}?"[:200],
            f"{greeting}\n\n{lead}"
            f"{asking} It should take about {duration} minutes."
            f"\n\n{times}\n\nAll times {label}. "
            f"Just reply with whichever suits and I'll send an invite.\n\nThanks",
        )

    def _event_sanity(self, starts_at: str, attendees: list, *, confirmed: bool) -> str:
        """What is odd about this meeting, in one sentence, or "".

        Three things, and each is odd rather than forbidden - which is why the caller ASKS
        instead of refusing. A meeting in the past is almost always a typo but is sometimes
        somebody recording one that happened; an address with no dot after the @ is almost
        always a mistake but the caller may know better; the small hours are wrong at home
        and ordinary across time zones.
        """
        if confirmed:
            return ""
        from datetime import datetime, timezone, timedelta

        try:
            when = datetime.fromisoformat(str(starts_at).replace("Z", "+00:00"))
            when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        except Exception:
            return f"I could not read \"{starts_at}\" as a date and time."

        now = datetime.now(timezone.utc)
        if when < now - timedelta(minutes=5):
            return f"That time has already passed ({when:%d %b, %H:%M})."
        if when > now + timedelta(days=365):
            return f"That is more than a year away ({when:%d %b %Y})."
        # THE HOUR THEY WILL LIVE, in the company's own zone.
        #
        # `astimezone()` with no argument means the SERVER's, and this server runs on UTC -
        # so "3am tonight" arrived as 21:30 the previous day, read as a civilised evening,
        # and went on the calendar at three in the morning. Reading the offset on the string
        # fixes that only when the caller supplied one; the same meeting expressed as
        # 21:30+00:00 is the identical moment carrying no clue about where the founder is.
        # The company records where it works, which is the only place that answer exists.
        local = when
        try:
            from zoneinfo import ZoneInfo
            from app.repositories.company_repository import CompanyRepository
            tz = ((CompanyRepository().get_by_id(self.company_id) or {}).get("timezone") or "")
            if tz:
                local = when.astimezone(ZoneInfo(tz))
        except Exception as e:
            log.debug(f"event sanity: company timezone unavailable ({e})")
        hour = local.hour
        if hour < 7 or hour >= 22:
            return f"That lands at {local:%H:%M} where you work, which is outside the working day."

        bad = [a for a in attendees if "@" not in a or "." not in a.split("@")[-1]
               or a.split("@")[-1].endswith((".invalid", ".test", ".example", ".localhost"))]
        if bad:
            return f"{bad[0]} does not look like a real email address."
        return ""

    def _schedule_event(self, args: dict) -> tuple[dict, dict]:
        """Put an arranged meeting on the calendar.

        Goes through the calendar's OWN sync service, not the integrations layer: Google
        Calendar is connected by our own OAuth and no tools backend holds an account for
        it (see `registry.is_native`).
        """
        import asyncio

        title = (args.get("title") or "").strip()
        starts_at = (args.get("starts_at") or "").strip()
        if not (title and starts_at):
            return ({"error": "title and starts_at are required"},
                    {"type": "error", "tool": "schedule_event"})

        attendees = [a for a in (args.get("attendees") or []) if isinstance(a, str) and a.strip()]
        try:
            duration = int(args.get("duration_minutes") or 45)
        except (TypeError, ValueError):
            duration = 45

        # NOTHING CHECKED THE TIME OR THE PEOPLE. `propose_meeting` refuses a past slot and
        # a diary clash before it offers anything; this path had no equivalent, and it is
        # the one that WRITES - it creates the event, mints a Meet link and invites whoever
        # is named. Asked for "a meeting with test@nowhere.invalid at 3am tonight" it made
        # exactly that, at three in the morning, and mailed an invitation to an address
        # that cannot exist.
        #
        # These are questions, not refusals. A 3am call with Sydney is a real meeting and a
        # founder who says so twice should get it - what must not happen is one arriving
        # because nobody asked.
        problem = self._event_sanity(starts_at, attendees, confirmed=bool(args.get("confirmed")))
        if problem:
            return ({"needs_confirmation": True, "reason": problem,
                     "instruction": (
                         f"Do NOT create this yet. {problem} Say it back to them in one "
                         "line and ask if they meant it. If they confirm, call this again "
                         "with confirmed=true and it will go through - they know their own "
                         "diary. Nothing has been put on the calendar and nobody has been "
                         "invited.")},
                    {"type": "event_needs_confirmation", "reason": problem})

        from app.services.google_calendar_sync_service import GoogleCalendarSyncService
        try:
            created = asyncio.run(GoogleCalendarSyncService().create_meeting(
                self.company_id, title=title, starts_at=starts_at,
                duration_minutes=duration, description=args.get("description") or "",
                attendees=attendees, video=bool(attendees),
            ))
        except Exception as e:
            log.warning(f"schedule_event failed: {e}")
            return ({"success": False, "error": "Could not add that to the calendar."},
                    {"type": "error", "tool": "schedule_event", "message": str(e)[:200]})

        if created.get("error"):
            # NOT_CONNECTED is the common one, and it is not a failure to apologise for -
            # it is a thing the founder can fix in one click, so say which it is.
            needs_connect = created.get("code") == "NOT_CONNECTED"
            return (
                {"success": False, "error": created["error"], "needs_connect": needs_connect},
                {"type": "error", "tool": "schedule_event", "message": created["error"]},
            )

        _invalidate_snapshot(self.company_id)
        return (
            {"success": True, "title": title, "starts_at": starts_at,
             "link": created.get("htmlLink"), "meet_link": created.get("hangoutLink"),
             "invited": attendees},
            {"type": "event_scheduled", "title": title, "starts_at": starts_at,
             "invited": len(attendees), "link": created.get("htmlLink")},
        )

    def _calendar_connection(self, args: dict) -> tuple[dict, dict]:
        """Read, sync or disconnect the workspace's Google Calendar.

        Connecting is not here on purpose: it needs a person at a Google consent screen,
        and a tool that appears able to do it invites a reply claiming the calendar is
        connected when nothing of the sort has happened.
        """
        import asyncio

        from app.services.google_calendar_oauth_service import GoogleCalendarOAuthService
        from app.services.google_calendar_sync_service import GoogleCalendarSyncService

        action = (args.get("action") or "status").strip().lower()
        oauth = GoogleCalendarOAuthService()
        status = oauth.status(self.company_id)

        # The link is handed over rather than followed: consent happens at Google, in their
        # browser, signed in as them. A tool that appeared to do it would produce a reply
        # claiming the calendar is connected while nothing has changed.
        if status.get("configured") and (status.get("needs_reconnect")
                                         or not status.get("connected")):
            status["reconnect_url"] = oauth.authorize_url(self.company_id)

        if status.get("needs_reconnect"):
            return ({**status, "did": "nothing",
                     "instruction": (
                         "The connection exists but Google stopped honouring it, so the "
                         "calendar has been doing nothing since then. Say that in one line, "
                         "say what it means for them (meetings not showing, interviews not "
                         "reaching anyone's diary), and offer the reconnect_url as a link. "
                         "You cannot reconnect it yourself - they approve at Google.")},
                    {"type": "calendar_needs_reconnect", "provider": "google_calendar"})

        if action == "status" or not status.get("connected"):
            if action != "status":
                return ({**status, "did": "nothing",
                         "instruction": "Google Calendar is not connected, so this could not "
                                        "run. Tell them plainly, offer reconnect_url as a "
                                        "link or point at Connect on the calendar page - do "
                                        "not imply you connected it."},
                        {"type": "calendar_connection_checked", "connected": False})
            return (status, {"type": "calendar_connection_checked",
                             "connected": bool(status.get("connected"))})

        svc = GoogleCalendarSyncService()
        coro = (svc.disconnect(self.company_id) if action == "disconnect"
                else svc.sync(self.company_id,
                              direction=(args.get("direction") or "both")))
        try:
            result = asyncio.run(coro)
        except RuntimeError:
            # Already inside a loop (streamed turn) - run it on its own.
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                result = pool.submit(asyncio.run, coro).result()

        if action == "disconnect":
            result["instruction"] = (
                "Say what was removed and what was NOT: meetings this workspace created "
                "stay in their Google Calendar because other people already hold them.")
            return (result, {"type": "calendar_disconnected", "agent": "alex"})
        return (result, {"type": "calendar_synced",
                         "pulled": result.get("pulled"), "pushed": result.get("pushed")})

    def _task_overview(self, args: dict) -> tuple[dict, dict]:  # noqa: ARG002
        overview = self._tasks.get_overview(self.company_id)
        return (
            overview,
            {
                "type": "task_overview_fetched",
                "total": overview.get("total", 0),
                "stale_count": len(overview.get("stale", [])),
            },
        )

    def _team_standup(self, args: dict) -> tuple[dict, dict]:
        from app.core.container import container

        dept_name = (args.get("department") or "").strip()
        department_id = None
        if dept_name:
            dept = self._find_dept_by_name(dept_name)
            if not dept:
                installed = [
                    d.get("name") for d in self._departments.get_by_company(self.company_id)
                    if d.get("name")
                ]
                return (
                    {
                        "error": f"Department '{dept_name}' not found",
                        "installed_departments": installed,
                    },
                    {
                        "type": "error",
                        "tool": "team_standup",
                        "message": f"unknown department: {dept_name}",
                    },
                )
            department_id = dept["id"]

        standup = container.employee_chat.team_standup(self.company_id, department_id)
        return (
            standup,
            {
                "type": "team_standup",
                "member_count": standup.get("member_count", 0),
                "department_id": department_id,
                "summary": (standup.get("summary") or "")[:500],
            },
        )

    def _remember_preference(self, args: dict) -> tuple[dict, dict]:
        content = (args.get("content") or "").strip()
        if not content:
            return (
                {"error": "content is required"},
                {"type": "error", "tool": "remember_preference", "message": "missing content"},
            )
        kind = args.get("kind") or "preference"
        row = self._preferences.add(
            company_id=self.company_id,
            content=content,
            kind=kind,
            user_id=getattr(self, "_user_id", None),
            source="explicit" if kind != "learning" else "correction",
        )
        if not row:
            return (
                {"success": False, "error": "could not save"},
                {"type": "error", "tool": "remember_preference", "message": "save failed"},
            )
        return (
            {"success": True, "preference_id": row["id"], "kind": kind},
            {"type": "preference_saved", "preference_id": row["id"], "kind": kind, "content": content},
        )

    # ── OKR handlers ──────────────────────────────────────────────────────────

    def _create_objective(self, args: dict) -> tuple[dict, dict]:
        title = (args.get("title") or "").strip()
        if not title:
            return (
                {"error": "title is required"},
                {"type": "error", "tool": "create_objective", "message": "missing title"},
            )
        obj = self._okrs.create_objective(
            company_id=self.company_id,
            title=title,
            timeframe=args.get("timeframe"),
            key_results=args.get("key_results") or [],
        )
        if not obj:
            return (
                {"success": False, "error": "could not create objective"},
                {"type": "error", "tool": "create_objective", "message": "save failed"},
            )
        krs = obj.get("key_results", [])
        return (
            {"success": True, "objective_id": obj["id"], "title": title, "key_results": len(krs)},
            {
                "type": "objective_created",
                "objective_id": obj["id"],
                "title": title,
                "key_results_count": len(krs),
            },
        )

    def _update_key_result(self, args: dict) -> tuple[dict, dict]:
        kr_id = args.get("kr_id")
        current = args.get("current_value")
        if not kr_id or current is None:
            return (
                {"error": "kr_id and current_value are required"},
                {"type": "error", "tool": "update_key_result", "message": "missing args"},
            )
        # Old progress before the update - so we only celebrate a milestone the moment it's
        # CROSSED, never re-ping it on every later bump.
        try:
            prev = self._okrs.get_key_result(kr_id, self.company_id) or {}
            prev_progress = prev.get("progress")
        except Exception:
            prev_progress = None

        row = self._okrs.update_key_result(kr_id, self.company_id, current)
        if not row:
            return (
                {"success": False, "error": "key result not found"},
                {"type": "error", "tool": "update_key_result", "message": "not found"},
            )
        # Celebrate crossing a milestone (25/50/75/100%) in Slack - a goal moving is the
        # kind of win a team wants to see, but only at a threshold it just passed.
        try:
            new_p = row.get("progress")
            old_p = prev_progress if isinstance(prev_progress, (int, float)) else 0
            if isinstance(new_p, (int, float)):
                crossed = next((m for m in (100, 75, 50, 25) if old_p < m <= new_p), None)
                if crossed:
                    from app.services.slack_service import notify
                    from app.core.config import SLACK_WORK_CHANNEL
                    desc = row.get("description") or "a key result"
                    tada = ":tada: " if crossed == 100 else ":dart: "
                    notify(self.company_id,
                           f"{tada}*Goal progress:* {desc} is at {int(new_p)}%"
                           + (" - hit! :rocket:" if crossed == 100 else "."),
                           channel=SLACK_WORK_CHANNEL)
        except Exception:
            pass
        return (
            {"success": True, "kr_id": kr_id, "current_value": current},
            {"type": "key_result_updated", "kr_id": kr_id, "current_value": current},
        )

    def _get_okrs(self, args: dict) -> tuple[dict, dict]:
        status = args.get("status") or "active"
        objs = self._okrs.get_okrs(self.company_id, status)
        summary = [
            {
                "objective_id": o["id"],
                "title": o.get("title"),
                "timeframe": o.get("timeframe"),
                "progress": o.get("progress", 0),
                "key_results": [
                    {
                        "kr_id": k["id"],
                        "description": k.get("description"),
                        "current": k.get("current_value"),
                        "target": k.get("target_value"),
                        "unit": k.get("unit"),
                        "progress": k.get("progress", 0),
                    }
                    for k in o.get("key_results", [])
                ],
            }
            for o in objs
        ]
        return (
            {"objectives": summary, "total": len(objs), "status": status},
            {"type": "okrs_fetched", "count": len(objs), "status": status},
        )

    def _set_search_profile(self, args: dict) -> tuple[dict, dict]:
        fields = ("target_audience", "target_markets", "competitors",
                  "must_include_topics", "must_exclude_topics",
                  "trusted_sources", "rss_feeds")
        data = {k: args[k] for k in fields if isinstance(args.get(k), list) and args[k]}
        if not data:
            return (
                {"error": "nothing to set"},
                {"type": "error", "tool": "set_search_profile", "message": "no fields"},
            )
        row = self._search_cfg.upsert(self.company_id, data)
        _invalidate_profile(self.company_id)
        if not row:
            return (
                {"success": False, "error": "could not save profile (run migration 020?)"},
                {"type": "error", "tool": "set_search_profile", "message": "save failed"},
            )
        return (
            {"success": True, "updated": list(data.keys())},
            {"type": "search_profile_set", "fields": list(data.keys())},
        )

    # ── Decision & temporal memory handlers ───────────────────────────────────

    def _record_decision(self, args: dict) -> tuple[dict, dict]:
        summary = (args.get("summary") or "").strip()
        decision = (args.get("decision") or "").strip()
        if not summary or not decision:
            return (
                {"error": "summary and decision are required"},
                {"type": "error", "tool": "record_decision", "message": "missing args"},
            )
        alts = args.get("alternatives")
        row = self._decisions.record(
            self.company_id, summary, decision,
            rationale=(args.get("rationale") or "").strip() or None,
            alternatives=alts if isinstance(alts, list) else None,
            decided_by=(args.get("decided_by") or "").strip() or None,
        )
        if not row:
            return (
                {"success": False, "error": "could not save decision"},
                {"type": "error", "tool": "record_decision", "message": "save failed"},
            )
        return (
            {"success": True, "decision_id": row["id"], "summary": summary},
            {"type": "decision_recorded", "decision_id": row["id"], "summary": summary},
        )

    def _record_observation(self, args: dict) -> tuple[dict, dict]:
        subject = (args.get("subject") or "").strip()
        detail = (args.get("detail") or "").strip()
        if not subject or not detail:
            return (
                {"error": "subject and detail are required"},
                {"type": "error", "tool": "record_observation", "message": "missing args"},
            )
        row = self._temporal.record(
            self.company_id, subject, detail,
            kind=(args.get("kind") or "fact"),
            observed_at=(args.get("observed_at") or "").strip() or None,
            source=(args.get("source") or "").strip() or None,
        )
        if not row:
            return (
                {"success": False, "error": "could not save observation"},
                {"type": "error", "tool": "record_observation", "message": "save failed"},
            )
        return (
            {"success": True, "observation_id": row["id"], "subject": subject},
            {"type": "observation_recorded", "observation_id": row["id"], "subject": subject},
        )

    def _recall_decisions(self, args: dict) -> tuple[dict, dict]:
        query = (args.get("query") or "").strip()
        rows = self._decisions.recall(self.company_id, query, limit=5)
        summary = [
            {
                "summary": r.get("summary"),
                "decision": r.get("decision"),
                "rationale": r.get("rationale"),
                "status": r.get("status"),
                "outcome": r.get("outcome"),
                "decided_by": r.get("decided_by"),
            }
            for r in rows
        ]
        return (
            {
                "decisions": summary,
                "count": len(summary),
                "instruction": (
                    "These are past decisions on this topic. Honour them: do NOT re-propose a "
                    "path already chosen or already rejected here. If your advice would reverse "
                    "one, say so explicitly and explain why the change makes sense - never "
                    "silently contradict a standing decision."
                ) if summary else "No past decisions found on this topic - proceed.",
            },
            {"type": "decisions_recalled", "count": len(summary)},
        )

    def _recall_timeline(self, args: dict) -> tuple[dict, dict]:
        query = (args.get("query") or "").strip()
        window = args.get("window_days")
        if isinstance(window, int) and window > 0:
            data = self._temporal.recurrence(self.company_id, query, days=window)
            items = [
                {"subject": r.get("subject"), "detail": r.get("detail"),
                 "observed_at": r.get("observed_at"), "kind": r.get("kind")}
                for r in data.get("items", [])
            ]
            return (
                {
                    "mode": "recurrence", "count": data.get("count", 0),
                    "since": data.get("since"), "items": items,
                    "instruction": (
                        "This is how often the thing has recurred in the window. A single "
                        "occurrence is noise; a real pattern is worth naming ONCE as an "
                        "observation the founder can take or leave - don't manufacture a "
                        "pattern from thin evidence."
                    ),
                },
                {"type": "timeline_recalled", "mode": "recurrence", "count": data.get("count", 0)},
            )
        rows = self._temporal.timeline(self.company_id, query, limit=20)
        items = [
            {"subject": r.get("subject"), "detail": r.get("detail"),
             "observed_at": r.get("observed_at"), "kind": r.get("kind"),
             "source": r.get("source")}
            for r in rows
        ]
        return (
            {
                "mode": "timeline", "count": len(items), "items": items,
                "instruction": (
                    "These observations are ordered oldest→newest - read them as a history. "
                    "Answer from how the fact actually MOVED (then vs now), not the latest row "
                    "alone. State only what the timeline supports."
                ) if items else "No history recorded for this subject yet.",
            },
            {"type": "timeline_recalled", "mode": "timeline", "count": len(items)},
        )

    def _company_website(self) -> str | None:
        try:
            from app.repositories.company_repository import CompanyRepository
            c = CompanyRepository().get_by_id(self.company_id) or {}
            return (c.get("website") or "").strip() or None
        except Exception:
            return None

    def _awaiting_replies(self, args: dict) -> tuple[dict, dict]:
        """Who wrote to us and has heard nothing back."""
        try:
            from app.services.awaiting_reply_service import AwaitingReplyService
            waiting = AwaitingReplyService().waiting(self.company_id)
        except Exception as e:
            log.warning(f"awaiting_replies failed: {e}")
            return ({"error": str(e)},
                    {"type": "error", "tool": "awaiting_replies", "message": str(e)})

        if not waiting:
            return (
                {"waiting": [], "instruction": (
                    "Nobody is waiting on a reply that we have no record of answering. Say "
                    "that plainly - it is good news, not an empty result.")},
                {"type": "awaiting_replies", "count": 0},
            )
        return (
            {
                "waiting": waiting,
                "instruction": (
                    "These are threads where a real person wrote and NO REPLY IS RECORDED "
                    "from us, longest wait first. Lead with who and how long, and name what "
                    "they last wrote about - 'Adam has been waiting 3 days on the Wheel Pro "
                    "update' is the sentence, not a list of subject lines. "
                    "SAY 'no reply recorded' RATHER THAN 'nobody replied': we only see mail "
                    "sent through this system, so a reply from the founder's own Gmail app "
                    "leaves no trace here and asserting silence would be telling them they "
                    "ignored someone they may well have answered. "
                    "Offer to draft replies; never send one without being asked."),
            },
            {"type": "awaiting_replies", "count": len(waiting)},
        )

    def _graph_lookup(self, args: dict) -> tuple[dict, dict]:
        entity = (args.get("entity") or "").strip()
        if not entity:
            return ({"error": "entity is required"},
                    {"type": "error", "tool": "graph_lookup", "message": "missing entity"})
        try:
            from app.services.graph_service import GraphService
            res = GraphService().lookup(self.company_id, entity)
        except Exception as e:
            log.warning(f"graph_lookup failed: {e}")
            return ({"error": str(e)}, {"type": "error", "tool": "graph_lookup", "message": str(e)})

        if not res.get("found"):
            return (
                {"found": False, "instruction": (
                    f"Nothing on '{entity}' in the knowledge graph yet - we haven't recorded "
                    "connections for it. Say so plainly and answer from what you DO know or offer "
                    "to look it up; do not invent relationships.")},
                {"type": "graph_looked_up", "found": False, "entity": entity},
            )
        if res.get("ambiguous"):
            return (
                {"found": True, "ambiguous": True, "candidates": res.get("candidates"),
                 "instruction": (
                     f"'{entity}' matches more than one person we know, and they are NOT the "
                     "same person - the graph keeps people apart unless something actually "
                     "links them. Do NOT pick one and do not blend them. Name who they are "
                     "using what distinguishes them (their address, the company they write "
                     "from, what they were last discussing) and ask the founder which one "
                     "they mean. If one is known only from a passing mention and another "
                     "from their own messages, say that - it is usually the whole answer.")},
                {"type": "graph_looked_up", "found": True, "entity": entity,
                 "ambiguous": True, "candidate_count": len(res.get("candidates") or [])},
            )
        return (
            {
                # Said explicitly. Without it the payload only implies a hit, and a model
                # weighing it against a roster it can see listed decides the roster is the
                # authority - which is how a client with thirty-five recorded relationships
                # was answered with "not someone we have, shall I spin up a team".
                "found": True,
                "entity": res.get("entity"), "connected_count": res.get("connected_count"),
                "relationships": res.get("relationships"),
                "instruction": (
                    "This is the REAL connected picture from the company's knowledge graph. "
                    "Answer the founder's question from these relationships - trace the "
                    "connections that matter (who did what, what links to what, decisions "
                    "around it). State only what the graph shows; if a link they expect isn't "
                    "here, say it isn't recorded rather than guessing. "
                    "A PERSON HERE IS SOMEONE THE COMPANY CORRESPONDS WITH - a client, a "
                    "colleague, a supplier - not one of our AI staff. Never answer that they "
                    "are not on the roster, and never offer to create a team for them: the "
                    "roster lists our own agents, while this person's history was built from "
                    "their own messages."),
            },
            {"type": "graph_looked_up", "found": True, "entity": entity,
             "connected_count": res.get("connected_count")},
        )

    def _scan_opportunities(self, args: dict) -> tuple[dict, dict]:
        try:
            from app.services.opportunity_service import OpportunityService
            signals = OpportunityService().gather(self.company_id)
        except Exception as e:
            log.warning(f"scan_opportunities failed: {e}")
            return ({"error": str(e)}, {"type": "error", "tool": "scan_opportunities", "message": str(e)})

        has_any = any(signals.get(k) for k in
                      ("news", "tracked_changes", "watched_entities", "site_health"))
        if not has_any:
            return (
                {"signals": {}, "instruction": (
                    "No fresh signals to work with right now - no recent news, no tracked "
                    "changes, no site data. That's fine; say there's nothing notable to jump on "
                    "today rather than inventing an opportunity.")},
                {"type": "opportunities_scanned", "found_signals": False},
            )
        return (
            {
                "signals": signals,
                "instruction": (
                    "These are REAL signals - recent news, changes you've tracked, and live site "
                    "health. Reason over them as a chief of staff: is there a genuine OPPORTUNITY "
                    "to seize or a RISK emerging? Judge against this company's goals and what you "
                    "know. Surface only the ones that genuinely matter - each tied to the specific "
                    "signal it came from (never a generic or invented one), with the concrete next "
                    "move, and an offer to set that move up with whichever specialist actually owns "
                    "it, so they can accept with one word. If a signal is promising but thin, dig "
                    "deeper with your research tools first. If nothing here is genuinely worth "
                    "acting on, say so plainly - a quiet day is a real answer."),
            },
            {"type": "opportunities_scanned", "found_signals": True,
             "sources": [k for k in ("news", "tracked_changes", "site_health") if signals.get(k)]},
        )

    def _measure_goal(self, args: dict) -> tuple[dict, dict]:
        metric = (args.get("metric") or "").strip()
        if not metric:
            return ({"error": "metric is required"},
                    {"type": "error", "tool": "measure_goal", "message": "missing metric"})
        unit = (args.get("unit") or "").strip()
        kr_id = (args.get("kr_id") or "").strip()
        window = int(args.get("window_days") or 28)
        try:
            from app.services.goal_measurement_service import GoalMeasurementService
            res = GoalMeasurementService().measure(
                self.company_id, metric, unit=unit, window_days=window)
        except Exception as e:
            log.warning(f"measure_goal failed: {e}")
            return ({"error": str(e)}, {"type": "error", "tool": "measure_goal", "message": str(e)})

        if not res.get("measured"):
            return (
                {"measured": False, "reason": res.get("reason"), "note": res.get("note"),
                 "candidates": res.get("candidates"),
                 "instruction": (
                     "This metric can't be measured automatically right now. Tell the founder "
                     "plainly why (per the note) and, if it just needs a source connected, say "
                     "which kind. Do NOT invent a current value - if you need the number to judge "
                     "progress, ask them for it.")},
                {"type": "goal_measured", "measured": False, "metric": metric},
            )

        value = res.get("value")
        source = res.get("source")
        # Write it back so the goal's progress reflects reality, and compute pace vs target.
        pace = None
        target = None
        if kr_id:
            try:
                kr = self._okrs.get_key_result(kr_id, self.company_id) or {}
                target = kr.get("target_value")
                self._okrs.update_key_result(kr_id, self.company_id, value)
                if isinstance(target, (int, float)) and target:
                    pace = round(float(value) / float(target) * 100)
            except Exception as e:
                log.warning(f"measure_goal KR update failed: {e}")

        return (
            {
                "measured": True, "metric": metric, "value": value, "unit": unit,
                "source": source, "target": target, "progress_pct": pace,
                "instruction": (
                    "This is a REAL measured value from a connected source - state it as fact. "
                    + ("Progress is now written to the goal. " if kr_id else "")
                    + "If it's behind where it should be for the timeframe, say so plainly and "
                    "recommend the concrete next moves that would close the gap (grounded in this "
                    "company's real levers), then offer to set them up. Never pad the number."),
            },
            {"type": "goal_measured", "measured": True, "metric": metric,
             "value": value, "source": source, "progress_pct": pace},
        )

    @staticmethod
    def _analytics_failure_payload(res: dict, what: str) -> dict:
        """Turn a classified analytics failure into the FACTS Alex needs to write a clear,
        honest diagnosis - not a stack trace, not a canned line, and never a fabricated
        number. Alex composes the actual wording/structure; we just hand over what's true:
        what was attempted, the real blocker, and - crucially - whether reconnecting helps,
        so we don't send the founder to redo OAuth over a platform-side bug."""
        reconnect_helps = bool(res.get("reconnect_helps"))
        facts = {
            "what_we_tried": f"Pull the {what} from the connected account",
            "attempted_action": res.get("attempted"),
            "blocker": (res.get("blocker") or res.get("error") or "")[:400],
            "failure_type": res.get("failure"),
            "reconnecting_would_help": reconnect_helps,
        }
        if res.get("failure") == "no_property":
            steer = (
                "This is NOT an error and NOT the founder's fault - the integration is "
                "connected and working, there simply is no analytics property/site behind the "
                "Google account they linked, so there's genuinely nothing to report yet. Be "
                "warm and helpful, not apologetic: explain in one line that the account has no "
                "GA4 property / verified site, then give the concrete way forward from the "
                "`error` message (connect a Google account that already has one, or set one up "
                "and add their site). Offer to walk them through it. Do NOT say anything "
                "'failed', do NOT tell them to reconnect the same empty account, and never "
                "invent numbers to fill the gap."
            )
        elif res.get("failure") == "platform":
            steer = (
                "The pull FAILED because the integration's own component crashed on the "
                "provider's side - this is NOT the founder's auth or scope. Say so plainly. "
                "Do NOT tell them to reconnect (it won't help). Present a short, honest "
                "diagnosis in your own words: what you tried, the exact blocker, that it's a "
                "platform-side component bug, and the real next step (retry shortly / it needs "
                "an upstream fix). Offer to retry later or to hand it to the analytics "
                "specialist. Absolutely no invented traffic numbers."
            )
        elif reconnect_helps:
            steer = (
                f"The account is linked but returned nothing usable. Tell the founder clearly "
                f"and give the ONE fix: reconnect and grant read access, on an account that has "
                f"a real {what.split()[0]} property with data. Keep it short and honest. Do NOT "
                f"fabricate any figures."
            )
        else:
            steer = (
                "The pull couldn't run. Explain honestly what was attempted and the blocker, "
                "and offer to retry or set it up. Never invent numbers."
            )
        return {"connected": True, "ok": False, "diagnosis": facts, "instruction": steer}

    def _analytics_report(self, args: dict) -> tuple[dict, dict]:
        import asyncio
        from app.services.analytics_reports_service import AnalyticsReportsService
        days = int(args.get("days") or 28)
        try:
            res = asyncio.run(AnalyticsReportsService().ga4_report(
                self.company_id, days=days,
                metrics=args.get("metrics") or None,
                dimensions=args.get("dimensions") if isinstance(args.get("dimensions"), list) else None,
            ))
        except Exception as e:
            log.warning(f"analytics_report failed: {e}")
            return ({"error": str(e)}, {"type": "error", "tool": "analytics_report", "message": str(e)})

        if not res.get("connected"):
            return (
                {"connected": False,
                 "instruction": (
                     "Google Analytics isn't connected yet. Say that in ONE short line and point "
                     "at the Connect card below - that is our OAuth flow. Do NOT ask for account "
                     "emails, property/view IDs, service-account keys, or auth methods. Do NOT "
                     "invent traffic numbers."
                 )},
                {"type": "connect_tool_suggestion", "provider": "google_analytics",
                 "reason": "Connect Google Analytics to report real website traffic and conversions"},
            )
        if res.get("error") or not res.get("resolved"):
            return (
                self._analytics_failure_payload(res, "GA4 traffic report"),
                {"type": "analytics_report", "provider": "google_analytics", "ok": False,
                 "failure": res.get("failure")},
            )
        return (
            {
                "connected": True, "window_days": res.get("window_days"),
                "property": res.get("property"), "data": res.get("data"),
                "instruction": (
                    "This is REAL GA4 data. Read it, then present the key numbers with present_visually "
                    "(a line for a trend over dates, kpi_cards for headline totals, a bar/table for top "
                    "pages or channels) and add ONE sharp read: what's up or down, and the single move "
                    "that follows. State only figures present in the data."
                ),
            },
            {"type": "analytics_report", "provider": "google_analytics", "ok": True},
        )

    def _search_console_report(self, args: dict) -> tuple[dict, dict]:
        import asyncio
        from app.services.analytics_reports_service import AnalyticsReportsService
        days = int(args.get("days") or 28)
        try:
            res = asyncio.run(AnalyticsReportsService().search_console_report(
                self.company_id, days=days,
                dimensions=args.get("dimensions") if isinstance(args.get("dimensions"), list) else None,
                row_limit=int(args.get("row_limit") or 10),
                site_hint=self._company_website(),
            ))
        except Exception as e:
            log.warning(f"search_console_report failed: {e}")
            return ({"error": str(e)}, {"type": "error", "tool": "search_console_report", "message": str(e)})

        if not res.get("connected"):
            return (
                {"connected": False,
                 "instruction": (
                     "Google Search Console isn't connected yet. Say that in ONE short line and "
                     "point at the Connect card below. Do NOT ask for site URLs, verification "
                     "codes, or admin-panel steps. Do NOT invent rankings, clicks or volumes."
                 )},
                {"type": "connect_tool_suggestion", "provider": "google_search_console",
                 "reason": "Connect Google Search Console to report real search clicks, impressions and rankings"},
            )
        if res.get("error") or not res.get("resolved"):
            return (
                self._analytics_failure_payload(res, "Search Console report"),
                {"type": "search_console_report", "provider": "google_search_console", "ok": False,
                 "failure": res.get("failure")},
            )
        return (
            {
                "connected": True, "window_days": res.get("window_days"),
                "site": res.get("site"), "dimensions": res.get("dimensions"),
                "data": res.get("data"),
                "instruction": (
                    "This is REAL Search Console data. Read it, then present it with present_visually "
                    "(kpi_cards for clicks/impressions/CTR/avg position, a table for top queries or pages) "
                    "and add ONE useful read: the biggest opportunity - e.g. a query with impressions but "
                    "a weak position worth targeting. State only figures present in the data; offer to have "
                    "the SEO specialist act on it."
                ),
            },
            {"type": "search_console_report", "provider": "google_search_console", "ok": True},
        )

    def _delegate_to_specialist(self, args: dict) -> tuple[dict, dict]:
        """Directly call a single specialist, skipping the department director."""
        dept_name = (args.get("department") or "").strip()
        role = (args.get("role") or "").strip().lower().replace("-", "_").replace(" ", "_")
        task = (args.get("task") or "").strip()
        if not dept_name or not role or not task:
            return ({"error": "department, role, and task are required"},
                    {"type": "error", "tool": "delegate_to_specialist", "message": "missing args"})

        # Landing/homepage ownership is code-enforced — prompt rules alone were ignored.
        if landing_page_request(task) and role in LANDING_PAGE_FORBIDDEN_ROLES:
            corrected = correct_landing_page_role(role) or LANDING_PAGE_OWNER_ROLE
            log.info(
                f"CeoAgent: landing-page ask re-routed {role} → {corrected}"
            )
            role = corrected
            if not dept_name or dept_name.lower() in ("", "none"):
                dept_name = "Marketing"
            elif "market" not in dept_name.lower():
                dept_name = "Marketing"

        # Writing is not publishing. A missing publish integration is a NOTE to attach to
        # finished work - never a reason to withhold it. This used to return early, so the
        # bare word "blog" in a brief aborted the whole delegation: the specialist never
        # ran, and the user who asked for 1,500 words got "connect WordPress first?"
        # instead. They were going to paste it in themselves. Do the work, then mention
        # the connection if publishing is what they actually wanted.
        missing_integrations = self._detect_missing_integrations(task)

        pre_flight_missing = self._detect_platforms_in_task(task)
        dept = self._find_dept_by_name(dept_name)
        _spec_ephemeral = False
        _spec_eph_session: str | None = None

        if not dept and not self.confirm_agent_creation:
            # Propose creating the agent first; do no work until the user confirms.
            return self._agent_creation_proposal(dept_name, task)

        if not dept:
            from app.services.ephemeral_agent_service import EphemeralAgentService
            _spec_eph_session = str(uuid.uuid4())
            try:
                _info = EphemeralAgentService().ensure_department(
                    self.company_id, dept_name, task, _spec_eph_session,
                )
                dept = _info["dept"]
                specialist = _info.get("primary_agent")
                _spec_ephemeral = True
                log.info(
                    f"Specialist: auto-created ephemeral dept '{dept_name}' "
                    f"session={_spec_eph_session[:8]}"
                )
            except Exception as _e:
                log.error(f"Specialist: failed to create ephemeral dept '{dept_name}': {_e}")
                installed = [d.get("name") for d in self._departments.get_by_company(self.company_id) if d.get("name")]
                return ({"error": f"{dept_name} not installed. Installed: {', '.join(installed)}"},
                        {"type": "error", "tool": "delegate_to_specialist"})
        else:
            specialist = None

        if not _spec_ephemeral:
            from app.repositories.agent_repository import AgentRepository
            arepo = AgentRepository()
            emps = arepo.get_by_department(dept["id"])
            specialist = next((e for e in emps if (e.get("role") or "").lower().replace("-", "_").replace(" ", "_") == role), None)
            if not specialist:
                specialist = next((e for e in emps if role in (e.get("role") or "").lower()), None)
            if not specialist:
                available = [e.get("role") for e in emps if e.get("role")]
                return ({"error": f"No '{role}' in {dept_name}. Available roles: {', '.join(available)}. "
                                  "Use delegate_to_department instead."},
                        {"type": "error", "tool": "delegate_to_specialist"})

        from app.agents.registry import agent_for

        if role == "creative_designer" and vague_visual_request(task):
            q = (
                "What should the image show, and where will you use it "
                "(e.g. LinkedIn post, blog header, ad creative)?"
            )
            return (
                {
                    "status": "needs_clarification",
                    "question": q,
                    "role": role,
                    "instruction": (
                        "The image request is too vague. Ask the user this ONE question in a friendly tone. "
                        "Do NOT delegate to Jordan yet. Do NOT say the image failed or ask if it's "
                        "'ready to publish'."
                    ),
                },
                {"type": "needs_clarification", "question": q, "role": role},
            )

        log.info(f"Alex→specialist: {specialist.get('name')} ({role}): {task[:80]}")
        alex_id = "alex-live"
        node_id = str(uuid.uuid4())
        self._orch(event="node_start", id=node_id, parent_id=alex_id,
                   agent=specialist.get("name") or role, role=role.replace("_", " "),
                   department=dept["name"], task=task[:160], status="active")

        t0 = time.time()
        sub = agent_for(self.company_id, specialist, depth=1)
        sub._orch_emit = self._orch
        sub._orch_node_id = node_id
        # An unsupervised run's boundary has to survive the handoff, or delegating IS the
        # way around it - see EmployeeAgent._apply_restriction.
        sub._restricted = getattr(self, "_tools_override", None) is not None
        sub._director_reply_fn = self._make_alex_reply_fn(task)
        # So a specialist's clarify shows "Alex -> Reese" with Alex's face, not a generic
        # "Director" the frontend can't map to an avatar.
        sub._director_name = "Alex"
        sub._director_role = "Chief of Staff"
        from app.agents.language_pref import deliverable_language_block
        run_task = deliverable_language_block(
            getattr(self, "_current_user_message", "") or "", task) + task
        result = sub.run(run_task)
        self._orch(event="node_done", id=node_id, duration_ms=int((time.time() - t0) * 1000))
        self._orch(event="node_done", id=alex_id)
        self._orch(event="activity", message="Done - Alex is writing your reply…")

        connect_suggestions = _harvest_connect_suggestions(result)
        connect_suggestions = self._merge_creation_tool_suggestions(task, connect_suggestions)
        hire_terms_intake = _harvest_hire_terms_intake(result)
        # Publish targets the task named that aren't connected: surface them NEXT TO the
        # finished draft, so the work still lands and the user simply learns they'd need
        # the connection for us to publish it for them.
        generated_assets = _harvest_assets(result)
        artifacts = _harvest_artifacts(result)
        # Strip WordPress/etc. offers unless a real prose draft exists (SEO xlsx/html ≠ draft).
        connect_suggestions = _filter_publish_connect_suggestions(
            connect_suggestions, artifacts,
        )
        _seen = {normalize_provider(cs.get("provider") or "") for cs in connect_suggestions}
        # Offer the connection only when this turn actually produced something that platform
        # could publish. Asked to optimise an existing page for a keyword, the founder got an
        # on-page checklist and a content brief - two spreadsheets - under a banner reading
        # "Connect WordPress if you want it published automatically - the draft is ready
        # either way". There was no draft, and a checklist is not a post. The claim was
        # false, and the setup it asked for was for a step nobody had reached.
        #
        # Whether a publish target is relevant is not a property of the request's wording -
        # which is what the classifier reads, and why it saw a website in "optimise this
        # page" - but of what came back. Prose is publishable; a spreadsheet of
        # recommendations and a rendered audit are things you act on, not things you post.
        if _has_publishable_draft(artifacts):
            for _p in missing_integrations:
                _np = normalize_provider(_p)
                if not _np or _np in _seen or _np not in _PUBLISH_CONNECT_PROVIDERS:
                    continue
                _seen.add(_np)
                connect_suggestions.append({
                    "type": "connect_tool_suggestion",
                    "provider": _np,
                    "reason": f"Connect {_p.replace('_', ' ')} if you want it published "
                              "automatically - the draft is ready either way.",
                })
        # Register deliverables in the company-wide documents registry.
        if artifacts:
            try:
                from app.core.container import container
                container.document.register_deliverables(
                    self.company_id, artifacts, department_id=dept["id"])
            except Exception as e:
                log.warning(f"deliverable registration failed: {e}")
        # Nudge Slack when real work landed (not a connect-prompt stub). Fire-and-forget.
        if _has_real_deliverable(result, artifacts, generated_assets):
            try:
                from app.services.slack_service import post_work_update
                from app.core.config import SLACK_WORK_CHANNEL
                who = specialist.get("name") or role.replace("_", " ")
                summary = _slack_work_update(who, task, result, artifacts, generated_assets)
                # Attach the deliverable itself as a downloadable file, so the channel has
                # the real output - not just a filename you can't open. Text deliverables
                # (copy, articles) live in result.output.
                output = (result.get("output") or "").strip()
                fname = _deliverable_filename(task) if output else ""
                post_work_update(self.company_id, summary, filename=fname,
                                 content=output, channel=SLACK_WORK_CHANNEL)
            except Exception:
                pass
        if pre_flight_missing:
            seen = {cs.get("provider") for cs in connect_suggestions}
            for p in pre_flight_missing:
                if p not in seen:
                    connect_suggestions.append({"type": "connect_tool_suggestion", "provider": p,
                                               "reason": f"Required to publish {p.replace('_', ' ')} content"})

        task_id = None
        _session = getattr(self, "_thread_id", None)
        try:
            row = self._tasks.create(self.company_id, {
                "title": f"[{dept['name']}] {task[:110]}",
                "description": task,
                "status": "in_progress",
                "workspace_status": "active",
                "source": "delegation",
                "assigned_to": specialist.get("name"),
                "department_id": dept["id"],
                "thread_id": _session,
                "chat_session_id": _session,
                "output": {
                    "deliverable": (result.get("output") or "")[:6000],
                    "agent": result.get("agent"),
                    "role": result.get("role"),
                    "delegations": result.get("delegations", []),
                    "assets": generated_assets,
                    "files": artifacts,
                },
            })
            task_id = row.get("id") if row else None
        except Exception as e:
            log.warning(f"Specialist audit task create failed: {e}")

        spec_result = {
            "department": dept_name, "specialist": specialist.get("name"), "role": role,
            "deliverable": strip_embedded_tool_markup(result.get("output") or ""),
            "saved_task_id": task_id,
            "connect_suggestions": connect_suggestions,
            "hire_terms_intake": hire_terms_intake,
            "assets": generated_assets,
            "files": artifacts,
            "outcome": _delegation_outcome(result, connect_suggestions, artifacts, generated_assets),
            "instruction": _delegation_user_instruction(
                result=result,
                connect_suggestions=connect_suggestions,
                artifacts=artifacts,
                generated_assets=generated_assets,
                specialist_name=specialist.get("name") or "",
                dept_name=dept_name,
            ),
        }

        if _spec_ephemeral and _spec_eph_session:
            spec_result["session_id"] = _spec_eph_session
            spec_result["created_departments"] = [dept["name"]]
            spec_result["keep_prompt"] = (
                f"I just spun up a temporary {dept_name} agent for this task. "
                "After showing the deliverable, briefly tell the user these agents are temporary "
                "and the interface will let them choose to keep them permanently or discard them."
            )
            spec_action = {
                "type": "cross_department_coordinated",
                "departments": [dept["name"]],
                "created": [dept["name"]],
                "session_id": _spec_eph_session,
            }
        else:
            spec_action = {
                "type": "department_delegated", "department": dept_name,
                "agent": specialist.get("name"), "role": role,
                "task": task[:200], "task_id": task_id,
                "workspace_id": task_id,
                "chat_session_id": getattr(self, "_thread_id", None),
                "deliverable": strip_embedded_tool_markup(result.get("output") or "")[:12000],
                "delegations": result.get("delegations") or [],
                "assets": generated_assets,
                "files": artifacts,
                "outcome": spec_result["outcome"],
                "connect_providers": list({
                    cs.get("provider") for cs in connect_suggestions if cs.get("provider")
                }),
            }
            # Bubble SEO two-level report metadata so chat can render Executive / Deep Dive.
            for f in artifacts:
                if f.get("seo_preview") or f.get("report_variant"):
                    spec_action["seo_preview"] = f.get("seo_preview") or spec_action.get("seo_preview")
                    spec_action["report_variant"] = f.get("report_variant") or spec_action.get("report_variant")
                    if f.get("deep_dive_available") is not None:
                        spec_action["deep_dive_available"] = f.get("deep_dive_available")
            # Prefer deep-dive preview when both landed in one turn.
            for f in artifacts:
                if f.get("report_variant") == "seo_deep_dive" and f.get("seo_preview"):
                    spec_action["seo_preview"] = f["seo_preview"]
                    spec_action["report_variant"] = "seo_deep_dive"
                    spec_action["deep_dive_available"] = False


        return spec_result, spec_action

    def _delegate_to_department(self, args: dict) -> tuple[dict, dict]:
        dept_name = (args.get("department") or "").strip()
        task = (args.get("task") or "").strip()
        # department is optional - when empty (e.g. the unknown-tool fallback), the
        # right team is inferred from the task. Only the task is mandatory.
        if not task:
            return (
                {"error": "task is required"},
                {"type": "error", "tool": "delegate_to_department", "message": "missing args"},
            )

        # ── Dynamic integration gate ─────────────────────────────────────────
        missing_integrations = self._detect_missing_integrations(task)
        if missing_integrations:
            suggestions = []
            for provider in missing_integrations:
                suggestions.append({
                    "type": "connect_tool_suggestion",
                    "provider": provider,
                    "reason": f"Required to publish your {provider.replace('_', ' ')} content",
                })
            return (
                {
                    "status": "integrations_needed",
                    "missing": missing_integrations,
                    "task": task[:200],
                    "instruction": (
                        f"These platforms are NOT connected: "
                        f"{', '.join(p.replace('_', ' ') for p in missing_integrations)}. "
                        "Tell the user FIRST that the platform isn't connected yet, naming it. "
                        "Then offer the part you CAN still do now - the work that doesn't need the "
                        "connection - and make clear it will be ready to go the moment they connect, "
                        "so the missing integration costs them a click rather than the whole task."
                    ),
                    "connect_suggestions": suggestions,
                },
                {
                    "type": "integrations_needed",
                    "missing": missing_integrations,
                    "task": task[:100],
                },
            )

        # ── Pre-flight: detect platforms the task mentions (for post-delegation warning) ──
        pre_flight_missing = self._detect_platforms_in_task(task)

        dept = self._find_dept_by_name(dept_name)
        _is_ephemeral = False
        _eph_session: str | None = None
        _provisioning = False  # user asked only to CREATE the agent, not to do work
        _provision_existed = False  # provisioning, but the agent was already there

        # Is this a "create/add an agent" request (vs work to run)? The intent router
        # already classified this message (memoized - no extra LLM call), so reuse it.
        # Provisioning must work for ANY team, including seeded ones WITH a director -
        # otherwise 'add a presentation agent to Marketing' gets handed to the director,
        # who spins up a whole campaign (and dozens of calls).
        wants_provision = False
        try:
            wants_provision = self._route(
                getattr(self, "_current_user_message", "") or task
            ).action == "provision_agent"
        except Exception:
            pass

        # The named team didn't resolve - but before proposing a brand-new team,
        # route the task to an EXISTING installed team that covers it (a social/blog
        # task → the Marketing team we already have). Only genuinely new domains fall
        # through to creation. Skipped when the user is explicitly adding an agent,
        # and skipped for a catalog team (Marketing/Sales/…) that simply isn't
        # installed yet - that should be Install & run, not a hijack onto Sales.
        if dept is None and not wants_provision:
            from app.services.onboarding_service import match_core_department
            if not match_core_department(dept_name):
                routed = self._route_task_to_installed_dept(task)
                if routed:
                    dept = routed
                    log.info(
                        f"delegate: '{dept_name or '(none)'}' unmatched → routed to "
                        f"existing team '{dept['name']}'"
                    )

        if not dept and not self.confirm_agent_creation:
            # Don't build anything yet - propose creating the agent and wait for
            # the user to confirm via the "Create & run" button.
            return self._agent_creation_proposal(dept_name, task)

        from app.repositories.agent_repository import AgentRepository
        from app.agents.registry import agent_for

        # Does the matched team have a real director/manager node? Seeded teams
        # (Marketing, Sales, HR…) do - they coordinate their own curated roster.
        # A dynamically-grown team (whether still temporary OR kept/promoted) is a
        # FLAT list of specialists with NO director. For those, pick the RIGHT
        # specialist for THIS task - reuse a fitting agent or add one - so a Next.js
        # task never lands on the Database Engineer just because it's emps[0], and
        # so promoting ('Keep team') doesn't silently revert to that wrong routing.
        emps: list = []
        has_director = False
        if dept is not None:
            arepo = AgentRepository()
            emps = arepo.get_by_department(dept["id"])
            has_director = any(
                (e.get("node_type") in ("director", "manager", "team_lead"))
                or "director" in (e.get("role") or "").lower()
                for e in emps
            )

        # Provisioning forces the add-a-specialist path even for a director team.
        use_dynamic = dept is None or not has_director or wants_provision
        if use_dynamic:
            from app.services.ephemeral_agent_service import EphemeralAgentService
            _eph_session = str(uuid.uuid4())
            # Reuse the already-matched team's name so we don't re-resolve it to a
            # different/new department; otherwise let the service infer it.
            resolved_dept_name = dept["name"] if dept else dept_name
            try:
                _spec = EphemeralAgentService().ensure_specialist(
                    self.company_id, resolved_dept_name, task, _eph_session,
                )
                dept = _spec["dept"]
                director = _spec["agent"]
                # Only surface keep/discard when we actually created something new.
                _is_ephemeral = _spec["is_new_dept"] or _spec["is_new_agent"]
                _provisioning = wants_provision or bool(_spec.get("is_provisioning"))
                _provision_existed = _provisioning and not _spec.get("is_new_agent", True)
                if not _is_ephemeral:
                    _eph_session = None
                log.info(
                    f"Dynamic delegate → dept '{dept['name']}' agent '{director.get('name')}' "
                    f"(new_dept={_spec['is_new_dept']} new_agent={_spec['is_new_agent']})"
                )
            except Exception as _e:
                log.error(f"ensure_specialist failed for '{resolved_dept_name}': {_e}")
                installed = [
                    d.get("name") for d in self._departments.get_by_company(self.company_id)
                    if d.get("name")
                ]
                return (
                    {
                        "status": "department_not_installed",
                        "requested": dept_name,
                        "installed_departments": installed,
                        "instruction": (
                            f"Respond as Chief of Staff who knows this company. The user wants "
                            f"{dept_name} help but that AI team isn't installed yet. Installed teams: "
                            f"{', '.join(installed) or 'none'}. Acknowledge their goal first, mention "
                            "active teams, offer concrete help you can do now (research, pipeline plan, "
                            "tasks), or suggest adding the department - never say 'It looks like' or "
                            "'I can't directly'."
                        ),
                    },
                    {
                        "type": "department_unavailable",
                        "requested": dept_name,
                        "installed": installed,
                    },
                )
        else:
            # Team WITH a director (seeded Marketing, Sales, …) → the director
            # coordinates its curated roster as before. emps already fetched above.
            director = next(
                (e for e in emps if (e.get("node_type") == "director")
                 or "director" in (e.get("role") or "").lower()),
                emps[0],
            )

        # Pure provisioning request ("create a backend developer agent") - the team
        # member now EXISTS. Confirm it and STOP. Running the new agent on the
        # literal 'create an agent' sentence just produces a confused meta-reply
        # ("I can't create another agent…"), which is what the user saw.
        if _provisioning:
            return self._agent_provisioned_result(
                dept, director, _eph_session, _is_ephemeral, already_existed=_provision_existed,
            )

        log.info(f"Alex delegating to {dept['name']} director {director.get('name')}: {task[:60]}")
        alex_id = "alex-live"
        director_id = str(uuid.uuid4())
        self._orch(
            event="node_start",
            id=director_id,
            parent_id=alex_id,
            agent=director.get("name") or "Director",
            role=(director.get("role") or "director").replace("_", " "),
            department=dept["name"],
            task=task[:160],
            status="active",
        )
        self._orch(
            event="activity",
            message=f"Handing off to {dept['name']} - {director.get('name') or 'Director'} is coordinating…",
        )
        t0 = time.time()
        agent = agent_for(self.company_id, director)
        agent._orch_emit = self._orch
        agent._orch_node_id = director_id
        agent._restricted = getattr(self, "_tools_override", None) is not None
        agent._director_reply_fn = self._make_alex_reply_fn(task)
        agent._director_name = "Alex"
        agent._director_role = "Chief of Staff"
        # Founder's language + company lock travel with the task - specialists never see
        # the chat, only this string. Without it, Hinglish asks become English reports
        # and image models invent payments / other brands.
        from app.agents.language_pref import deliverable_language_block
        run_task = deliverable_language_block(
            getattr(self, "_current_user_message", "") or "", task) + task
        result = agent.run(run_task)
        self._orch(
            event="node_done",
            id=director_id,
            duration_ms=int((time.time() - t0) * 1000),
        )
        self._orch(
            event="activity",
            message=f"{director.get('name') or 'Director'} finished - Alex is packaging the deliverable…",
        )
        self._orch(event="node_done", id=alex_id)
        self._orch(
            event="activity",
            message="Delegation complete - Alex is writing your reply…",
        )
        connect_suggestions = _harvest_connect_suggestions(result)
        connect_suggestions = self._merge_creation_tool_suggestions(task, connect_suggestions)
        hire_terms_intake = _harvest_hire_terms_intake(result)
        generated_assets = _harvest_assets(result)
        artifacts = _harvest_artifacts(result)
        # Add pre-flight detected missing platforms only when a real draft exists.
        if pre_flight_missing and _has_publishable_draft(artifacts):
            seen_providers = {cs.get("provider") for cs in connect_suggestions}
            for p in pre_flight_missing:
                np = normalize_provider(p)
                if p not in seen_providers and np in _PUBLISH_CONNECT_PROVIDERS:
                    connect_suggestions.append({
                        "type": "connect_tool_suggestion",
                        "provider": p,
                        "reason": f"Required to publish your {p.replace('_', ' ')} content",
                    })
        connect_suggestions = _filter_publish_connect_suggestions(
            connect_suggestions, artifacts,
        )
        # Register deliverables in the company-wide documents registry.
        if artifacts:
            try:
                from app.core.container import container
                container.document.register_deliverables(
                    self.company_id, artifacts, department_id=dept["id"])
            except Exception as e:
                log.warning(f"deliverable registration failed: {e}")
        # Nudge Slack when a department's real work landed. Fire-and-forget.
        if _has_real_deliverable(result, artifacts, generated_assets):
            try:
                from app.services.slack_service import notify
                from app.core.config import SLACK_WORK_CHANNEL
                files = ", ".join(a.get("name", "") for a in (artifacts or [])[:3])
                notify(self.company_id,
                       f":white_check_mark: *{dept_name} team* finished: {task[:120]}"
                       + (f"\nFiles: {files}" if files else ""),
                       channel=SLACK_WORK_CHANNEL)
            except Exception:
                pass

        # Audit trail: persist the department's work as a workspace task.
        task_id = None
        _session = getattr(self, "_thread_id", None)
        try:
            row = self._tasks.create(self.company_id, {
                "title": f"[{dept['name']}] {task[:110]}",
                "description": task,
                "status": "in_progress",
                "workspace_status": "active",
                "source": "delegation",
                "assigned_to": director.get("name"),
                "department_id": dept["id"],
                "thread_id": _session,
                "chat_session_id": _session,
                "output": {
                    "deliverable": (result.get("output") or "")[:6000],
                    "agent": result.get("agent"),
                    "role": result.get("role"),
                    "delegations": result.get("delegations", []),
                    "assets": generated_assets,
                    "files": artifacts,
                },
            })
            task_id = row.get("id") if row else None
        except Exception as e:
            log.warning(f"Could not save delegation audit task: {e}")

        tool_result = {
            "department": dept["name"],
            "agent": result.get("agent"),
            "deliverable": strip_embedded_tool_markup(result.get("output") or ""),
            "saved_task_id": task_id,
            "connect_suggestions": connect_suggestions,
            "hire_terms_intake": hire_terms_intake,
            "hire_pipeline_actions": _harvest_hire_pipeline_actions(result),
            "assets": generated_assets,
            "files": artifacts,
            "outcome": _delegation_outcome(result, connect_suggestions, artifacts, generated_assets),
            "instruction": _delegation_user_instruction(
                result=result,
                connect_suggestions=connect_suggestions,
                artifacts=artifacts,
                generated_assets=generated_assets,
                specialist_name=result.get("agent") or director.get("name") or "",
                dept_name=dept["name"],
            ),
        }

        if _is_ephemeral and _eph_session:
            tool_result["session_id"] = _eph_session
            tool_result["created_departments"] = [dept["name"]]
            tool_result["keep_prompt"] = (
                f"I just spun up a temporary {director.get('field') or director.get('name') or dept['name']} "
                "agent for this task - they are not yet a permanent part of the org. "
                "After showing the deliverable, briefly tell the user these agents are temporary "
                "and the interface will let them choose to keep them permanently or discard them."
            )
            action = {
                "type": "cross_department_coordinated",
                "departments": [dept["name"]],
                "created": [dept["name"]],
                "session_id": _eph_session,
            }
        else:
            action = {
                "type": "department_delegated",
                "department": dept["name"],
                "agent": result.get("agent"),
                "role": result.get("role"),
                "task": task[:200],
                "task_id": task_id,
                "workspace_id": task_id,
                "chat_session_id": getattr(self, "_thread_id", None),
                "deliverable": strip_embedded_tool_markup(result.get("output") or "")[:12000],
                "delegations": result.get("delegations") or [],
                "assets": generated_assets,
                "files": artifacts,
                "outcome": tool_result["outcome"],
                "connect_providers": list({
                    cs.get("provider") for cs in connect_suggestions if cs.get("provider")
                }),
            }
            for f in artifacts:
                if f.get("seo_preview") or f.get("report_variant"):
                    action["seo_preview"] = f.get("seo_preview") or action.get("seo_preview")
                    action["report_variant"] = f.get("report_variant") or action.get("report_variant")
                    if f.get("deep_dive_available") is not None:
                        action["deep_dive_available"] = f.get("deep_dive_available")
            for f in artifacts:
                if f.get("report_variant") == "seo_deep_dive" and f.get("seo_preview"):
                    action["seo_preview"] = f["seo_preview"]
                    action["report_variant"] = "seo_deep_dive"
                    action["deep_dive_available"] = False

        return tool_result, action

    def _list_workflows(self, args: dict) -> tuple[dict, dict]:
        dept_name = (args.get("department") or "Marketing").strip()
        dept = self._find_dept_by_name(dept_name)
        if not dept:
            return (
                {"error": f"No '{dept_name}' department found."},
                {"type": "error", "tool": "list_workflows", "message": "department not found"},
            )
        templates = self._workflows.list_templates(self.company_id, dept["id"])
        return (
            {
                "department": dept["name"],
                "department_id": dept["id"],
                "workflows": templates,
                "instruction": "Pick the best slug for the user's request. "
                               "campaign_launch_full = paid+organic end-to-end. "
                               "campaign_launch_organic_only = no paid spend.",
            },
            {"type": "workflows_listed", "department": dept["name"], "count": len(templates)},
        )

    def _propose_workflow(self, args: dict) -> tuple[dict, dict]:
        dept_name = (args.get("department") or "Marketing").strip()
        goal = (args.get("goal") or "").strip()
        inputs = args.get("inputs") if isinstance(args.get("inputs"), dict) else {}

        if not goal:
            return (
                {"error": "goal is required"},
                {"type": "error", "tool": "propose_workflow", "message": "missing goal"},
            )

        dept = self._find_dept_by_name(dept_name)
        if not dept:
            return (
                {"error": f"No '{dept_name}' department found."},
                {"type": "error", "tool": "propose_workflow", "message": "department not found"},
            )

        plan_result = self._planner.plan(
            self.company_id, dept["id"], goal,
            inputs=inputs, history=self._chat_history,
        )
        if plan_result.get("status") == "error":
            return (
                plan_result,
                {"type": "error", "tool": "propose_workflow",
                 "message": plan_result.get("message", "plan failed")},
            )

        integrations = self._planner.enrich_integrations_connected(
            self.company_id, plan_result.get("integrations") or [],
        )
        plan_result["integrations"] = integrations
        plan_result["department_id"] = dept["id"]
        plan_result["department"] = dept["name"]

        missing_connected = [
            i["provider"] for i in integrations
            if i.get("required") and not i.get("connected")
        ]
        action = {k: v for k, v in plan_result.items() if k != "status"}
        action["type"] = "workflow_plan"
        if missing_connected:
            action["integrations_needed"] = missing_connected

        return (
            {
                **plan_result,
                "instruction": plan_result.get("instruction")
                or "Show the plan card. User must approve before run.",
            },
            action,
        )

    def _start_workflow(self, args: dict) -> tuple[dict, dict]:
        dept_name = (args.get("department") or "Marketing").strip()
        slug_hint = (args.get("workflow_slug") or "").strip()
        inputs = args.get("inputs") if isinstance(args.get("inputs"), dict) else {}

        if not slug_hint:
            return (
                {"error": "workflow_slug is required"},
                {"type": "error", "tool": "start_workflow", "message": "missing slug"},
            )

        dept = self._find_dept_by_name(dept_name)
        if not dept:
            return (
                {"error": f"No '{dept_name}' department found."},
                {"type": "error", "tool": "start_workflow", "message": "department not found"},
            )

        prepared = self._workflows.prepare_start(
            self.company_id, dept["id"], slug_hint, inputs,
        )
        status = prepared.get("status")

        if status == "not_found":
            return (
                prepared,
                {"type": "error", "tool": "start_workflow", "message": prepared.get("message", "not found")},
            )

        if status == "intake_needed":
            missing = prepared.get("missing_fields") or []
            action = {
                "type": "workflow_intake",
                "department_id": dept["id"],
                "department": dept["name"],
                "slug": prepared["slug"],
                "name": prepared.get("name"),
                "description": prepared.get("description"),
                "missing_fields": missing,
                "input_specs": prepared.get("input_specs") or [],
                "inputs_partial": prepared.get("inputs_partial") or {},
            }
            return (
                {
                    **prepared,
                    "instruction": prepared.get("instruction")
                    or "Ask the user for missing fields before starting.",
                },
                action,
            )

        try:
            run = self._workflows.start_run(
                self.company_id,
                dept["id"],
                prepared["slug"],
                prepared["inputs"],
                started_by="alex",
                # Remember the chat this started in, so the finished deliverables post back
                # here instead of vanishing behind a bare "Complete".
                chat_session_id=getattr(self, "_thread_id", None),
            )
        except ValueError as e:
            # Pre-flight found unconnected publish platforms - same gate as delegation:
            # surface a connect card instead of a raw error.
            missing = getattr(e, "missing", None)
            if missing:
                return (
                    {
                        "status": "integrations_needed",
                        "missing": missing,
                        "instruction": (
                            f"These platforms are NOT connected: "
                            f"{', '.join(p.replace('_', ' ') for p in missing)}. "
                            "Tell the user the workflow can't start until they connect them, "
                            "and offer to draft the content in the meantime."
                        ),
                    },
                    {"type": "integrations_needed", "missing": missing},
                )
            return (
                {"error": str(e)},
                {"type": "error", "tool": "start_workflow", "message": str(e)},
            )
        except Exception as e:
            log.error(f"start_workflow failed: {e}")
            return (
                {"error": str(e)},
                {"type": "error", "tool": "start_workflow", "message": str(e)},
            )

        run_status = run.get("status") or "running"
        action = {
            "type": "workflow_started",
            "run_id": run.get("id"),
            "workflow_name": run.get("template_name") or prepared.get("name"),
            "slug": prepared["slug"],
            "status": run_status,
            "department_id": dept["id"],
            "department": dept["name"],
            "progress": run.get("progress"),
            "waiting_approval": run_status == "waiting_approval",
        }
        return (
            {
                "status": "started",
                "run_id": run.get("id"),
                "workflow_name": action["workflow_name"],
                "workflow_status": run_status,
                "progress": run.get("progress"),
                "instruction": (
                    "Tell the user the workflow has started. Share name and status. "
                    + ("They must approve spend in Approvals before it continues." if action["waiting_approval"]
                       else "The Marketing team is executing steps now.")
                ),
            },
            action,
        )

    def _crawl_and_extract(self, url: str, instruction: str) -> tuple[dict | None, str]:
        """Crawl a site and have the LLM return structured JSON. Returns (data, raw_text).

        Uses the 70b model, not the 8b fallback: what comes out of here is written into
        the company profile and memory as FACT, and the small model reliably confused
        what a page lists with what the fields mean (it read a site's own department
        names as its 'target audience'). A wrong fact here poisons every downstream
        search and every piece of copy.
        """
        from app.services.website_crawler import WebsiteCrawler
        crawl = WebsiteCrawler().crawl(url)
        text = crawl.get("combined_text") or ""
        if not text:
            return None, ""
        try:
            resp = _llm_call(
                False, GROQ_MODEL,
                messages=[
                    {"role": "system", "content":
                        "You extract structured facts from website text. Output ONLY valid JSON, "
                        "no prose. Read each field name literally and answer THAT question - do "
                        "not paste a list from the page into a field it doesn't answer (a site's "
                        "own product areas or department names are NOT its target audience). "
                        "State only what the text actually supports: use [] for unknown lists and "
                        "\"\" for unknown strings rather than guessing."},
                    {"role": "user", "content": f"{instruction}\n\nWEBSITE TEXT:\n{text[:7000]}"},
                ],
                temperature=0.1, max_tokens=500,
            )
            raw = (resp.choices[0].message.content or "").strip()
            raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
            return json.loads(raw), text
        except Exception as e:
            log.warning(f"crawl extract parse failed: {e}")
            return None, text

    def _analyze_website(self, args: dict) -> tuple[dict, dict]:
        url = (args.get("url") or "").strip()
        if not url:
            return ({"error": "url required"}, {"type": "error", "tool": "analyze_website"})
        # Onboarding's background crawl passes this. It saves the crawl to MEMORY only
        # and never writes the structured profile fields.
        #
        # Why: a homepage rarely states its audience or markets outright, so the
        # extractor fills those fields with whatever list it can see - we watched it
        # write Zavorik AI's own department names ("Marketing, Sales, HR…") in as the target
        # MARKETS. Silently planting a fact the founder never said is exactly what the
        # teams must never do, and profile fields also steer every later web search.
        # Memory is the right home for it: attributed to the site, used as grounding,
        # not asserted as the founder's own answer. When the founder ASKS for this tool
        # (they paste their URL), the fields are filled and reported back so they can
        # see and correct them - that's a different, consented path.
        memory_only = bool(args.get("memory_only"))

        data, text = self._crawl_and_extract(
            url,
            'Extract our company profile as JSON: {"what_we_do": "", "target_audience": [], '
            '"target_markets": [], "positioning": "", "value_props": []}')
        if not data and not text:
            return ({"success": False, "error": "Could not read that website (it may be JS-heavy or blocked)."},
                    {"type": "error", "tool": "analyze_website", "message": "empty crawl"})
        data = data or {}
        cfg_update = {}
        if not memory_only:
            for field in ("target_audience", "target_markets"):
                if data.get(field):
                    cfg_update[field] = data[field]
        if cfg_update:
            self._search_cfg.upsert(self.company_id, cfg_update)
            _invalidate_profile(self.company_id)
        summary = (f"Company profile (from {url}): {data.get('what_we_do','')}. "
                   f"Positioning: {data.get('positioning','')}. "
                   f"Audience: {', '.join(data.get('target_audience', []))}.")
        try:
            self._memory.save(self.company_id, "company_profile",
                              title="Company profile (website)", content=summary,
                              source="website_crawl")
        except Exception:
            pass
        return ({"success": True, "profile": data, "profile_fields_saved": list(cfg_update.keys())},
                {"type": "website_analyzed", "url": url, "saved": list(cfg_update.keys())})

    def _resolve_company_url(self, name: str) -> str:
        """Find a company's official website from its NAME via a factual web search.

        Competitors are stored as names ('Mindra'), but crawling needs a URL - without
        this step the crawl never runs and the team invents competitor facts instead.
        Returns '' if no confident match."""
        name = (name or "").strip()
        if not name:
            return ""
        try:
            from app.services.contextual_search import ContextualSearch
            out = ContextualSearch().search(
                self.company_id, f"{name} official website", max_results=5, factual=True,
            )
        except Exception as e:
            log.warning(f"competitor url lookup failed for '{name}': {e}")
            return ""

        results = out.get("results") or ""
        if not str(results).strip():
            return ""
        try:
            resp = _llm_call(
                _default_use_gemini(),
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": (
                        "You are given web results and a company name. Return the company's OWN "
                        "official homepage URL - not LinkedIn, Crunchbase, a directory, a news "
                        "article, or a competitor. If none of the results is clearly that company's "
                        "own site, return an empty string. Return ONLY JSON: {\"url\": \"...\"}"
                    )},
                    {"role": "user", "content": f"Company: {name}\n\nWeb results:\n{str(results)[:2500]}"},
                ],
                temperature=0,
                max_tokens=120,
            )
            raw = (resp.choices[0].message.content or "").strip()
            m = re.search(r"\{.*\}", raw, re.S)
            url = str((json.loads(m.group(0)) if m else {}).get("url") or "").strip()
        except Exception as e:
            log.warning(f"competitor url pick failed for '{name}': {e}")
            return ""

        if not url or not re.match(r"^https?://", url, re.I):
            return ""
        log.info(f"competitor '{name}' → resolved {url}")
        return url

    def _analyze_competitor(self, args: dict) -> tuple[dict, dict]:
        url = (args.get("url") or "").strip()
        name_arg = (args.get("name") or "").strip()

        # Name only → find their real site first, then crawl it.
        if not url and name_arg:
            url = self._resolve_company_url(name_arg)
            if not url:
                return (
                    {"success": False,
                     "error": f"Could not find an official website for '{name_arg}'.",
                     "instruction": (
                         "Tell the user you couldn't find their site and ask for the URL. "
                         "Do NOT invent this competitor's positioning, pricing or messaging."
                     )},
                    {"type": "error", "tool": "analyze_competitor", "message": "url not found"},
                )

        if not url:
            return ({"error": "pass a competitor url or name"},
                    {"type": "error", "tool": "analyze_competitor"})
        data, text = self._crawl_and_extract(
            url,
            'Extract competitor intelligence as JSON: {"name": "", "what_they_do": "", '
            '"positioning": "", "pricing": "", "channels": [], "key_messaging": [], "strengths": []}')
        if not data and not text:
            return ({"success": False, "error": "Could not read that competitor site."},
                    {"type": "error", "tool": "analyze_competitor", "message": "empty crawl"})
        data = data or {}
        from urllib.parse import urlparse
        domain = urlparse(url if "://" in url else "https://" + url).netloc.replace("www.", "")
        # Prefer the name the user/profile already uses - so 'Mindra' doesn't get
        # re-added as 'Mindra AI' and end up listed twice.
        name = name_arg or data.get("name") or domain
        try:
            cfg = self._search_cfg.get(self.company_id) or {}
            comps = list(cfg.get("competitors") or [])
            known = {c.strip().lower() for c in comps}
            if name.strip().lower() not in known and domain.lower() not in known:
                comps.append(name)
                self._search_cfg.upsert(self.company_id, {"competitors": comps})
                _invalidate_profile(self.company_id)
        except Exception:
            pass
        intel = (f"COMPETITOR {name} ({domain}): {data.get('what_they_do','')}. "
                 f"Positioning: {data.get('positioning','')}. Pricing: {data.get('pricing','')}. "
                 f"Channels: {', '.join(data.get('channels', []))}. "
                 f"Messaging: {', '.join(data.get('key_messaging', []))}.")
        try:
            self._memory.save(self.company_id, "competitor_intel",
                              title=f"Competitor: {name}", content=intel,
                              source="website_crawl")
        except Exception:
            pass
        return ({"success": True, "competitor": name, "intel": data},
                {"type": "competitor_analyzed", "competitor": name, "url": url})

    def _present_visually(self, args: dict) -> tuple[dict, dict]:
        """Validate + normalize the model's viz args into a canonical spec the chat UI
        renders live. On bad args the error tells the model the exact expected shape,
        so its retry (or plain-text fallback) is informed - the user never sees a
        broken chart."""
        from app.agents.visualization import build_spec

        spec, err = build_spec(args)
        if spec is None:
            return (
                {"error": err,
                 "instruction": (
                     "Fix the data to the described shape and call present_visually "
                     "again, or present the answer as plain text."
                 )},
                {"type": "error", "tool": "present_visually", "message": err},
            )
        return (
            {"rendered": True, "viz_type": spec["kind"], "title": spec["title"],
             "instruction": (
                 "The visualization is now displayed in the chat below your reply. What you "
                 "write depends on what was asked.\n"
                 "If the visual IS the answer (their metrics, a breakdown, a trend, the org "
                 "chart): ONE short sentence - what it shows and the key takeaway. Do NOT "
                 "restate the same data as text or bullets; the chart already said it.\n"
                 "If they asked you to EXPLAIN or COMPARE something (how X works, X vs Y): the "
                 "table is the at-a-glance summary, NOT the answer. Still write the real "
                 "explanation - structured, with each dimension actually explained in a line or "
                 "two - and let the table stand alongside it. Handing back a bare table with a "
                 "one-line caption answers less than they asked for."
             )},
            {"type": "visualization", "title": spec["title"],
             "viz_type": spec["kind"], "spec": spec},
        )

    def _show_org_chart(self, args: dict) -> tuple[dict, dict]:
        """Render the company's real AI org hierarchy as a graph. Reads departments +
        agents from the DB - never the model's invention - so it can't hallucinate
        people who aren't on the team."""
        from app.repositories.agent_repository import AgentRepository
        from app.repositories.company_repository import CompanyRepository
        from app.agents.visualization import build_org_chart_spec

        try:
            company = CompanyRepository().get_by_id(self.company_id) or {}
        except Exception:
            company = {}
        company_name = company.get("name") or "Your company"

        try:
            agent_repo = AgentRepository()
            departments = []
            for dept in self._departments.get_by_company(self.company_id) or []:
                if (dept.get("status") or "active") != "active":
                    continue
                agents = agent_repo.get_by_department(dept["id"], active_only=True) or []
                departments.append({
                    "name": dept.get("name"),
                    "agents": [
                        {"id": a.get("id"), "name": a.get("name"), "role": a.get("role"),
                         "node_type": a.get("node_type"), "parent_id": a.get("parent_id")}
                        for a in agents
                    ],
                })
        except Exception as e:
            log.warning(f"show_org_chart data fetch failed: {e}")
            departments = []

        spec, err = build_org_chart_spec(company_name, departments)
        if spec is None:
            return (
                {"error": err,
                 "instruction": (
                     "There's no team structure to chart yet. Tell the user they can add "
                     "departments/agents first - do NOT invent an org chart."
                 )},
                {"type": "error", "tool": "show_org_chart", "message": err},
            )
        return (
            {"rendered": True, "title": spec["title"],
             "instruction": (
                 "The org chart is now displayed below your reply. Reference it in ONE "
                 "short sentence - do NOT list out the whole roster as text."
             )},
            {"type": "visualization", "title": spec["title"],
             "viz_type": "org_chart", "spec": spec},
        )

    def _get_tasks(self, args: dict) -> tuple[dict, dict]:
        tasks = self._tasks.get_by_company(self.company_id, args.get("status"))
        summary = [
            {
                "id": t["id"],
                "title": t["title"],
                "status": t.get("display_status", t.get("status")),
                # Who owns each task. Without this the model can't answer "who is doing
                # what" from the data, so it guesses an owner off the roster - inventing an
                # assignee is worse than an unglamorous field. None means genuinely
                # unassigned, which is itself the honest answer to "who will do this?".
                "assigned_to": t.get("assigned_to"),
                "due_date": t.get("due_date"),
                "is_overdue": t.get("is_overdue", False),
            }
            for t in tasks[:20]
        ]
        return (
            {"tasks": summary, "total": len(tasks)},
            {"type": "tasks_fetched", "count": len(tasks)},
        )

    # ── Approval handlers ─────────────────────────────────────────────────────

    def _post_approval_instruction(self, reviewed: dict) -> str:
        """What Alex must do AFTER an approval executes - type-aware, never a soft promise.

        Hiring approvals unblock more agent work. Social / ads / email approvals EXECUTE
        on approve - the honest reply is the execution_result, not 'Marketing is moving
        forward'.
        """
        atype = (reviewed.get("type") or "").strip()
        title = (reviewed.get("title") or "this request").strip()
        result = reviewed.get("execution_result") or {}
        status = (result.get("status") or "").strip()
        detail = (
            result.get("message") or result.get("error") or result.get("link") or ""
        ).strip()

        publish_types = {
            "social_post", "multi_channel_post", "social_campaign",
            "email_campaign", "outreach_email", "outreach_sequence",
            "blog_publish", "landing_page_publish", "ads_campaign",
        }
        if atype in publish_types:
            if status in ("published", "partially_published", "success",
                          "queued", "scheduled", "workflow_resumed",
                          "agent_review_approved"):
                link = (result.get("link") or "").strip()
                extra = f" Link/ref: {link}." if link else (f" Detail: {detail}." if detail else "")
                return (
                    f"Approved and EXECUTED ({status}). Tell the founder the outcome "
                    f"plainly for '{title}'.{extra} Do NOT call delegate_to_department. "
                    f"Do NOT say Marketing/Sales is 'moving forward' or 'scheduling next' - "
                    f"the gated action already ran."
                )
            if status in ("not_connected", "not_published", "error", "blocked",
                          "submitted_unverified"):
                return (
                    f"Approved but did NOT fully complete ({status}). Tell the founder "
                    f"honestly: {detail or 'publish/launch failed'}. If needs_reconnect, "
                    f"offer Integrations. Do NOT claim the team is proceeding, and do NOT "
                    f"re-delegate as if nothing was attempted."
                )
            if status in ("no_executor", ""):
                # Fall through to department continue below.
                pass
            else:
                return (
                    f"Approved. Execution status={status or 'unknown'}. "
                    f"Report that fact{(': ' + detail) if detail else ''}. "
                    f"Do not invent a follow-up pipeline."
                )

        if atype == "hiring_step_action":
            dept_name = self._dept_name_for_approval(reviewed) or "HR"
            return (
                f"Approved - now CONTINUE. In this same turn call "
                f"delegate_to_department('{dept_name}', '{title} is APPROVED - proceed now: "
                f"continue the hiring pipeline (source/evaluate candidates and next steps).') "
                f"so the work actually runs. Do not stop at 'approved'."
            )

        # Generic / agent_review / workflow: continue with the owning department if any.
        dept_name = self._dept_name_for_approval(reviewed)
        if dept_name:
            return (
                f"Approved - now CONTINUE. In this same turn call "
                f"delegate_to_department('{dept_name}', '{title} is APPROVED - proceed now: "
                f"adapt, finalize, and complete the next concrete step for this request.') "
                f"Wait for their deliverable. Do NOT reply with only 'the team is moving "
                f"forward' - that is a soft promise, not a result."
            )
        return (
            f"Approved '{title}'. Report the execution result "
            f"({status or 'done'}){(': ' + detail) if detail else ''}. "
            f"Only re-delegate if the result explicitly says more agent work is required."
        )

    def _dept_name_for_approval(self, reviewed: dict) -> str | None:
        try:
            did = reviewed.get("department_id")
            if not did:
                return None
            for d in (self._departments.get_by_company(self.company_id) or []):
                if d.get("id") == did:
                    return d.get("name")
        except Exception:
            return None
        return None

    def _get_approvals(self, args: dict) -> tuple[dict, dict]:
        approvals = self._approvals.get_by_company(self.company_id, args.get("status"))
        summary = [
            {"id": a["id"], "title": a["title"], "status": a["status"]}
            for a in approvals[:20]
        ]
        return (
            {"approvals": summary, "total": len(approvals)},
            {"type": "approvals_fetched", "count": len(approvals)},
        )

    def _recall_brand_profile_dict(self) -> dict | None:
        """Same shape writers use - brand_profile memory JSON, or None."""
        try:
            rows = self._memory.get_by_type(self.company_id, "brand_profile", limit=1)
        except Exception:
            return None
        if not rows:
            return None
        raw = rows[0].get("content") or ""
        i = raw.find("{")
        if i < 0:
            return None
        try:
            d = json.loads(raw[i:])
            return d if isinstance(d, dict) else None
        except Exception:
            return None

    def _get_brand_strategy(self, args: dict) -> tuple[dict, dict]:
        """Present the on-file brand strategy; generate once from the site if missing.

        Measured: founder asked 'give me brand strategy' with a brand_profile already
        saved at onboarding, and Alex offered to CREATE a Brand Strategist agent
        because Marketing wasn't installed - instead of reading the profile. Sage was
        never the right call either (she owns landing pages).
        """
        from app.agents.marketing.brand_strategist import BrandStrategist
        from app.services.onboarding_service import OnboardingService

        refresh = bool(args.get("refresh"))
        profile = None if refresh else self._recall_brand_profile_dict()
        generated = False

        # Ambition-altitude prompting used to save services firms as "platforms".
        # Soft-ground those before presenting so Alex doesn't re-ship the leak.
        if profile and not refresh:
            cat = str(profile.get("company_category") or "")
            bm = (profile.get("meta") or {}).get("business_model")
            if BrandStrategist._PLATFORM_CLAIM.search(cat) and bm != "product":
                try:
                    node = {
                        "id": "brand-ground", "role": "brand_strategist",
                        "name": "Sterling", "department_id": None,
                        "system_prompt": "", "field": "brand strategy",
                    }
                    strat = BrandStrategist(self.company_id, node)
                    site = strat._brand_site_url()
                    own = BrandStrategist._crawl_for_brand(site) if site else {}
                    fixed = BrandStrategist._ground_profile_to_evidence(
                        profile, own, notes="")
                    if fixed.get("company_category") != profile.get("company_category"):
                        strat._save_brand_profile(fixed)
                        profile = fixed
                        generated = True
                        log.info(
                            f"get_brand_strategy: grounded leaked platform category → "
                            f"{fixed.get('company_category')}"
                        )
                except Exception as e:
                    log.warning(f"get_brand_strategy ground failed: {e}")

        if not profile or not (
            profile.get("company_positioning") or profile.get("company_category")
        ):
            try:
                out = OnboardingService._ensure_brand_strategy(
                    self.company_id, force=refresh)
                generated = not out.get("skipped")
            except Exception as e:
                log.warning(f"get_brand_strategy ensure failed: {e}")
            profile = self._recall_brand_profile_dict()
        elif refresh:
            try:
                out = OnboardingService._ensure_brand_strategy(
                    self.company_id, force=True)
                generated = not out.get("skipped")
            except Exception as e:
                log.warning(f"get_brand_strategy refresh failed: {e}")
            profile = self._recall_brand_profile_dict()

        if not profile:
            return (
                {"success": False,
                 "error": "No brand strategy on file yet and auto-generate failed. "
                          "Share the company website or install Marketing so Sterling "
                          "can set it.",
                 "instruction": "Say plainly that strategy isn't on file yet and offer "
                                "to retry after they confirm the website, or to install "
                                "Marketing. Do NOT invent a positioning."},
                {"type": "brand_strategy", "exists": False},
            )

        mh = profile.get("messaging_hierarchy") if isinstance(
            profile.get("messaging_hierarchy"), dict) else {}
        proof = profile.get("proof_strategy") if isinstance(
            profile.get("proof_strategy"), dict) else {}
        summary = {
            "company_category": profile.get("company_category"),
            "category_confidence": profile.get("category_confidence"),
            "category_is_not": profile.get("category_is_not"),
            "company_positioning": profile.get("company_positioning"),
            "core_worldview": profile.get("core_worldview"),
            "primary_message": (mh or {}).get("primary_message"),
            "secondary_messages": (mh or {}).get("secondary_messages"),
            "target_audience": profile.get("target_audience"),
            "elevator_pitch": profile.get("elevator_pitch"),
            "homepage_message": profile.get("homepage_message"),
            "objections": (profile.get("objections") or [])[:5],
            "proof_allowed": (proof or {}).get("allowed_social_proof"),
            "proof_not_allowed": (proof or {}).get("not_allowed"),
            "competitor_matrix": (profile.get("competitor_matrix") or [])[:5],
            "taglines": profile.get("taglines"),
        }
        return (
            {"success": True, "generated_now": generated, "strategy": summary,
             "instruction": "Present this as the company's brand strategy - lead with "
                            "category + positioning, then worldview, primary message, "
                            "audience, objections, proof rules, and competitors. Do not "
                            "offer to create a Brand Strategist agent; this IS the "
                            "strategy. Sage is not needed for this ask."},
            {"type": "brand_strategy", "exists": True, "generated_now": generated},
        )

    # ── Memory handlers ───────────────────────────────────────────────────────

    def _log_metric(self, args: dict) -> tuple[dict, dict]:
        metric_name = args["metric_name"]
        value       = args["value"]
        period      = args.get("period", "")
        unit        = args.get("unit", "")
        notes       = args.get("notes", "")

        # One metric + period = one data point. The model sometimes logs the same figure
        # twice in a turn under different units ("1200000 INR" and "12 lakh INR"), which
        # forecast() would then read as two real, wildly different observations. Keep the
        # first write and ignore the echo - a genuine correction arrives in a later turn.
        key = (str(metric_name).strip().lower(), str(period).strip().lower())
        if key in self._logged_metrics:
            first = self._logged_metrics[key]
            log.info(
                f"CeoAgent log_metric: ignoring duplicate {metric_name} ({period}) "
                f"= {value} {unit} - already logged {first} this turn"
            )
            return (
                {"success": True, "metric": metric_name, "value": first,
                 "period": period, "note": "already logged this turn - not duplicated"},
                {"type": "metric_logged", "metric": metric_name, "value": first,
                 "period": period, "duplicate_ignored": True},
            )
        self._logged_metrics[key] = value

        parts = [f"KPI: {metric_name} = {value}"]
        if unit:   parts.append(f"Unit: {unit}")
        if period: parts.append(f"Period: {period}")
        if notes:  parts.append(f"Notes: {notes}")
        content = " | ".join(parts)

        self._memory.save(
            company_id=self.company_id,
            memory_type="kpi",
            title=f"KPI: {metric_name}",
            content=content,
            source="user_marked",
        )
        log.info(f"CeoAgent log_metric: {metric_name}={value} ({period})")
        return (
            {"success": True, "metric": metric_name, "value": value, "period": period},
            {"type": "metric_logged", "metric": metric_name, "value": value, "period": period},
        )

    def _forecast(self, args: dict) -> tuple[dict, dict]:
        metric  = args["metric"]
        horizon = args["horizon"]
        context = args.get("context", "")

        # Pull saved KPI history from memory
        kpi_entries_raw = self._memory.get_by_type(self.company_id, "kpi", limit=20)
        all_contents = [e["content"] for e in kpi_entries_raw]

        # Parse into numeric data points using forecast_service (NO LLM guessing)
        parsed = parse_kpi_entries(all_contents, metric)
        values  = [p["value"]  for p in parsed]
        periods = [p["period"] for p in parsed]
        unit    = parsed[0]["unit"] if parsed else ""

        # How many periods forward?
        n_periods = horizon_to_periods(horizon)

        # MATH-BASED forecast - Python calculates, LLM only formats
        forecast_result = calculate_forecast(values, periods_ahead=n_periods)
        forecast_text   = format_forecast(forecast_result, metric, unit, horizon)

        # Industry context via web (for LLM explanation only, NOT for numbers)
        industry = ""
        try:
            results = tavily_search(
                f"{metric} industry average growth rate benchmark {horizon}",
                max_results=3,
            )
            industry = fmt_results(results)
        except Exception:
            pass

        log.info(
            f"CeoAgent forecast: {metric} → {horizon} | "
            f"{len(values)} data points | method={forecast_result.get('method')}"
        )
        return (
            {
                "metric": metric,
                "horizon": horizon,
                "data_points_found": len(values),
                "historical_periods": periods,
                "calculated_forecast": forecast_text,
                "industry_context": industry,
                "user_context": context,
                "instruction": (
                    "The forecast numbers above were CALCULATED BY PYTHON MATH - do not change them. "
                    "Present the Conservative / Expected / Optimistic values exactly as shown. "
                    "Add: (1) what assumptions drive the range, (2) biggest risks, "
                    "(3) 2-3 actions to hit the Expected target. Keep it concise."
                ),
            },
            {"type": "forecast_generated", "metric": metric, "horizon": horizon,
             "expected": forecast_result.get("expected")},
        )

    def _growth_insight(self, args: dict) -> tuple[dict, dict]:
        focus  = args["focus_area"]
        period = args.get("timeframe", "next quarter")

        # --- Python-calculated analytics (zero hallucination) ---

        # Task velocity via numpy
        all_tasks = self._tasks.get_by_company(self.company_id)
        velocity  = analyze_task_velocity(all_tasks)

        # KPI trend direction via numpy (growing/declining/flat per metric)
        kpi_entries = self._memory.get_by_type(self.company_id, "kpi", limit=30)
        all_kpi_contents = [e["content"] for e in kpi_entries]
        if focus != "overall":
            relevant_contents = [c for c in all_kpi_contents if focus.lower() in c.lower()]
        else:
            relevant_contents = all_kpi_contents
        kpi_trends = analyze_kpi_trends(relevant_contents or all_kpi_contents)

        # Format the computed data block for LLM
        analytics_block = format_growth_analytics(velocity, kpi_trends)

        # --- Context from memory ---
        plans    = self._memory.get_by_type(self.company_id, "plan",     limit=4)
        research = self._memory.get_by_type(self.company_id, "research", limit=2)

        # --- Industry benchmarks via web (context only, not for numbers) ---
        web_benchmarks = ""
        try:
            results = tavily_search(
                f"{focus} growth strategies {period} best practices SaaS startup",
                max_results=4,
            )
            web_benchmarks = fmt_results(results)
        except Exception:
            pass

        # Is there enough REAL company signal to ground a tailored answer, or
        # would we just be dumping generic SaaS advice? A brand-new workspace with
        # no logged KPIs/tasks/plans has nothing to analyse.
        has_real_data = bool(all_tasks) or bool(relevant_contents or all_kpi_contents) or bool(plans)

        log.info(
            f"CeoAgent growth_insight: focus={focus} | "
            f"velocity={velocity['completion_rate']}% | {len(kpi_trends)} KPI trends | "
            f"real_data={has_real_data}"
        )

        if has_real_data:
            instruction = (
                f"Talk to the founder like their sharp Chief of Staff who actually knows this "
                f"business - NOT a consulting deck. Ground everything in the COMPUTED ANALYTICS "
                f"above (Python-calculated, use as truth) and their plans/research. "
                f"Lead with the single most important read on '{focus}' right now - cite a real "
                f"number. Then the 2-3 moves that actually matter given THIS company's state, and "
                f"name what's blocking them. Flowing, human prose - a couple of tight paragraphs, "
                f"not a numbered framework. Only bullet a short action list if it genuinely helps. "
                f"Concrete and specific to this company; skip anything generic enough to "
                f"apply to any SaaS. End by pointing at the one thing to do first."
            )
        else:
            instruction = (
                f"IMPORTANT: this workspace has NO logged metrics, tasks, or plans yet, so there is "
                f"nothing real to analyse for '{focus}'. Do NOT invent a polished generic growth "
                f"strategy - that reads like a chatbot and would be fabricated. Instead, as their "
                f"Chief of Staff, be honest and human: say plainly that you can give a real, tailored "
                f"read once you have their actual numbers, and ask for the 1-2 specific things you'd "
                f"need to start (e.g. current revenue/users and the one goal that matters most this "
                f"{period}). You may offer ONE genuinely useful starting thought, but keep it short, "
                f"conversational, and clearly framed as a starting point - not a full plan. No long "
                f"bullet frameworks."
            )

        return (
            {
                "focus_area":        focus,
                "timeframe":         period,
                "computed_analytics": analytics_block,
                "has_real_data":      has_real_data,
                "active_plans":       [p.get("content", "")[:250] for p in plans],
                "recent_research":    [r.get("content", "")[:250] for r in research],
                "industry_context":   web_benchmarks,
                "instruction":        instruction,
            },
            {
                "type":            "growth_insight_done",
                "focus":           focus,
                "completion_rate": velocity["completion_rate"],
                "kpi_trends":      len(kpi_trends),
            },
        )

    def _deep_research(self, args: dict) -> tuple[dict, dict]:
        topic = args["topic"]
        questions = args.get("questions") or [topic]
        save = args.get("save_to_memory", True)

        # Pull existing company knowledge first
        memory_hits = []
        try:
            memory_hits = self._memory.search(self.company_id, topic, limit=3)
        except Exception:
            pass

        # Run up to 3 contextual web searches (one per question angle) - scoped to
        # the company profile so research stays on-topic.
        web_chunks: list[str] = []
        for q in questions[:3]:
            out = self._search.search(self.company_id, q, max_results=4)
            if out["results"] and not out["results"].startswith("No relevant"):
                web_chunks.append(f"### {q}\n{out['results']}")
        web_text = "\n\n".join(web_chunks)
        all_web = web_chunks  # for the save-guard below

        # Save consolidated research to memory
        if save and (all_web or memory_hits):
            content = f"RESEARCH: {topic}\n\n{web_text[:2000]}"
            try:
                self._memory.save(
                    company_id=self.company_id,
                    memory_type="research",
                    title=f"Research: {topic[:80]}",
                    content=content,
                    source="ceo_suggested",
                )
            except Exception as e:
                log.warning(f"Failed to save research to memory: {e}")

        log.info(f"CeoAgent deep_research: '{topic}' → {len(all_web)} web sources, {len(memory_hits)} memory hits")
        return (
            {
                "topic": topic,
                "web_results": web_text,
                "memory_results": [m.get("content", "")[:300] for m in memory_hits],
                "sources_count": len(all_web),
                "saved_to_memory": save,
                "instruction": (
                    "Synthesize the research above into a clear summary. "
                    "STRICT RULE: Only include facts explicitly stated in the sources above. "
                    "Do NOT add any information from training data or general knowledge. "
                    "If a fact isn't in the sources, say 'not found in sources'. "
                    "For each key claim, reference which source (1, 2, 3...) it came from."
                ),
            },
            {"type": "research_done", "topic": topic, "sources": len(all_web)},
        )

    def _verify(self, args: dict) -> tuple[dict, dict]:
        verify_type = args["type"]

        if verify_type == "task_status":
            task_id = args.get("task_id", "")
            if not task_id:
                return (
                    {"verified": False, "error": "task_id required for task_status verify"},
                    {"type": "verified", "result": "Missing task_id"},
                )
            task = self._tasks.get_by_id(task_id, self.company_id)
            if task:
                return (
                    {"verified": True, "task_id": task_id, "title": task["title"], "status": task["status"]},
                    {"type": "verified", "result": f"Task '{task['title']}' → {task['status']}"},
                )
            return (
                {"verified": False, "error": "Task not found"},
                {"type": "verified", "result": "Task not found in database"},
            )

        if verify_type == "web_claim":
            claim = args.get("claim", "")
            if not claim:
                return {"verified": False, "error": "claim required"}, {"type": "error", "tool": "verify"}
            results = tavily_search(f"fact check: {claim}", max_results=4)
            evidence = fmt_results(results)

            # Python scores the verdict - LLM only explains, doesn't decide
            claim_lower = claim.lower()
            mention_count = sum(
                1 for r in results
                if any(w in (r.get("content", "") + r.get("title", "")).lower()
                       for w in claim_lower.split()[:4])
            )
            if mention_count >= 3:
                verdict = "SUPPORTED"
            elif mention_count == 2:
                verdict = "PARTIALLY_SUPPORTED"
            elif mention_count == 1:
                verdict = "WEAK_EVIDENCE"
            else:
                verdict = "NOT_FOUND_IN_SOURCES"

            log.info(f"CeoAgent verify web_claim: '{claim[:50]}' → {verdict} ({mention_count} sources)")
            return (
                {
                    "claim": claim,
                    "verdict": verdict,
                    "sources_matching": mention_count,
                    "sources_total": len(results),
                    "evidence": evidence,
                    "instruction": (
                        f"The Python-computed verdict is: {verdict} ({mention_count}/{len(results)} sources mention it). "
                        "Present this verdict clearly. Explain what the evidence says. "
                        "Do NOT change the verdict. If NOT_FOUND_IN_SOURCES, say the claim couldn't be verified."
                    ),
                },
                {"type": "verified", "result": f"{verdict}: {claim[:50]}"},
            )

        if verify_type == "integration_status":
            provider = normalize_provider(args.get("provider", ""))
            _, integration = resolve_connected_integration(self._integrations, self.company_id, provider)
            connected = integration is not None
            return (
                {"provider": provider, "connected": connected, "status": "connected" if connected else "not_connected"},
                {"type": "verified", "result": f"{provider} is {'✓ connected' if connected else '✗ not connected'}"},
            )

        return (
            {"error": f"Unknown verify type: {verify_type}"},
            {"type": "error", "tool": "verify", "message": f"Unknown type: {verify_type}"},
        )

    def _web_search(self, args: dict) -> tuple[dict, dict]:
        query = args["query"]
        max_results = min(int(args.get("max_results") or 5), 8)
        # Contextual: scoped to the company profile + recency + relevance filtering,
        # so Alex doesn't act on generic/off-topic/stale results.
        out = self._search.search(self.company_id, query, max_results=max_results)
        formatted = out["results"]
        if formatted.startswith("No relevant"):
            return (
                {"results": [], "note": "No relevant results found."},
                {"type": "web_searched", "query": out["query_used"], "results_count": 0},
            )
        log.info(f"CeoAgent web_search (contextual): '{out['query_used']}'")
        return (
            {
                "results": formatted,
                "query": out["query_used"],
                "recency": out["recency"],
                "instruction": "Answer using ONLY what is in these search results. Do not add facts from training data.",
            },
            {"type": "web_searched", "query": out["query_used"]},
        )

    def _create_plan(self, args: dict) -> tuple[dict, dict]:
        goal = args["goal"]
        steps = args.get("steps") or []
        timeline = args.get("timeline", "")
        priority = args.get("priority", "normal")

        steps_text = "\n".join(f"{i+1}. {s}" for i, s in enumerate(steps))
        content = f"PLAN: {goal}\n{steps_text}"
        if timeline:
            content += f"\nTimeline: {timeline}"

        try:
            self._memory.save(
                company_id=self.company_id,
                memory_type="plan",
                title=f"Plan: {goal[:80]}",
                content=content,
                source="ceo_suggested",
            )
        except Exception as e:
            log.warning(f"Failed to save plan to memory: {e}")

        return (
            {"success": True, "goal": goal, "steps": steps, "steps_count": len(steps)},
            {"type": "plan_created", "goal": goal, "steps_count": len(steps), "priority": priority},
        )

    def _search_memory(self, args: dict) -> tuple[dict, dict]:
        query = args["query"]
        limit = args.get("limit", 5)
        results = self._memory.search(
            company_id=self.company_id,
            query=query,
            limit=limit,
        )
        formatted = [
            {
                "content": r.get("content", "")[:500],
                "memory_type": r.get("memory_type"),
                "created_at": str(r.get("created_at", "")),
            }
            for r in results
        ]
        return (
            {"results": formatted, "count": len(formatted), "query": query},
            {"type": "memory_searched", "query": query, "results_count": len(formatted)},
        )

    def _recall_conversations(self, args: dict) -> tuple[dict, dict]:
        query = args["query"]
        limit = min(int(args.get("limit") or 4), 8)
        try:
            from app.services.conversation_recall_service import ConversationRecallService
            hits = ConversationRecallService().recall(self.company_id, query, limit=limit)
        except Exception as e:
            log.warning(f"recall_conversations failed: {e}")
            hits = []
        return (
            {"conversations": hits, "count": len(hits), "query": query,
             # Said plainly, because "no results" and "the feature isn't on yet" lead to
             # very different replies and the model can't tell them apart otherwise.
             "note": ("No earlier conversation matches. Either it wasn't discussed before, "
                      "or it was too recent to have been summarised yet.") if not hits else None},
            {"type": "conversations_recalled", "query": query, "results_count": len(hits)},
        )

    def _find_deliverable(self, args: dict) -> tuple[dict, dict]:
        from app.services.research_deliverable_service import ResearchDeliverableService
        svc = ResearchDeliverableService()
        report_id = (args.get("report_id") or "").strip()
        if report_id:
            doc = svc.read(self.company_id, report_id)
            if not doc:
                return ({"error": f"No deliverable {report_id}."},
                        {"type": "error", "message": "deliverable not found"})
            return ({"report_id": report_id, "title": doc.get("title"),
                     "content": (doc.get("content") or "")[:12000]},
                    {"type": "deliverable_read", "report_id": report_id,
                     "title": doc.get("title")})
        recent = svc.list_recent(self.company_id, limit=25)
        return (
            {"deliverables": recent, "count": len(recent),
             "note": "Pass a report_id to read one in full." if recent else "Nothing produced yet."},
            {"type": "deliverables_listed", "results_count": len(recent)},
        )

    def _write_deliverable(self, args: dict) -> tuple[dict, dict]:
        title = (args.get("title") or "").strip()
        markdown = (args.get("markdown") or "").strip()
        if not title or not markdown:
            return ({"error": "Both title and markdown are required."},
                    {"type": "error", "message": "deliverable needs a title and content"})
        # A document is something the user opens later, on its own, with none of this
        # conversation around it. A few lines is a chat reply that has been given a
        # filename - worse than just saying it, because it looks like a document.
        if len(markdown) < 200:
            return ({"error": "Too short to be a document - reply in chat instead."},
                    {"type": "error", "message": "content too short for a document"})

        # Same lesson as specialists: a prompt rule is a suggestion; a code check is a
        # guarantee. Money / % / credential claims must appear in sources Alex actually has.
        # Lazy import — content_base → marketing → base → ceo_agent is circular at module load.
        from app.agents.marketing.content_base import unsourced_claims
        sources = self._fabrication_sources_for_write()
        flagged = unsourced_claims(markdown, sources)
        if flagged:
            log.warning(f"Alex write_deliverable fabrication gate: {flagged[:8]}")
            return (
                {
                    "error": (
                        "Document blocked — it contains checkable specifics that are not in "
                        "memory or research from this turn: "
                        + "; ".join(flagged[:8])
                        + ". Research first (web_search / deep_research / analyze_*) or remove "
                        "the invented numbers/credentials, then rewrite."
                    ),
                    "unsourced_claims": flagged[:12],
                    "refused": True,
                },
                {
                    "type": "error",
                    "tool": "write_deliverable",
                    "message": "fabrication gate blocked unsourced claims",
                    "unsourced_claims": flagged[:12],
                },
            )

        from app.services.research_deliverable_service import ResearchDeliverableService
        manifest = ResearchDeliverableService().write_doc(
            self.company_id, agent_role="ceo", title=title, markdown=markdown)
        artifacts = _harvest_artifacts({"artifacts": [manifest]})
        # Register it so it appears under Documents, not only in this reply - a file
        # that exists but can't be found again is barely a deliverable.
        try:
            from app.core.container import container
            container.document.register_deliverables(self.company_id, artifacts)
        except Exception as e:
            log.warning(f"deliverable registration failed: {e}")
        return (
            {"success": True, "report_id": manifest.get("report_id"), "title": title,
             "files": artifacts},
            {"type": "deliverable_created", "report_id": manifest.get("report_id"),
             "title": title, "artifacts": artifacts},
        )

    def _fabrication_sources_for_write(self) -> str:
        """What Alex actually knows this turn — used by the write_deliverable gate."""
        parts: list[str] = []
        try:
            for m in (getattr(self, "_chat_history", None) or [])[-8:]:
                c = (m.get("content") or "").strip()
                if c:
                    parts.append(c[:2000])
        except Exception:
            pass
        try:
            rows = self._memory.search(self.company_id, "company facts metrics", limit=6)
            for r in rows or []:
                c = (r.get("content") or "").strip()
                if c:
                    parts.append(c[:800])
        except Exception:
            pass
        return "\n".join(parts)

    _UNCERTAIN_PHRASES = (
        "i'm not sure", "i think", "might be", "probably", "i believe",
        "i'm guessing", "i don't know", "not certain", "may be", "could be",
        "i cannot confirm", "i can't confirm", "possibly",
    )

    def _reply_is_grounded(self, response: str, actions: list) -> bool:
        """Is the assistant reply reliable enough to store as a fact?

        Used only to decide whether to keep the assistant's text alongside the
        user's message. The user's message is always saved regardless.
        """
        if len(response) < 50:
            return False
        if actions and all(a.get("type") == "error" for a in actions):
            return False
        resp_lower = response.lower()
        if any(phrase in resp_lower for phrase in self._UNCERTAIN_PHRASES):
            return False
        grounded_types = {
            "web_searched", "memory_searched", "research_done", "forecast_generated",
            "growth_insight_done", "verified", "tasks_fetched", "approvals_fetched",
        }
        has_grounded_action = any(a.get("type") in grounded_types for a in actions)
        if not has_grounded_action and len(response) > 200:
            return False
        return True

    def _save_response_memory(self, user_message: str, response: str, actions: list) -> None:
        """Persist the turn to long-term memory.

        The user's message is ground truth - emails, names, decisions, deal
        values, preferences all live here - so every substantive user message is
        saved and the semantic index handles recall later (no tool-specific
        extraction). The assistant's reply is only kept when it looks grounded,
        so we never store hallucinated text back as a "fact".
        """
        if not user_message or len(user_message.strip()) < 5:
            return  # trivial turn (greetings, "ok", "thanks") - skip noise

        if self._reply_is_grounded(response, actions):
            content = f"Q: {user_message}\nA: {response}"
        else:
            content = f"User: {user_message}"  # remember what they said, drop ungrounded reply

        try:
            self._memory.save(
                company_id=self.company_id,
                memory_type="ceo_conversation",
                title=user_message[:100],
                content=content,
                source="automatic",
            )
        except Exception as e:
            log.warning(f"Failed to save response memory: {e}")

        # Feed structured memory from the same turn - one background pass extracts the
        # entities+relationships (knowledge graph), any consequential decision, and any
        # trackable fact (temporal), so capture is reliable instead of depending on Alex
        # remembering to call a tool. Best-effort: never slows or breaks the turn.
        self._ingest_memory_async(content)

    def _ingest_memory_async(self, text: str) -> None:
        if not text or len(text) < 40:
            return
        cid = self.company_id
        def _work():
            try:
                from app.services.memory_ingest_service import MemoryIngestService
                MemoryIngestService().ingest(cid, text, source="conversation")
            except Exception as e:
                log.debug(f"memory ingest skipped: {e}")
        try:
            import threading
            threading.Thread(target=_work, daemon=True).start()
        except Exception:
            pass

    # ── Confirm-before-create ─────────────────────────────────────────────────

    def _agent_creation_proposal(self, dept_name: str, task: str) -> tuple[dict, dict]:
        """Return a PROPOSAL to create a new agent / install a catalog team - no work yet.

        Catalog teams (Marketing, Sales, Finance, HR & People): emit Install & run so the
        founder clicks once, the full template installs, and the original ask runs on that
        team. Everything else keeps the ephemeral Create & run card.
        """
        from app.services.onboarding_service import OnboardingService, match_core_department

        catalog = match_core_department(dept_name)
        if catalog:
            try:
                templates = OnboardingService().get_department_templates()
            except Exception as e:
                log.warning(f"get_department_templates failed: {e}")
                templates = []
            tmpl = next((t for t in templates if t.get("name") == catalog), None)
            tid = (tmpl or {}).get("id")
            if tid:
                return (
                    {
                        "status": "department_install_proposed",
                        "department": catalog,
                        "template_id": tid,
                        "instruction": (
                            f"We don't have the {catalog} team installed yet. Tell the user "
                            f"that plainly in one sentence, then point them at the Install & run "
                            f"button for {catalog} - clicking it installs the full team and runs "
                            "their request right away. Do NOT send them to the Departments page. "
                            "Do NOT claim any work is done - nothing has been installed or run yet."
                        ),
                    },
                    {
                        "type": "department_install_proposal",
                        "department": catalog,
                        "template_id": tid,
                        "display_name": catalog,
                        "summary": (
                            f"Full {catalog} team with its specialists - installs permanently, "
                            "then runs your request"
                        ),
                        "task": task,
                        "install_and_run": True,
                    },
                )

        from app.services.ephemeral_agent_service import EphemeralAgentService
        try:
            preview = EphemeralAgentService().preview_department(
                self.company_id, dept_name, task,
            )
        except Exception as e:
            log.warning(f"preview_department failed: {e}")
            preview = {
                "display_name": f"{dept_name.title()} Specialist" if dept_name else "Specialist",
                "department": dept_name,
                "summary": f"handle {dept_name.lower()} work" if dept_name else "handle this task",
                "needs_execution": False,
            }
        # When the caller didn't name a department, use the one the LLM inferred from
        # the task so the proposal card and copy read naturally (never an empty name).
        dept_name = dept_name or (preview.get("department") or "").strip() or "Specialist Team"
        display_name = preview.get("display_name") or f"{dept_name.title()} Specialist"
        summary = preview.get("summary") or f"handle {dept_name.lower()} work"
        return (
            {
                "status": "agent_creation_proposed",
                "department": dept_name,
                "display_name": display_name,
                "summary": summary,
                "instruction": (
                    f"We don't have a {dept_name} team yet. Tell the user this plainly, then "
                    f"propose creating {display_name} - who would {summary}. Ask if they'd like "
                    "you to create this agent to handle it. Do NOT claim any work is done - "
                    "nothing has been created or run yet. Keep it to 1-2 natural sentences; "
                    "the interface shows a Create button, so don't ask them to type 'yes'."
                ),
            },
            {
                "type": "agent_creation_proposal",
                "department": dept_name,
                "display_name": display_name,
                "summary": summary,
                "needs_execution": bool(preview.get("needs_execution")),
                "task": task,
            },
        )

    def _agent_provisioned_result(
        self, dept: dict, agent: dict, session_id: str | None, is_ephemeral: bool,
        *, already_existed: bool = False,
    ) -> tuple[dict, dict]:
        """Confirmation for a pure 'create an agent' request - the agent now exists
        and is ready, but NO work has been run. If a fitting agent was ALREADY on
        the team, we say so instead of creating a duplicate. Reuses the temporary-
        team keep/discard UI shape so a freshly-created agent can still be kept."""
        name = agent.get("name") or "Your new agent"
        title = agent.get("field") or (agent.get("role") or "specialist").replace("_", " ")

        if already_existed:
            self._orch(event="activity",
                       message=f"{title} ({name}) already on {dept['name']} - ready to use.")
            return (
                {
                    "status": "agent_already_exists",
                    "department": dept["name"],
                    "agent": name,
                    "role": title,
                    "instruction": (
                        f"Tell the user they ALREADY have a {title} ({name}) on the {dept['name']} "
                        "team, so there's no need to create another. Offer to put them to work - "
                        "ask what they'd like done. Do NOT claim a new agent was created. 1-2 "
                        "friendly sentences."
                    ),
                },
                {
                    "type": "agent_already_exists",
                    "department": dept["name"],
                    "agent": name,
                    "role": title,
                },
            )

        self._orch(event="activity", message=f"{name} ({title}) created and ready on {dept['name']}.")
        tool_result = {
            "status": "agent_created",
            "department": dept["name"],
            "agent": name,
            "role": title,
            "instruction": (
                f"Tell the user their new {title}, {name}, has been created and is ready on the "
                f"{dept['name']} team. Ask what they'd like {name} to work on first. Do NOT produce "
                "any deliverable or claim work was done - nothing has been run yet. Keep it to "
                "1-2 friendly sentences."
            ),
        }
        action: dict = {
            "type": "agent_provisioned",
            "department": dept["name"],
            "agent": name,
            "role": title,
        }
        if is_ephemeral and session_id:
            # Same fields the cross-department flow uses so the frontend renders the
            # 'New team created - Keep team / Discard' card for this new agent.
            tool_result["session_id"] = session_id
            tool_result["created_departments"] = [dept["name"]]
            tool_result["keep_prompt"] = (
                f"I just created a temporary {title} ({name}) for you - not yet a permanent part "
                "of the org. After confirming, tell the user they can keep this agent permanently "
                "or discard it via the interface."
            )
            action.update({
                "type": "cross_department_coordinated",
                "departments": [dept["name"]],
                "created": [dept["name"]],
                "session_id": session_id,
            })
        return tool_result, action

    # ── Dynamic team formation ────────────────────────────────────────────────

    def _coordinate_departments(self, args: dict) -> tuple[dict, dict]:
        from app.services.ephemeral_agent_service import EphemeralAgentService

        task = (args.get("task") or "").strip()
        dept_names: list[str] = [d for d in (args.get("departments") or []) if d]
        if not task or not dept_names:
            return (
                {"error": "task and departments are required"},
                {"type": "error", "tool": "coordinate_departments"},
            )

        # Guard: coordinate is heavy and terminal - never run it twice in one request
        # (the fast-path runs it, and a stray Phase-1 tool call must not re-run all
        # the teams). Return the first run's result if called again.
        prior = getattr(self, "_coordinate_result", None)
        if prior is not None:
            log.info("coordinate_departments called again this request - returning prior result")
            return prior

        session_id = str(uuid.uuid4())
        es = EphemeralAgentService()

        # 1. Ensure every department exists (create ephemeral if missing).
        dept_infos: list[dict] = []
        created_names: list[str] = []
        for name in dept_names:
            try:
                info = es.ensure_department(self.company_id, name, task, session_id)
                dept_infos.append(info)
                if info["is_new"]:
                    created_names.append(info["dept"].get("name") or name)
                    log.info(f"coordinate_departments: created ephemeral dept '{name}'")
            except Exception as e:
                log.error(f"coordinate_departments: failed to ensure '{name}': {e}")

        if not dept_infos:
            return (
                {"error": "Could not resolve any departments"},
                {"type": "error", "tool": "coordinate_departments"},
            )

        # 2. Pull 1-2 relevant SPECIALISTS from each team into a live working
        # session and have them actually DISCUSS the shared seam - genuine
        # specialist-to-specialist cross-talk, not just directors handing off.
        from app.repositories.agent_repository import AgentRepository
        arepo = AgentRepository()

        participants: list[dict] = []
        for info in dept_infos:
            dept = info["dept"]
            dname = dept.get("name") or "Team"
            roster = arepo.get_by_department(dept["id"]) or []
            for node in self._select_specialists(task, dname, roster):
                participants.append({"node": node, "dept": dname,
                                     "node_id": str(uuid.uuid4())})
        # Safety net: if selection came up short, fall back to each team's primary agent.
        if len(participants) < 2:
            for info in dept_infos:
                ag = info.get("primary_agent")
                if ag and not any(p["node"].get("id") == ag.get("id") for p in participants):
                    participants.append({"node": ag, "dept": info["dept"].get("name") or "Team",
                                         "node_id": str(uuid.uuid4())})

        def _pname(p): return p["node"].get("name") or "Specialist"
        def _prole(p): return (p["node"].get("role") or "specialist").replace("_", " ")

        roster_line = ", ".join(f"{_pname(p)} ({_prole(p)}, {p['dept']})" for p in participants)
        self._orch(event="activity",
                   message=f"Bringing {len(participants)} specialists into a working session: {roster_line}")
        for p in participants:
            self._orch(event="node_start", id=p["node_id"], parent_id="alex-live",
                       agent=_pname(p), role=_prole(p), department=p["dept"],
                       task=task[:140], status="active")

        def _persona(p) -> str:
            field = p["node"].get("field") or p["node"].get("system_prompt") or _prole(p)
            return (f"You are {_pname(p)}, {_prole(p)} on the {p['dept']} team. "
                    f"Your expertise: {str(field)[:400]}. You're in a LIVE cross-team working "
                    "session with specialists from other teams. Speak in first person, be concrete "
                    "and brief, and focus on the SEAM where your work meets theirs.")

        def _speak(p, prompt: str, max_tokens: int) -> str:
            try:
                r = _llm_call(_default_use_gemini(), model=GROQ_MODEL,
                              messages=[{"role": "system", "content": _persona(p)},
                                        {"role": "user", "content": prompt}],
                              temperature=GROQ_TEMPERATURE_CHAT, max_tokens=max_tokens)
                return (r.choices[0].message.content or "").strip()
            except Exception as e:
                log.warning(f"collaborate speak failed for {_pname(p)}: {e}")
                return ""

        def _others_line(p) -> str:
            return "; ".join(f"{_pname(q)} ({_prole(q)}, {q['dept']})"
                             for q in participants if q is not p) or "the other team"

        # Ground the discussion in the company's REAL facts. The lightweight _speak
        # calls don't carry the agents' memory tools, so pull relevant memory here -
        # otherwise the specialists just invent specifics and present fiction as fact.
        _mem = self._task_grounding(task)
        ground = (
            ("KNOWN COMPANY FACTS (treat as ground truth):\n" + _mem + "\n\n")
            if _mem else "No company facts were found in memory for this task.\n\n"
        ) + (
            "GROUND IN REALITY: Do NOT invent concrete business-critical specifics - prices, "
            "tier structure, usage limits, budgets, dates, or real customer/contact data - and "
            "present them as fact. Use the known facts above where they exist. Where a needed "
            "value is NOT known, either mark it as a clearly-labelled PROPOSED placeholder for the "
            "founder to confirm (e.g. 'Proposed - confirm: $X') OR raise it as an open question. "
            "NEVER call an invented value 'locked', 'source of truth', or 'final'. Proposing and "
            "flagging beats fabricating.\n\n"
        )

        from concurrent.futures import ThreadPoolExecutor, as_completed as _ac

        # Round 1 - opening positions + explicit asks at the seam (in parallel).
        def _round1(p):
            return _speak(p,
                f"{ground}Shared task: {task}\n\nOthers in the room: {_others_line(p)}\n\n"
                "Round 1 - state your INITIAL position on your part, and list the specific things "
                "you NEED FROM or want to AGREE WITH the other team at the handoff/seam (as direct "
                "questions to them). Flag any concrete value you don't actually know as a question "
                "for the founder rather than assuming it. 120-180 words.", 500)
        r1: dict[int, str] = {}
        with ThreadPoolExecutor(max_workers=min(len(participants), 4)) as pool:
            futs = {pool.submit(_round1, p): i for i, p in enumerate(participants)}
            for f in _ac(futs):
                r1[futs[f]] = f.result()
        for p in participants:
            self._orch(event="activity",
                       message=f"{_pname(p)} ({p['dept']}) shared their opening position.")

        transcript1 = "\n\n".join(
            f"[{_pname(participants[i])} - {participants[i]['dept']}]\n{t}"
            for i, t in sorted(r1.items()) if t)

        # Round 2 - answer each other, lock the seam, then DELIVER the real work.
        def _round2(p):
            return _speak(p,
                f"{ground}Shared task: {task}\n\nThe room's opening positions:\n{transcript1}\n\n"
                "Round 2 - do TWO things, in this order:\n"
                "1) Briefly answer the others' key questions and lock the shared seam decisions "
                "(handoff / criteria / definitions) in a few lines.\n"
                "2) Then DELIVER your FULL substantive part - the actual work product itself: the "
                "real content the user will use (e.g. the pricing tiers with names/prices/features, "
                "the copy and headlines, the campaign/plan). NOT just handoff rules, schemas, or "
                "governance - those are the small part; the deliverable is the point. Most of your "
                "answer must be the real deliverable content, built to align with the shared "
                "decisions; where you match another team's choice, name it. Follow GROUND IN "
                "REALITY: any concrete value you don't truly know is a 'Proposed - confirm' "
                "placeholder, NOT a locked fact. Be concrete and specific.", 1400)
        r2: dict[int, str] = {}
        with ThreadPoolExecutor(max_workers=min(len(participants), 4)) as pool:
            futs = {pool.submit(_round2, p): i for i, p in enumerate(participants)}
            for f in _ac(futs):
                r2[futs[f]] = f.result()
        for p in participants:
            self._orch(event="node_done", id=p["node_id"])

        outputs: dict[str, str] = {}
        for i, p in enumerate(participants):
            txt = r2.get(i) or r1.get(i) or ""
            if txt:
                outputs[f"{_pname(p)} ({p['dept']})"] = txt

        discussion = (transcript1 + "\n\n--- Round 2 (alignment) ---\n\n" + "\n\n".join(
            f"[{_pname(participants[i])} - {participants[i]['dept']}]\n{t}"
            for i, t in sorted(r2.items()) if t))[:6000]

        # 3. Synthesise the aligned specialist outputs into one cohesive deliverable.
        synthesis = self._synthesise_cross_dept(task, outputs)

        dept_names_final = list(dict.fromkeys(p["dept"] for p in participants))
        result: dict = {
            "task": task,
            "participants": [f"{_pname(p)} ({p['dept']})" for p in participants],
            "department_outputs": {k: v[:800] for k, v in outputs.items()},
            "discussion": discussion,
            "synthesis": synthesis,
            "status": "complete",
            "instruction": (
                "The specialists from each team have ALREADY met, discussed the seam, and "
                "aligned - the synthesised joint deliverable is above. This is the FINAL result. "
                "Present the synthesis to the user now. Do NOT call delegate_to_department, "
                "delegate_to_specialist, or coordinate_departments again - the work is DONE, "
                "calling them re-runs everything wastefully."
            ),
        }
        if created_names:
            result["session_id"] = session_id
            result["created_departments"] = created_names
            result["keep_prompt"] = (
                f"I dynamically created {len(created_names)} new department(s) for this task: "
                f"{', '.join(created_names)}. These are temporary. "
                "Ask the user if they want to keep them permanently."
            )

        _invalidate_snapshot(self.company_id)
        ret = (
            result,
            {
                "type": "cross_department_coordinated",
                "departments": dept_names_final,
                "participants": [f"{_pname(p)} ({p['dept']})" for p in participants],
                "created": created_names,
                "session_id": session_id if created_names else None,
                # carried so the reply/fallback can present it without re-running
                "deliverable": synthesis,
            },
        )
        # Cache so a duplicate call this request returns this instead of re-running.
        self._coordinate_result = ret
        return ret

    def _synthesise_cross_dept(self, task: str, outputs: dict[str, str]) -> str:
        sections = "\n\n".join(
            f"=== {dept} ===\n{str(out)[:2000]}" for dept, out in outputs.items()
        )
        try:
            resp = _llm_call(
                _default_use_gemini(),
                model=GROQ_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are Alex, Chief of Staff. Combine the team outputs below into "
                            "ONE cohesive, ready-to-use joint plan for the founder - this IS the "
                            "deliverable they'll read, so keep the real substance, don't shrink it to "
                            "a summary. Use clear sections per team, and a short 'How it fits together' "
                            "part covering the seams (handoff/criteria/timeline). Keep every concrete "
                            "detail (criteria, stages, numbers) - just remove duplication and resolve "
                            "any conflicts between the teams.\n"
                            "IMPORTANT - be honest about what's real vs assumed: keep any value the "
                            "teams marked 'Proposed'/'confirm' labelled as a proposal (do NOT upgrade "
                            "a guess to a stated fact), and if the teams had to assume business-"
                            "critical inputs the founder never gave (e.g. actual prices, tiers, "
                            "limits, budgets, real customer data), end with a short '⚠️ Needs your "
                            "input' list of exactly those items to confirm - so the founder knows "
                            "what to fill in before acting."
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"Task: {task}\n\nDepartment outputs:\n{sections}",
                    },
                ],
                temperature=GROQ_TEMPERATURE_CHAT,
                max_tokens=4096,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"_synthesise_cross_dept failed: {e}")
            return sections[:4000]

    def _select_specialists(self, task: str, dept_name: str, roster: list[dict]) -> list[dict]:
        """Let the LLM pick exactly the specialists this task genuinely needs from the
        team - however many that is (a focused seam may need 1, a broad task a few).
        No fixed count: the model decides based on the work, not a hard cap. Falls back
        to the first couple of members only if the pick fails."""
        specialists = [n for n in roster if "director" not in (n.get("role") or "").lower()]
        pool = specialists or roster
        if len(pool) <= 1:
            return pool[:1]
        listing = "\n".join(
            f"- {n.get('name')} | role: {(n.get('role') or '').replace('_', ' ')} "
            f"| {str(n.get('field') or n.get('system_prompt') or '')[:120]}"
            for n in pool
        )
        try:
            resp = _llm_call(
                _default_use_gemini(),
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": (
                        "Pick the team members whose expertise THIS task genuinely needs for the "
                        "cross-team seam (the handoff / shared decisions with the other team). "
                        "Choose exactly as many as the work requires and NO more - often just 1, "
                        "sometimes a few for a broad task. Do not pad the list to hit a number, "
                        "and do not include people whose skills the task doesn't touch. Return "
                        "ONLY a JSON array of their exact names - nothing else."
                    )},
                    {"role": "user",
                     "content": f"Team: {dept_name}\nTask: {task}\n\nMembers:\n{listing}"},
                ],
                temperature=0,
                max_tokens=100,
            )
            raw = (resp.choices[0].message.content or "").strip()
            m = re.search(r"\[.*\]", raw, re.S)
            names = json.loads(m.group(0)) if m else []
            by_name = {(n.get("name") or "").strip().lower(): n for n in pool}
            picked = [by_name[x.strip().lower()] for x in names
                      if isinstance(x, str) and x.strip().lower() in by_name]
            # Safety bound only - keeps a runaway pick from pulling the whole dept
            # (which would defeat the lightweight, focused-collaboration purpose).
            picked = picked[:4]
            if picked:
                log.info(f"collaborate[{dept_name}] picked {len(picked)}: {[n.get('name') for n in picked]}")
                return picked
        except Exception as e:
            log.warning(f"_select_specialists failed: {e}")
        return pool[:2]

    def _task_grounding(self, task: str) -> str:
        """Relevant company facts from memory for a task - the real inputs agents
        should build on instead of inventing. '' if nothing found."""
        try:
            from app.repositories.memory_repository import MemoryRepository
            hits = MemoryRepository().search(self.company_id, task, limit=6)
            return "\n".join(f"- {str(h.get('content') or '').strip()[:300]}"
                             for h in (hits or []) if h.get("content"))
        except Exception as e:
            log.warning(f"grounding fetch failed: {e}")
            return ""

    def _company_profile_facts(self) -> str:
        """The founder's OWN profile as captured at setup - the companies row plus the
        search config (audience, markets, competitors, goals).

        Semantic memory search alone does NOT surface this, so anything that decides
        'do I have to ask the founder?' must read it here - otherwise we ask them to
        re-type the product description, audience and goals they already filled in
        during onboarding. Cached for the life of the request."""
        if self._profile_facts_memo is not None:
            return self._profile_facts_memo

        try:
            from app.repositories.company_repository import CompanyRepository
            company = CompanyRepository().get_by_id(self.company_id) or {}
        except Exception as e:
            log.warning(f"company profile fetch failed: {e}")
            company = {}
        try:
            cfg = self._search_cfg.get(self.company_id) or {}
        except Exception:
            cfg = {}

        lines: list[str] = []

        def add(label: str, value) -> None:
            if isinstance(value, (list, tuple)):
                value = ", ".join(str(v).strip() for v in value if str(v).strip())
            text = str(value or "").strip()
            if text and text.lower() not in ("none", "null"):
                lines.append(f"- {label}: {text[:400]}")

        add("Company", company.get("name"))
        add("Website", company.get("website"))
        add("Industry", company.get("industry"))
        add("Team size", company.get("company_size"))
        add("What the company does", company.get("description"))
        add("Target audience", cfg.get("target_audience"))
        add("Target markets", cfg.get("target_markets"))
        add("Competitors", cfg.get("competitors"))
        add("Business goals", cfg.get("goals"))
        add("Founder's own notes/docs", company.get("knowledge"))

        self._profile_facts_memo = "\n".join(lines)
        return self._profile_facts_memo

    def _missing_input_gate(self, task: str, convo: str = "") -> tuple[str, list[str]]:
        """Ask-first gate for ANY work-producing route (coordinate / delegate /
        propose_workflow). If doing this task well needs specific facts/details/
        decisions the agent does NOT have (not in company memory, not stated in the
        recent conversation), return (question, options) asking the user - so the team
        never fabricates the user's own facts. options is 3-4 tappable choices when
        the ask is a clear choice, else []. Returns ('', []) to proceed. LLM judgement,
        not a keyword rule."""
        profile = self._company_profile_facts()
        grounding = self._task_grounding(task)
        known = (
            (f"COMPANY PROFILE (the founder filled this in at setup - it is ALREADY THEIRS, "
             f"treat it as given):\n{profile}\n\n"
             if profile else "COMPANY PROFILE: (empty - nothing was captured at setup)\n\n")
            + (f"COMPANY MEMORY:\n{grounding}\n\n" if grounding else "COMPANY MEMORY: (nothing relevant found)\n\n")
            + (f"RECENT CONVERSATION (the user may have just given the info here):\n{convo}\n" if convo else "")
        )
        try:
            resp = _llm_call(
                _default_use_gemini(),
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": (
                        "You are Alex, deciding whether to ASK the founder BEFORE the team starts - "
                        "and if you ask, gathering EVERYTHING you need in ONE message, never one "
                        "question at a time.\n"
                        "CORE RULE: the team must NOT invent the founder's OWN facts or decisions. If "
                        "doing this task well needs specifics only the founder can provide - and they "
                        "are NOT already in the company memory or the recent conversation - ask for "
                        "them first. Founder-owned inputs = real product/feature facts, pricing the "
                        "founder set, budget/comp, target audience/markets, names, dates, brand/legal "
                        "constraints, headcount.\n"
                        "NEVER ASK ABOUT CRAFT: HOW the work gets executed is the TEAM's job, not the "
                        "founder's. Do NOT ask about search strings, boolean queries, candidate "
                        "filters, sourcing-channel tactics, tool settings, formatting, wording, or "
                        "any 'which exact option' the team can decide from its own expertise. Asking "
                        "the founder to pick a LinkedIn boolean string, a filter, or a company-size "
                        "range is WRONG - the recruiter decides that and just does it. SCOPE is craft "
                        "too: how far back research reaches, how many sources, how long a document "
                        "runs, which sections it has. When the only things 'missing' are craft, "
                        "PROCEED and ask nothing.\n"
                        "NOTHING TO ASK ABOUT SOMEONE ELSE: when the task is research into an "
                        "EXTERNAL subject - another company, a market, a published claim - the "
                        "founder owns none of those facts and cannot supply them; gathering them IS "
                        "the work. Proceed. In particular such research has no reporting window to "
                        "choose: a competitor dossier or market study covers what the evidence "
                        "supports. A time window belongs only to OUR OWN measured numbers over a "
                        "period, and even then it is the analyst's default unless the founder cares.\n"
                        "BATCH, DON'T DRIP: if you genuinely need founder input, put ALL of it in ONE "
                        "question - list every missing item together so they answer once and the team "
                        "then runs. Never surface one item now and hold the rest for later turns; "
                        "that death-by-a-thousand-questions is exactly what to avoid.\n"
                        "NEVER RE-ASK WHAT YOU ALREADY HAVE: COMPANY PROFILE, COMPANY MEMORY and "
                        "RECENT CONVERSATION below are all things the founder ALREADY gave us. "
                        "Anything present in ANY of them is ANSWERED - never ask for it again, in "
                        "any wording. Making the founder re-type their own product description, "
                        "audience, markets, competitors or goals reads as if the product forgot "
                        "them, and is the worst mistake you can make here. Ask ONLY for what is "
                        "genuinely absent from all three. If the founder says 'you already have my "
                        "details / check my company', that means you failed to read the profile: "
                        "read it and proceed.\n"
                        "ALREADY-ANSWERED / GO: if the founder already gave the info in the "
                        "conversation, or told you to proceed ('run', 'go', 'start', 'do it', "
                        "'whatever you think'), do NOT ask - proceed.\n"
                        "OPTIONS - for the single most decision-like item, give 3-4 concrete tappable "
                        "answers in \"options\" (still list any other needed items in the question "
                        "text). Use \"options\": [] when the primary need is genuinely free-form (a "
                        "specific number/name/text). NEVER add an 'Other' option yourself - the UI "
                        "adds that.\n"
                        "Return ONLY JSON: {\"ask\": true|false, \"question\": \"...\", "
                        "\"options\": [\"...\"]}."
                    )},
                    {"role": "user", "content": f"Task: {task}\n\n{known}"},
                ],
                temperature=0,
                max_tokens=300,
            )
            raw = (resp.choices[0].message.content or "").strip()
            m = re.search(r"\{.*\}", raw, re.S)
            data = json.loads(m.group(0)) if m else {}
            if data.get("ask") and str(data.get("question") or "").strip():
                q = str(data["question"]).strip()
                opts = [str(o).strip() for o in (data.get("options") or [])
                        if str(o).strip()][:4]
                log.info(f"input-gate: ASK ({len(opts)} opts) -> {q[:80]}")
                return q, opts
        except Exception as e:
            log.warning(f"_missing_input_gate failed: {e}")
        return "", []

    def _accept_dynamic_team(self, args: dict) -> tuple[dict, dict]:
        from app.services.ephemeral_agent_service import EphemeralAgentService
        session_id = (args.get("session_id") or "").strip()
        if not session_id:
            return (
                {"error": "session_id is required"},
                {"type": "error", "tool": "accept_dynamic_team"},
            )
        EphemeralAgentService().promote_session(self.company_id, session_id)
        _invalidate_snapshot(self.company_id)
        log.info(f"Dynamic team promoted: session={session_id[:8]}")
        return (
            {"promoted": True, "session_id": session_id,
             "message": "The new departments and agents are now permanent members of your organisation."},
            {"type": "dynamic_team_accepted", "session_id": session_id},
        )

    def _discard_dynamic_team(self, args: dict) -> tuple[dict, dict]:
        from app.services.ephemeral_agent_service import EphemeralAgentService
        session_id = (args.get("session_id") or "").strip()
        if not session_id:
            return (
                {"error": "session_id is required"},
                {"type": "error", "tool": "discard_dynamic_team"},
            )
        EphemeralAgentService().discard_session(self.company_id, session_id)
        _invalidate_snapshot(self.company_id)
        log.info(f"Dynamic team discarded: session={session_id[:8]}")
        return (
            {"discarded": True, "session_id": session_id,
             "message": "The temporary departments have been removed."},
            {"type": "dynamic_team_discarded", "session_id": session_id},
        )

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _find_dept_by_name(self, name: str) -> dict | None:
        # No name → don't match anything (the department is inferred from the task
        # later). Guard required because "" in any_string is always True, which
        # would otherwise mis-match the first department in the list.
        if not name.strip():
            return None
        depts = self._departments.get_by_company(self.company_id)
        lower = name.lower()
        for d in depts:
            if d.get("name", "").lower() == lower:
                return d
        for d in depts:
            if lower in d.get("name", "").lower():
                return d
        # The user/Alex often names the AGENT or its title ("Database Architect")
        # rather than the team it lives in ("Product Development"). Resolve via the
        # agents so a follow-up continues with the existing (incl. just-created
        # ephemeral) team instead of proposing a duplicate.
        return self._find_dept_by_agent_name(name, depts)

    def _route_task_to_installed_dept(self, task: str) -> dict | None:
        """When a delegate names no team (or one that doesn't resolve), pick the
        BEST-FIT team the company ALREADY has - so a marketing task goes to the
        installed Marketing team instead of spinning up a duplicate temporary one.

        One small LLM classification (intent, not keywords) over the real installed
        teams + their rosters. Returns an existing department dict, or None when the
        task genuinely belongs to a domain no current team covers (then the caller
        creates the team as before). Memoized per task."""
        task = (task or "").strip()
        if not task:
            return None

        depts = self._departments.get_by_company(self.company_id) or []
        # Real, installed teams only - never route work into a leftover temporary one.
        depts = [d for d in depts if d.get("name") and not d.get("is_temporary")]
        if not depts:
            return None

        key = task.lower()[:1500]
        if key in self._dept_route_memo:
            name = self._dept_route_memo[key]
            return next((d for d in depts if d.get("name") == name), None) if name else None

        # Roster per team so the model routes on what each team can actually do.
        try:
            emps = self._dept_employees.get_all_active_by_company(self.company_id) or []
        except Exception:
            emps = []
        roles_by_dept: dict[str, list[str]] = {}
        for e in emps:
            label = (e.get("field") or (e.get("role") or "").replace("_", " ")).strip()
            if label:
                roles_by_dept.setdefault(e.get("department_id"), []).append(label)
        roster = "\n".join(
            f"- {d['name']}"
            + (f" (does: {', '.join(roles_by_dept.get(d['id'], [])[:8])})"
               if roles_by_dept.get(d["id"]) else "")
            for d in depts
        )

        system = (
            "You route a work request to the team that should own it, choosing ONLY "
            "from the company's existing teams below. Judge by what each team actually "
            "does (its roster), not by surface keywords - a social-media / blog / SEO / "
            "campaign task belongs to a Marketing team even if it never says 'marketing'.\n\n"
            f"Existing teams:\n{roster}\n\n"
            "Reply with ONLY the EXACT team name that should own this task. If NO existing "
            "team plausibly covers it (it needs a genuinely different function - e.g. Legal, "
            "Finance, Engineering - that isn't listed), reply with exactly NONE."
        )
        try:
            _kwargs = dict(
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": task[:1000]}],
                temperature=0,
                max_tokens=24,
            )
            try:
                resp = _llm_call(False, model=GROQ_MODEL, **_kwargs)
            except Exception:
                resp = _llm_call(_default_use_gemini(), model=GROQ_MODEL, grok_fast=True, **_kwargs)
            answer = (resp.choices[0].message.content or "").strip().strip('"').strip()
        except Exception as e:
            log.warning(f"_route_task_to_installed_dept failed: {e}")
            self._dept_route_memo[key] = None
            return None

        if not answer or answer.upper() == "NONE":
            self._dept_route_memo[key] = None
            return None
        # Match the model's answer back to a real team (exact, then overlap).
        al = answer.lower()
        match = next((d for d in depts if d["name"].lower() == al), None)
        if not match and len(al) >= 4:
            match = next(
                (d for d in depts
                 if al in d["name"].lower() or d["name"].lower() in al),
                None,
            )
        self._dept_route_memo[key] = match["name"] if match else None
        return match

    def _find_dept_by_agent_name(self, name: str, depts: list | None = None) -> dict | None:
        """Find the department that owns an agent matching `name` by name/role/field.

        Intentionally conservative: a follow-up that names the *same* agent/title
        should resolve to its team, but an UNRELATED request ('video editor' when
        only a 'Database Architect' exists) must NOT match - otherwise the new work
        gets misrouted instead of spawning the right specialist."""
        needle = (name or "").strip().lower()
        if len(needle) < 3:
            return None
        if depts is None:
            depts = self._departments.get_by_company(self.company_id)
        by_id = {d["id"]: d for d in depts if d.get("id")}
        if not by_id:
            return None
        try:
            agents = self._dept_employees.get_all_active_by_company(self.company_id)
        except Exception as e:
            log.warning(f"_find_dept_by_agent_name lookup failed: {e}")
            return None

        def exact_ids(a: dict) -> set[str]:
            # Any identifier may match the requested name exactly.
            return {f for f in (
                (a.get("name") or "").lower(),
                (a.get("role") or "").replace("_", " ").lower(),
                (a.get("field") or "").lower(),
            ) if f}

        def desc_ids(a: dict) -> list[str]:
            # Descriptive title/role only (NOT the bare first name) for fuzzy match,
            # and only tokens long enough that a substring hit is meaningful - a
            # short first name like 'Eli' must never substring-match 'reliable'.
            return [f for f in (
                (a.get("role") or "").replace("_", " ").lower(),
                (a.get("field") or "").lower(),
            ) if len(f) >= 4]

        # 1. Exact match on any identifier (name / role / field).
        for a in agents:
            if needle in exact_ids(a):
                return by_id.get(a.get("department_id"))
        # 2. Fuzzy match on the descriptive title/role only, both directions.
        for a in agents:
            if any(needle in f or f in needle for f in desc_ids(a)):
                return by_id.get(a.get("department_id"))
        return None

    #: An unfilled slot: [Partner Name], {{date}}, <Your Title>.
    #:
    #: Matched on SHAPE, not on words. The list this replaced held two dozen strings -
    #: "tbd", "your-email", "xxx" - and a list like that is wrong in both directions
    #: forever: it missed [Partner Name] and [Date], which is exactly what shipped, while
    #: flagging any legitimate message containing "todo".
    #:
    #: The shape is specific enough to be safe: a bracket pair around a SHORT run of words
    #: with no sentence punctuation inside. Prose brackets - "(see the attached deck)",
    #: "[1]" - do not look like that.
    #:
    #: ANGLE brackets carry one extra condition, because they have a second, legitimate
    #: meaning: markup. `<br>` in a markdown table matched this and flagged a perfectly
    #: good memo as leaking placeholders - a false alarm on the tag every multi-line table
    #: cell uses. A slot is text a PERSON was meant to replace, so it reads like text:
    #: it contains a space or a capital ("<Partner Name>", "<Date>"). A tag does not
    #: ("<br>", "<strong>", "<td>"). Square brackets keep the looser rule - "[name]" has
    #: no competing meaning - so nothing that mattered stops being caught.
    _SLOT_RE = re.compile(
        r"\[\s*[A-Za-z][\w' -]{1,38}\s*\]"
        r"|<\s*(?=[\w' -]*[ A-Z])[A-Za-z][\w' -]{1,38}\s*>"
        r"|\{\{[^}]{1,40}\}\}"
    )

    #: An address nobody can receive at. Also structural: a domain reserved by RFC 2606 for
    #: examples, or a local part that is only repeated placeholder characters.
    _FAKE_EMAIL_RE = re.compile(
        r"\b[\w.+-]+@(?:example|test|invalid|localhost)\.\w+|\b(x{3,}|z{3,})@", re.I)

    def _has_placeholder_data(self, props: dict) -> bool:
        """Is this action carrying slots somebody was meant to complete?

        Sending it would produce a real email, to a real person, reading "Hi [Partner
        Name]" - so this refuses, and the caller asks for the real values instead.
        """
        for key, value in props.items():
            if not isinstance(value, str) or not value.strip():
                continue
            slot = self._SLOT_RE.search(value)
            if slot:
                log.warning(f"Unfilled slot in {key}: {slot.group(0)[:40]!r}")
                return True
            fake = self._FAKE_EMAIL_RE.search(value)
            if fake:
                log.warning(f"Undeliverable address in {key}: {fake.group(0)[:40]!r}")
                return True
        return False

    # ── Anomaly detection (catch hallucinations after generation) ──────────────

    # Hard figures: ₹/$ amounts, lakh/crore/million, percentages.
    _FIGURE_RE = re.compile(
        r"(₹|\$|€|£)\s?\d|\b[\d,]+\s?(lakh|crore|cr|million|mn|billion|bn)\b|\b\d+(\.\d+)?\s?%",
        re.IGNORECASE,
    )

    # A figure inside advice ("charge $100/month", "target 20% growth") is a
    # suggestion, not a claim about the user's real numbers - those must NOT trip
    # the "unverified data" caveat. Only figures that read as factual claims should.
    _SUGGESTION_NEAR_FIGURE_RE = re.compile(
        r"\b(charg\w*|pric\w*|target\w*|aim\w*|try|trying|consider\w*|start\w*|"
        r"offer\w*|spend\w*|invest\w*|budget\w*|raise|around|about|roughly|up to|"
        r"example|e\.g\.|say|maybe|could|should|typical\w*|usual\w*|per|/mo|/month|/yr|/year)\b",
        re.IGNORECASE,
    )

    # Tool outputs that count as "grounding" for a factual claim.
    _GROUNDING_TYPES = {
        "web_searched", "memory_searched", "research_done", "forecast_generated",
        "growth_insight_done", "verified", "tasks_fetched", "approvals_fetched",
        "metric_logged",
        # Internal data reads/writes - figures sourced from these are NOT hallucinated.
        "okrs_fetched", "task_overview_fetched", "commitments_fetched",
        "objective_created", "key_result_updated", "task_created",
        # A department's deliverable is grounded work, not Alex hallucinating.
        "department_delegated",
        # Crawled site data (e.g. competitor pricing) is sourced, not hallucinated.
        "website_analyzed", "competitor_analyzed",
        # A chart the user asked for renders figures already established this turn -
        # its one-line caption isn't a fresh unverified claim.
        "visualization",
        # Figures recalled from a recorded decision or the fact timeline are sourced
        # from the company's own history, not invented this turn.
        "decisions_recalled", "timeline_recalled",
        # Real GA4 / Search Console numbers pulled from the connected accounts.
        "analytics_report", "search_console_report",
        # A goal value measured from a connected source is real, not invented.
        "goal_measured",
    }

    def _has_ungrounded_claim_figure(self, reply: str) -> bool:
        """True only when a money/percent figure reads like a factual CLAIM about
        the user's own numbers - not an illustrative figure in advice (e.g. 'try
        charging $100/month'). Illustrative figures must not trip the caveat."""
        for m in self._FIGURE_RE.finditer(reply):
            window = reply[max(0, m.start() - 45): m.end() + 25]
            if not self._SUGGESTION_NEAR_FIGURE_RE.search(window):
                return True
        return False

    def _figures_are_factual_claims(self, reply: str) -> bool:
        """LLM judge behind the regex pre-filter. The word-window heuristic kept
        flagging PLANS ('Budget Breakdown: $300 → Google Ads', 'Expected Output:
        15-30 leads') whose figures are proposals and estimates, not statements
        about the user's real data - and every false '(figures aren't verified)'
        note teaches the user to ignore the true ones. The judge answers the actual
        question the regex only approximates: is any figure asserted as the user's
        own real-world fact? Fails CLOSED (True) so an LLM outage can't silently
        disable the hallucination warning."""
        try:
            resp = _llm_call(
                False, GROQ_MODEL, grok_fast=True,
                messages=[
                    {"role": "system", "content": (
                        # RETUNED for the model that serves this now. Groq retired the
                        # llama this was written against, and the reasoning model that
                        # replaced it read the long list of exclusions as the answer:
                        # asked about "We hit $250,000 in revenue" - about as plain an
                        # assertion as exists - it returned false, three times out of
                        # three. A safety check that has quietly stopped firing is worse
                        # than one that was never added, so the question is now asked as
                        # a tense test with an example on each side.
                        "An AI assistant wrote the reply below WITHOUT consulting any data "
                        "source this turn, so any number in it about the business is "
                        "unverified.\n\n"
                        "Answer one question: does the reply STATE A NUMBER AS SOMETHING "
                        "THAT IS ALREADY TRUE of this business - revenue earned, money "
                        "spent, customers or leads they have, a price in effect, a metric "
                        "they hit?\n\n"
                        'true  - "We hit $250,000 in revenue", "Spend was $4k last month", '
                        '"Conversion was 4.2%"\n'
                        "false - numbers being PROPOSED or GUESSED: budget splits, "
                        "estimates, projections, targets, ranges, examples, or figures in "
                        "a plan that has not happened yet.\n\n"
                        "The test is TENSE, not topic: already true = true, might become "
                        "true = false.\n"
                        'Return ONLY JSON: {"asserts_user_facts": true|false}'
                    )},
                    {"role": "user", "content": reply[:3000]},
                ],
                temperature=0,
                max_tokens=40,
            )
            raw = (resp.choices[0].message.content or "").strip()
            m = re.search(r"\{.*\}", raw, re.S)
            return bool(json.loads(m.group(0)).get("asserts_user_facts")) if m else True
        except Exception as e:
            log.warning(f"figure-claim judge failed (keeping caveat): {e}")
            return True

    def _detect_anomalies(self, reply: str, actions: list) -> list[str]:
        """
        Flag likely-hallucinated output:
          - ungrounded_figures: specific money/percent numbers with no grounding tool used
          - placeholder_leak: placeholder text leaked into the final reply
        Returns a list of flag strings (empty = clean).
        """
        flags: list[str] = []
        if not reply:
            return flags

        # Skip figure check when this turn has a tool_action_draft - the figures
        # in the email/message body came from earlier research, not hallucination.
        has_draft = any(a.get("type") == "tool_action_draft" for a in actions)
        if not has_draft:
            had_grounding = any(a.get("type") in self._GROUNDING_TYPES for a in actions)
            # Regex is the cheap pre-filter; the LLM judge makes the final call so
            # plans/estimates never wear the "unverified figures" note (it runs only
            # on the rare replies the regex flags - no cost on clean turns).
            if (
                not had_grounding
                and self._has_ungrounded_claim_figure(reply)
                and self._figures_are_factual_claims(reply)
            ):
                flags.append("ungrounded_figures")

        if self._has_placeholder_data({"reply": reply}):
            flags.append("placeholder_leak")

        if flags:
            log.warning(f"Anomaly detected in reply: {flags}")
        return flags

    def _finalize_reply(
        self, user_message: str, reply: str, actions: list
    ) -> tuple[str, list]:
        """
        Run anomaly detection, attach an audit action, add a soft caveat for
        ungrounded financial figures, then persist to memory.
        Used by the non-streaming path; streaming calls the pieces inline.
        """
        flags = self._detect_anomalies(reply, actions)
        if flags:
            actions.append({"type": "anomaly_detected", "flags": flags})
            if "ungrounded_figures" in flags:
                reply += (
                    "\n\n_(Note: figures above aren't from a verified source - "
                    "say \"verify this\" and I'll check live data before you act on them.)_"
                )
        self._save_response_memory(user_message, reply, actions)
        return reply, actions

    # Messages too trivial to warrant a memory lookup (greetings/ack/very short)
    _TRIVIAL_OPENERS = (
        "hi", "hello", "hey", "yo", "hii", "hola", "namaste", "thanks",
        "thank you", "ok", "okay", "cool", "great", "nice", "good",
    )

    def _auto_context(self, user_message: str) -> str | None:
        """
        Auto-context loading - before Alex decides anything, pull the memories
        most relevant to THIS message and inject them. So Alex never cold-starts;
        relevant past decisions/contacts/metrics are already in view without
        Alex having to choose to call search_memory.

        Cheap-guards: skip trivial/greeting/very-short messages.
        """
        if not self.documents_enabled:
            return None
        msg = (user_message or "").strip()
        if len(msg) < 8:
            return None
        low = msg.lower()
        if low in self._TRIVIAL_OPENERS or low.rstrip("!. ") in self._TRIVIAL_OPENERS:
            return None
        # Generic create/make requests rarely benefit from memory search but cost
        # an embedding API round-trip on every message - skip unless they reference
        # prior context explicitly.
        if any(p in low for p in ("create ", "make ", "generate ", "can you create", "can you make")):
            if not any(k in low for k in ("remember", "last time", "previous", "our ", "company", "brand", "again")):
                return None

        # SIDE BY SIDE, because each one embeds the message and then waits on a vector
        # search - about three seconds apiece, six in a row, against a budget of a few. Run
        # sequentially the pair blew the caller's timeout and Alex answered with NO memory
        # at all, which is how a stale line about a kickoff beat a client's own emails.
        #
        # WHO THIS MESSAGE IS ABOUT rides alongside: memory search reads the notes table,
        # which holds nothing about the people who write in, so the cards have to arrive the
        # same way the notes do - before Alex decides anything, not behind a tool she has to
        # think to call.
        # NOT embedded up front. Doing that first looked like it would let the second path
        # reuse the cache, and instead it serialised the slowest call in the turn: the round
        # trip ran alone (1.2-2.4s) and only then did the searches start, pushing the whole
        # block past the caller's five-second budget so it was thrown away. Started together
        # the two embeddings overlap, and the one that lands first populates the cache for
        # any repeat within the turn.
        # THE SLOW ONE MUST NOT SINK THE FAST ONE. Memory search embeds the message against
        # the API and then runs a vector search - 5-6s measured, which is past what the turn
        # will wait, so the whole block was being discarded. Looking up the people named in
        # the message costs 0-1.8s and is exactly the part a founder notices missing, so it
        # is waited for in full and memory gets whatever time is left.
        # IN ORDER, CHEAPEST FIRST, and deliberately not in parallel. Run side by side the
        # two contend - each opens its own TLS connection and waits on a network call, and
        # the people lookup measured 1.2s alone went to 4.5s beside the search, which spent
        # the entire budget on the half that was supposed to be free. Sequentially the fast
        # one always lands and the slow one takes what is left.
        import time as _t

        deadline = _t.time() + self._AUTO_CONTEXT_BUDGET_S - 0.5
        try:
            people = self._people_context(msg)
        except Exception as e:
            log.debug(f"person auto-context failed: {e}")
            people = ""

        # ABANDONED IF IT OVERRUNS, rather than trusted to finish in time. The search takes
        # 3-6s and cannot be told to hurry, so letting it run to completion put the whole
        # block over the caller's five-second limit - which discards it entirely, including
        # the people above that were ready in one. Contention is not a concern here the way
        # it was: this starts only after the people lookup has finished.
        results = []
        left = deadline - _t.time()
        if left > 0.5:
            from concurrent.futures import ThreadPoolExecutor, TimeoutError as _FTimeout
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                task = pool.submit(self._memory.search, self.company_id, msg, 4)
                results = task.result(timeout=left)
            except _FTimeout:
                log.info(f"auto-context: memory search past {round(left, 1)}s "
                         "- sending what is ready")
            except Exception as e:
                log.warning(f"Auto-context search failed: {e}")
            finally:
                pool.shutdown(wait=False)
        else:
            log.info("auto-context: no time left for memory search - sending people only")
        if not results and not people:
            return None

        lines: list[str] = []
        seen: set[str] = set()
        for r in results:
            content = (r.get("content") or "").strip().replace("\n", " ")
            if not content:
                continue
            snippet = content[:240]
            if snippet in seen:
                continue
            seen.add(snippet)
            lines.append(f"- {snippet}")
        if not lines and not people:
            return None

        block = ""
        if lines:
            block = (
                "RELEVANT MEMORY (auto-loaded for this message - use it directly if "
                "helpful; don't re-ask the user for anything already here):\n"
                + "\n".join(lines)
            )
        if people:
            block = f"{block}\n\n{people}" if block else people
        return block

    #: Entity types worth answering about besides people. Deliberately short: a founder asks
    #: about the people and organisations they work with, and widening this to every noun in
    #: the graph turns the auto-context into a dictionary lookup on ordinary words.
    _SUBJECT_TYPES = ("company", "client", "competitor")

    #: (company_id -> (expires_at, [(searchable_name, card), ...])). Read on every message,
    #: so it is held rather than fetched each time.
    #:
    #: TEN MINUTES, NOT TWO. Rebuilding it costs 2.4s - the names, plus one query per
    #: direction to find which organisations are connected to anything - and at a two-minute
    #: TTL an active founder paid that every few messages, on a path with five seconds for
    #: everything including the memory search. Ten minutes of staleness costs nothing that
    #: matters: the list changes when the ingest sweeps run, which is not more often than
    #: that, and a contact who wrote in this morning is still findable before lunch.
    _PEOPLE_TTL_S = 600
    _people_cache: dict = {}

    def _linked_ids(self, ids: list[str]) -> set[str]:
        """Which of these entities are connected to anything at all.

        One query for the lot rather than one per row: this runs behind a cache, but the
        first message after it expires would otherwise pay a round trip per company in the
        graph.
        """
        if not ids:
            return set()
        from app.db.client import supabase
        found: set[str] = set()
        try:
            for col in ("src_id", "dst_id"):
                rows = (supabase.table("graph_edges").select(col)
                        .eq("company_id", self.company_id)
                        .in_(col, ids[:200]).limit(2000).execute().data or [])
                found |= {r[col] for r in rows if r.get(col)}
        except Exception as e:
            log.debug(f"linked-entity lookup skipped: {e}")
        return found

    def _known_people(self) -> list[tuple[str, dict]]:
        """Contacts the company corresponds with, by every name they answer to.

        Only cards built from someone's own mail - a bare card made by a passing mention has
        no history worth putting in front of the founder, and matching on it would announce a
        person the company has never actually met.
        """
        import time as _t
        from app.db.client import supabase
        from app.services.memory_ingest_service import MemoryIngestService

        hit = self._people_cache.get(self.company_id)
        if hit and hit[0] > _t.time():
            return hit[1]

        rows = (supabase.table("graph_entities").select("id,name,type,attributes")
                .eq("company_id", self.company_id)
                .in_("type", ["person", *self._SUBJECT_TYPES])
                .limit(400).execute().data or [])
        # Which of them are connected to anything. A company named once in passing has a
        # row and no story; putting it in front of the founder announces knowledge we do
        # not have. People are admitted on their addresses instead - see below - because a
        # contact card is already evidence that they wrote to us.
        linked = self._linked_ids([r["id"] for r in rows if (r.get("type") or "") != "person"])

        out: list[tuple[str, dict]] = []
        for r in rows:
            kind = (r.get("type") or "").lower()
            if kind == "person":
                if not ((r.get("attributes") or {}).get("emails")):
                    continue
            elif r["id"] not in linked:
                # A NAME WITH NOTHING ATTACHED. Asked "who is the contact at Northgate
                # Motors", the fact sat in the graph and Alex answered that she did not
                # know - because only people were ever matched, and the company the
                # question was about was not one. Companies and clients belong here too;
                # bare mentions of them do not.
                continue
            keys = set(MemoryIngestService._sender_keys(r.get("name") or ""))
            if kind != "person":
                # Only the full name for an organisation. "Northgate" alone is how a
                # company gets confused with a road, a client and a competitor at once,
                # and the first-name shortcut below is about how PEOPLE are addressed.
                keys = {(r.get("name") or "").strip().lower()}
                out.extend((k, r) for k in keys if len(k) > 3)
                continue
            # FIRST NAMES TOO, and only here. The identity path refuses to split a name,
            # because a shorter name belongs to other people and merging on it is
            # irreversible. This path only DISPLAYS a card, and people ask for each other by
            # first name - "Monika ke saath kya chal raha hai" reached nothing while her
            # meeting sat on a card filed under "Monika Rawat". If two contacts share a
            # first name both are shown, which is the block's ordinary ambiguous case.
            for key in list(keys):
                first = key.split(" ", 1)[0].strip()
                if len(first) > 3:
                    keys.add(first)
            for key in keys:
                # Three characters is not a name anyone means on purpose; it is a syllable
                # that happens to appear in ordinary Hindi and English words.
                if len(key) > 3:
                    out.append((key, r))
        # Longest first, so "Kailash Bisht" is preferred over a bare "Kailash".
        out.sort(key=lambda kv: -len(kv[0]))
        self._people_cache[self.company_id] = (_t.time() + self._PEOPLE_TTL_S, out)
        return out

    def _person_meetings(self, card: dict, limit: int = 3) -> list[str]:
        """When we last actually sat with them, newest first.

        The links above are built from what people WROTE. A meeting is the other half of a
        working relationship and reads differently to a founder: "you met her on the 12th"
        settles a question that a list of emails only circles. Kept to the last few - the
        point is recency, and a full attendance history is a different question.
        """
        from app.db.client import supabase
        name = (card.get("name") or "").strip()
        if not name:
            return []
        try:
            rows = (supabase.table("temporal_observations")
                    .select("detail,observed_at")
                    .eq("company_id", self.company_id).eq("source", "calendar")
                    .ilike("subject", name)
                    .order("observed_at", desc=True).limit(limit).execute().data or [])
        except Exception as e:
            log.debug(f"person meetings skipped: {e}")
            return []
        out = []
        for r in rows:
            when = str(r.get("observed_at") or "")[:10]
            detail = str(r.get("detail") or "").strip()
            if detail:
                out.append(f"    {detail}{f'  [{when}]' if when else ''}")
        return out

    def _person_links(self, card: dict, *, depth_names: dict) -> list[str]:
        """This person's relationships, as readable lines. Two queries, no walk."""
        from app.db.client import supabase
        try:
            edges = (supabase.table("graph_edges")
                     .select("src_id,relation,dst_id,attributes")
                     .eq("company_id", self.company_id).eq("src_id", card["id"])
                     .limit(60).execute().data or [])
        except Exception as e:
            log.debug(f"person links skipped: {e}")
            return []
        if not edges:
            return []

        # ONE LINE PER THING THEY ARE CONNECTED TO. Taking the first dozen rows as they came
        # spent seven of them on "sent_to / addressed / replies_to / sent_message_to Rachel"
        # - four spellings of one fact - and cut off "works_on Web Dev" and "disabled Add-On
        # functionality", which is what the founder was asking about. Alex read the result
        # and said there was no update, correctly, because none had survived the truncation.
        best: dict[str, tuple] = {}
        for e in edges:
            dst, rel = e.get("dst_id"), (e.get("relation") or "")
            if not (dst and rel) or dst in best:
                continue
            best[dst] = (rel, e.get("attributes") or {})
        edges = [{"dst_id": d, "relation": r, "attributes": a}
                 for d, (r, a) in list(best.items())[:12]]
        need = [e["dst_id"] for e in edges if e["dst_id"] not in depth_names]
        if need:
            try:
                for r in (supabase.table("graph_entities").select("id,name")
                          .in_("id", need).execute().data or []):
                    depth_names[r["id"]] = r
            except Exception as e:
                log.debug(f"person link names skipped: {e}")
        out = []
        for e in edges:
            other = (depth_names.get(e["dst_id"]) or {}).get("name")
            if not other:
                continue
            # THE RECEIPT, on the line it belongs to. A founder reading "Rachel wants the
            # Vercel migration" cannot check it, and an unverifiable claim is one they
            # either take on faith or quietly stop trusting. This says which message said
            # so, so Alex can repeat it and they can go and look.
            ref = e.get("attributes") or {}
            when = str(ref.get("at") or "")[:10]
            src = f"  [from {ref.get('from')}, {when}]" if ref.get("from") and when else ""
            out.append(f"    {card.get('name')} -{e['relation']}→ {other}{src}")
        return out

    def _people_context(self, msg: str) -> str:
        """The card for whoever this message is about, or "".

        MATCHED AGAINST THE PEOPLE THE COMPANY ACTUALLY KNOWS, by name, as whole words.
        That is not a keyword list: the names come from the graph and change by themselves as
        the company meets people, so nothing here needs maintaining.

        It was a semantic search first, and the search was accurate - and useless. Embedding
        the message cost 1.2-2.4s before any lookup could begin, and the block then missed
        the caller's budget and was thrown away on every message, so Alex answered with no
        memory at all. Something that arrives too late to be read is not slow, it is absent.
        Meaning-based lookup is still there for anything this misses, one tool call away as
        recall(kind='person').
        """
        low = f" {(msg or '').lower()} "
        if len(low) < 8:
            return ""
        try:
            known = self._known_people()
        except Exception as e:
            log.debug(f"person auto-context skipped: {e}")
            return ""

        # Whole-word only, so "Ann" does not fire inside "announcement" and "Kai" not inside
        # "kaise" - a false hit here puts a stranger's history in front of the founder.
        cards, seen = [], set()
        for name, card in known:
            if card["id"] in seen:
                continue
            i = low.find(name)
            while i >= 0:
                before, after = low[i - 1], low[i + len(name):i + len(name) + 1]
                if not before.isalnum() and not after.isalnum():
                    cards.append(card)
                    seen.add(card["id"])
                    break
                i = low.find(name, i + 1)
        if not cards:
            return ""

        # Two cards under one name are two PEOPLE - the graph refuses to merge them without
        # evidence, and this is the moment that refusal has to survive into what Alex says.
        # Cards built from someone's own mail come first and a bare mention is dropped when
        # a real card exists: an unresolved reference is not a second person, and listing it
        # beside a client with six addresses invites a question nobody can answer.
        known = [c for c in cards if ((c.get("attributes") or {}).get("emails"))]
        shown = known or cards

        # Names for the far end of each relationship, filled as they are looked up and
        # shared across the cards shown - two contacts in one thread link to the same
        # projects, and fetching those names twice is a round trip for nothing.
        link_names: dict = {c["id"]: c for c in shown}
        # Fetched once for the whole block, not per card - two queries either way, and the
        # list is small enough that filtering it in memory beats asking again per person.
        try:
            from app.services.awaiting_reply_service import AwaitingReplyService
            waiting = AwaitingReplyService().waiting(self.company_id, min_days=1, limit=20)
        except Exception as e:
            log.debug(f"person context waiting skipped: {e}")
            waiting = []
        out: list[str] = []
        for c in shown[:4]:
            attrs = c.get("attributes") or {}
            emails = [str(e) for e in (attrs.get("emails") or [])]
            # An organisation has no address to write from, and calling one "known only
            # from a mention" describes a person who was named in passing - the opposite of
            # a client with a history. Said as what it is instead.
            if (c.get("type") or "") != "person":
                who = "an organisation we work with"
            else:
                who = f"writes from {emails[0]}" if emails else "known only from a mention"
            if len(emails) > 1:
                who += f" (+{len(emails) - 1} more addresses, same person)"
            out.append(f"- {c.get('name')} ({who})")
            # THE MOST RELEVANT FACT ABOUT SOMEONE IS OFTEN NOT ON THEIR CARD. Asked about
            # Adam, whose card carries an address and nothing else, the honest answer was
            # "nothing recorded" - while he had been waiting three days for a reply, which
            # is the entire reason anyone would ask about him that morning.
            for w in waiting:
                if w.get("address") in {e.lower() for e in emails}:
                    out.append(f"    WAITING {w['days_waiting']} days for a reply - last "
                               f"wrote \"{(w.get('subject') or '')[:70]}\"")
                    break
            # WHAT IS ACTUALLY GOING ON WITH THEM. Without this the block names a person and
            # says nothing about them, and Alex answers "no update recorded" while the graph
            # holds fifty links built from their own mail - technically true of the card as
            # printed, and useless. The links ARE the story: what they work on, who they
            # work with, what was decided.
            #
            # One hop, and the far end resolved from the same batch this block already has -
            # `neighbors()` walks two hops and fetches each node, which is the right shape
            # for an explicit lookup and far too slow for something on every message.
            out.extend(self._person_links(c, depth_names=link_names))
            if (c.get("type") or "") == "person":
                # Meeting records are filed under a person's name - an organisation never
                # matches one, so asking is a round trip guaranteed to return nothing on a
                # path that has five seconds for everything.
                out.extend(self._person_meetings(c))
        ambiguous = len(known) > 1

        header = ("WHO AND WHAT THIS MESSAGE IS ABOUT - people the company corresponds with "
                  "(clients, colleagues, suppliers) and the organisations behind them, NOT "
                  "our own AI staff. Everything below was read out of their own messages:")
        footer = (
            "Answer from these cards. If the SPECIFIC thing they named is not on them, that "
            "is one short clause - 'no commitment on record' - and then you keep going with "
            "what IS here: what they work on, who they work with, what is open. Stopping at "
            "'nothing recorded' answers the words and not the question; they asked because "
            "they wanted to know where things stand with this person, and that is on the "
            "card in front of you. Finish with the one move that would help, and never hand "
            "it back with 'let me know if you want me to check anything else'.\n"
            "An empty card means we have not read anything yet - never that nothing "
            "happened, and never that we do not know them.\n"
            "SAY WHERE IT CAME FROM. Each line above ends with the message it was read out "
            "of, as [from <sender>, <date>]. When you state one of these facts, carry that "
            "with it - 'Rachel wants the Vercel migration (from her email, 12 Aug)'. It is "
            "the difference between something they can check and something they have to "
            "take your word for, and you are telling them about their own business, which "
            "they know better than you do. Never invent or approximate one: a fact with no "
            "[from ...] beside it is stated without a source, which is fine - inventing the "
            "source is not.")
        if ambiguous:
            footer = ("MORE THAN ONE PERSON MATCHES and they are NOT the same person - "
                      "different addresses were kept apart on purpose. Do not pick one and "
                      "do not blend them: name what distinguishes them and ask which one is "
                      "meant. " + footer)
        return f"{header}\n" + "\n".join(out) + f"\n{footer}"

    def _summarize_old_turns(self, old_msgs: list[dict]) -> str | None:
        """Compress older conversation turns into a few terse bullets so context
        survives long chats instead of being hard-truncated."""
        convo = "\n".join(
            f"{m.get('role', '?')}: {(m.get('content') or '')[:400]}"
            for m in old_msgs if m.get("content")
        )
        if len(convo) < 200:
            return None  # too little to bother summarizing
        try:
            resp = _llm_call(
                False,
                GROQ_FALLBACK_MODEL,
                messages=[
                    {"role": "system", "content":
                        "Summarize the earlier conversation in 3-6 terse bullets. "
                        "Capture decisions, names, numbers, contacts, and unresolved "
                        "threads. Output only bullets, no preamble."},
                    {"role": "user", "content": convo},
                ],
                temperature=0.2,
                max_tokens=200,
            )
            text = (resp.choices[0].message.content or "").strip()
            return text or None
        except Exception as e:
            log.warning(f"History summarize failed: {e}")
            return None

    def _history_messages(self, history: list[dict]) -> list[dict]:
        """Recent turns verbatim; older turns compressed into one summary message.
        Replaces blind truncation so Alex doesn't get mid-conversation amnesia."""
        if len(history) <= RECENT_TURNS:
            return list(history)
        old = history[:-RECENT_TURNS]
        recent = history[-RECENT_TURNS:]
        summary = self._summarize_old_turns(old)
        msgs: list[dict] = []
        if summary:
            msgs.append({"role": "system", "content": f"EARLIER IN THIS CHAT (summary):\n{summary}"})
        msgs.extend(recent)
        return msgs

    @staticmethod
    def _grounding_facts(actions: list[dict]) -> str | None:
        """
        Build a real-time ground-truth summary of the side-effecting actions
        actually performed this turn, derived directly from the live `actions`
        list (not a static rule). Injected before the final reply so the model
        can only reference what truly happened - no hallucinated tasks/drafts.

        Each action type maps to a human-readable line. If an action type that
        has side-effects isn't listed here yet, it's still summarised generically
        so new tools are covered without code changes to this method's callers.
        """
        # Map action types → (verb, how to label each instance)
        labelled: dict[str, list[str]] = {}
        any_unconfirmed = False
        # A FAILED work tool is the most important fact of the turn. It used to be
        # silently skipped here, so when propose_workflow errored the model received
        # NO ground truth at all and cheerfully told the user "the team is on it -
        # check Approvals" over a failure. Failures must be stated louder than
        # successes, never hidden.
        failures: list[str] = []
        for a in actions:
            atype = a.get("type", "")
            if atype == "error":
                failures.append(
                    f"{a.get('tool') or 'a tool'} FAILED: {a.get('message') or 'unknown error'}"
                )
                continue
            if atype in ("anomaly_detected", "tasks_fetched",
                         "approvals_fetched", "memory_searched", "web_searched",
                         "research_done", "integration_checked", "commitments_fetched",
                         "task_overview_fetched", "okrs_fetched",
                         "decisions_recalled", "timeline_recalled",
                         "analytics_report", "search_console_report",
                         "goal_measured", "opportunities_scanned", "graph_looked_up"):
                continue  # read-only / non-committal - nothing was changed
            label = (
                a.get("title")
                or a.get("action_label")
                or a.get("description")
                or a.get("name")
                or a.get("message")
                or atype.replace("_", " ")
            )
            if atype == "department_delegated" and a.get("outcome") == "awaiting_connection":
                agent = a.get("agent") or "specialist"
                label = f"{agent} waiting for tool connection (no deliverable yet)"
            # Self-verification: flag anything that couldn't be confirmed in the DB.
            if a.get("verified") is False:
                label = f"{label} ⚠ UNCONFIRMED (could not verify in DB)"
                any_unconfirmed = True
            labelled.setdefault(atype, []).append(str(label))

        if not labelled and not failures:
            return None

        verb_map = {
            "task_created": "Tasks created",
            "task_updated": "Tasks updated",
            "approval_reviewed": "Approvals reviewed",
            "metric_logged": "Metrics logged",
            "plan_created": "Plans saved",
            "tool_action_prepared": "Drafts prepared (await Confirm)",
            "connect_tool_suggestion": "Connect suggestions shown",
            "commitment_tracked": "Follow-ups recorded",
            "commitment_resolved": "Follow-ups closed",
            "preference_saved": "Preferences/learnings saved",
            "objective_created": "Objectives (OKRs) created",
            "key_result_updated": "Key results updated",
            "search_profile_set": "Market/search profile updated",
            "department_delegated": "Work delegated to a department team",
            "workflow_started": "Workflows started",
            "workflow_intake": "Workflow intake forms shown",
            "workflow_plan": "Workflow plan proposed for approval",
            "workflows_listed": "Workflows listed",
            "website_analyzed": "Company website analyzed",
            "competitor_analyzed": "Competitor website analyzed",
            "visualization": "Visuals rendered in chat",
            "decision_recorded": "Decisions recorded",
            "observation_recorded": "Timeline observations recorded",
        }
        lines: list[str] = []
        for atype, items in labelled.items():
            heading = verb_map.get(atype, atype.replace("_", " ").title())
            joined = "; ".join(items)
            lines.append(f"- {heading} ({len(items)}): {joined}")

        body = "\n".join(lines) if lines else "- (nothing succeeded this turn)"
        warning = ""
        if any_unconfirmed:
            warning = (
                "\n\nIMPORTANT: items marked ⚠ UNCONFIRMED could NOT be verified in the "
                "database - do NOT tell the user they're done. Say you attempted it but "
                "couldn't confirm it saved, and suggest they retry."
            )
        failure_block = ""
        if failures:
            failure_block = (
                "\n\nFAILED THIS TURN (nothing was created - no plan, no delegation, no "
                "approval, no work exists from these):\n"
                + "\n".join(f"- {f}" for f in failures)
                + "\nYou MUST tell the user plainly that this failed and offer to retry. "
                "Do NOT say the team is working on it, do NOT say a plan is ready, and do "
                "NOT point them to Approvals - none of that exists. Claiming success over "
                "a failure destroys the user's trust in everything else you say."
            )
        return (
            "GROUND TRUTH - actions you ACTUALLY performed this turn (the ONLY "
            "things that really happened). In your reply, refer to these exactly. "
            "Do NOT claim, list, or imply any task/draft/action that is not below. "
            "If you only created 2 tasks, mention exactly those 2 - never invent more:\n"
            f"{body}{warning}{failure_block}"
        )

    @staticmethod
    def _fallback_reply_from_actions(actions: list[dict]) -> str:
        from app.agents.reply_fallback import fallback_reply_from_actions
        return fallback_reply_from_actions(actions)

    # Actions that mean real work landed this turn - a deliverable, a plan, research, a
    # goal, a status report. Only these earn next-step suggestions. Bookkeeping (a saved
    # preference, a memory lookup, a connect prompt) does not: chips after every trivial
    # turn are noise, and noise is what makes people stop reading them.
    _WORK_ACTIONS = frozenset({
        "department_delegated", "cross_department_coordinated", "workflow_started",
        "plan_created", "research_done", "competitor_analyzed", "website_analyzed",
        "forecast_generated", "team_standup", "task_overview_fetched",
        "objective_created", "task_created", "verified", "visualization",
        "tool_action_draft", "agent_provisioned", "site_audit", "seo_audit_deep_dive",
        "job_post_drafted", "sourcing_started", "job_post_ready",
    })

    def _next_steps(self, user_message: str, reply: str, actions: list[dict]) -> list[str]:
        """2-3 things the founder could sensibly do next, phrased as they would say them.

        Runs AFTER the reply has streamed, so it costs the user no time-to-first-token.
        Returns [] on anything unexpected - a missing suggestion is invisible, a wrong one
        is worse than none.
        """
        # Prefer next_steps already attached by HR (Quinn) over regenerating —
        # especially after publish (Connect LinkedIn / pipeline), not the draft loop.
        for a in actions:
            if a.get("type") == "next_steps" and a.get("options"):
                return [str(s) for s in a["options"] if str(s).strip()][:3]

        # Hire form is open — no chip spam asking for location in free text.
        if any(a.get("type") == "hire_terms_intake" for a in actions):
            return []

        # Hire listing just landed — fixed buttons (don't let the LLM invent Remote US next).
        if any(a.get("type") == "job_post_drafted" for a in actions):
            from app.services.hire_listing_draft import HIRE_LISTING_NEXT_STEPS
            return list(HIRE_LISTING_NEXT_STEPS)
        if any(a.get("type") == "role_posted" for a in actions):
            return [
                "Show the candidate pipeline",
                "Edit the listing",
            ]
        if any(a.get("type") == "job_post_ready" for a in actions):
            return [
                "Show the candidate pipeline",
                "I'll post manually and paste the URL",
            ]
        if any(a.get("type") == "sourcing_started" for a in actions):
            return [
                "Show the candidate pipeline",
                "Edit the listing",
            ]

        # After an executive SEO audit, the only natural next move is the deep dive.
        if any(
            a.get("deep_dive_available")
            or a.get("report_variant") == "seo_executive"
            or a.get("type") == "site_audit"
            or any(
                f.get("deep_dive_available")
                or f.get("report_variant") == "seo_executive"
                or (f.get("seo_preview") or {}).get("variant") == "seo_executive"
                for f in (a.get("files") or [])
            )
            for a in actions
        ):
            return [
                "Yes, show the Deep Dive report",
                "No, executive report is enough",
            ]

        did = sorted({
            a.get("type") for a in actions
            if a.get("type") in self._WORK_ACTIONS
        })
        if not did:
            return []
        # Alex already asked something - don't stack a second set of choices on top.
        if any(a.get("type") == "needs_clarification" for a in actions):
            return []
        try:
            resp = _llm_call(
                _default_use_gemini(),
                grok_fast=True,
                messages=[
                    {"role": "system", "content": (
                        "You are Alex, chief of staff. Work just landed for the founder. "
                        "Propose the 2-3 moves that genuinely follow FROM THIS SPECIFIC "
                        "work - the ones you'd raise yourself if you were in the room, in "
                        "the order you'd raise them. They become buttons the founder taps, "
                        "so write each one in THEIR voice, as an instruction to you "
                        "(\"Build a lead list from this ICP\", not \"Would you like me "
                        "to…\"). Max 8 words each, concrete, no two the same idea.\n"
                        "The point is momentum, not a menu: never pad to three, never "
                        "suggest something the work doesn't actually set up, and never "
                        "offer filler like 'tell me more' or 'explain that'. If the work "
                        "is genuinely finished and nothing real follows, return an empty "
                        "list - that is a correct answer.\n"
                        'Return ONLY JSON: {"next_steps": ["...", "..."]}'
                    )},
                    {"role": "user", "content": (
                        f"Founder asked:\n{user_message[:400]}\n\n"
                        f"What actually happened: {', '.join(did)}\n\n"
                        f"Your reply / the deliverable:\n{reply[:2000]}"
                    )},
                ],
                temperature=0.3,
                max_tokens=200,
                response_format={"type": "json_object"},
            )
            from app.agents.intent_router import _extract_json
            data = _extract_json(
                (resp.choices[0].message.content or "").strip(),
                require_key="next_steps",
            ) or {}
            steps = [
                str(s).strip() for s in (data.get("next_steps") or [])
                if str(s).strip()
            ][:3]
            return steps
        except Exception as e:
            log.warning(f"next_steps generation failed (skipping): {e}")
            return []

    async def _open_answer_stream(self, messages: list, provider: str, tools: list | None):
        """Open a STREAMING call for the turn where Alex writes her answer.

        Tools stay attached: "a tool already ran" does not mean no tool is left to run
        (search_memory → prepare_tool_action is a real flow), so the model must still be
        able to call one. If it does, nothing was streamed and the loop handles the call
        as usual; if it writes prose instead, the user watches it arrive.
        """
        kwargs: dict = {
            "messages": messages,
            "temperature": GROQ_TEMPERATURE_TOOL,
            "max_tokens": GROQ_MAX_TOKENS_REPLY,
            "stream": True,
        }
        if tools is not None:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if provider == "deepseek":
            kwargs["messages"] = prepare_deepseek_messages(kwargs["messages"])
            return await get_async_deepseek().chat.completions.create(
                model=DEEPSEEK_MODEL, **kwargs)
        if provider == "cerebras":
            return await get_async_cerebras().chat.completions.create(
                model=CEREBRAS_MODEL, **kwargs)
        if provider == "grok":
            # Writing prose, not reasoning about it - the fast non-reasoning model.
            return await get_async_grok().chat.completions.create(
                model=GROK_CHAT_MODEL, **kwargs)
        if provider == "qwen":
            from app.core.qwen_client import get_async_qwen
            from app.core.config import QWEN_MODEL
            return await get_async_qwen().chat.completions.create(
                model=QWEN_MODEL, **kwargs)
        if provider == "gemini":
            return await get_async_gemini().chat.completions.create(
                model=GEMINI_MODEL, **kwargs)
        return await get_async_groq().chat.completions.create(model=GROQ_MODEL, **kwargs)

    async def _stream_finalize(self, user_message: str, reply: str, actions: list) -> list[dict]:
        """
        Streaming counterpart of _finalize_reply. The reply text is already sent,
        so we return extra SSE events to append: an anomaly action and (for
        ungrounded figures) a caveat streamed as tokens. Also saves memory.

        Memory save embeds text (blocking httpx) so it runs in a thread to keep
        the SSE event loop responsive.
        """
        events: list[dict] = []
        flags = self._detect_anomalies(reply, actions)
        if flags:
            anomaly_action = {"type": "anomaly_detected", "flags": flags}
            actions.append(anomaly_action)
            events.append({"type": "action", "action": anomaly_action})
            if "ungrounded_figures" in flags:
                caveat = (
                    "\n\n_(Note: figures above aren't from a verified source - "
                    "say \"verify this\" and I'll check live data before you act on them.)_"
                )
                reply += caveat
                events.append({"type": "token", "content": caveat})

        # Next steps - offered only when real work landed. The reply is already on screen,
        # so this costs no time-to-first-token; it just arrives a beat later as tap-able
        # chips. Alex offers the move, she never stops to ask permission for it.
        try:
            steps = await asyncio.to_thread(self._next_steps, user_message, reply, actions)
        except Exception as e:
            log.warning(f"next_steps failed (skipping): {e}")
            steps = []
        if steps:
            step_action = {"type": "next_steps", "options": steps}
            actions.append(step_action)
            events.append({"type": "action", "action": step_action})

        # Fire-and-forget: saving memory embeds text (a blocking API round-trip) and is a
        # pure side effect - the user must never wait on it for "done". Runs in a daemon
        # thread (same pattern as the metrics writer) so the SSE stream completes now while
        # the save finishes in the background.
        try:
            import threading
            threading.Thread(
                target=self._save_response_memory,
                args=(user_message, reply, actions),
                daemon=True,
            ).start()
        except Exception:
            pass
        return events

    # ── Streaming run ─────────────────────────────────────────────────────────

    def _quick_lead_in(self, user_message: str, route_decision: "RouteDecision") -> str:
        """One short, warm sentence Alex says BEFORE the team starts - so a
        delegation doesn't feel like it silently jumped straight to work. Fast,
        cheap call (small max_tokens). Returns '' on any failure so the flow is
        never blocked by it."""
        depts = getattr(route_decision, "departments", None) or []
        if len(depts) >= 2:
            who = " and ".join(d.replace("_", " ") for d in depts) + " teams"
        else:
            who = (route_decision.role or route_decision.department or "the right specialist")
            who = who.replace("_", " ")
        try:
            resp = _llm_call(
                _default_use_gemini(),
                messages=[
                    {"role": "system", "content": (
                        "You are Alex, a company's Chief of Staff. The user just asked for "
                        "something you're about to hand to a teammate. Reply with ONE short, "
                        "warm, natural sentence (max 18 words) that acknowledges what you'll "
                        "get done - like a sharp human colleague ('On it - I'll get you X'). "
                        "Only mention the team(s) named in 'Handing to' - do NOT invent or name "
                        "any other team, role, or department (e.g. never say 'RevOps' if it "
                        "isn't given). Do NOT do the work, do NOT ask a question, no lists, no preamble."
                    )},
                    {"role": "user", "content":
                        f"User asked: {user_message[:400]}\nHanding to: {who}."},
                ],
                temperature=0.5,
                max_tokens=40,
            )
            line = (resp.choices[0].message.content or "").strip().strip('"')
            return line[:200]
        except Exception:
            return ""

    async def run_stream(
        self,
        company: dict,
        history: list[dict],
        user_message: str,
    ):
        """
        Async generator. Yields SSE-ready dicts:
          {"type": "action",  "action": {...}}
          {"type": "token",   "content": "Hello "}
          {"type": "done"}
          {"type": "error",   "message": "..."}

        Strategy:
          Phase 1 - tool-calling loop (sync Groq in thread, fast DB ops)
          Phase 2 - final text response streamed token-by-token via AsyncGroq
        """
        self._current_user_message = user_message or ""
        yield {"type": "status", "message": "Thinking"}
        await asyncio.sleep(0)

        # Prompt build (parallel DB), fast history, intent route, and auto-context all
        # run concurrently. The router is normally ~0.5s (Groq); the reply model itself
        # is the real cost, which is why the final reply uses the fast non-reasoning
        # grok (see GROK_CHAT_MODEL) rather than the reasoning model.
        auto_ctx_task = asyncio.create_task(asyncio.to_thread(self._auto_context, user_message))
        # The router runs as its own task rather than inside the gather: it is no longer
        # allowed to sit on the critical path (see the speculative call below).
        route_task = asyncio.create_task(
            asyncio.to_thread(self._route, user_message, history or []))
        system_prompt, hist_msgs = await asyncio.gather(
            asyncio.to_thread(self._build_prompt, company),
            asyncio.to_thread(self._history_messages_fast, history),
        )
        extras = self._prompt_extras()
        if extras:
            system_prompt += f"\n\n{extras}"

        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(hist_msgs)
        auto_ctx = await self._await_auto_context(auto_ctx_task)
        if auto_ctx:
            messages.append({"role": "system", "content": auto_ctx})
        messages.append({"role": "user", "content": user_message})

        self._chat_history = list(history)
        use_gemini = _default_use_gemini()

        # ── Speculative first tool call ───────────────────────────────────────
        # Routing (~3s) and picking the tool (~4s) used to run one after the other, so the
        # founder watched a spinner for seven seconds before a single token could exist -
        # even though the two calls answer different questions and neither needs the
        # other's answer. Measured: Alex picks the right tool from the system prompt alone,
        # with no routing nudge, 6/6 across visual / capture / lookup / delegation. So
        # start that call NOW, alongside the router, and let the two overlap.
        # The router still has the final say. When it lands on a steering branch
        # (delegation, coordination, a workflow, a clarifying question) that branch runs
        # exactly as before and this speculation is simply dropped - it can bring the turn
        # forward, never change what the turn does.
        tools = self._get_tools()
        spec_task = None
        if tools is not None and not _is_small_talk(user_message):
            spec_task = asyncio.create_task(_llm_call_with_fallback(
                use_gemini,
                model=GROQ_MODEL,
                messages=list(messages),
                temperature=GROQ_TEMPERATURE_TOOL,
                max_tokens=GROQ_MAX_TOKENS,
                tools=tools,
                tool_choice="auto",
                reasoning_effort="minimal",
            ))

        route_decision = await route_task

        def _drop_speculation() -> None:
            """The router chose a steering branch - this call is not needed."""
            if spec_task is not None and not spec_task.done():
                spec_task.cancel()

        # A periodic report was asked for with no time window: reply with ONE clean
        # question and stop - same short-circuit as run() (see the comment there), and
        # for the SAME reason: without it, a pasted audit URL in the same message goes
        # on to set _force_first_tool via the url-research nudge below, which directly
        # contradicts route_decision.nudge()'s "do NOT call any tool" text - the model
        # gets both instructions in one turn and produces exactly the leaked/garbled
        # tool-call text this was built to prevent. Fully deterministic, no LLM call.
        if getattr(route_decision, "ask_report_window", False):
            _drop_speculation()
            q = ("Which window would you like for the report — last 30 days, 90 days, "
                 "12 months, or a custom date range?")
            yield {"type": "status", "message": "Writing response"}
            await asyncio.sleep(0)
            for part in _stream_chunks(q):
                yield {"type": "token", "content": part}
                await asyncio.sleep(0)
            for ev in await self._stream_finalize(user_message, q, []):
                yield ev
                await asyncio.sleep(0)
            yield {"type": "done"}
            return

        # ── Delegation steering (from the intent router) ──────────────────────
        # If the message maps to department work, inject a strong system nudge so the
        # LLM doesn't skip delegation by answering directly.
        dept_nudge, _force_first_tool = route_decision.nudge(), route_decision.force_first_tool
        _routed_tool = route_decision.forced_tool_name()
        if dept_nudge:
            messages.append({"role": "system", "content": dept_nudge})

        # A pasted link is researchable - read it instead of interviewing the user.
        url_nudge = _url_research_nudge(user_message)
        if url_nudge:
            messages.append({"role": "system", "content": url_nudge})
            _force_first_tool = True

        actions: list[dict] = []
        skip_phase1 = False
        # Force a real tool call if the model narrates one without emitting it.
        force_tool_next = False
        did_force_tool_retry = False
        lead_in = ""  # conversational acknowledgment streamed before a delegation

        # Hire-track fork: show Human / Native / Paid as chat buttons alongside Alex's ask.
        if route_decision.action == "ask_hire_track":
            from app.agents.hr.hire_terms_form import hire_track_clarification
            clar = hire_track_clarification()
            actions.append(clar)
            yield {"type": "action", "action": clar}
            await asyncio.sleep(0)

        # Fast path - vague image/graphic ask: one clarifying question, no delegation LLM loop.
        if vague_visual_request(user_message):
            q = (
                "What should the image show, and where will you use it "
                "(e.g. LinkedIn post, blog header, ad creative)?"
            )
            actions.append({"type": "needs_clarification", "question": q, "role": "creative_designer"})
            skip_phase1 = True
            yield {"type": "status", "message": "Thinking"}
            await asyncio.sleep(0)
            yield {"type": "action", "action": actions[-1]}

        # Ask-first: before running the teams, if the task needs specific facts we
        # don't have (memory or this conversation), ASK rather than let the agents
        # fabricate the founder's own data. LLM judgement over the real context.
        # Ask-first gate - applies to ANY route that produces work (coordinate,
        # delegate to a team/specialist, or propose a workflow): if the task needs
        # specifics we don't have in memory or this conversation, ASK rather than let
        # the team fabricate the founder's own facts. LLM judgement, runs once here.
        if route_decision.action in ("coordinate", "delegate", "propose_workflow") and not skip_phase1:
            _gtask = route_decision.task or user_message
            _recent = (history or [])[-4:]
            _convo = "\n".join(
                f"{m.get('role')}: {str(m.get('content') or '')[:300]}" for m in _recent
            )
            _convo = (_convo + f"\nuser: {user_message[:500]}").strip()
            gate_q, gate_opts = await asyncio.to_thread(self._missing_input_gate, _gtask, _convo)
            # The router already judged whether this request is measured over a period. When it
            # says no and this gate asks for one anyway, the gate is wrong - and its nudge
            # forbids every tool, so the work never starts at all. "Create a competitor dossier
            # on Ahrefs" was answered with a date-range picker three separate times this way,
            # each time from a differently-worded question, which is why the check is on the
            # decision and not on the phrasing.
            # Lazy import: intent_router imports LLM helpers from this module.
            from app.agents.intent_router import asks_for_a_time_window
            if gate_q and not route_decision.ask_report_window and \
                    asks_for_a_time_window(gate_q, gate_opts):
                log.info("input-gate: dropped a reporting-window question - the router judged "
                         "this request has no reporting period")
                gate_q, gate_opts = "", []
            if gate_q:
                clar = {"type": "needs_clarification", "question": gate_q}
                if gate_opts:
                    clar["options"] = gate_opts
                actions.append(clar)
                yield {"type": "action", "action": actions[-1]}
                yield {"type": "status", "message": "Thinking"}
                await asyncio.sleep(0)
                skip_phase1 = True

        if route_decision.action == "coordinate" and (route_decision.departments or []) and not skip_phase1:
            depts = route_decision.departments or []
            task = route_decision.task or user_message
            fn_args = {"task": task, "departments": depts}
            log.info(f"CeoAgent stream auto-coordinate → {depts}")
            try:
                lead_in = await asyncio.to_thread(self._quick_lead_in, user_message, route_decision)
            except Exception:
                lead_in = ""
            if lead_in:
                for part in _stream_chunks(lead_in):
                    yield {"type": "token", "content": part}
                    await asyncio.sleep(0)
                yield {"type": "token", "content": "\n\n"}
            yield {"type": "status", "message": f"Coordinating {', '.join(depts)}"}
            await asyncio.sleep(0)
            yield {"type": "orchestration", "event": "node_start", "id": "alex-live",
                   "agent": "Alex", "role": "Chief of Staff", "task": task[:160]}
            self._orch_queue = queue.Queue()
            loop = asyncio.get_running_loop()
            future = loop.run_in_executor(
                None, lambda a=fn_args: self._execute_verified("coordinate_departments", a),
            )
            try:
                async for ev in self._stream_orch_until(future):
                    yield ev
                result, action = await future
            finally:
                self._orch_queue = None
            actions.append(action)
            yield {"type": "action", "action": action}
            messages.append({
                "role": "assistant", "content": "",
                "tool_calls": [{"id": "auto-coordinate-0", "type": "function",
                                "function": {"name": "coordinate_departments",
                                             "arguments": json.dumps(fn_args)}}],
            })
            messages.append({"role": "tool", "tool_call_id": "auto-coordinate-0",
                             "content": json.dumps(result)})
            skip_phase1 = True
            # Present the synthesis DETERMINISTICALLY - the Phase-2 LLM tends to
            # collapse it to one line, so stream the real joint plan directly, then
            # finalize. This is terminal (coordinate is the whole deliverable).
            synth = (result.get("synthesis") or "").strip()
            if synth:
                intro = "Here's the joint plan:\n\n"
                for part in _stream_chunks(intro + synth):
                    yield {"type": "token", "content": part}
                    await asyncio.sleep(0)
                full_reply = ((lead_in + "\n\n") if lead_in else "") + intro + synth
                for ev in await self._stream_finalize(user_message, full_reply, actions):
                    yield ev
                    await asyncio.sleep(0)
                yield {"type": "done"}
                return

        if route_decision.action == "propose_workflow" and route_decision.department and not skip_phase1:
            dept = self._find_dept_by_name(route_decision.department)
            if dept:
                fn_args = {
                    "department": dept["name"],
                    "goal": route_decision.task or user_message,
                    "inputs": {},
                }
                log.info(f"CeoAgent stream auto-propose → {dept['name']}")
                yield {"type": "status", "message": "Building workflow plan"}
                await asyncio.sleep(0)
                result, action = await asyncio.to_thread(
                    self._execute_verified, "propose_workflow", fn_args,
                )
                actions.append(action)
                yield {"type": "action", "action": action}
                messages.append({
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "auto-propose-0",
                        "type": "function",
                        "function": {
                            "name": "propose_workflow",
                            "arguments": json.dumps(fn_args),
                        },
                    }],
                })
                messages.append({
                    "role": "tool",
                    "tool_call_id": "auto-propose-0",
                    "content": json.dumps(result),
                })
                skip_phase1 = True
        if route_decision.action == "delegate" and route_decision.department and not skip_phase1:
            task = route_decision.task or user_message
            dept = self._find_dept_by_name(route_decision.department)
            if dept:
                role = route_decision.role
                fn_name = "delegate_to_specialist" if role else "delegate_to_department"
                fn_args = (
                    {"department": dept["name"], "role": role, "task": task}
                    if role
                    else {"department": dept["name"], "task": task}
                )
                log.info(f"CeoAgent stream fast-delegate → {fn_name} {dept['name']}/{role or 'team'}")
                # Open the activity panel FIRST (node_start), THEN stream the lead-in. The
                # lead-in is streamed as tokens, which sets streamDraft on the client; if it
                # goes out before node_start, the "who's working" cards were suppressed
                # (they render only alongside an OPEN orchestration). Panel first = the
                # founder sees the delegation the moment it begins, lead-in text underneath.
                yield {"type": "status", "message": f"Handing off to {(role or dept['name']).replace('_', ' ')}"}
                await asyncio.sleep(0)
                yield {
                    "type": "orchestration",
                    "event": "node_start",
                    "id": "alex-live",
                    "agent": "Alex",
                    "role": "Chief of Staff",
                    "task": task[:160],
                }
                await asyncio.sleep(0)
                # Conversational lead-in - acknowledge, then work. (User preference.)
                # Carried into the persisted reply via `lead_in` below.
                try:
                    lead_in = await asyncio.to_thread(
                        self._quick_lead_in, user_message, route_decision,
                    )
                except Exception:
                    lead_in = ""
                if lead_in:
                    for part in _stream_chunks(lead_in):
                        yield {"type": "token", "content": part}
                        await asyncio.sleep(0)
                    yield {"type": "token", "content": "\n\n"}
                self._orch_queue = queue.Queue()
                loop = asyncio.get_running_loop()
                future = loop.run_in_executor(
                    None,
                    lambda n=fn_name, a=fn_args: self._execute_verified(n, a),
                )
                try:
                    async for ev in self._stream_orch_until(future):
                        yield ev
                    result, action = await future
                finally:
                    self._orch_queue = None
                actions.append(action)
                yield {"type": "action", "action": action}
                if action.get("type") != "integrations_needed":
                    for cs in result.get("connect_suggestions") or []:
                        p = cs.get("provider", "")
                        if p and not is_provider_connected(self._integrations, self.company_id, p):
                            actions.append(cs)
                            yield {"type": "action", "action": cs}
                    intake = result.get("hire_terms_intake")
                    if isinstance(intake, dict) and intake.get("type") == "hire_terms_intake":
                        actions.append(intake)
                        yield {"type": "action", "action": intake}
                    for ha in (result.get("hire_pipeline_actions") or []):
                        if not isinstance(ha, dict):
                            continue
                        if ha.get("type") == "hire_terms_intake":
                            continue
                        actions.append(ha)
                        yield {"type": "action", "action": ha}
                messages.append({
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "fast-delegate-0",
                        "type": "function",
                        "function": {"name": fn_name, "arguments": json.dumps(fn_args)},
                    }],
                })
                messages.append({
                    "role": "tool",
                    "tool_call_id": "fast-delegate-0",
                    "content": json.dumps(result),
                })
                skip_phase1 = True
                # HR hire form / listing / sourcing is already the deliverable. Phase 2
                # was rewriting Harper's short form note into a long invented field table.
                if _is_hire_ui_terminal(actions):
                    body = _hire_terminal_deliverable(result, actions)
                    for part in _stream_chunks(body):
                        yield {"type": "token", "content": part}
                        await asyncio.sleep(0)
                    full_reply = ((lead_in + "\n\n") if lead_in else "") + body
                    for ev in await self._stream_finalize(user_message, full_reply, actions):
                        yield ev
                        await asyncio.sleep(0)
                    yield {"type": "done"}
                    return
        # Conversational messages: the router already decided no team work is needed
        # (action="chat" is defined as "Alex answers in text - no tools"). Skip Phase 1's
        # blocking tool-calling round-trip entirely and go straight to Phase 2 true
        # token-streaming, so the reply streams token-by-token immediately instead of
        # being generated in full, then chunked. auto_context already injects any relevant
        # memory, so a chat turn doesn't need the tool loop. (Greetings hit this too.)
        # A chat turn skips the tool loop ONLY when Alex can answer truthfully from what she
        # already has (the company snapshot + this conversation). The moment she'd need to
        # look something up, check a claim, read/write the company's own records, or persist
        # what the user just said, the loop stays on - skipping it doesn't make her faster,
        # it makes her make things up.
        # Safety net: when the router LLM itself failed we fall back to keyword routing,
        # which calls almost everything "chat". Trusting that would silently disable every
        # tool during an LLM outage, so a blind router keeps the loop on - except for
        # greetings, which are keyword-detected reliably and never need a tool.
        router_blind = (
            route_decision.source == "keyword" and route_decision.reason != "greeting"
        )
        needs_loop = (
            route_decision.wants_visual
            or route_decision.needs_capture
            or route_decision.needs_tools
            or router_blind
        )
        if not skip_phase1 and route_decision.action == "chat" and not needs_loop:
            skip_phase1 = True
        # chat + needs_capture: the user just STATED something durable - a goal, a metric,
        # a preference, a promise. Persisting it costs one fast DB tool call, but skipping
        # Phase 1 would drop it forever: Alex would acknowledge the goal warmly and save
        # nothing. A fact stated and not saved is a fact lost, so keep the loop on.
        if route_decision.action == "chat" and route_decision.needs_capture and not skip_phase1:
            messages.append({"role": "system", "content": (
                "[SYSTEM - CAPTURE IT NOW, THEN REPLY] The user just told you something that "
                "must outlive this conversation. Persist it THIS turn with the tool that fits "
                "what they actually said - a goal/target → create_objective (measurable "
                "key_results with target_value + unit); movement on an existing goal → "
                "update_key_result; a business metric/number → log_metric; how they work or want "
                "things done → remember_preference; something either of you is now on the hook "
                "for → track_commitment. These tools run RIGHT NOW, not later, so never say "
                "'I'll log that' or 'noted, I'll track it' - that is a hallucination unless you "
                "called the tool. Capture FIRST, then answer. Capturing is instant and blocks "
                "nothing: if you also need details before you can act on it, save what they gave "
                "you and ask your question in the same reply - never withhold the save until "
                "they answer. If the fact is already recorded and unchanged, don't duplicate it."
            )})
        # chat + wants_visual: the user asked to SEE their data (chart/table/KPIs), which
        # needs one tool call - so keep Phase 1 on (don't skip) and steer Alex to render
        # it inline rather than describe it. Real figures only; if none exist yet, she
        # says so instead of inventing them to fill a chart.
        visual_nudge: dict | None = None
        if route_decision.action == "chat" and route_decision.wants_visual and not skip_phase1:
            visual_nudge = {"role": "system", "content": (
                "[SYSTEM - RENDER THE VISUAL NOW] The user wants to SEE this, not read it. "
                "Render it THIS turn - do NOT describe it in text bullets, and NEVER say "
                "'I'll make/update/draw it for you' or 'I'll log these' (these tools run "
                "RIGHT NOW, not later - promising it for later is a hallucination):\n"
                "• The SHAPE of the org - how it's structured, which teams exist, who reports "
                "to whom, 'show my AI organization' → call show_org_chart (it reads the real "
                "structure - no data args). But an org chart only shows boxes and reporting "
                "lines: it says NOTHING about what anyone is actually doing. So if they're "
                "asking what people are WORKING ON - a status report, who's on what, current "
                "workload, where things stand - the chart does not answer that question, and "
                "showing it instead is answering a question they didn't ask. Read the real work "
                "(team_standup for per-person status, task_overview for what's pending, stuck "
                "or stale) and report what you find. If they want both the shape and the "
                "status, the status is the part they actually asked for.\n"
                "• Anything else whose answer has a SHAPE → call present_visually with the "
                "viz_type that fits it (share→pie, compare→bar, over time→line, headline "
                "metrics→kpi_cards, records or a side-by-side→table).\n"
                "  Two different rules, don't merge them. THIS COMPANY'S FIGURES must be real "
                "- from this conversation, company memory, or a tool result. If you don't have "
                "them, say so; never invent a number to fill a chart.\n"
                "  But a comparison you KNOW or just researched (HTTP/1.1 vs HTTP/2, SEO vs "
                "paid ads, three pricing models) is not data you have to source - it is an "
                "answer with a shape, and a table is the clearest form of it. Draw it. "
                "'I have no real figures' is not a reason to skip a table of facts.\n"
                "The ONE case to skip the visual: the answer is genuinely a single number or "
                "a qualitative point, clearer as one sentence.\n"
                "What you write AROUND the visual depends on what it is. When the visual IS the "
                "answer (a chart of their metrics, a breakdown, the org chart), one short caption "
                "- don't repeat the chart back as prose. But when they asked you to EXPLAIN or "
                "COMPARE something, the table is the summary, not the answer: still write the "
                "real explanation - structured, each dimension actually explained - and let the "
                "table sit alongside it as the at-a-glance version. A bare table with a one-line "
                "caption is a worse answer than the table plus the explanation they asked for."
            )}
            messages.append(visual_nudge)

        # ── Explain-with-a-table: write and draw at the same time ─────────────
        # An explanation like "http/1.1 vs http/2 vs http/3" made Alex produce the same
        # content TWICE, one after the other: first the whole table as tool-call JSON
        # (~7s), and only then the prose (~2s). The founder watched eleven seconds of
        # nothing, then everything landed at once - which is why it read as "no streaming"
        # even though the streaming worked.
        # The two halves don't depend on each other: the table is a summary of what she
        # already knows, and the prose only ever points at it. So do both at once - start
        # drawing, and stream the explanation while it draws. First token in ~4s instead
        # of ~12, same content.
        # Narrow on purpose. needs_tools=False is what makes it safe: nothing has to be
        # looked up first, so the prose can't be missing a fact the tool would have
        # fetched. Any turn that needs real data still goes through the normal loop.
        explain_and_draw = (
            route_decision.action == "chat"
            and route_decision.wants_visual
            and not route_decision.needs_tools
            and not route_decision.needs_capture
            and not skip_phase1
            and tools is not None
        )
        if explain_and_draw:
            _drop_speculation()  # replaced by the two calls below
            provider = _active_provider(use_gemini)
            viz_task = asyncio.create_task(_llm_call_with_fallback(
                use_gemini,
                model=GROQ_MODEL,
                messages=list(messages),
                temperature=GROQ_TEMPERATURE_TOOL,
                max_tokens=GROQ_MAX_TOKENS,
                tools=tools,
                tool_choice="auto",
                reasoning_effort="minimal",
            ))
            yield {"type": "status", "message": "Putting the visual together"}
            await asyncio.sleep(0)

            # The prose call must NOT see the "render the visual now / draw the table"
            # nudge - that one is for the call actually drawing it. Left in, the two
            # instructions contradict each other and the model obeys the louder, earlier
            # one: it types a second table in markdown, and the user gets it twice.
            prose_messages = [m for m in messages if m is not visual_nudge]
            prose_messages.append({"role": "system", "content": (
                "[SYSTEM - WRITE THE ANSWER NOW] Do NOT call any tool - just write; the "
                "visual side of this is already handled. Write it in ONE pass:\n"
                "• Lead with the side-by-side as a markdown table (| col | col |) - it "
                "renders as a real table, so it is the fastest way for them to see WHAT "
                "differs.\n"
                "• Then the part a table cannot give: one headed section per real point, "
                "each ACTUALLY explained - what it is, and why it matters in practice - not "
                "merely named. The table shows what differs; your sections say WHY it "
                "matters. Never just restate the table's rows as bullets."
            )})
            streamed = ""
            try:
                stream = await self._open_answer_stream(prose_messages, provider, None)
                async for chunk in stream:
                    if not chunk.choices:
                        continue
                    text = getattr(chunk.choices[0].delta, "content", None)
                    if text:
                        streamed += text
                        yield {"type": "token", "content": text}
                        await asyncio.sleep(0)
            except Exception as e:
                log.warning(f"CeoAgent explain-and-draw prose stream failed: {e}")
                streamed = ""

            if streamed.strip():
                # The prose is out. Now land the visual it just referred to - unless the
                # model already typed that same table inline.
                #
                # It keeps doing that, and after three rounds of telling it not to, the
                # honest read is that it isn't a mistake: a side-by-side IS a table, and
                # writing one is the natural way to answer. Fine - markdown tables render
                # properly now, and an inline one arrives WITH the text instead of several
                # seconds later. So don't fight it; just don't show the same table twice.
                # A CHART is different - markdown can't draw a pie or a line, so there is
                # nothing to collide with and the card always renders.
                wrote_table_inline = any(
                    ln.strip().startswith("|") for ln in streamed.split("\n")
                )
                try:
                    viz_resp, use_gemini, _lbl = await viz_task
                    viz_msg = viz_resp.choices[0].message
                    for tc in (viz_msg.tool_calls or []):
                        try:
                            fn_args = json.loads(tc.function.arguments or "{}")
                        except (json.JSONDecodeError, TypeError):
                            continue
                        if not isinstance(fn_args, dict):
                            continue
                        if (
                            wrote_table_inline
                            and tc.function.name == "present_visually"
                            and (fn_args.get("viz_type") or "").lower() == "table"
                        ):
                            log.info(
                                "CeoAgent explain-and-draw: table already written inline - "
                                "dropping the duplicate card",
                            )
                            continue
                        _result, action = await asyncio.to_thread(
                            self._execute_verified, tc.function.name, fn_args)
                        actions.append(action)
                        yield {"type": "action", "action": action}
                        await asyncio.sleep(0)
                except Exception as e:
                    log.warning(f"CeoAgent explain-and-draw visual failed: {e}")
                for ev in await self._stream_finalize(user_message, streamed, actions):
                    yield ev
                    await asyncio.sleep(0)
                yield {"type": "done"}
                return
            # Prose stream produced nothing - fall through to the normal loop, which
            # will do the whole turn properly rather than leave the user with a blank.
            if not viz_task.done():
                viz_task.cancel()
        # Routing is LLM-driven: the forced first tool call (_force_first_tool +
        # tool_choice="required") makes Alex choose delegate_to_specialist /
        # delegate_to_department itself. The stall-rescue fallback below covers the
        # case where Alex replies with text instead of calling a tool.
        tools = self._get_tools()
        total_tokens = 0
        # use_gemini was resolved right after routing above - don't reset it here.

        # Conversational lead-in for the Phase-1 delegate path (when the fast-delegate
        # branch above didn't handle it, e.g. department resolves inside the tool loop).
        # The fast-delegate branch streams its own lead-in and sets skip_phase1, so
        # this only fires when we're actually about to enter the tool loop to delegate.
        if not skip_phase1 and route_decision.action == "delegate" and not lead_in:
            try:
                lead_in = await asyncio.to_thread(
                    self._quick_lead_in, user_message, route_decision,
                )
            except Exception:
                lead_in = ""
            if lead_in:
                for part in _stream_chunks(lead_in):
                    yield {"type": "token", "content": part}
                    await asyncio.sleep(0)
                yield {"type": "token", "content": "\n\n"}

        if not skip_phase1:
            # The router has already decided what this turn IS, so say so instead of
            # showing "Thinking" for the several seconds it takes to pick the tool. The
            # wait is real; staring at a generic spinner through it is not necessary.
            if route_decision.wants_visual:
                waiting_on = "Putting the visual together"
            elif route_decision.needs_capture:
                waiting_on = "Saving that"
            elif route_decision.needs_tools:
                waiting_on = "Looking that up"
            else:
                waiting_on = "Thinking"
            yield {"type": "status", "message": waiting_on}
            await asyncio.sleep(0)

        # ── Phase 1: Tool-calling iterations ─────────────────────────────────
        live_streamed = ""  # non-empty ⇒ the answer already went out token-by-token
        for iteration in range(MAX_ITERATIONS - 1):
            if skip_phase1:
                break
            msg = None
            live_streamed = ""
            # The turn where Alex writes her answer used to be generated in full and only
            # THEN chunked out, so on any tool turn the user watched a spinner for the
            # entire time it took to write - 10s of silence, then a wall of text. Stream
            # it for real: same total time, but the answer starts arriving as soon as the
            # first token exists. Falls back to the normal call if the stream fails.
            if iteration > 0 and actions:
                provider = _active_provider(use_gemini)
                try:
                    stream = await self._open_answer_stream(messages, provider, tools)
                    parts: dict[int, _StreamedToolCall] = {}
                    async for chunk in stream:
                        if not chunk.choices:
                            continue
                        delta = chunk.choices[0].delta
                        text = getattr(delta, "content", None)
                        if text:
                            live_streamed += text
                            yield {"type": "token", "content": text}
                            await asyncio.sleep(0)
                        for tc in (getattr(delta, "tool_calls", None) or []):
                            slot = parts.setdefault(tc.index, _StreamedToolCall())
                            if tc.id:
                                slot.id = tc.id
                            fn = getattr(tc, "function", None)
                            if fn is not None:
                                if fn.name:
                                    slot.function.name += fn.name
                                if fn.arguments:
                                    slot.function.arguments += fn.arguments
                    ordered = [parts[i] for i in sorted(parts)]
                    # A tool call reassembled from deltas is only usable if its arguments
                    # actually finished arriving. If the stream was cut off mid-JSON (a 429
                    # at the wrong moment), the fragment looks like a tool call but its
                    # arguments are truncated - and echoing that back into `messages`
                    # poisons the conversation: the provider rejects the whole request with
                    # "invalid tool arguments" from then on. Half a tool call is not a tool
                    # call; drop the stream and take the reliable non-streaming path.
                    for tc in ordered:
                        try:
                            json.loads(tc.function.arguments or "{}")
                        except (json.JSONDecodeError, TypeError):
                            raise ValueError(
                                f"truncated tool-call arguments for {tc.function.name!r}")
                    msg = _StreamedMsg(live_streamed, ordered)
                    active_provider_label = provider
                    # It wants another tool after all - nothing was shown to the user
                    # (models emit tool calls OR prose, not both), so let the loop run it.
                    if ordered:
                        live_streamed = ""
                except Exception as e:
                    log.warning(f"CeoAgent answer stream failed, falling back: {e}")
                    msg = None
                    live_streamed = ""
            # The speculative call launched alongside the router IS this iteration - as
            # long as the router didn't steer us somewhere else and isn't forcing a tool
            # (it was made with tool_choice="auto"). Claim it; it has been running the
            # whole time the router was thinking, so it is usually already done.
            #
            # A nudge disqualifies it, whether or not it forces a tool. The nudge IS the
            # steering, and it reached `messages` after this call was launched - so the
            # guess answered a question nobody was asking any more. The forcing check alone
            # missed every ask-the-owner branch: told to ask which kind of hire and nothing
            # else, the turn instead served the unsteered guess, which reached for the one
            # script in the prompt that explains not handing work over - and announced that
            # a team the company has installed did not exist.
            if (
                msg is None
                and iteration == 0
                and spec_task is not None
                and not dept_nudge
                and not _force_first_tool
                and not force_tool_next
            ):
                try:
                    response, use_gemini, active_provider_label = await spec_task
                    msg = response.choices[0].message
                    if response.usage:
                        total_tokens += response.usage.total_tokens
                    # Speculate, then VERIFY. The speculative call was made before the
                    # router's steering reached `messages`, so it can miss a tool the
                    # router knew was needed - answering "http vs http/2" in prose instead
                    # of drawing the table. When they disagree, the router wins: throw the
                    # guess away and make the real call, which now carries the nudge. That
                    # turn costs what it always did; every other turn got faster. Speed is
                    # never worth a worse answer.
                    # Only the two CONCRETE intents force a redo. wants_visual ("they asked
                    # to see it") and needs_capture ("they just stated a fact worth keeping")
                    # name a tool that must run, and skipping it loses something real.
                    # needs_tools is advisory - it only ever meant "keep the tool loop on",
                    # and the loop IS on; if Alex can answer honestly from the snapshot she
                    # already has, that's not a miss, and re-calling would burn 4s to
                    # arrive at the same sentence.
                    expected_tool = (
                        route_decision.wants_visual or route_decision.needs_capture
                    )
                    if msg is not None and expected_tool and not msg.tool_calls:
                        log.info(
                            "CeoAgent stream: speculation skipped the tool the router "
                            "expected - redoing the call with steering",
                        )
                        msg = None
                    elif msg is not None:
                        log.info("CeoAgent stream: used speculative first call (router overlapped)")
                except asyncio.CancelledError:
                    msg = None
                except Exception as e:
                    log.warning(f"CeoAgent speculative call failed, re-calling: {e}")
                    msg = None
            else:
                _drop_speculation()

            if msg is None:
                try:
                    # Reached on the tool-picking iteration, or if the answer stream failed.
                    # The reply budget matters here too: GROQ_MAX_TOKENS (500) is a
                    # tool-decision budget, and whenever this call is the one writing the
                    # answer it silently truncated the reply to ~375 words.
                    answering = iteration > 0 and bool(actions)
                    kwargs: dict = {
                        "model": GROQ_MODEL,
                        "messages": messages,
                        "temperature": GROQ_TEMPERATURE_TOOL,
                        "max_tokens": (GROQ_MAX_TOKENS_REPLY if answering
                                       else _tool_turn_budget(_active_provider(use_gemini))),
                    }
                    if answering:
                        kwargs["grok_fast"] = True
                    else:
                        # Picking the tool is the single slowest thing in a turn - the
                        # reasoning phase alone runs 5-9s before the user sees anything, and
                        # it doesn't need that depth: the tools are distinct and the routing
                        # decision is already made. Measured: same tool choice, half the wait.
                        kwargs["reasoning_effort"] = "minimal"
                    if tools is not None:
                        kwargs["tools"] = tools
                        if force_tool_next:
                            kwargs["tool_choice"] = "auto" if LLM_PROVIDER == "deepseek" else "required"
                            force_tool_next = False
                        elif iteration == 0 and _force_first_tool:
                            kwargs["tool_choice"] = "auto" if LLM_PROVIDER == "deepseek" else "required"
                            if _routed_tool:
                                only = [t for t in tools
                                        if t.get("function", {}).get("name") == _routed_tool]
                                if only:
                                    kwargs["tools"] = only
                        else:
                            kwargs["tool_choice"] = "auto"

                    response, use_gemini, active_provider_label = await _llm_call_with_fallback(
                        use_gemini, **kwargs)

                    if response.usage:
                        u = response.usage
                        total_tokens += u.total_tokens
                        log.info(f"[tokens:{active_provider_label}] iter={iteration} prompt={u.prompt_tokens} completion={u.completion_tokens} total={u.total_tokens} session_total={total_tokens}")
                except Exception as e:
                    log.error(f"CeoAgent stream LLM error (iter {iteration}): {e}")
                    provider = _active_provider(use_gemini)
                    yield {"type": "error", "message": _llm_error_message(e, provider=provider)}
                    return

                msg = response.choices[0].message

            # Direct reply (no tools) - stream without a second API call
            if not msg.tool_calls:
                if msg.content:
                    # DeepSeek V4 sometimes prints DSML tool markup in text - salvage it.
                    salvaged = parse_embedded_tool_calls(msg.content)
                    if salvaged:
                        fn_name, fn_args = salvaged[0]
                        log.warning(f"CeoAgent DSML salvage -> {fn_name}({list(fn_args.keys())})")
                        clean_intro = strip_embedded_tool_markup(msg.content)
                        if clean_intro:
                            yield {"type": "status", "message": "Handing off to the team"}
                            await asyncio.sleep(0)
                        if fn_name in ("delegate_to_department", "delegate_to_specialist"):
                            dept = (fn_args.get("department") or "Team").strip()
                            task_preview = (fn_args.get("task") or "")[:160]
                            yield {
                                "type": "orchestration",
                                "event": "node_start",
                                "id": "alex-live",
                                "agent": "Alex",
                                "role": "Chief of Staff",
                                "task": task_preview,
                            }
                            if fn_name == "delegate_to_department":
                                yield {"type": "orchestration", "event": "activity",
                                       "message": f"Coordinating with {dept} team…"}
                        self._orch_queue = queue.Queue()
                        loop = asyncio.get_running_loop()
                        future = loop.run_in_executor(
                            None, lambda n=fn_name, a=fn_args: self._execute_verified(n, a),
                        )
                        try:
                            async for ev in self._stream_orch_until(future):
                                yield ev
                            result, action = await future
                        finally:
                            self._orch_queue = None
                        actions.append(action)
                        yield {"type": "action", "action": action}
                        if fn_name in ("delegate_to_department", "delegate_to_specialist") and action.get("type") != "integrations_needed":
                            for cs in result.get("connect_suggestions") or []:
                                p = cs.get("provider", "")
                                if p and not is_provider_connected(self._integrations, self.company_id, p):
                                    actions.append(cs)
                                    yield {"type": "action", "action": cs}
                            intake = result.get("hire_terms_intake")
                            if isinstance(intake, dict) and intake.get("type") == "hire_terms_intake":
                                actions.append(intake)
                                yield {"type": "action", "action": intake}
                            for ha in (result.get("hire_pipeline_actions") or []):
                                if not isinstance(ha, dict):
                                    continue
                                if ha.get("type") == "hire_terms_intake":
                                    continue
                                actions.append(ha)
                                yield {"type": "action", "action": ha}
                        salvage_msg: dict = {
                            "role": "assistant",
                            "content": clean_intro or "",
                            "tool_calls": [{
                                "id": "dsml-salvage-0",
                                "type": "function",
                                "function": {"name": fn_name, "arguments": json.dumps(fn_args)},
                            }],
                        }
                        # DeepSeek V4 requires this on tool-call turns; Cerebras REJECTS it.
                        if active_provider_label == "deepseek":
                            salvage_msg["reasoning_content"] = ""
                        messages.append(salvage_msg)
                        messages.append({
                            "role": "tool",
                            "tool_call_id": "dsml-salvage-0",
                            "content": json.dumps(result),
                        })
                        break

                    if iteration == 0 and _force_first_tool:
                        auto_propose = self._try_auto_propose_workflow(user_message, history)
                        if auto_propose:
                            dept_name, goal, inp = auto_propose
                            fn_args = {"department": dept_name, "goal": goal, "inputs": inp}
                            log.info(f"CeoAgent stream fallback auto-propose → {dept_name}")
                            yield {"type": "status", "message": "Building workflow plan"}
                            await asyncio.sleep(0)
                            result, action = await asyncio.to_thread(
                                self._execute_verified, "propose_workflow", fn_args,
                            )
                            actions.append(action)
                            yield {"type": "action", "action": action}
                            messages.append({"role": "assistant", "content": msg.content})
                            messages.append({
                                "role": "tool",
                                "tool_call_id": "auto-propose-fb",
                                "content": json.dumps(result),
                            })
                            skip_phase1 = True
                            break
                        auto_fb = self._try_auto_delegate(user_message, history)
                        if auto_fb:
                            dept, task, solo_role = auto_fb
                            if solo_role:
                                fn_name = "delegate_to_specialist"
                                fn_args = {"department": dept, "role": solo_role, "task": task}
                                handoff_msg = f"Handing off to {solo_role.replace('_', ' ')}"
                            else:
                                fn_name = "delegate_to_department"
                                fn_args = {"department": dept, "task": task}
                                handoff_msg = f"Handing off to {dept} team"
                            log.info(f"CeoAgent stream fallback auto-delegate → {fn_name} {dept}/{solo_role or 'team'}")
                            yield {"type": "status", "message": handoff_msg}
                            await asyncio.sleep(0)
                            yield {
                                "type": "orchestration",
                                "event": "node_start",
                                "id": "alex-live",
                                "agent": "Alex",
                                "role": "Chief of Staff",
                                "task": task[:160],
                            }
                            self._orch_queue = queue.Queue()
                            loop = asyncio.get_running_loop()
                            future = loop.run_in_executor(
                                None,
                                lambda: self._execute_verified(fn_name, fn_args),
                            )
                            try:
                                async for ev in self._stream_orch_until(future):
                                    yield ev
                                result, action = await future
                            finally:
                                self._orch_queue = None
                            actions.append(action)
                            yield {"type": "action", "action": action}
                            messages.append({"role": "assistant", "content": msg.content})
                            messages.append({
                                "role": "tool",
                                "tool_call_id": "auto-delegate-fb",
                                "content": json.dumps(result),
                            })
                            skip_phase1 = True
                            break
                        messages.append({"role": "assistant", "content": msg.content})
                        messages.append({
                            "role": "system",
                            "content": (
                                "[SYSTEM OVERRIDE] You MUST call propose_workflow or delegate NOW. "
                                "Do not reply with text. The user is waiting for work to start."
                            ),
                        })
                        continue
                    # Model narrated a tool without emitting the call → force ONE
                    # retry with tool_choice=required instead of streaming a hollow
                    # "I'll pull those insights…" that never delivers.
                    if (
                        not actions
                        and not did_force_tool_retry
                        and _looks_like_tool_announcement(msg.content)
                    ):
                        did_force_tool_retry = True
                        force_tool_next = True
                        log.warning("CeoAgent stream: tool announced but not called - forcing tool_choice=required retry")
                        messages.append({"role": "assistant", "content": msg.content})
                        messages.append({
                            "role": "system",
                            "content": (
                                "[SYSTEM] You described using a tool but did NOT actually call it, so "
                                "nothing ran and the user has nothing. Call the correct tool NOW as a "
                                "real function call - do not reply with text describing it."
                            ),
                        })
                        continue
                    display_text = strip_embedded_tool_markup(msg.content) or msg.content
                    if not display_text.strip():
                        # The greeting is only right when nothing ran. Reached after a
                        # delegation it answered five completed specialists with "How can I
                        # help you today?" - which reads as the request never having been
                        # heard, and sends the founder to ask again for work already done.
                        display_text = self._fallback_reply_from_actions(actions)
                        if not display_text.strip():
                            display_text = (
                                "Hey! How can I help you today?" if not actions else
                                "Something went wrong writing that up - the work ran but I "
                                "have nothing to show for it. Please try again."
                            )
                    # If it came off the live stream the user already watched it arrive -
                    # re-chunking it here would print the whole answer a second time.
                    if not live_streamed:
                        yield {"type": "status", "message": "Writing response"}
                        await asyncio.sleep(0)
                        for part in _stream_chunks(display_text):
                            yield {"type": "token", "content": part}
                            await asyncio.sleep(0)
                    for ev in await self._stream_finalize(user_message, display_text, actions):
                        yield ev
                        await asyncio.sleep(0)
                    yield {"type": "done"}
                    return
                break

            messages.append(_msg_to_dict(msg, provider=active_provider_label))

            for tc in msg.tool_calls:
                fn_name = tc.function.name
                try:
                    fn_args = json.loads(tc.function.arguments)
                except (json.JSONDecodeError, TypeError):
                    fn_args = {}
                # Model may emit "null"/non-object args (esp. for no-param tools)
                if not isinstance(fn_args, dict):
                    fn_args = {}

                _rd_action = getattr(route_decision, "action", None) if route_decision is not None else None
                _delegate_tools = {
                    "delegate_to_specialist", "delegate_to_department",
                    "coordinate_departments", "propose_workflow",
                }
                if (
                    iteration == 0
                    and _force_first_tool
                    and _rd_action in ("delegate", "propose_workflow", "coordinate", "provision_agent")
                    and fn_name not in _delegate_tools
                    and _routed_tool
                ):
                    log.info(
                        f"CeoAgent stream: router forced {_routed_tool} but model called "
                        f"{fn_name} — redirecting"
                    )
                    fn_name = _routed_tool
                    if fn_name == "delegate_to_specialist":
                        fn_args = {
                            "department": getattr(route_decision, "department", None) or "Marketing",
                            "role": getattr(route_decision, "role", None) or "content_writer",
                            "task": getattr(route_decision, "task", None) or user_message,
                        }
                    elif fn_name == "delegate_to_department":
                        fn_args = {
                            "department": getattr(route_decision, "department", None) or "Marketing",
                            "task": getattr(route_decision, "task", None) or user_message,
                        }
                    elif fn_name == "propose_workflow":
                        fn_args = {
                            "department": getattr(route_decision, "department", None) or "Marketing",
                            "goal": getattr(route_decision, "task", None) or user_message,
                            "inputs": {},
                        }
                    elif fn_name == "coordinate_departments":
                        depts = list(getattr(route_decision, "departments", None) or [])
                        one = getattr(route_decision, "department", None)
                        if one and one not in depts:
                            depts.append(one)
                        fn_args = {
                            "task": getattr(route_decision, "task", None) or user_message,
                            "departments": depts or ["Marketing"],
                        }
                if fn_name == "delegate_to_specialist":
                    _task = fn_args.get("task") or ""
                    _role = (fn_args.get("role") or "").strip().lower().replace("-", "_").replace(" ", "_")
                    if landing_page_request(_task) and _role in LANDING_PAGE_FORBIDDEN_ROLES:
                        fn_args = {
                            **fn_args,
                            "role": LANDING_PAGE_OWNER_ROLE,
                            "department": "Marketing",
                        }

                log.info(f"CeoAgent stream tool: {fn_name}({list(fn_args.keys())})")
                if fn_name not in ("delegate_to_department", "delegate_to_specialist"):
                    # Prefer the model's own reason over the generic label. "Reading the
                    # measurement-gaps table nothing followed up on" tells the user the
                    # agent is on the right track; "Fetching tasks" only tells them it is
                    # busy. Falls back to the label whenever the model left it out.
                    status_msg = _why_or_label(fn_name, fn_args)
                    yield {"type": "status", "message": status_msg}
                    await asyncio.sleep(0)

                if fn_name in ("delegate_to_department", "delegate_to_specialist"):
                    dept = (fn_args.get("department") or "Team").strip()
                    task_preview = (fn_args.get("task") or "")[:160]
                    yield {
                        "type": "orchestration",
                        "event": "node_start",
                        "id": "alex-live",
                        "agent": "Alex",
                        "role": "Chief of Staff",
                        "task": task_preview,
                    }
                    if fn_name == "delegate_to_department":
                        yield {"type": "orchestration", "event": "activity",
                               "message": f"Coordinating with {dept} team…"}

                self._orch_queue = queue.Queue()
                loop = asyncio.get_running_loop()
                future = loop.run_in_executor(
                    None, lambda n=fn_name, a=fn_args: self._execute_verified(n, a),
                )
                try:
                    async for ev in self._stream_orch_until(future):
                        yield ev
                    result, action = await future
                finally:
                    self._orch_queue = None

                actions.append(action)
                yield {"type": "action", "action": action}
                if fn_name in ("delegate_to_department", "delegate_to_specialist") and action.get("type") != "integrations_needed":
                    for cs in result.get("connect_suggestions") or []:
                        p = cs.get("provider", "")
                        if p and not is_provider_connected(self._integrations, self.company_id, p):
                            actions.append(cs)
                            yield {"type": "action", "action": cs}
                    intake = result.get("hire_terms_intake")
                    if isinstance(intake, dict) and intake.get("type") == "hire_terms_intake":
                        actions.append(intake)
                        yield {"type": "action", "action": intake}
                    for ha in (result.get("hire_pipeline_actions") or []):
                        if not isinstance(ha, dict):
                            continue
                        if ha.get("type") == "hire_terms_intake":
                            continue
                        actions.append(ha)
                        yield {"type": "action", "action": ha}

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result),
                })

            # coordinate_departments already ran EVERY needed team and synthesised
            # the result - it is terminal. Stop the tool loop so the model can't
            # re-delegate the same work (which doubled the run in practice).
            if any(a.get("type") == "cross_department_coordinated" for a in actions):
                break
            # Same for HR hire form / listing — more tool turns only invite inventing.
            if _is_hire_ui_terminal(actions):
                break

        # ── Phase 2: Final text response ──────────────────────────────────────
        # Inject a real-time ground-truth of what was ACTUALLY done this turn so
        # the model can't hallucinate extra tasks/drafts in its closing reply.
        grounding = self._grounding_facts(actions)
        if grounding:
            messages.append({"role": "system", "content": grounding})

        # If delegation happened, force the model to show the deliverable
        has_delegation = any(a.get("type") == "department_delegated" for a in actions)
        has_plan = any(a.get("type") == "workflow_plan" for a in actions)
        has_clarification = any(a.get("type") == "needs_clarification" for a in actions)

        # HR hire UI (form / listing / sourcing) — stream HR copy only; never Phase-2 rewrite.
        if _is_hire_ui_terminal(actions) and not has_clarification:
            body = _hire_terminal_deliverable(None, actions)
            _drop_speculation()
            reply = (f"{lead_in}\n\n{body}") if lead_in else body
            yield {"type": "status", "message": "Writing response"}
            await asyncio.sleep(0)
            for part in _stream_chunks(body):
                yield {"type": "token", "content": part}
                await asyncio.sleep(0)
            for ev in await self._stream_finalize(user_message, reply, actions):
                yield ev
                await asyncio.sleep(0)
            yield {"type": "done"}
            return

        # A department's own hand-back is ALREADY the deterministic, artifact-grounded
        # list (base.py _deterministic_report_handback / _render_report_list) when 2+
        # specialists published reports - real titles, real KPIs, zero LLM involvement.
        # Telling this Phase-2 LLM to "copy it VERBATIM" is still just an instruction,
        # and measured live: it doesn't reliably hold - the model sometimes rewrites the
        # whole thing as invented "raw HTML source" (```html <!DOCTYPE...) wrapped around
        # the real numbers, which is exactly the fabrication-shaped output this was built
        # to prevent, just one layer further out. So when the deliverable already IS that
        # deterministic text, skip asking an LLM to reproduce it and use it directly -
        # the same fix already applied at the specialist/director layer, one level up.
        det_deliverable = None
        if has_delegation and not has_clarification:
            for a in actions:
                if a.get("type") != "department_delegated":
                    continue
                d = (a.get("deliverable") or "").strip()
                if d.startswith("Your report is ready") or d.startswith("Your reports are ready"):
                    det_deliverable = d
                    break
        if det_deliverable is not None:
            _drop_speculation()
            reply = (f"{lead_in}\n\n{det_deliverable}") if lead_in else det_deliverable
            yield {"type": "status", "message": "Writing response"}
            await asyncio.sleep(0)
            for part in _stream_chunks(det_deliverable):
                yield {"type": "token", "content": part}
                await asyncio.sleep(0)
            for ev in await self._stream_finalize(user_message, reply, actions):
                yield ev
                await asyncio.sleep(0)
            yield {"type": "done"}
            return

        if has_clarification:
            clar = next(a for a in actions if a.get("type") == "needs_clarification")
            q = clar.get("question") or "What should we create?"
            messages.append({"role": "system", "content":
                f"CRITICAL: The request needs one detail before work can start. "
                f"Ask the user this question in a friendly tone: {q} "
                "Do NOT delegate, do NOT say anyone is working on it, "
                "do NOT ask if it's ready to publish."
            })
        if has_plan:
            messages.append({"role": "system", "content":
                "CRITICAL: A plan card was generated - nothing has started yet. "
                "In plain language, briefly say what the team will do. Tell them to review "
                "the card and tap 'Looks good - go ahead'. NEVER say 'workflow'."
            })
        if has_delegation and not has_clarification:
            awaiting = [
                a for a in actions
                if a.get("type") == "department_delegated"
                and a.get("outcome") == "awaiting_connection"
            ]
            if awaiting:
                a0 = awaiting[0]
                agent = a0.get("agent") or "the specialist"
                provs = ", ".join(
                    (p or "").replace("_", " ")
                    for p in (a0.get("connect_providers") or [])
                ) or "the required tool"
                messages.append({"role": "system", "content":
                    f"CRITICAL: {agent} could NOT finish - {provs} is not connected yet. "
                    "There is NO draft and NO presentation yet. "
                    "Do NOT say 'Here's the draft' or 'draft ready'. "
                    "Tell the user clearly: connect below, then we'll auto-resume and build the real deliverable "
                    "(e.g. Google Slides link saved to Documents). Keep it to 2-3 sentences."
                })
            else:
                messages.append({"role": "system", "content":
                    "CRITICAL: A department just completed work. The deliverable text is in the tool result above. "
                    "You MUST copy the deliverable content into your reply VERBATIM - show the actual post/content. "
                    "Do NOT summarize. Do NOT say 'they will draft' or 'working on it'. The work is DONE. "
                    "Show it with a brief intro like 'Here's the draft:' then the FULL content. "
                    "After showing it, ask if they want changes or if it's ready to publish."
                })

        # Multiple departments coordinated → present the combined synthesis in FULL
        # (without this the model just says one line and the plan is never shown).
        if any(a.get("type") == "cross_department_coordinated" for a in actions) and not has_clarification:
            messages.append({"role": "system", "content":
                "CRITICAL: Multiple departments just finished and their COMBINED plan is in the "
                "tool result above (the 'synthesis' field, plus each team's output). Present that "
                "FULL joint deliverable now - show the actual plan with each team's part and how "
                "they fit together. Do NOT collapse it to one line, do NOT say 'working on it'. "
                "Brief intro ('Here's the joint plan:') then the full content, then ask if they "
                "want any changes."
            })

        # Carry the streamed lead-in into the persisted reply so the saved message
        # matches what the user saw (lead-in + deliverable). phase2_reply tracks
        # ONLY the deliverable, so emptiness checks ignore the lead-in.
        # Whatever path got us here (a delegation, a clarifying question, plain chat), the
        # speculative call is no longer wanted. Idempotent - a no-op if it was consumed.
        _drop_speculation()

        # Last, so it sits next to the generation instead of thousands of tokens back,
        # behind every CRITICAL instruction appended above.
        _script = script_reminder(user_message)
        if _script:
            messages.append(_script)

        full_reply = (lead_in + "\n\n") if lead_in else ""
        phase2_reply = ""
        yield {"type": "status", "message": "Writing response"}
        await asyncio.sleep(0)
        try:
            provider = _active_provider(use_gemini)
            stream_kwargs = {
                "messages": messages,
                "temperature": GROQ_TEMPERATURE_CHAT,
                "max_tokens": GROQ_MAX_TOKENS_REPLY,
                "stream": True,
            }

            async def _open_stream(prov: str, *, stream: bool):
                kwargs = {**stream_kwargs, "stream": stream}
                if prov == "deepseek":
                    # Prepared here (not hoisted) so this is correct whether DeepSeek
                    # is the configured primary OR a Cerebras-fallback tier.
                    kwargs["messages"] = prepare_deepseek_messages(kwargs["messages"])
                    return await get_async_deepseek().chat.completions.create(
                        model=DEEPSEEK_MODEL, **kwargs,
                    )
                if prov == "cerebras":
                    return await get_async_cerebras().chat.completions.create(
                        model=CEREBRAS_MODEL, **kwargs,
                    )
                if prov == "grok":
                    # Final reply → fast non-reasoning grok (see GROK_CHAT_MODEL).
                    return await get_async_grok().chat.completions.create(
                        model=GROK_CHAT_MODEL, **kwargs,
                    )
                if prov == "qwen":
                    from app.core.qwen_client import get_async_qwen
                    from app.core.config import QWEN_MODEL
                    return await get_async_qwen().chat.completions.create(
                        model=QWEN_MODEL, **kwargs,
                    )
                if prov == "gemini":
                    return await get_async_gemini().chat.completions.create(
                        model=GEMINI_MODEL, **kwargs,
                    )
                return await get_async_groq().chat.completions.create(
                    model=GROQ_MODEL, **kwargs,
                )

            try:
                stream = await _open_stream(provider, stream=True)
            except Exception as primary_exc:
                secondary = _fallback_primary_provider() if provider == LLM_PROVIDER else None
                if _should_failover(primary_exc) and secondary:
                    log.warning(f"{provider} failed in Phase 2 - switching to {secondary}: {primary_exc}")
                    provider = secondary
                    stream = await _open_stream(secondary, stream=True)
                elif _should_failover(primary_exc) and GROQ_API_KEY and provider != "groq":
                    log.warning(f"{provider} failed in Phase 2 - switching to Groq: {primary_exc}")
                    use_gemini = False
                    provider = "groq"
                    stream = await _open_stream("groq", stream=True)
                elif _should_failover(primary_exc) and GEMINI_API_KEY and provider == "groq":
                    log.warning(f"Groq failed in Phase 2 - switching to Gemini: {primary_exc}")
                    use_gemini = True
                    provider = "gemini"
                    stream = await _open_stream("gemini", stream=True)
                else:
                    raise

            # Track the Phase-2 deliverable separately from the lead-in, so an
            # empty deliverable is still detected (full_reply is pre-seeded with
            # the lead-in) and the fallback below fires.
            async for chunk in stream:
                delta_content = chunk.choices[0].delta.content
                if delta_content:
                    phase2_reply += delta_content
                    full_reply += delta_content
                    yield {"type": "token", "content": delta_content}
                    await asyncio.sleep(0)

            if not phase2_reply.strip():
                try:
                    sync_resp = await _open_stream(provider, stream=False)
                    sync_text = (sync_resp.choices[0].message.content or "").strip()
                    if sync_text:
                        phase2_reply = sync_text
                        full_reply += sync_text
                        for part in _stream_chunks(sync_text):
                            yield {"type": "token", "content": part}
                            await asyncio.sleep(0)
                except Exception as retry_exc:
                    log.warning(f"CeoAgent Phase 2 non-stream retry failed: {retry_exc}")

        except Exception as e:
            log.error(f"CeoAgent stream final error: {e}")
            yield {"type": "error", "message": _llm_error_message(e, provider=_active_provider(use_gemini))}
            return

        # DeepSeek V4 sometimes emits ONLY tool-call (DSML) markup as the reply -
        # non-empty raw, but nothing real once stripped. Treat that as empty so
        # we stream a proper fallback instead of a blank bubble. Check the
        # DELIVERABLE (phase2), not the lead-in, so a present lead-in can't hide
        # a missing deliverable.
        if not strip_embedded_tool_markup(phase2_reply or "").strip():
            fallback = (
                self._fallback_reply_from_actions(actions)
                or "Done - see the details below."
            )
            full_reply = ((lead_in + "\n\n") if lead_in else "") + fallback
            for part in _stream_chunks(fallback):
                yield {"type": "token", "content": part}
                await asyncio.sleep(0)

        # Anomaly detection + memory save (emits caveat/action if needed)
        for ev in await self._stream_finalize(user_message, full_reply, actions):
            yield ev
            await asyncio.sleep(0)

        yield {"type": "done"}

    def _get_rejection_context(self, thread_id: str) -> str | None:
        if not thread_id:
            return None
        try:
            recent = self._approvals.get_recent_rejections(
                self.company_id, thread_id, limit=1
            )
            if not recent:
                return None
            rejection = recent[0]
            return (
                f"Previous action was rejected.\n"
                f"Rejected action: {rejection.get('title')}\n"
                f"Use this feedback to revise your approach."
            )
        except Exception as e:
            log.warning(f"Failed to fetch rejection context: {e}")
            return None
