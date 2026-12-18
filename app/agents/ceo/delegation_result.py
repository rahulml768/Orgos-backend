"""Reading a finished delegation - what came back, and what Alex should say about it.

Every function here takes the dict a department or specialist returned and answers ONE
question about it: did anything real get built, which files came out, which platforms still
need connecting, and what instruction Alex should be handed so she describes it honestly.

They belong together because they share a single hazard. A run that produced NOTHING looks,
from the outside, exactly like one that produced something: the specialist writes a
confident paragraph either way. Almost every rule in this file exists because that
similarity once cost something real - a case study invented around a client who does not
exist, a "draft ready" for a deliverable that was never written, WordPress offered to
publish a spreadsheet. Judging the outcome from the RESULT rather than from the prose is
what they all have in common, and it is why they are pure functions with no agent state.
"""

from __future__ import annotations

import re

from app.utils.provider_utils import normalize_provider
from app.core.logger import get_logger

log = get_logger(__name__)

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

    def from_posts(posts) -> None:
        # The picture belongs to the post. Live: Quinn attached 104b8c87 on the
        # caption, `_generated_assets` never landed on result.assets, and the
        # founder saw copy with no image on the card.
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            aid = str(p.get("asset_id") or "").strip()
            if aid:
                add_asset({
                    "asset_id": aid,
                    "platform": p.get("platform") or "image",
                    "url": f"/api/v1/assets/{aid}/file",
                })

    def walk_actions(actions: list | None) -> None:
        for a in actions or []:
            if not isinstance(a, dict):
                continue
            for asset in a.get("assets") or []:
                if isinstance(asset, dict):
                    add_asset(asset)
            from_posts(a.get("social_posts"))
            walk_actions(a.get("actions") if isinstance(a.get("actions"), list) else None)

    def walk_delegations(delegations: list | None) -> None:
        for d in delegations or []:
            for a in d.get("assets") or []:
                add_asset(a)
            from_posts(d.get("social_posts"))
            walk_delegations(d.get("delegations"))

    for a in agent_result.get("assets") or []:
        add_asset(a)
    from_posts(agent_result.get("social_posts"))
    walk_actions(agent_result.get("actions"))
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


def _harvest_community_reply(agent_result: dict) -> dict | None:
    """Gated comment draft, if Quinn actually ran community_reply."""
    from app.agents.marketing.reply_claims import harvest_community_reply
    return harvest_community_reply(agent_result)


def _harvest_social_posts(agent_result: dict) -> list | None:
    """Per-platform captions for the feed preview card."""
    from app.agents.marketing.social_preview import harvest_social_posts
    return harvest_social_posts(agent_result)


def _harvest_tell_founder(agent_result: dict) -> list[str]:
    """Lines the founder must read whatever else the reply leaves out, from anywhere in the run."""
    found: list[str] = []

    def walk(node) -> None:
        for a in (node.get("actions") or []):
            line = str(a.get("tell_founder") or "").strip() if isinstance(a, dict) else ""
            if line and line not in found:
                found.append(line)
        for d in (node.get("delegations") or []):
            if isinstance(d, dict):
                walk(d)

    if isinstance(agent_result, dict):
        walk(agent_result)
    return found


#: Said to Alex beside those lines, which are put under the reply by code.
TELL_FOUNDER_RULE = (
    "\n\nThe lines in `tell_founder` are added under your reply word for word. Do not repeat, "
    "reword or contradict them.")


def _harvest_articles(agent_result: dict) -> list[dict]:
    """Finished articles a writer produced in this run, in their exact words - from the
    writer's own action, wherever in the delegation tree it ran."""
    found: list[dict] = []
    seen: set[str] = set()

    def walk(actions, delegations) -> None:
        for a in actions or []:
            art = a.get("article") if isinstance(a, dict) else None
            md = str((art or {}).get("markdown") or "").strip() if isinstance(art, dict) else ""
            if md and md[:300] not in seen:
                seen.add(md[:300])
                found.append(art)
        for d in delegations or []:
            if isinstance(d, dict):
                walk(d.get("actions"), d.get("delegations"))

    if isinstance(agent_result, dict):
        walk(agent_result.get("actions"), agent_result.get("delegations"))
    return found


def _article_card_from_actions(actions: list) -> str | None:
    """The reply for a turn whose deliverable is an article: the article itself.

    Skips Phase-2. Told to show it verbatim, Alex's model retyped it with licence to
    "fix" it - an NCA Excavating article reached the founder as 850 words of "Action:"
    bullets, its FAQ, author bio and call to action gone. Only when the turn made
    nothing else that needs presenting (posts, a question)."""
    articles: list[dict] = []
    for a in actions or []:
        if not isinstance(a, dict) or a.get("type") != "department_delegated":
            continue
        if a.get("social_posts"):
            return None
        articles += [x for x in (a.get("articles") or []) if isinstance(x, dict)]
    if not articles:
        return None
    parts: list[str] = []
    for art in articles:
        who = art.get("writer") or "The content writer"
        count = art.get("word_count")
        parts.append(f"{who} wrote this one" + (f" ({count} words)." if count else "."))
        parts.append(str(art.get("markdown") or "").strip())
        notes = [str(n) for n in (art.get("notes") or []) if str(n).strip()]
        if art.get("quality_note"):
            notes.append(str(art["quality_note"]))
        if notes:
            parts.append("\n".join(f"_{n}_" for n in notes))
    parts.append("Tell me what to change, or I can get it ready to publish.")
    return "\n\n".join(parts)


def _harvest_community_inbox(agent_result: dict) -> dict | None:
    """Sprout-shaped sweep buckets, if Quinn actually ran community_sweep."""
    from app.agents.marketing.community_inbox import harvest_community_inbox
    return harvest_community_inbox(agent_result)


def _harvest_best_times(agent_result: dict) -> dict | None:
    """Honest posting times, if Quinn ran a calendar / cadence / queue."""
    from app.agents.marketing.best_times import harvest_best_times
    return harvest_best_times(agent_result)


def _harvest_evergreen(agent_result: dict) -> dict | None:
    """SocialBee category library, if Quinn ran evergreen_recycle."""
    from app.agents.marketing.evergreen import harvest_evergreen
    return harvest_evergreen(agent_result)


def _evergreen_card_from_actions(actions: list) -> str | None:
    """Skip Phase-2 — Alex filled an empty library with invented posts."""
    from app.agents.marketing.evergreen import evergreen_card_from_actions
    return evergreen_card_from_actions(actions)


def _best_times_card_from_actions(actions: list) -> str | None:
    """Skip Phase-2 rewrite on cadence — Alex invented Tuesday 10am around unknown."""
    from app.agents.marketing.best_times import best_times_card_from_actions
    return best_times_card_from_actions(actions)


def _community_inbox_card_from_actions(actions: list) -> str | None:
    """Skip Phase-2 rewrite — Alex turned an empty sweep into invented comments."""
    from app.agents.marketing.community_inbox import community_inbox_card_from_actions
    return community_inbox_card_from_actions(actions)


def _community_reply_card_from_actions(actions: list, *, plain: bool = False) -> str | None:
    """Skip Phase-2 rewrite — Alex invented Slack OAuth around a gated holding line."""
    from app.agents.marketing.reply_claims import community_reply_card_from_actions
    return community_reply_card_from_actions(actions, plain=plain)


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
    # The specialist took its own work back (it cited what it never read): a note, not a deliverable.
    if result.get("withdrawn"):
        return False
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
        for a in (node.get("actions") or []):
            a = a or {}
            # An error, or a guard that sent the call back. `deferred` is a tool saying
            # "I did not do this" in its own words - the account-first guard, the generic
            # approval bypass, the copy that would be truncated, the planner reached for
            # after an approval was already queued. None of those are errors, and until
            # now none of them were visible here, so a run where every tool declined to
            # act still read as a run that produced something.
            if a.get("type") == "error" or a.get("deferred"):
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

    inbox = _harvest_community_inbox(result)
    if inbox is not None:
        return (
            "The community inbox is the deliverable. Quote the three bucket counts "
            "(safe / escalate / ignore). Do not invent comments. Do not turn this "
            "into a spreadsheet. Safe drafts are NOT posted. Name any platform that "
            "is not connected."
        )

    evergreen = _harvest_evergreen(result)
    if evergreen is not None:
        return (
            "The evergreen library card is the deliverable. Quote the categories. "
            "Do not invent posts. Recycle / first post / too soon are as labelled. "
            "Nothing was published."
        )

    times = _harvest_best_times(result)
    if times is not None:
        return (
            "The posting-times card is on screen. Quote its basis (our posts, or "
            "unknown). Never invent a peak or 10am. Unmeasured plan slots are a "
            "plan, not a best time."
            + (" The card IS the deliverable — no spreadsheet."
               if times.get("card_only") else
               " Then name the calendar themes. Do not rewrite the hours.")
        )

    cr = _harvest_community_reply(result)
    if cr and (cr.get("reply") or "").strip():
        return (
            "A gated community reply is the deliverable. Quote it VERBATIM. "
            "Do NOT add, confirm, or invent an integration, price or feature the "
            "draft did not already state. If needs_human_check is true, say a human "
            "must confirm before it posts. Never 'fix' a holding line into a yes."
        )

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

    # NOTHING WAS BUILT AND NOTHING MOVED, SO NOTHING WAS "SET UP".
    #
    # Measured three times on one request: the founder asked to switch an existing campaign
    # on; Logan replied that it still needed a landing URL and a daily budget; and Alex
    # opened with "Logan ne sab set kar diya hai" - Logan has set it all up - and then
    # printed the list of things Logan said were missing, directly underneath. The opener
    # contradicted the body it was introducing.
    #
    # The cause is this function's own default, which frames every deliverable as something
    # the specialist PRODUCED. When the deliverable is a question, that framing turns a
    # request into a completion. Whether anything was produced is a fact about the run -
    # files, assets, or a write - not a judgement about the prose, so it is checked here
    # and the framing follows it.
    if not artifacts and not generated_assets and not result.get("changed_something"):
        who = specialist_name or "The specialist"
        return (
            f"{who} BUILT NOTHING AND CHANGED NOTHING in this run - no file, no asset, no "
            "edit to any account. Relay what they actually said, and let its shape decide "
            "yours: if it is a finding, report the finding; if it is a question, put the "
            "question to the user as a question. Do NOT open with a line saying they set it "
            "up, prepared it, got it ready, produced or completed anything - an opener that "
            "contradicts the message underneath it is worse than no opener. Do not add "
            "specifics of your own: no campaign structure, budget, bid, keyword, headline, "
            "file or metric that is not already in their words."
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

    # A BUILT DECK IS ALREADY ON SCREEN - its slides as previews, its PDF and PowerPoint as
    # file chips - so Alex hands it over rather than re-authoring it.
    #
    # Under the default "show the full deliverable, verbatim" the same finished deck was
    # handed over three ways in three runs: the slides retyped as a text outline that no
    # longer matched them, "deck ready ho jayega" - will be ready - above a deck that was
    # ready, and two bare /api/v1/... paths pasted as the whole reply. Whether a deck was
    # built is a fact about the run: slide images and a presentation file both exist.
    deck_slides = [a for a in generated_assets
                   if re.match(r"slide[_-]?\d", str(a.get("platform") or ""), re.I)]
    deck_files = [a for a in artifacts
                  if a.get("report_type") == "presentation" and not a.get("external")]
    if deck_slides and deck_files:
        who = specialist_name or "The presentation specialist"
        editable = any(str(a.get("format") or "").lower() == "pptx" for a in deck_files)
        return (
            f"DECK HANDOFF. {who} BUILT the deck - {len(deck_slides)} slides - and it is on "
            "screen below this reply: every slide as a preview, and the PDF"
            + (" and the editable PowerPoint file" if editable else "")
            + " as file chips. It is finished, so say it in the past tense; never that it "
            "will be made, sent or ready. Write a short hand-off in the user's own language: "
            "that the deck is ready and who built it, then what it covers, taken from the "
            "slide titles in the deliverable, in a sentence or a short list. If the "
            "deliverable says lines were left off the slides, say which and why - that is "
            "the one thing the founder may want to supply. Do NOT retype the slides or add "
            "slide content of your own, and do NOT paste file paths or links: the chips "
            "are the links. Close by offering changes to any slide."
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
        "\n\nWHEN A TURN MADE SEVERAL THINGS, THE ONE THEY CAN ACT ON GOES FIRST. A "
        "single turn often ends with something finished AND the documents behind it - a "
        "post and the calendar it came from, a draft and the keyword sheet, an ad and the "
        "media plan. Open with the finished thing, in full, and put the supporting "
        "documents after it as what they are: the thinking behind it. Measured: a turn "
        "produced a strategy sheet, a trend analysis, a hashtag matrix, a calendar and a "
        "written post with its picture, and the reply listed the four files and never "
        "showed the post - so the founder was handed four things to read and nothing to "
        "publish, when the one publishable thing was already done. A file list is what a "
        "summary reaches for when nobody said which came first. "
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
    # The team's run broke (see EmployeeAgent._result). Nothing was delivered, whatever
    # sentence came back, and nobody downstream should read it as work.
    if (result or {}).get("failed"):
        return "failed"
    return "delivered"


def _invalidate_profile(company_id: str) -> None:
    """Drop the cached search profile after Alex changes it (set_search_profile / website analysis)."""
    try:
        from app.services.memory.contextual_search import invalidate_profile
        invalidate_profile(company_id)
    except Exception:
        pass
