"""
Marketing Director - the head of the Marketing department's agent graph.

Owns the marketing function: sets strategy, runs market/competitor research,
defines campaign briefs, delegates execution to specialists, and synthesises
their work into a single plan. Built on the base EmployeeAgent with extra,
director-grade tools. Persona + field still come from the DB (no hardcoding);
this class only adds capabilities and judgement framing.
"""

import difflib
import json
import re

from app.agents.base import EmployeeAgent, tool, llm, _consolidate_by_role, GROQ_TEMPERATURE_CHAT
from app.services.workflow.approval_service import ApprovalService
from app.core.logger import get_logger
from app.services.departments.charters import MARKETING as MARKETING_CHARTER

log = get_logger(__name__)

from app.agents.brief_checks import (
    _LANDING_PAGE_MARKERS, _TEXT_ONLY_MARKERS, wholly_text_only,
    asked_to_publish, default_social_platforms, platform_post_implies_visual,
    requested_post_count, social_pack_request, visual_requested,
)

_URL_RE = re.compile(r"https?://[^\s,)\]}\"']+")

#: A request for the strategy itself, which marketing_strategy writes as one document.
_STRATEGY_ASK = re.compile(r"(?i)\b(?:marketing|go[- ]to[- ]market|gtm)\s+strateg(?:y|ies)\b")


#: Names a platform AND a post-shaped artefact. Deliberately not a bare platform name:
#: 'run instagram ads' or 'our linkedin strategy' are not posts, and sweeping those in
#: would move real work off the specialists who own it.
#: The short forms count. "IG story bana do product launch ke liye" is a named-platform
#: request and read as none, because this knew a TYPO of Instagram (instgram) but not the
#: abbreviation people actually type. `x` was already here, so a two-letter network token
#: is not a new kind of risk - and both only match on a word boundary.
_NETWORKS = r"instagram|instgram|ig|linkedin|facebook|fb|twitter|x|tiktok"
_SOCIAL_POST_RE = re.compile(
    rf"\b({_NETWORKS})\b.{{0,40}}\b(post|reel|story|caption)\b"
    rf"|\b(post|reel|story|caption)\b.{{0,40}}\b({_NETWORKS})\b",
    re.IGNORECASE | re.DOTALL,
)


def is_social_production(task: str) -> bool:
    """A new social artefact — named-platform post OR a pack with no network named."""
    return bool(_SOCIAL_POST_RE.search(task or "") or social_pack_request(task))


def social_production_platforms(task: str, profile: dict | None = None) -> list[str]:
    """Channels the founder named, or the ones the director must invent."""
    named = requested_social_platforms(task)
    if named:
        return named
    if social_pack_request(task):
        return default_social_platforms(profile)
    return []


def requested_social_platforms(task: str) -> list[str]:
    """Exact channels named by the founder, including standalone X.

    X is intentionally accepted only near social-post language. Treating every
    standalone "x" as Twitter would turn dimensions such as 1200 x 628 into a channel.
    """
    text = task or ""
    low = text.lower()
    found: list[tuple[int, str]] = []
    aliases = (
        (r"\binstagram\b|\binstgram\b|\binsta\b|\big\b", "Instagram"),
        (r"\blinkedin\b|\blinkdin\b", "LinkedIn"),
        (r"\btwitter\b", "Twitter"),
        (r"\bfacebook\b|\bfb\b", "Facebook"),
        (r"\btiktok\b", "TikTok"),
    )
    for pattern, label in aliases:
        for match in re.finditer(pattern, low):
            found.append((match.start(), label))
    if re.search(r"\b(post|tweet|thread|social|platform|channel)\b", low):
        for match in re.finditer(r"(?<![/\w])x(?![/\w])", low):
            found.append((match.start(), "Twitter"))
    found.sort()
    out: list[str] = []
    for _, label in found:
        if label not in out:
            out.append(label)
    return out


def repair_social_subtasks(
    task: str, sub_tasks: list[dict], profile: dict | None = None,
) -> list[dict]:
    """Carry every requested channel and the production tool across delegation.

    The decomposition model twice changed "Twitter or LinkedIn" into LinkedIn-only,
    and a generic Blake task bypassed write_social_posts, losing its cleanup/length
    gates. These are facts in the original task, so repair them deterministically.
    A pack with no network named still has channels — the director invents them.
    """
    if not is_social_production(task):
        return sub_tasks
    platforms = social_production_platforms(task, profile)
    if not platforms:
        return sub_tasks
    named = ", ".join(platforms)
    count = requested_post_count(task) if social_pack_request(task) else max(1, len(platforms))
    out: list[dict] = []
    for sub in sub_tasks:
        fixed = dict(sub)
        role = (fixed.get("role") or "").strip().lower()
        current = (fixed.get("task") or "").strip()
        if role == "content_writer":
            fixed["task"] = (
                f"{current}\n\nREQUIRED: call write_social_posts with platforms "
                f"{platforms!r}. Produce {count} complete draft(s) across {named}; "
                "do not answer with generic prose. No markdown emphasis or "
                "decorative launch emoji. Include no URL unless it appears in the "
                "founder's original request or the stored company website."
            )
        elif role in {"social_media_manager", "social_manager"}:
            publish = asked_to_publish(task)
            fixed["task"] = (
                f"{current}\n\nREQUIRED PLATFORMS: {named}. Call "
                "adapt_posts_for_platforms for every one; Twitter means X and must not "
                "be dropped when LinkedIn is also present. "
                + ("Publish or schedule only after approval."
                   if publish else
                   "DRAFTS ONLY — do not publish or schedule unless the founder asked.")
            )
        out.append(fixed)
    return out


_COUNT_WORDS = {"one": 1, "a": 1, "an": 1, "single": 1, "two": 2, "three": 3, "four": 4,
                "five": 5, "ek": 1, "do": 2, "teen": 3}
_IMAGED_POSTS_RE = re.compile(
    r"\b(\d+|one|a|an|single|two|three|four|five|ek|do|teen)\s+(?:of them\s+|post\s+|posts\s+)?"
    r"(?:with|having|carrying|ke sath|ke saath)\s+(?:an?\s+)?"
    r"(?:image|images|picture|pictures|photo|photos|graphic|graphics|visual|visuals|pic|pics)\b",
    re.I)


def requested_image_count(task: str, total: int) -> int:
    """How many posts in a pack the founder wants a picture on - all of them by default.

    "3 posts - 1 with image and 2 other are with no images" was briefed to the designer as
    "a distinct visual for each of the 3 posts". Read off the count the founder gave.
    """
    m = _IMAGED_POSTS_RE.search(task or "")
    if not m:
        return total
    raw = m.group(1).lower()
    k = int(raw) if raw.isdigit() else _COUNT_WORDS.get(raw, total)
    return max(0, min(k, total))


def apply_social_pack_brief(
    task: str, sub_tasks: list[dict], profile: dict | None = None,
) -> list[dict]:
    """A founder saying 'make 3 posts' is a complete brief. The team invents the rest.

    Channels, topics, and pictures are craft decisions. Adding paid ads / SEO / email
    is inventing a different project. This writes the first kind into the sub-tasks
    so Blake, Jordan and Quinn do not wait for a shot list nobody will type.
    """
    if not social_pack_request(task) or not sub_tasks:
        return sub_tasks
    n = requested_post_count(task)
    platforms = social_production_platforms(task, profile)
    named = ", ".join(platforms) or "LinkedIn, Twitter"
    text_only = wholly_text_only(task)
    writer_note = (
        f"INVENT the campaign. The founder named a pack, not a shot list. "
        f"Produce exactly {n} distinct posts for {named}. If they did not name "
        "topics, invent different angles from company facts on file (what we sell, "
        "how it is priced, how someone uses it). Do not write the same announcement "
        f"{n} times."
    )
    k = requested_image_count(task, n)
    if k < n:
        which = "post 1" if k == 1 else f"posts 1-{k}"
        designer_note = (
            f"INVENT a distinct visual for {which} ONLY - exactly {k} image"
            f"{'s' if k != 1 else ''}. The founder asked for the other {n - k} post"
            f"{'s' if n - k != 1 else ''} to go out with NO image: make nothing for them. "
            "Do not ask what the picture should show - that is your job."
        )
        image_note = (f"Attach the image to {which} only; the other {n - k} go out "
                      "text-only, as asked. ")
    else:
        designer_note = (
            f"INVENT a distinct visual for each of the {n} posts from Blake's copy and "
            "the brand. Call direct_creative per post. Do not ask what the picture "
            "should show — that is your job. Do not reuse one layout for all of them."
        )
        image_note = ""
    quinn_note = (
        f"Package all {n} posts for {named}. " + image_note
        + ("Publish or schedule only if the founder asked."
           if asked_to_publish(task) else
           "Drafts only — do not publish or schedule.")
    )
    out: list[dict] = []
    for sub in sub_tasks:
        fixed = dict(sub)
        role = (fixed.get("role") or "").strip().lower()
        current = (fixed.get("task") or "").rstrip()
        if role == "content_writer" and "INVENT the campaign" not in current:
            fixed["task"] = f"{current}\n\n{writer_note}"
        elif role == "creative_designer" and not text_only \
                and "INVENT a distinct visual" not in current:
            fixed["task"] = f"{current}\n\n{designer_note}"
        elif role in {"social_media_manager", "social_manager"} \
                and "Package all" not in current:
            fixed["task"] = f"{current}\n\n{quinn_note}"
        out.append(fixed)
    return out


def keep_posts_away_from_the_page_builder(task: str, sub_tasks: list[dict]) -> list[dict]:
    """A social post is not a page, however much it is about us.

    Reported from the running product: "Instagram ke liye ek post banao - Agentra kya
    karta hai uspe" produced a LANDING PAGE, written by the demand-gen specialist, with a
    landing-page spreadsheet attached. The founder asked for a post and got a web page.
    Nothing errored - the wrong specialist did their own job perfectly.
    """
    if not is_social_production(task):
        return sub_tasks
    # Mentions a page AT ALL - checked directly rather than through
    # `landing_page_request`, whose own guard reads "linkedin post" as proof that a page
    # was NOT wanted. That is right for its job (spotting a page request) and wrong here:
    # "build a landing page and we'll share it in a linkedin post" asks for both, and the
    # page half must stay with the person who builds pages.
    if any(m in (task or "").lower() for m in _LANDING_PAGE_MARKERS):
        return sub_tasks

    fixed = []
    for st in sub_tasks:
        if "demand_gen" in (st.get("role") or "").lower():
            log.info("decompose_task: moved a social post off the page builder - "
                     "a post is not a landing page")
            fixed.append({**st, "role": "content_writer"})
        else:
            fixed.append(st)
    return fixed


_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)


def handoff_assets(prior: dict | None = None, *, all_delegations: list | None = None) -> str:
    """Hand the next specialist the FILES the last one made, not a description of them.

    A dependent sub-task is given its predecessor's prose output and nothing else. That is
    enough when the input is words. It is not enough when the input is a picture: Jordan
    generates a real image and reports it in his ACTIONS as an asset id, while his prose
    only says one exists.

    Measured end to end: Jordan produced a 373KB PNG, and Quinn - who needs an asset id to
    put an image on an Instagram post - called schedule_social_post with the literal string
    "<image_asset_id_placeholder>". The image was made, stored, and never reached the post
    it was made for. Nothing errored until a UUID parse failed deep in the asset lookup.

    Jordan often runs in parallel with Blake, so Quinn's direct `depends_on` is usually
    content_writer - not creative_designer. Asset ids must therefore be collected from
    EVERY delegation so far, not only from the one step immediately before Quinn.

    So the id travels as a fact. A model asked to carry an identifier it was never given
    will invent one that looks right, which is the same failure as a post naming a .jpg
    nobody made - and the fix is the same: give it the real thing, or let it say it has
    none.
    """
    sources: list[dict] = []
    if all_delegations:
        sources = [d for d in all_delegations if isinstance(d, dict)]
    elif prior:
        sources = [prior]

    ids: list[str] = []
    from_roles: list[str] = []
    for src in sources:
        role = str(src.get("to") or "").strip()
        for a in (src.get("actions") or []):
            v = str(a.get("asset_id") or "").strip()
            if v and _UUID_RE.fullmatch(v) and v not in ids:
                ids.append(v)
                if role and role not in from_roles:
                    from_roles.append(role)
        for a in (src.get("assets") or []):
            v = str((a or {}).get("asset_id") or "").strip()
            if v and _UUID_RE.fullmatch(v) and v not in ids:
                ids.append(v)
                if role and role not in from_roles:
                    from_roles.append(role)
    if not ids:
        return ""
    who = ", ".join(from_roles) if from_roles else "the previous step"
    log.info(f"decompose_task: passing {len(ids)} real asset id(s) from {who} "
             f"to the next specialist")
    return ("\n\nASSETS ALREADY CREATED by " + who
            + " - use these EXACT ids, they are real and already stored:\n"
            + "\n".join(f"- {i}" for i in ids)
            + "\nNever write a placeholder id. When scheduling an Instagram post, pass one "
              "of these to schedule_social_post as asset_id. If you need an asset that is "
              "not listed here, say so plainly instead of inventing an id.")


def carry_picture_brief(task: str, sub_tasks: list[dict]) -> list[dict]:
    """Give the designer the founder's own words, not a summary of them.

    A sub-task is written by a summariser, and a summariser keeps what a PLAN needs - the
    platform, the size, the brand - while dropping the sentence that says what the picture
    IS. Measured: a founder described a launch crowd and a glass sculpture, both survived
    Alex's summary and reached this director, and the designer was briefed "Create image
    for LinkedIn post #1 using correct size, Agentra logo". It rendered type on a
    gradient, correctly - nothing it could see described a picture.

    The WHOLE request is carried, not an extracted fragment. Deciding which sentence is
    "the picture one" is the same summarising that lost it, and the designer's own
    creative director already knows how to read a request for what it says about the
    picture - and for what it does not.
    """
    brief = (task or "").strip()
    if not brief or not sub_tasks:
        return sub_tasks
    out: list[dict] = []
    carried = 0
    for st in sub_tasks:
        role = str((st or {}).get("role") or "").strip().lower()
        body = str((st or {}).get("task") or "")
        if role == "creative_designer" and brief not in body:
            st = dict(st)
            st["task"] = (
                body.rstrip()
                + "\n\nTHE FOUNDER'S OWN REQUEST, in full. Read it for what it says "
                  "about the PICTURE - and note that asking for an image says nothing "
                  "about what should be in it:\n" + brief)
            carried += 1
        out.append(st)
    if carried:
        log.info(f"decompose_task: carried the founder's request into {carried} "
                 f"designer sub-task(s)")
    return out


def add_missing_designer(task: str, sub_tasks: list[dict], team: list[dict]) -> list[dict]:
    """Give a requested visual someone to make it.

    The director's prompt already says a sub-task MUST go to creative_designer when the
    task mentions images. Measured, it does not always obey: "Instagram post about what
    Agentra does, including an image" came back as a single content_writer sub-task, and
    what reached the founder was copy plus a SUGGESTION to design an image - the product
    answering a request to make something by proposing to make it.

    On Instagram that is not cosmetic. There is no text-only post, so the copy could never
    have been published, and nothing in the reply said so. Even without the word "image",
    an Instagram post implies a visual (see platform_post_implies_visual).

    Deterministic because the plan is checkable against its own instruction: a visual was
    asked for, the department has someone who makes visuals, and nobody was assigned. The
    same shape as the presentation backstop beside it, pointing the other way - that one
    removes a maker nobody invited, this one adds the one that was.

    Adds nothing when the department has no designer: a sub-task for an empty seat is a
    gap pretending to be a plan.
    """
    text_only = wholly_text_only(task)
    needs_visual = (
        visual_requested(task)
        or platform_post_implies_visual(task)
        or (social_pack_request(task) and not text_only)
    )
    if not needs_visual:
        return sub_tasks
    if any("creative_designer" in (s.get("role") or "").lower() for s in sub_tasks):
        return sub_tasks
    if not any("creative_designer" in (m.get("role") or "").lower() for m in (team or [])):
        return sub_tasks

    log.info("decompose_task: added the missing creative_designer sub-task - visuals were "
             "required and nobody was assigned to make them")
    return sub_tasks + [{
        "role": "creative_designer",
        "task": f"Create the image for: {(task or '')[:300]}",
        "depends_on": None,
        "reason": "platform post / visual request needs a designer",
    }]


def add_missing_writer(task: str, sub_tasks: list[dict], team: list[dict]) -> list[dict]:
    """A platform post needs Blake's draft before Quinn adapts it.

    Measured live: 'create an Instagram post for Agentra' landed on Quinn alone. Her
    specialty refuses first-draft copy, so she returned 'I need Blake's draft' as the
    deliverable - asking for work instead of producing it. When the plan has Quinn (or
    only Quinn) for a named-platform post and no content_writer, insert Blake.
    """
    if not is_social_production(task):
        return sub_tasks
    if any("content_writer" in (s.get("role") or "").lower() for s in sub_tasks):
        return sub_tasks
    if not any("content_writer" in (m.get("role") or "").lower() for m in (team or [])):
        return sub_tasks
    # Only intervene when social/design is already in the plan (or the plan is empty
    # and we're about to add Quinn) — don't invent Blake for unrelated marketing work.
    roles = {(s.get("role") or "").lower() for s in sub_tasks}
    if sub_tasks and not any(
        r for r in roles
        if "social_media" in r or "creative_designer" in r or "social_manager" in r
    ):
        return sub_tasks

    log.info("decompose_task: added missing content_writer - platform posts need Blake's draft")
    return [{
        "role": "content_writer",
        "task": f"Draft the social post copy for: {(task or '')[:300]}",
        "depends_on": None,
        "reason": "Quinn adapts; she does not write the first draft",
    }] + list(sub_tasks)


def add_missing_social_manager(task: str, sub_tasks: list[dict], team: list[dict]) -> list[dict]:
    """A named-platform post is not done until Quinn shapes and queues it.

    The director's prompt says content_writer AND social_media_manager together for
    LinkedIn/Instagram posts, but measured it often plans only Blake. What reaches the
    founder is a draft caption with no platform adaptation, no schedule, and no path to
    publish - even when Jordan's image id is waiting to be attached.
    """
    if not is_social_production(task):
        return sub_tasks
    if any("social_media_manager" in (s.get("role") or "").lower() for s in sub_tasks):
        return sub_tasks
    if not any("social_media_manager" in (m.get("role") or "").lower() for m in (team or [])):
        return sub_tasks

    depends = None
    if any("content_writer" in (s.get("role") or "").lower() for s in sub_tasks):
        depends = "content_writer"

    log.info("decompose_task: added missing social_media_manager - a platform post needs Quinn")
    return sub_tasks + [{
        "role": "social_media_manager",
        "task": (
            f"Adapt Blake's draft for the platform and schedule the post (use schedule_social_post "
            f"with a real asset_id when an image was generated): {(task or '')[:280]}"
        ),
        "depends_on": depends,
        "reason": "platform posts need format adaptation, critique, and scheduling",
    }]


def wire_research_and_copy_depends(sub_tasks: list[dict]) -> list[dict]:
    """Research must finish before anyone who builds on it starts.

    Not only Blake — Quinn, Jordan, Sterling, Parker, Sage, etc. Measured: Taylor often
    plans research_analyst + several craft roles all with depends_on null, so they run
    in parallel and nobody sees Morgan's findings. Prefer a natural craft chain when
    present (Quinn after Blake), otherwise hang the consumer directly on research.
    """
    if not sub_tasks:
        return sub_tasks

    def norm(r):
        return (r or "").strip().lower().replace("-", "_").replace(" ", "_")

    # Roles that consume research evidence (everyone except Morgan / directors).
    _RESEARCH_CONSUMERS = frozenset({
        "content_writer", "social_media_manager", "creative_designer",
        "brand_strategist", "brand_voice_specialist", "campaign_manager",
        "demand_gen_specialist", "seo_specialist", "email_ops",
        "email_marketing_manager", "ads_manager", "paid_ads_specialist",
        "meta_ads_manager", "google_ads_manager", "marketing_analyst",
    })

    roles = {norm(s.get("role")) for s in sub_tasks}
    has_research = "research_analyst" in roles
    has_writer = "content_writer" in roles
    out = []
    for s in sub_tasks:
        role = norm(s.get("role"))
        dep = norm(s.get("depends_on"))
        patched = dict(s)
        if dep or role not in _RESEARCH_CONSUMERS:
            out.append(patched)
            continue
        # Prefer craft chain: adapt/publish after copy when both exist.
        if role == "social_media_manager" and has_writer:
            patched["depends_on"] = "content_writer"
            log.info("decompose_task: social_media_manager now depends_on content_writer")
        elif has_research:
            patched["depends_on"] = "research_analyst"
            log.info(f"decompose_task: {role} now depends_on research_analyst")
        out.append(patched)
    return out


class MarketingDirector(EmployeeAgent):

    ROLE = "marketing_director"

    # decompose_task shows the LLM each team member's system_prompt to pick an owner -
    # but that field is typically just "You are Sage, the Demand Generation Specialist.",
    # a role label with zero information about what the role actually DOES. Measured:
    # that gave the director nothing to go on for "landing page" beyond the words in the
    # task itself, so it split copy/layout/SEO across Blake/Jordan/Reese instead of
    # recognising Sage owns the whole asset end-to-end (offer, page, form, capture) - a
    # worse, fragmented result than the one tool built for exactly this. This catalog is
    # the same real-ownership summary already used on the marketing site - a maintained
    # fact about each role, not a guess from the task text - and wins over the generic
    # DB system_prompt sentence when a role has one.
    _ROLE_OWNERSHIP = {
        "demand_gen_specialist": "Owns conversion and demand generation: the FULL landing page end-to-end (offer, copy, layout, SEO elements, form), offer/CTA/form optimization, A/B test planning, visitor-to-lead funnel drop-offs, and attribution of captured leads to sources. Do not split a landing-page request across other specialists; this is the single owner for it.",
        "content_writer": "Writes everything that is words - long-form articles, blog posts and case studies, and conversion copy: ad copy, email sequences, headlines and calls to action. NOT landing pages (that's demand_gen_specialist) and not SEO strategy (that's seo_specialist).",
        "seo_specialist": "Owns organic search whole - technical and on-page audits, keyword research and the briefs articles are written from, content gaps, rankings, links and local. Not landing pages themselves, and not AI-search citations (geo_specialist).",
        "creative_designer": "Produces real image/graphic FILES - ad creatives, blog headers, social images, infographics, mockups, resizes, edits, templates, thumbnails, campaign stills. NOT slide decks (presentation_specialist). Not full landing pages (demand_gen_specialist).",
        "marketing_analyst": "Broad traffic/analytics reporting - GA4, Search Console and cross-campaign performance. Demand-gen asset optimization, landing-page funnel drop-offs, A/B plans, and captured-lead source attribution belong to demand_gen_specialist.",
        "social_media_manager": ("Owns organic social on LinkedIn and X end to end (Instagram, "
                                 "Facebook and TikTok are not run right now): adapts content to each platform, "
                                 "manages the posting queue and calendar, listens (mentions, "
                                 "comments, complaints) and decides hashtags, cadence, trends and "
                                 "influencers from the accounts and posting history."),
        "content_lead": "Leads the content team (writers, brand voice, designer, decks) and splits content work across them.",
        "longform_writer": "Owns articles, blog posts and series, case studies and publishing them.",
        "copywriter": "Owns copy written to make someone act: ads and email sequences.",
        "seo_lead": "Leads the SEO team (technical SEO, keyword and content SEO, Reese) and splits organic-search work across them.",
        "geo_specialist": "Owns whether AI answer engines (ChatGPT, Google AI Overviews, Perplexity) can find, trust and cite the company.",
        "technical_seo_specialist": "Owns whether the site can be crawled, read and trusted: audits, indexing, structure, structured data.",
        "keyword_seo_specialist": "Owns what people search for and what the site says about it: keywords, SERPs, content gaps, briefs for Blake.",
        "social_lead": "Leads the social team (LinkedIn, X, Instagram, Reddit, Quinn) and splits social work across them.",
        "linkedin_specialist": "Owns the company's organic LinkedIn: posts, replies, calendar.",
        "twitter_specialist": "Owns the company's organic X: posts, threads, replies.",
        "instagram_specialist": "Owns the company's organic Instagram: captions, carousels, calendar.",
        "reddit_specialist": "Owns Reddit: finds threads the company can honestly help in and drafts replies for the founder to post.",
        "brand_strategist": "Defines company positioning, category, and messaging pillars - the strategic foundation other writers build on.",
        "brand_voice_specialist": "Owns tone/voice consistency - the style guide, and reviewing copy against it.",
        "campaign_manager": "Plans and coordinates a full campaign's budget/channels - the orchestrator across ad channels, not a single asset.",
        "email_marketing_manager": "Runs email programs - segmentation, automated flows, deliverability - and keeps existing customers close: renewal, expansion and win-back emails.",
        "meta_ads_manager": "Paid social campaigns on Facebook/Instagram.",
        "google_ads_manager": "Paid search/display campaigns on Google Ads.",
        "research_analyst": "Competitor dossiers, market research, fact-checking claims before publish.",
        "account_manager": "Manages existing customer relationships - health scoring, QBRs, renewals/expansion.",
        "presentation_specialist": "Builds slide decks/presentations - only when a deck was explicitly asked for.",
    }

    # ── Role framing ──────────────────────────────────────────────────────────

    # ── Dynamic team brief ────────────────────────────────────────────────────

    def _build_team_brief(self) -> str:
        """Build team description from actual DB agents - never hardcoded."""
        try:
            dept_id = self.node.get("department_id") or ""
            agents = self._agents.get_by_department(dept_id) if dept_id else []
            lines = []
            for a in agents:
                role = (a.get("role") or "").lower()
                if not role or "director" in role:
                    continue
                name = a.get("name") or role.replace("_", " ").title()
                sp = (a.get("system_prompt") or "").strip()
                cap = sp.split(".")[0].split("\n")[0].strip()[:90] if sp else role.replace("_", " ")
                lines.append(f"  - {name} [{role}]: {cap}")
            return "\n".join(lines) if lines else "  - (no specialists installed yet)"
        except Exception as e:
            log.warning(f"_build_team_brief failed: {e}")
            return "  - (team unavailable)"

    def _role_brief(self) -> str:
        team = self._build_team_brief()
        return (
            "AS MARKETING DIRECTOR you think in funnels, audiences, channels and ROI.\n"
            "TWO jobs, both yours:\n"
            "  1) ORCHESTRATE craft work (copy, design, SEO, social, ads execution) - never "
            "write those yourself; decompose_task / delegate_to the specialist who owns it.\n"
            "  2) DO director work yourself with YOUR tools: marketing_strategy, marketing_plan, "
            "plan_campaign, allocate_budget, forecast_channel, marketing_report, team_standup, "
            "detect_risks, market_research / competitor_scan / audience_insight, and "
            "launch_ads_campaign (approval). Do not delegate a standup or a channel strategy "
            "to a specialist who does not own that cross-team view.\n\n"
            f"{MARKETING_CHARTER.text()}\n\n"
            f"YOUR TEAM (live from company config):\n{team}\n\n"
            "STEP 1 - HOW MANY DIFFERENT CRAFTS does this need? Count the SPECIALISTS whose\n"
            "  expertise the work genuinely draws on - not the number of output files. A\n"
            "  distinct artefact needs its maker (copy, images, a schedule, a keyword plan),\n"
            "  AND a SINGLE artefact can still need two crafts: 'a LinkedIn post with images'\n"
            "  is copy + visuals; a combined report or page that draws on two different areas\n"
            "  of expertise needs BOTH specialists even though it is 'one report'. 'Write a\n"
            "  blog' is one craft.\n\n"
            "  MORE THAN ONE CRAFT → you MUST call decompose_task FIRST, so each specialist\n"
            "  owns the part they are actually expert in - never make one specialist cover\n"
            "  ground outside their expertise (that is how work comes back thin, or invented).\n"
            "  Do not delegate before decompose_task returns; then issue ALL delegations from\n"
            "  its plan together in ONE step, and SYNTHESISE their parts into ONE combined\n"
            "  deliverable for the founder. Judge from THIS task's own needs - never from a\n"
            "  list of example project types, which only makes you pattern-match a wrong one on.\n\n"
            "  EXACTLY ONE craft → skip decompose_task and use the FAST PATH below.\n\n"
            "FAST PATH - single-deliverable requests only. Route by OWNERSHIP of the\n"
            "  finished artefact (what each role in YOUR TEAM actually owns), not by a\n"
            "  surface word in the ask - and never invent a different artefact as a\n"
            "  stand-in (a carousel mock or slide deck is not a landing page).\n"
            "  Illustrative ownership (confirm against YOUR TEAM):\n"
            "  landing page / homepage / lead-capture page → demand_gen_specialist\n"
            "  blog/article/long-form copy → content_writer\n"
            "  images/graphics/visuals/carousel (when visuals were asked for) → creative_designer\n"
            "  email/newsletter/drip → email_ops or email_marketing_manager\n"
            "  SEO/keywords/meta → seo_specialist\n"
            "  a post for a NAMED platform (LinkedIn/Instagram/X/Facebook/TikTok) →\n"
            "    content_writer AND social_media_manager together. Blake drafts the copy;\n"
            "    Quinn adapts it to that platform (hook, length, hashtags, format) and\n"
            "    queues it. A platform post is NOT done until Quinn has shaped it.\n"
            "  scheduling/publishing/posting calendar → social_media_manager\n"
            "  anything else about OUR SOCIAL PRESENCE → social_media_manager, alone:\n"
            "    hashtags, posting cadence, social trends worth riding, influencers to\n"
            "    approach, who mentioned us, comments and complaints waiting on our posts,\n"
            "    how our organic social is performing. Quinn reads the accounts and the\n"
            "    posting history; nobody else on this team can see either, so sending these\n"
            "    to a writer or the brand voice specialist returns confident generic advice\n"
            "    that ignores what we actually posted. Asking for it as a 'hashtag strategy'\n"
            "    or an 'influencer strategy' does not make it brand strategy - it is social\n"
            "    work with a strategic-sounding name, and it stays with Quinn.\n\n"
            "STRATEGY PATH (campaigns, ads, budget):\n"
            "  1) market_research / competitor_scan first\n"
            "  2) Decide channel mix\n"
            "  3) Delegate to specialists\n"
            "  4) Synthesise into one plan\n\n"
            "RULES:\n"
            "  - If the user asks for images/graphics/visuals in ANY form, creative_designer\n"
            "    MUST be one of your delegations. Never let a copy specialist stand in for it.\n"
            "  - Delegate to each specialist AT MOST ONCE per request. If their output looks\n"
            "    incomplete, that is a synthesis problem for you to solve - not a reason to\n"
            "    re-delegate to the same person.\n"
            "  - Paid ads NEVER launch directly → use launch_ads_campaign (creates approval).\n"
            "  - Never write the final content yourself - that is the specialist's job.\n\n"
            "WHEN YOU HAND BACK - what a director owes that a specialist cannot give:\n"
            "  Your specialists already delivered their artefacts, and those are shown to the\n"
            "  founder in full alongside your reply. Repeating their copy back is not a summary,\n"
            "  it is duplication - the founder then reads the same post twice and cannot tell\n"
            "  what you actually decided.\n"
            "  Your hand-back must be CLEAN and SCANNABLE - the founder should see at a glance\n"
            "  exactly which reports they got. Use this structure, nothing more:\n"
            "    - One opening line: what you're handing back (e.g. 'Here are your 3 reports.').\n"
            "    - A short LIST, one clear entry per report, each on its own line: the report\n"
            "      name, one phrase on what it covers, and that it's attached. Keep the reports\n"
            "      as DISTINCT items - e.g. 'Google Analytics report (our site, last 30 days)',\n"
            "      'Search Console report (our site)', 'SEO audit (example.com)'. Never blend two\n"
            "      reports into one running paragraph the founder has to untangle.\n"
            "    - 2-3 key takeaways across the reports - the things you'd want them to notice.\n"
            "    - Anything genuinely missing or weak (e.g. a source not connected), in one line.\n"
            "    - The single decision you need, or 'ready to go' if none. Then stop.\n"
            "  Keep it SHORT and point to the deliverables - do NOT reproduce or re-narrate their\n"
            "  contents. When specialists have produced full reports (an analytics report, an SEO\n"
            "  audit), your hand-back is a few lines: name each report and who made it, 2-3 key\n"
            "  takeaways across them, and the one decision you need - then stop. Do NOT re-write\n"
            "  the reports into one giant combined document; that is where things get mislabelled.\n"
            "  In particular, do NOT write your OWN Google Analytics / Search Console / analytics\n"
            "  section - the analyst's report is the single source of those numbers; reference it,\n"
            "  never restate or contradict it. If you catch yourself writing 'GA/GSC for <a site>\n"
            "  is not connected' while the analyst's report already shows real numbers for our own\n"
            "  site, STOP - you are contradicting your own specialist and mislabelling their work.\n"
            "  Never invent a number, a date or a result to fill a section -\n"
            "  an honest 'not measured yet' is the correct content for a gap. NEVER dress an\n"
            "  invented figure as an 'estimate', a 'public-estimate snapshot' or a 'derived-from-\n"
            "  public-tools' number - a figure you did not measure is a fabrication whatever you\n"
            "  label it. If a specialist's real report already exists, THAT is the answer; do not\n"
            "  replace it with guesses.\n"
            "  KEEP EACH REPORT ON ITS OWN SUBJECT. Present each specialist's deliverable about\n"
            "  the exact thing THEY actually reported on - READ their report and describe THAT,\n"
            "  do not re-point it at a different site. The analyst's report names the property it\n"
            "  pulled (e.g. our own connected site with real numbers); use that, and never relabel\n"
            "  it as, or claim it is 'not connected' for, some other URL. The SEO audit's subject\n"
            "  is whatever site the audit ran on. Two reports, two subjects - describe each as it\n"
            "  actually is, never swap them.\n"
            "  A REPORTING WINDOW BELONGS ONLY TO THE PERIODIC REPORTS. 'Last 30 days' (or 90 days,\n"
            "  12 months, a custom range) describes the analytics / Search Console / ads numbers,\n"
            "  which are measured over time. An SEO audit is a point-in-time snapshot of the site\n"
            "  as it is right now - so never say the audit 'covers the last 30 days' or lump it\n"
            "  under the window. Apply the window to the reports; describe the audit as current.\n"
            "  ANSWER ONLY WHAT WAS ASKED - nothing more, nothing invented. Deliver the reports the\n"
            "  founder actually requested and no others; never manufacture an extra report or\n"
            "  section they did not ask for, and never fabricate or 'estimate' figures for\n"
            "  something we cannot measure just to fill a slot. If something genuinely can't be\n"
            "  produced from real data, one honest line saying so IS the complete answer for it -\n"
            "  not a guessed one.\n"
            "  Do not re-export your team's files under your own name. The specialist who made\n"
            "  the artefact owns it; a second copy from you just makes the founder choose."
        )

    def run(self, task: str, context: str = "") -> dict:
        """A marketing strategy is written whole, by marketing_strategy - not left to a model
        deciding how to split it. Measured on the same request: one run split it between
        Sterling and Parker, the next handed it to Sterling alone, and neither produced the
        channel ranking or the roadmap."""
        if not _STRATEGY_ASK.search(task or ""):
            return super().run(task, context)
        self._task = task
        self._tools_used = ["marketing_strategy"]
        if self._orch_emit:
            self._emit_orch(event="activity",
                            message=f"{self.node.get('name') or 'The director'} is writing the "
                                    "marketing strategy from what the team has learned…")
        result, action = self._marketing_strategy({"goal": task})
        output = result.get("strategy") or result.get("error") or ""
        return self._result(output, [action], [])

    # ── Capability scoping ────────────────────────────────────────────────────

    def _scope_always(self) -> tuple:
        # Spine: hand work out AND do the director's own job. Measured feel from the
        # product: founders only ever saw delegate_to / decompose_task because RESEARCH /
        # PLANNING / LAUNCH / OVERSIGHT sat behind open_toolkit and craft asks never
        # opened those families. Strategy, standup, pulse report, and launch are the
        # director's craft - keep them on every turn so orchestration is not the only
        # thing that looks "productive".
        return (
            "delegate_to", "decompose_task",
            "market_research", "competitor_scan", "audience_insight",
            "marketing_strategy", "marketing_plan", "plan_campaign",
            "allocate_budget", "forecast_channel",
            "launch_ads_campaign",
            "marketing_report", "team_standup", "detect_risks",
        )

    def _capability_families(self) -> dict:
        """The director's own analysis tools grouped by the JOB they do, so a given turn
        carries only the ones the task needs and the rest stay one open_toolkit call away.
        Delegation is never scoped (see _scope_always) - this only trims the 13 director-
        grade tools it reaches for when it does the thinking itself. Tools that genuinely
        serve two jobs are listed in both families, so scoping never hides the right one."""
        return {
            "RESEARCH": (
                "understanding the market, the audience or competitors before any "
                "decision - what people want, who else is in the space, where attention is",
                ("market_research", "competitor_scan", "audience_insight"),
            ),
            "PLANNING": (
                "setting direction and turning it into something to execute - the channel "
                "strategy, the phased plan, a campaign brief, and how the budget is split",
                # forecast_channel informs a budget call, so it sits here as well as OVERSIGHT;
                # plan_campaign is the brief that precedes a launch, so it is also in LAUNCH.
                ("marketing_strategy", "marketing_plan", "plan_campaign",
                 "allocate_budget", "forecast_channel"),
            ),
            "LAUNCH": (
                "putting real spend or a campaign live - the step that commits money and "
                "therefore goes through approval, and the brief that sets it up",
                ("launch_ads_campaign", "plan_campaign"),
            ),
            "OVERSIGHT": (
                "reviewing what is actually happening - the founder-facing report, the "
                "team's live status, the risks in the signals, and what a change would do",
                ("marketing_report", "team_standup", "detect_risks", "forecast_channel"),
            ),
        }

    # ── Extra director tools ──────────────────────────────────────────────────

    def _extra_tools(self) -> list:
        return [
            tool("market_research",
                 "Research a market/topic from multiple angles at once. Pass 2-5 specific questions; "
                 "returns synthesised live findings. Use before making channel/budget decisions.",
                 {"topic": {"type": "string"},
                  "questions": {"type": "array", "items": {"type": "string"}}},
                 ["topic", "questions"]),
            tool("competitor_scan",
                 "Scan named competitors for their positioning, channels and recent marketing moves.",
                 {"competitors": {"type": "array", "items": {"type": "string"}}},
                 ["competitors"]),
            tool("audience_insight",
                 "Research a target audience: who they are, where they spend attention, what messaging resonates.",
                 {"audience": {"type": "string"}},
                 ["audience"]),
            tool("plan_campaign",
                 "Produce a structured campaign brief (no spend). Use to design a campaign before launching.",
                 {"objective": {"type": "string"}, "audience": {"type": "string"},
                  "channels": {"type": "array", "items": {"type": "string"}},
                  "budget": {"type": "string", "description": "Budget amount in USD, e.g. '500' or '$500'"}},
                 ["objective"]),
            tool("launch_ads_campaign",
                 "Launch a PAID ads campaign. This SPENDS MONEY, so it does NOT run directly - it "
                 "creates a high-risk approval request for the human to approve first. platform: "
                 "meta_ads | google_ads | linkedin_ads | tiktok_ads. For google_ads pass "
                 "landing_url (required for create) plus optional keywords/headlines/descriptions.",
                 {"platform": {"type": "string"}, "objective": {"type": "string"},
                  "audience": {"type": "string"}, "budget": {"type": "string", "description": "Budget amount as text"},
                  "targeting": {"type": "string"}, "creative_angle": {"type": "string"},
                  "landing_url": {"type": "string", "description": "Landing page URL (required for Google Ads create)"},
                  "keywords": {"type": "array", "items": {"type": "string"}},
                  "headlines": {"type": "array", "items": {"type": "string"}},
                  "descriptions": {"type": "array", "items": {"type": "string"}}},
                 ["platform", "objective", "budget"]),
            tool("decompose_task",
                 "Break a task that genuinely needs several kinds of work in sequence into "
                 "concrete sub-tasks and map each to the best available team member. "
                 "Call this BEFORE delegating when the task is multi-step or doesn't obviously "
                 "belong to a single specialist.",
                 {"task": {"type": "string",
                           "description": "The full task description to decompose"}},
                 ["task"]),
            tool("marketing_report",
                 "A BROAD weekly/monthly marketing PULSE for the founder: leads (count, by source, "
                 "trend), active campaigns and status, a glance at traffic, ending in prioritised "
                 "recommendations. This is the director's cross-channel summary - it is NOT the "
                 "founder's dedicated Google Analytics or Search Console report. When the founder "
                 "asks specifically for a GA / GA4 / Search Console / analytics / traffic report, "
                 "that is the marketing analyst's own styled deliverable (analytics_report / "
                 "search_console_report): decompose_task and delegate it to marketing_analyst - "
                 "never satisfy it here, and never produce a specialist's report yourself. Says "
                 "plainly what needs a connection rather than inventing a figure.",
                 {"period_days": {"type": "integer", "description": "Look-back window, default 30"}},
                 []),
            tool("team_standup",
                 "Run a standup of the marketing team: each specialist's real status from their "
                 "tasks, workflows and recent output - who's on track, behind, or blocked. Reads "
                 "live data, not a guess. Use for a weekly team coordination summary.",
                 {}),
            tool("marketing_strategy",
                 "Write the company's marketing strategy as ONE document and file: ideal customer, "
                 "positioning, messaging framework, ranked channels with owners, a week-by-week "
                 "30-day roadmap, what to measure and the founder's open decisions - from what "
                 "onboarding learned and the team that is installed. A request for a marketing "
                 "strategy, a go-to-market plan or any of those parts together is this one call, "
                 "never decompose_task: the parts are written from each other.",
                 {"goal": {"type": "string"}, "timeframe": {"type": "string"},
                  "budget": {"type": "string", "description": "Total budget as text, optional"}},
                 ["goal"]),
            tool("marketing_plan",
                 "Turn a strategy into a phased, month-by-month execution plan: what launches when, "
                 "on which channel, owned by which specialist. Sequenced against the team you "
                 "actually have. A proposal for the founder to confirm before work starts.",
                 {"goal": {"type": "string"}, "months": {"type": "integer", "description": "How many months, default 3"},
                  "channels": {"type": "array", "items": {"type": "string"}}},
                 ["goal"]),
            tool("allocate_budget",
                 "Split a marketing budget across channels. When campaign performance data exists "
                 "it shifts toward what actually returns (real ROAS/CPL); without it, the split is "
                 "a starting PROPOSAL from channel norms, clearly flagged as needing the founder's "
                 "confirmation. Never presents an assumed number as measured.",
                 {"total_budget": {"type": "string"},
                  "channels": {"type": "array", "items": {"type": "string"}},
                  "goal": {"type": "string"}},
                 ["total_budget"]),
            tool("forecast_channel",
                 "Project the likely outcome of a channel/budget change (e.g. 'SEO budget +20%'). "
                 "Uses real performance history when we have it; otherwise gives a clearly-labelled "
                 "projection with its assumptions stated, never a fabricated ROI. Use to weigh a "
                 "budget decision before making it.",
                 {"change": {"type": "string", "description": "The change to model, e.g. 'increase SEO budget 20%'"},
                  "metric": {"type": "string", "description": "What to project, e.g. traffic, leads"}},
                 ["change"]),
            tool("detect_risks",
                 "Scan for marketing risks from real signals: a falling lead trend, a campaign the "
                 "guardian flagged, a tracked competitor that moved, an off-pace goal. Each risk is "
                 "tied to the signal it came from and paired with a concrete action. Surfaces only "
                 "real ones - a quiet result is a valid answer.",
                 {}),
        ]

    def _execute_extra(self, name: str, args: dict):
        if name == "market_research":
            return self._market_research(args)
        if name == "competitor_scan":
            return self._competitor_scan(args)
        if name == "audience_insight":
            return self._audience_insight(args)
        if name == "plan_campaign":
            return self._plan_campaign(args)
        if name == "launch_ads_campaign":
            return self._launch_ads_campaign(args)
        if name == "decompose_task":
            return self._decompose_task(args)
        if name == "marketing_report":
            return self._marketing_report(args)
        if name == "team_standup":
            return self._team_standup(args)
        if name == "marketing_strategy":
            return self._marketing_strategy(args)
        if name == "marketing_plan":
            return self._marketing_plan(args)
        if name == "allocate_budget":
            return self._allocate_budget(args)
        if name == "forecast_channel":
            return self._forecast_channel(args)
        if name == "detect_risks":
            return self._detect_risks(args)
        return None

    # ── Tool implementations (real research, then synthesise) ─────────────────

    def _market_research(self, args: dict):
        topic = (args.get("topic") or "").strip()
        questions = args.get("questions") or []
        if not topic and not questions:
            return {"error": "topic or questions required"}, {"type": "error", "tool": "market_research"}
        queries = [topic + " " + q for q in questions] if topic else list(questions)
        findings = self.web_research(queries or [topic])
        synthesis = self._synthesise(
            f"Market research on '{topic}'. Summarise the key findings into tight, decision-ready "
            f"bullets (numbers where available, with their source angle):\n\n{findings}")
        return ({"topic": topic, "findings": synthesis},
                {"type": "market_researched", "topic": topic, "agent": self.ROLE})

    def _competitor_scan(self, args: dict):
        comps = args.get("competitors") or []
        if not comps:
            return {"error": "competitors required"}, {"type": "error", "tool": "competitor_scan"}
        queries = [f"{c} marketing strategy channels positioning 2026" for c in comps[:5]]
        findings = self.web_research(queries)
        synthesis = self._synthesise(
            "Competitor scan. For each competitor give: positioning, main channels, and one move "
            f"we can learn from or counter:\n\n{findings}")
        return ({"competitors": comps, "analysis": synthesis},
                {"type": "competitor_scanned", "competitors": comps, "agent": self.ROLE})

    def _audience_insight(self, args: dict):
        audience = (args.get("audience") or "").strip()
        if not audience:
            return {"error": "audience required"}, {"type": "error", "tool": "audience_insight"}
        findings = self.web_research([
            f"{audience} demographics behaviour",
            f"where does {audience} spend time online channels",
            f"messaging that resonates with {audience}",
        ])
        synthesis = self._synthesise(
            f"Audience insight for '{audience}'. Give: who they are, top 2-3 channels to reach them, "
            f"and the angle/message that lands:\n\n{findings}")
        return ({"audience": audience, "insight": synthesis},
                {"type": "audience_researched", "audience": audience, "agent": self.ROLE})

    def _plan_campaign(self, args: dict):
        objective = (args.get("objective") or "").strip()
        audience = args.get("audience") or "the target audience"
        channels = ", ".join(args.get("channels") or []) or "best-fit channels"
        budget = args.get("budget")
        brief = self._synthesise(
            f"Write a tight campaign brief.\nObjective: {objective}\nAudience: {audience}\n"
            f"Channels: {channels}\nBudget: {budget}\n"
            "Include: positioning/message, channel plan with budget split, timeline (weeks), "
            "creative concept, and the primary KPI. Be concrete.")
        return ({"objective": objective, "brief": brief},
                {"type": "campaign_planned", "objective": objective, "agent": self.ROLE})

    def _launch_ads_campaign(self, args: dict):
        """Delegates to the shared implementation - the channel specialists queue the same
        approval from their own turn, and two copies of a money-spending path is one copy
        too many. See app/services/ads_launch."""
        from app.services.ads_launch import launch_ads_campaign
        website = None
        try:
            website = (self._agents.get_company(self.company_id) or {}).get("website")
        except Exception:
            pass
        return launch_ads_campaign(
            company_id=self.company_id, args=args,
            department_id=self.node.get("department_id"),
            created_by=self.node.get("name"), role=self.ROLE,
            company_website=website)

    @staticmethod
    def _repair_urls_in_subtasks(task: str, sub_tasks: list[dict]) -> list[dict]:
        """A URL is an exact fact, not something an LLM should ever retype from memory -
        measured live: decompose occasionally mistypes a domain by a character
        ("agentra.live" -> "agentna.live") when carrying it from the founder's task into
        a sub-task's own text. Rather than trust the retyping, pull the real URL(s)
        straight out of the founder's ORIGINAL task text and force every sub-task's URL
        to exactly match the closest one - the sub-task's own wording around it is
        untouched, only the URL substring itself."""
        orig_urls = list(dict.fromkeys(_URL_RE.findall(task)))  # dedupe, keep order
        if not orig_urls:
            return sub_tasks
        norm = lambda u: u.rstrip("/").lower()
        orig_by_norm = {norm(u): u for u in orig_urls}
        for s in sub_tasks:
            t = s.get("task") or ""
            found = _URL_RE.findall(t)
            for f in found:
                if norm(f) in orig_by_norm:
                    continue  # already exact
                match = difflib.get_close_matches(norm(f), orig_by_norm.keys(), n=1, cutoff=0.75)
                correct = orig_by_norm[match[0]] if match else (orig_urls[0] if len(orig_urls) == 1 else None)
                if correct and correct != f:
                    log.info(f"decompose_task: repaired URL in sub-task - {f!r} -> {correct!r}")
                    t = t.replace(f, correct)
            s["task"] = t
        return sub_tasks

    def _decompose_task(self, args: dict):
        task = (args.get("task") or "").strip()
        if not task:
            return ({"error": "task is required"},
                    {"type": "error", "tool": "decompose_task"})
        # A strategy split in two came back as a brand profile with no channels and no roadmap.
        if (_STRATEGY_ASK.search(task)
                and "marketing_strategy" not in (getattr(self, "_tools_used", None) or [])):
            return ({"error": "A marketing strategy is written whole - call marketing_strategy "
                              "with this goal instead of splitting it.", "use": "marketing_strategy"},
                    {"type": "error", "tool": "decompose_task"})

        # Build live team list from DB so decomposition uses actual available agents.
        try:
            dept_id = self.node.get("department_id") or ""
            agents = self._agents.get_by_department(dept_id) if dept_id else []
            team = [
                {
                    "role": a.get("role", ""),
                    "name": a.get("name", ""),
                    "capability": self._ROLE_OWNERSHIP.get(a.get("role", ""))
                        or (a.get("system_prompt") or "").split(".")[0].split("\n")[0].strip()[:120],
                }
                for a in agents
                if a.get("role") and "director" not in (a.get("role") or "").lower()
            ]
        except Exception as e:
            log.warning(f"decompose_task team load failed: {e}")
            team = []

        team_text = "\n".join(
            f"  - {t['role']} ({t['name']}): {t['capability']}" for t in team
        ) or "  - (no specialists available)"

        try:
            brand_profile = self._recall_brand_profile()
        except Exception:
            brand_profile = None
        brand_profile_on_file = bool(brand_profile)
        pack = social_pack_request(task)
        pack_platforms = social_production_platforms(task, brand_profile) if pack else []
        pack_count = requested_post_count(task) if pack else 0
        pack_rule = ""
        if pack:
            pack_rule = (
                f"  - THIS IS A SOCIAL PACK. The founder saying \"make {pack_count} posts\" is a\n"
                f"    complete brief. YOU invent the channels (default {', '.join(pack_platforms)}),\n"
                f"    {pack_count} distinct angles from company facts on file, and you send\n"
                "    creative_designer to invent the pictures. Do NOT ask what each picture\n"
                "    should look like — that is Jordan's job. Do NOT add paid ads, SEO, email\n"
                "    or a brand-strategy step. Do NOT publish unless they asked to publish.\n"
                "    Craft decisions (channel, angle, picture) are the reason they hired a\n"
                "    director. Extra departments of work are a different, larger project.\n"
            )

        # The decomposer is one LLM call away from the director's own prompt, so it never
        # saw the founder - it split up Alex's summary and the rules below kept saying
        # "what the founder asked" about a sentence the founder did not write.
        job = getattr(self, "_job", None)
        job_context = job.render(viewer=self.node.get("name") or "") if job is not None else ""

        prompt = (
            "You are a marketing director. Break the task below into concrete sub-tasks, then\n"
            "assign each to the BEST available team member.\n\n"
            f"Task: {task}\n\n"
            + (f"{job_context}\n\n" if job_context else "")
            + f"Brand profile (category/positioning/differentiation) on file for this company: "
            f"{'YES' if brand_profile_on_file else 'NO'}.\n\n"
            f"Available team members:\n{team_text}\n\n"
            "Rules:\n"
            "  - COVER EVERY DELIVERABLE THE FOUNDER NAMED - drop nothing, merge nothing. Each\n"
            "    distinct thing they asked for gets its OWN sub-task to the specialist who owns\n"
            "    it. Two clearly different requests in one message (e.g. an analytics report AND\n"
            "    a site audit) are TWO sub-tasks to TWO specialists - never collapse both into a\n"
            "    single audit, and never quietly leave one out because the other is bigger. If a\n"
            "    report and an audit are both asked for, BOTH appear in your sub-tasks or you\n"
            "    have failed the founder.\n"
            + pack_rule +
            "  - AND INVENT NOTHING THEY DID NOT ASK FOR. The rule above is one half of the\n"
            "    job and this is the other, because only one of them has been failing: told to\n"
            "    drop nothing, the safe-looking move is to add, and adding has no cost written\n"
            "    anywhere - so a request to publish an announcement we have ALREADY WRITTEN\n"
            "    across our own channels came back as ten sub-tasks including paid ads, SEO,\n"
            "    email and a brand strategy. Every one of those was defensible on its own and\n"
            "    together they are a different, larger and more expensive project than the one\n"
            "    that was asked for. Before each sub-task, point at the words that asked for\n"
            "    it. If you cannot, it does not exist. In particular: no paid channel unless\n"
            "    they asked to PAY to reach people, no strategy step unless they asked what to\n"
            "    do rather than to do it. A NAMED COMPANY PROBLEM IS NOT A RESEARCH BRIEF: when\n"
            "    they say rivals are visible and we are not, the deliverable is SHOWING UP -\n"
            "    social_media_manager writes posts from company context on file, creative_designer\n"
            "    makes the pictures. Research may ground that work; it must not be the only\n"
            "    sub-task, and you do not ask which competitor to study. 'We should have something\n"
            "    going out this week, you decide' is ONE organic post with an image this week -\n"
            "    Quinn owns it and asks Jordan for the picture. That is NOT a paid campaign, NOT\n"
            "    campaign_manager, and NOT a follow-up asking for a landing-page URL. 'You decide'\n"
            "    means use brand/product context already on file; asking them to specify the\n"
            "    artefact is failing the request. A near-miss here is\n"
            "    not free - each invented sub-task spends a specialist, delays the answer, and\n"
            "    buries the thing they actually wanted inside work they did not want.\n"
            "    Craft decisions inside a social pack (which channel, which angle, which picture)\n"
            "    are NOT invented work — they are the director's job when the founder did not\n"
            "    name them. Extra functions (ads, SEO, email, brand strategy) still are.\n"
            "  - Decompose ONLY the actual production work the founder asked for. Do NOT add a\n"
            "    sub-task for combining, synthesising, packaging, formatting or 'creating a\n"
            "    polished deliverable' from the other sub-tasks' outputs - that is YOUR job as\n"
            "    director, done AFTER they return. Never hand a 'combine into one report/deck'\n"
            "    step to presentation_specialist: only involve presentation_specialist when the\n"
            "    founder EXPLICITLY asked for slides / a deck / a presentation. Two report\n"
            "    requests plus an audit = exactly the maker of each (analyst, SEO) - no extra\n"
            "    packager.\n"
            "  - Each sub-task must map to exactly ONE team member's role slug.\n"
            "  - Use only roles from the list above - do NOT invent new roles.\n"
            "  - If no team member can handle a sub-task, add it to 'gaps'.\n"
            "  - Be specific about each sub-task (e.g. 'Write 500-word webinar promotional blog').\n"
            "  - If the task names a social platform (LinkedIn, Instagram, X, Facebook, TikTok),\n"
            "    split it: content_writer drafts the copy, then social_media_manager adapts that\n"
            "    draft to the platform (hook, length, hashtags, format) and queues it.\n"
            "  - If the task mentions images, graphics, visuals or creative of any kind, one\n"
            "    sub-task MUST go to creative_designer. Never fold visuals into a copy task.\n"
            "  - KEEP EACH SUB-TASK'S SUBJECT STRAIGHT. Read the subject the FOUNDER attached\n"
            "    to EACH part and carry THAT into its sub-task - never move a target named for\n"
            "    one part onto another, never merge two parts, never drop a subject. Example of\n"
            "    the trap to avoid: 'a Google Analytics/Search Console report for MY website AND\n"
            "    an SEO audit of example.com' is TWO parts with DIFFERENT subjects - the report\n"
            "    is about OUR site (they said 'my website'), the audit is about example.com. Write\n"
            "    the analyst's sub-task about our own site and Reese's about example.com; do NOT\n"
            "    put example.com in the analyst's report task. Whatever site the founder tied to a\n"
            "    part IS that part's subject; if they tied none, it defaults to our own. This is\n"
            "    NOT a rule that reports are 'always about us' - if the founder explicitly asks for\n"
            "    a report on a DIFFERENT site, that other site is that sub-task's subject. Just\n"
            "    keep each part with the subject the founder actually gave it.\n"
            "  - FOUNDATIONAL BRAND WORK COMES BEFORE COPY THAT SPEAKS FOR THE COMPANY ITSELF:\n"
            "    a landing page or the homepage - A PAGE, nothing else - is owned end-to-end by\n"
            "    demand_gen_specialist (Sage). A social post, a blog, an email or an ad is NOT a\n"
            "    page, even when it is entirely about us: those stay with the writer and the\n"
            "    designer. (This clause used to read 'anything presenting our own identity to an\n"
            "    outside audience', and it swallowed everything - 'an Instagram post about what\n"
            "    we do' went to Sage, who correctly built the only thing Sage builds, and the\n"
            "    founder got a landing page they never asked for.) - offer,\n"
            "    copy, layout, form, publish as ONE asset. Do NOT split it across content_writer +\n"
            "    creative_designer, and never invent a carousel mock or slide deck as the page.\n"
            "    Without a real strategic foundation underneath it, Sage has nothing to build on but\n"
            "    a guess, and an invented positioning for the company itself is worse than no page at\n"
            "    all. If the brand profile above is NO, give brand_strategist a sub-task to define\n"
            "    it (category, positioning, differentiation) with depends_on null, and make the\n"
            "    demand_gen_specialist sub-task for that SAME page depend_on 'brand_strategist' so\n"
            "    it builds from the real thing. If the brand profile is YES, demand_gen_specialist\n"
            "    can go straight - no dependency needed. Routine copy that already has a frame to\n"
            "    follow (a social caption, a follow-up email, ad variations on a live campaign)\n"
            "    never needs this, brand profile or not.\n"
            "  - depends_on: set it to the role slug whose OUTPUT this sub-task needs before it\n"
            "    can start (e.g. social_media_manager adapting content_writer's draft → depends_on\n"
            "    'content_writer'; content_writer writing from research_analyst findings →\n"
            "    depends_on 'research_analyst'). Leave it null when the sub-task can run on its\n"
            "    own. Independent\n"
            "    sub-tasks (e.g. an analytics report for our site AND an SEO audit of another\n"
            "    site) each get depends_on null so they run in PARALLEL - never chain independent\n"
            "    work.\n\n"
            "  - shared: the choices EVERY sub-task has to match for the parts to fit\n"
            "    together - who the work is aimed at, the angle or message, the tone, a\n"
            "    name/number/offer they will all refer to, what is off limits. Specialists\n"
            "    working at the same time cannot see each other, so anything you leave open\n"
            "    here gets decided differently by each of them, and the halves arrive not\n"
            "    matching. Take these from what was actually asked; where it was left open\n"
            "    and more than one sub-task depends on it, decide it yourself now. Leave the\n"
            "    list empty when the sub-tasks genuinely do not touch each other.\n\n"
            "Return ONLY valid JSON:\n"
            '{"sub_tasks": [{"task": "...", "role": "role_slug", "depends_on": "role_slug"|null, "reason": "..."}], '
            '"shared": ["a choice every sub-task must match"], '
            '"gaps": ["capability not covered by any agent"]}'
        )

        try:
            resp = llm(
                [{"role": "system",
                  "content": "You are a precise marketing director. Decomposition is a REASONING "
                  "task: read what the founder asked, list each distinct deliverable, and keep the "
                  "subject the founder tied to each one - do not merge, drop, or swap subjects. "
                  "Then return only valid JSON, no markdown."},
                 {"role": "user", "content": prompt}],
                None, 0.1, max_tokens=4000, reasoning_effort="medium",
                provider_override="cerebras",
            )
            raw = (resp.choices[0].message.content or "").strip()
            # Strip markdown fences if model wraps in ```json
            import re as _re
            raw = _re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=_re.MULTILINE).strip()
            plan = json.loads(raw)
        except Exception as e:
            log.warning(f"decompose_task LLM/parse failed: {e}")
            return (
                {"error": "Could not decompose task", "detail": str(e)},
                {"type": "error", "tool": "decompose_task"},
            )

        sub_tasks = plan.get("sub_tasks") or []
        gaps = plan.get("gaps") or []
        # Settle the shared choices BEFORE anyone is dispatched. Recorded in the job file
        # rather than pasted into each sub-task, so the specialists, anyone they consult and
        # a later turn of this conversation are all working from the same call.
        if job is not None:
            for shared in [s for s in (plan.get("shared") or [])
                           if isinstance(s, str) and s.strip()][:6]:
                job.note(self._job_label(), "decision", shared)
        sub_tasks = _consolidate_by_role(sub_tasks)
        sub_tasks = self._repair_urls_in_subtasks(task, sub_tasks)

        # Deterministic backstop for the "combine into a polished deliverable" trap: a
        # presentation/packaging step only belongs here when the founder actually asked for
        # a deck or slides. Otherwise combining the parts is the director's OWN job, so a
        # stray presentation_specialist sub-task is dropped rather than spawning an
        # unasked-for packager (the Morgan-appears-from-nowhere bug).
        tl = (task or "").lower()
        wants_deck = any(w in tl for w in ("deck", "slide", "presentation", "ppt", "powerpoint", "pitch"))
        if not wants_deck:
            dropped = [s for s in sub_tasks if "presentation" in (s.get("role") or "").lower()]
            if dropped:
                sub_tasks = [s for s in sub_tasks if "presentation" not in (s.get("role") or "").lower()]
                log.info(f"decompose_task: dropped {len(dropped)} presentation sub-task(s) - "
                         "no deck was requested; director synthesises instead")

        # The mirror of the rule above, and the one that actually bit.
        sub_tasks = keep_posts_away_from_the_page_builder(task, sub_tasks)
        sub_tasks = add_missing_writer(task, sub_tasks, team)
        sub_tasks = add_missing_designer(task, sub_tasks, team)
        # Briefed last and summarised hardest - see carry_picture_brief.
        sub_tasks = carry_picture_brief(task, sub_tasks)
        sub_tasks = add_missing_social_manager(task, sub_tasks, team)
        sub_tasks = repair_social_subtasks(task, sub_tasks, brand_profile)
        sub_tasks = apply_social_pack_brief(task, sub_tasks, brand_profile)
        sub_tasks = wire_research_and_copy_depends(sub_tasks)

        summary_lines = [f"  • [{s['role']}] {s['task']}" for s in sub_tasks]
        if gaps:
            summary_lines.append(f"  ⚠ Gaps (no agent available): {', '.join(gaps)}")

        log.info(
            f"decompose_task: '{task[:60]}' → {len(sub_tasks)} sub-tasks"
            + (f", {len(gaps)} gaps" if gaps else "")
        )

        # Deterministically EXECUTE the plan instead of handing it back for the LLM to
        # delegate one sub-task at a time. Two wins: the analyst/SEO/etc. each own their
        # part (the director can't quietly do a specialist's report itself and skip them),
        # and independent sub-tasks run in PARALLEL instead of one-after-another. Runs only
        # inside the normal tool loop, where the delegations accumulator is available.
        delegations = getattr(self, "_active_delegations", None)
        if delegations is not None and sub_tasks:
            ran = self._dispatch_subtasks(sub_tasks, delegations)
            if ran:
                results = [{"role": d.get("to"), "delivered": bool((d.get("output") or "").strip())}
                           for d in ran]
                return (
                    {"task": task, "sub_tasks": sub_tasks, "gaps": gaps, "executed": True,
                     "delegated": results,
                     "instruction": "These sub-tasks have ALREADY been executed by the specialists "
                                    "(independent ones ran in parallel) and their real deliverables "
                                    "are attached. Do NOT call delegate_to or any report tool again - "
                                    "SYNTHESISE their parts into ONE combined reply for the founder, "
                                    "and never reproduce a specialist's report yourself. OPEN the "
                                    "reply with THE PLAN in 2-5 short lines - what each piece is for "
                                    "(for a set of posts: each post's angle, and which ones carry a "
                                    "picture) and who made it - so the founder sees the thinking, "
                                    "not only the output."},
                    {"type": "task_decomposed", "task": task, "sub_task_count": len(sub_tasks),
                     "gaps": gaps, "executed": True, "agent": self.ROLE},
                )

        return (
            {"task": task, "sub_tasks": sub_tasks, "gaps": gaps,
             "summary": "\n".join(summary_lines)},
            {"type": "task_decomposed", "task": task,
             "sub_task_count": len(sub_tasks), "gaps": gaps, "agent": self.ROLE},
        )

    def _dispatch_subtasks(self, sub_tasks: list, delegations: list) -> list:
        """Run the decomposed sub-tasks: independent ones (depends_on null) together in
        PARALLEL, then any dependent ones, feeding each the output of the sub-task it waited
        on. Returns the delegation records created (in `delegations`).

        Each parallel worker gets its OWN list (not a shared `delegations` append) - measured
        live: Blake+Jordan racing on one list left the turn hanging with only Alex's
        'On it' lead-in saved and no final post. Per-specialist wall clock so one hung
        image gen / writer loop cannot eat the whole request.
        """
        from concurrent.futures import ThreadPoolExecutor, wait, TimeoutError as FuturesTimeout

        # Wall clock per specialist - a bound on a hung run, not a budget for real work.
        # It was 150s, on the belief that the chat proxy drops past ~3 min; measured on
        # Railway, a streamed run went 418s and completed. One researched 1,500-word
        # article with its keyword pass measured 173s, so 150 timed out a single blog.
        # Several articles never run here at all - see blog_series_service.
        _SPECIALIST_TIMEOUT_S = 300

        def norm(r):
            return (r or "").strip().lower().replace("-", "_").replace(" ", "_")

        independent = [s for s in sub_tasks if not norm(s.get("depends_on"))]
        dependent = [s for s in sub_tasks if norm(s.get("depends_on"))]
        before = len(delegations)

        # The whole plan goes into the job file before the first specialist starts, so each
        # of them can see what the others were asked for - including the ones running
        # alongside them, who are the ones they can most easily contradict.
        for s in sub_tasks:
            self._job_assign(s.get("role") or "", s.get("task") or "")

        def run_one(s: dict) -> tuple[list, str | None]:
            local: list = []
            try:
                self._delegate({"target": s["role"], "subtask": s["task"]}, local)
                return local, None
            except Exception as e:
                log.warning(f"dispatch {s.get('role')} failed: {e}")
                return local, str(e)[:200]

        def _timeout_record(s: dict, err: str) -> dict:
            return {
                "to": s.get("role"),
                "name": s.get("role"),
                "subtask": s.get("task"),
                "output": (
                    f"(Timed out after {_SPECIALIST_TIMEOUT_S}s — {err}. "
                    "Continue with whatever other specialists delivered; do not invent "
                    "their work.)"
                ),
                "actions": [],
                "delegations": [],
                "assets": [],
                "artifacts": [],
                "presentations": [],
                "timed_out": True,
            }

        def _shutdown(ex: ThreadPoolExecutor) -> None:
            # Critical: plain `with ThreadPoolExecutor` calls shutdown(wait=True), which
            # would sit on hung Blake/Jordan forever and undo the timeout.
            try:
                ex.shutdown(wait=False, cancel_futures=True)
            except TypeError:
                ex.shutdown(wait=False)

        # Wave 1 - everything with no dependency, concurrently + bounded wait.
        if independent:
            ex = ThreadPoolExecutor(max_workers=min(len(independent), 6))
            try:
                futures = {ex.submit(run_one, s): s for s in independent}
                done, not_done = wait(futures.keys(), timeout=_SPECIALIST_TIMEOUT_S)
                for fut in done:
                    s = futures[fut]
                    try:
                        local, err = fut.result()
                    except Exception as e:
                        local, err = [], str(e)[:200]
                    if local:
                        delegations.extend(local)
                    elif err:
                        delegations.append(_timeout_record(s, err))
                for fut in not_done:
                    s = futures[fut]
                    log.warning(
                        f"decompose_task: {s.get('role')} exceeded "
                        f"{_SPECIALIST_TIMEOUT_S}s - continuing without them"
                    )
                    delegations.append(
                        _timeout_record(s, "specialist did not finish in time"))
            finally:
                _shutdown(ex)

        # Wave 2+ - dependents, after their input exists; hand them that input verbatim.
        # Also attach Morgan's research when it ran earlier, even if this role depends on
        # someone else (e.g. Quinn → Blake) — otherwise research dies at the first hop.
        research = next(
            (d for d in delegations if norm(d.get("to")) == "research_analyst"), None)

        def _append_prior(task_text: str, prior: dict | None, *, label: str | None = None) -> str:
            if not prior or not (prior.get("output") or "").strip():
                return task_text
            who = label or prior.get("to") or "prior"
            task_text += (f"\n\nInput from {who} to build on:\n"
                          f"{(prior.get('output') or '')[:3000]}")
            arts = [a for a in (prior.get("artifacts") or []) if isinstance(a, dict)]
            if arts:
                names = [str(a.get("name") or a.get("filename") or "").strip()
                         for a in arts]
                names = [n for n in names if n]
                if names:
                    task_text += ("\n\nResearch files already published (open these, do not "
                                  "re-narrate): " + ", ".join(names[:8]))
            return task_text

        for s in dependent:
            dep = norm(s.get("depends_on"))
            prior = next((d for d in delegations if norm(d.get("to")) == dep), None)
            task_text = s["task"]
            task_text = _append_prior(task_text, prior)
            if research and dep != "research_analyst":
                task_text = _append_prior(task_text, research, label="research_analyst")
            # Asset ids may come from Jordan running in parallel with Blake - collect all.
            asset_block = handoff_assets(all_delegations=delegations)
            if asset_block:
                task_text += asset_block
            # Bound dependents the same way - Quinn waiting forever is the same dead chat.
            # Bind role/task_text in defaults - late-bound loop vars would share the last s.
            role = s["role"]
            ex = ThreadPoolExecutor(max_workers=1)
            try:
                fut = ex.submit(
                    self._delegate,
                    {"target": role, "subtask": task_text},
                    delegations,
                )
                try:
                    fut.result(timeout=_SPECIALIST_TIMEOUT_S)
                except FuturesTimeout:
                    log.warning(
                        f"decompose_task: dependent {role} exceeded "
                        f"{_SPECIALIST_TIMEOUT_S}s - continuing without them"
                    )
                    if not any(norm(d.get("to")) == norm(role) for d in delegations[before:]):
                        delegations.append(
                            _timeout_record(s, "specialist did not finish in time"))
                except Exception as e:
                    log.warning(f"decompose_task: dependent {role} failed: {e}")
                    if not any(norm(d.get("to")) == norm(role) for d in delegations[before:]):
                        delegations.append(_timeout_record(s, str(e)[:120] or "error"))
            finally:
                _shutdown(ex)

        return delegations[before:]

    # ── Director tools: report, coordinate, plan, forecast, risk ────────────────

    def _leads_snapshot(self, days: int) -> dict:
        """Real lead numbers from the leads table: how many, by source, and the trend
        against the prior window. The one hard marketing outcome we store ourselves, so
        it needs no external connection to report."""
        from datetime import datetime, timezone, timedelta
        try:
            from app.repositories.lead_repository import LeadRepository
            rows = LeadRepository().list_for_company(self.company_id, limit=1000)
        except Exception as e:
            log.warning(f"leads snapshot failed: {e}")
            return {}
        now = datetime.now(timezone.utc)
        cur_start = now - timedelta(days=days)
        prev_start = now - timedelta(days=days * 2)

        def _dt(r):
            try:
                return datetime.fromisoformat(str(r.get("captured_at") or r.get("created_at") or "").replace("Z", "+00:00"))
            except Exception:
                return None
        cur = [r for r in rows if (d := _dt(r)) and d >= cur_start]
        prev = [r for r in rows if (d := _dt(r)) and prev_start <= d < cur_start]
        by_source: dict[str, int] = {}
        for r in cur:
            s = (r.get("source_detail") or r.get("source") or "unknown")
            by_source[s] = by_source.get(s, 0) + 1
        trend = None
        if prev:
            trend = round((len(cur) - len(prev)) / len(prev) * 100, 1)
        return {"window_days": days, "leads_this_period": len(cur),
                "leads_prior_period": len(prev),
                "trend_pct": trend, "by_source": by_source}

    def _marketing_report(self, args: dict):
        """The founder-facing marketing report, from real data. Leads and campaigns come
        from our own tables; traffic/search from GA4/GSC when connected, and are reported
        as 'not connected' otherwise rather than filled with a plausible number. It ends
        with recommendations because a report the CEO cannot act on is just a dashboard."""
        days = int(args.get("period_days") or 30)
        leads = self._leads_snapshot(days)

        campaigns = []
        try:
            from app.repositories.campaign_repository import CampaignRepository
            for c in CampaignRepository().list_for_company(self.company_id)[:12]:
                campaigns.append({"name": c.get("name"), "status": c.get("status"),
                                  "channel": c.get("channel") or c.get("platform"),
                                  "metrics": c.get("last_metrics") or {}})
        except Exception as e:
            log.debug(f"report campaigns skipped: {e}")

        traffic = {}
        ga_state = "not connected"   # not connected | no data | live
        try:
            import asyncio
            from app.services.analytics.analytics_reports_service import AnalyticsReportsService
            svc = AnalyticsReportsService()
            ga = asyncio.run(svc.ga4_report(self.company_id, days=days, dimensions=["sessionDefaultChannelGroup"]))
            rows = ((ga.get("data") or {}).get("rows") or []) if ga.get("connected") else []
            if ga.get("connected") and rows:
                ga_state = "live"
                traffic["ga4"] = {"totals": (ga["data"].get("totals") or {}),
                                  "by_channel": [{k: r.get(k) for k in r} for r in rows[:8]]}
            elif ga.get("connected"):
                # Connected but the property returns nothing - as unusable as unconnected
                # for a report, and the founder needs to know which of the two it is.
                ga_state = "no data"
                traffic["ga4"] = "connected but no traffic data yet (verify the GA4 property)"
            else:
                traffic["ga4"] = "not connected"
        except Exception:
            traffic["ga4"] = "not connected"

        # SEO belongs in a marketing report as much as leads and ads - it is the SEO
        # specialist's work, read from the SAME shared rank store they write to, so the
        # director's report spans the whole department without having to call another
        # agent. Empty means no keyword has been tracked yet, not "SEO is fine".
        seo = {}
        try:
            from app.repositories.rank_repository import RankRepository
            hist = RankRepository().history(self.company_id, limit=300)
            by_kw: dict[str, list] = {}
            for row in hist:
                by_kw.setdefault(row.get("keyword"), []).append(row)
            tracked = len(by_kw)
            improved = declined = 0
            for kw, rowset in by_kw.items():
                rowset.sort(key=lambda r: r.get("captured_at") or "", reverse=True)
                if len(rowset) >= 2 and rowset[0].get("position") and rowset[1].get("position"):
                    if rowset[0]["position"] < rowset[1]["position"]:
                        improved += 1
                    elif rowset[0]["position"] > rowset[1]["position"]:
                        declined += 1
            seo = ({"keywords_tracked": tracked, "improved": improved, "declined": declined}
                   if tracked else "no keywords tracked yet (SEO not being measured)")
        except Exception:
            seo = "no keywords tracked yet"

        best = worst = None
        if leads.get("by_source"):
            ranked = sorted(leads["by_source"].items(), key=lambda x: x[1], reverse=True)
            best = ranked[0][0]
            worst = ranked[-1][0] if len(ranked) > 1 else None

        # Recommendations grounded in what the numbers show.
        recs = []
        if leads.get("trend_pct") is not None and leads["trend_pct"] < 0:
            recs.append({"priority": "high", "action": f"Leads fell {leads['trend_pct']}% vs the prior "
                         f"{days} days - diagnose the top channel's drop before it compounds."})
        if best:
            recs.append({"priority": "medium", "action": f"'{best}' is the strongest lead source - "
                         "consider shifting more effort/budget to it."})
        if worst and worst != best:
            recs.append({"priority": "medium", "action": f"'{worst}' brings the fewest leads - review "
                         "whether it earns its spend or should be paused."})
        if ga_state == "not connected":
            recs.append({"priority": "high", "action": "Connect Google Analytics - traffic, CAC and "
                         "channel ROI can't be reported without it, only guessed (and we won't)."})
        elif ga_state == "no data":
            recs.append({"priority": "high", "action": "GA4 is connected but returns no data - verify "
                         "the property/site in Analytics so traffic actually flows into reports."})
        if not leads.get("leads_this_period") and ga_state != "live":
            recs.append({"priority": "high", "action": "No leads captured and no traffic data yet - "
                         "the lead form and analytics need to be live before performance can be "
                         "reported. Until then there is nothing real to measure."})
        if isinstance(seo, dict) and seo.get("declined"):
            recs.append({"priority": "medium", "action": f"{seo['declined']} tracked keyword(s) lost "
                         "rank - have the SEO specialist diagnose and refresh those pages."})
        elif not isinstance(seo, dict):
            recs.append({"priority": "medium", "action": "No keyword rankings are being tracked - "
                         "have the SEO specialist set up rank tracking so SEO shows in this report."})

        synthesis = self._synthesise(
            "Write a tight marketing report for the founder from this REAL data. State the lead "
            "numbers and trend, name the best and worst channel, note campaign status AND the SEO "
            "ranking picture, and be explicit about any metric that is unavailable because a source "
            "isn't connected - never invent traffic/revenue/ranking figures. Keep it skimmable.\n\n"
            f"LEADS: {json.dumps(leads)}\nCAMPAIGNS: {json.dumps(campaigns)[:800]}\n"
            f"TRAFFIC: {json.dumps(traffic)[:600]}\nSEO: {json.dumps(seo)}\n"
            f"BEST/WORST channel: {best} / {worst}")
        return (
            {"success": True, "period_days": days, "leads": leads, "campaigns": campaigns,
             "traffic": traffic, "seo": seo, "best_channel": best, "worst_channel": worst,
             "recommendations": recs, "report": synthesis,
             "instruction": "Present the report spanning the whole department - leads, campaigns, "
                            "traffic AND SEO - then the recommendations (this is the point: action, "
                            "not just numbers). Every figure is real or labelled 'not connected'; "
                            "relay those labels, never substitute a number."},
            {"type": "marketing_report", "leads": leads.get("leads_this_period"), "agent": self.ROLE},
        )

    def _team_standup(self, args: dict):
        """Marketing team status from real task/workflow/audit data, reusing the same
        standup the CEO runs - scoped to this director's own department."""
        try:
            from app.core.container import container
            standup = container.employee_chat.team_standup(self.company_id, self._dept_id)
        except Exception as e:
            log.warning(f"team_standup failed: {e}")
            return ({"error": f"Standup failed: {str(e)[:120]}"},
                    {"type": "error", "tool": "team_standup"})
        return (
            {"success": True, **standup,
             "instruction": "Present each specialist's real status (on track / behind / blocked) "
                            "and close with the 1-2 things that need your attention as director. "
                            "This is from live task and workflow data - do not embellish a status "
                            "the data doesn't show."},
            {"type": "team_standup", "member_count": standup.get("member_count", 0), "agent": self.ROLE},
        )

    def _detect_risks(self, args: dict):
        """Marketing risks from real signals only: a falling lead trend (our table), a
        campaign the guardian flagged, a tracked competitor that moved (watched entities).
        Each risk names the signal it rests on, so none is manufactured."""
        risks = []
        leads = self._leads_snapshot(30)
        if leads.get("trend_pct") is not None and leads["trend_pct"] < -10:
            risks.append({"risk": f"Lead volume down {leads['trend_pct']}% over 30 days",
                          "signal": f"{leads['leads_this_period']} leads vs {leads['leads_prior_period']} prior",
                          "action": "Diagnose the top-source drop; if it's organic, run a content refresh."})
        # Campaigns the guardian has flagged / paused.
        try:
            from app.repositories.campaign_repository import CampaignRepository
            for c in CampaignRepository().list_for_company(self.company_id):
                if (c.get("status") or "").lower() in ("paused", "flagged", "at_risk"):
                    risks.append({"risk": f"Campaign '{c.get('name')}' is {c.get('status')}",
                                  "signal": "campaign status in our records",
                                  "action": "Review why it stalled and decide relaunch vs reallocation."})
        except Exception:
            pass
        # Watched-entity movement (competitors etc.) via the shared signal store.
        try:
            from app.repositories.watch_repository import SignalRepository
            for s in SignalRepository().unsurfaced(self.company_id, department_id=self._dept_id, limit=8):
                risks.append({"risk": f"{s.get('entity_name')}: {s.get('headline')}",
                              "signal": f"watched for '{s.get('watch_for')}'",
                              "action": "Assess whether this competitor move needs a response."})
        except Exception:
            pass

        if not risks:
            return ({"success": True, "risks": [],
                     "instruction": "No marketing risks surfaced from the real signals - falling "
                                    "leads, flagged campaigns, or competitor moves. Say that plainly; "
                                    "a quiet result is valid, do not invent a risk to look vigilant."},
                    {"type": "detect_risks", "count": 0, "agent": self.ROLE})
        rows = [[r["risk"], r["signal"], r["action"]] for r in risks]
        self._publish_table_safe("Marketing risks", ["risk", "signal", "action"], rows)
        return (
            {"success": True, "risks": risks,
             "instruction": "Present each risk with the signal it rests on and the action it calls "
                            "for. Every one traces to real data above - claim no risk the signals "
                            "don't show."},
            {"type": "detect_risks", "count": len(risks), "agent": self.ROLE},
        )

    def _team_channels_context(self) -> str:
        """What the team can actually execute and what's connected - the real constraints
        a strategy/plan/budget must fit. A plan for channels we have no specialist or no
        connection for is fiction."""
        parts = []
        try:
            dept_id = self.node.get("department_id") or ""
            agents = self._agents.get_by_department(dept_id) if dept_id else []
            roles = sorted({(a.get("role") or "") for a in agents if a.get("role") and "director" not in (a.get("role") or "").lower()})
            parts.append("Installed specialists: " + (", ".join(roles) or "none"))
        except Exception:
            pass
        try:
            from app.services.integrations.integration_service import IntegrationService
            connected = IntegrationService().list_connected(self.company_id) if hasattr(IntegrationService(), "list_connected") else []
            if connected:
                parts.append("Connected platforms: " + ", ".join(str(c) for c in connected[:12]))
        except Exception:
            pass
        return "\n".join(parts)

    def _marketing_strategy(self, args: dict):
        """The whole strategy - customer, positioning, messaging, ranked channels, a four-week
        roadmap - as one document and one file (services/departments/strategy_document.py)."""
        goal = (args.get("goal") or "").strip() or (self._task or "").strip()
        if not goal:
            return {"error": "goal required"}, {"type": "error", "tool": "marketing_strategy"}
        tf = args.get("timeframe") or ""
        budget = args.get("budget") or ""
        from app.services.departments import strategy_document
        ask = goal + (f" (timeframe: {tf})" if tf else "") + (f", budget {budget}" if budget else "")
        markdown = strategy_document.write(self.company_id, ask)
        if not markdown:
            return ({"error": "The strategy could not be written just now. Say so and offer to try "
                              "again - do not write one by hand."},
                    {"type": "error", "tool": "marketing_strategy"})
        manifest = None
        try:
            from app.services.analytics.research_deliverable_service import ResearchDeliverableService
            files = getattr(self, "_files", None) or ResearchDeliverableService()
            manifest = files.write_doc(self.company_id, agent_role=self.ROLE,
                                       department_id=self._dept_id,
                                       title=strategy_document.TITLE, markdown=markdown)
            arts = getattr(self, "_artifacts", None)
            if arts is None:
                arts = []
                self._artifacts = arts
            arts.append(manifest)
        except Exception as e:
            log.warning(f"strategy document not saved as a file: {e}")
        return (
            {"success": True, "goal": goal, "strategy": markdown[:9000],
             "status": "Proposed - confirm",
             "instruction": "This is the finished strategy, written whole. Do not delegate its parts "
                            "or rewrite it. Tell the founder in a few lines: the primary customer, "
                            "the top three channels and what week 1 does, that it is a proposal "
                            "for them to confirm, and the decisions it needs from them. "
                            + self._files_line(manifest)},
            {"type": "marketing_strategy", "goal": goal, "agent": self.ROLE},
        )

    def _marketing_plan(self, args: dict):
        goal = (args.get("goal") or "").strip()
        if not goal:
            return {"error": "goal required"}, {"type": "error", "tool": "marketing_plan"}
        months = min(int(args.get("months") or 3), 12)
        channels = ", ".join(args.get("channels") or []) or "the best-fit channels"
        ctx = self._team_channels_context()
        out = self._synthesise(
            f"Turn this goal into a {months}-month phased marketing plan: {goal}.\n"
            f"Channels: {channels}\nTeam & connections available:\n{ctx}\n\n"
            "For each month, list what launches, on which channel, owned by which installed "
            "specialist (use only roles that exist above). Sequence sensibly - foundations before "
            "amplification. This is a PROPOSAL for the founder to confirm before work starts; label "
            "it so. Assign nothing to a specialist or channel that isn't available.")
        return (
            {"success": True, "goal": goal, "months": months, "plan": out, "status": "Proposed - confirm",
             "instruction": "Present the phased plan as a proposal. Owners are real installed "
                            "specialists; flag anything that needs a role or connection we don't "
                            "have yet. Offer to kick off month 1 once the founder confirms."},
            {"type": "marketing_plan", "goal": goal, "months": months, "agent": self.ROLE},
        )

    def _allocate_budget(self, args: dict):
        total = (args.get("total_budget") or "").strip()
        if not total:
            return {"error": "total_budget required"}, {"type": "error", "tool": "allocate_budget"}
        channels = args.get("channels") or []
        goal = args.get("goal") or ""

        # Real campaign performance, if we have it - the only thing that turns an allocation
        # from a guess into a decision.
        perf = []
        try:
            from app.repositories.campaign_repository import CampaignRepository
            for c in CampaignRepository().list_for_company(self.company_id):
                m = c.get("last_metrics") or {}
                if m:
                    perf.append({"channel": c.get("channel") or c.get("platform"),
                                 "spend": m.get("spend"), "roas": m.get("roas"), "cpl": m.get("cpl")})
        except Exception:
            pass
        grounded = bool(perf)
        out = self._synthesise(
            f"Split a marketing budget of {total} across "
            + (", ".join(channels) if channels else "the sensible channels for this goal")
            + (f" (goal: {goal})" if goal else "") + ".\n"
            + ("REAL campaign performance to weight toward what returns:\n" + json.dumps(perf)
               if grounded else
               "We have NO campaign performance data yet, so this split is a STARTING PROPOSAL from "
               "channel norms - say so clearly and do not present any number as measured ROI.")
            + "\n\nGive the per-channel split and the reasoning. Where performance data drove a shift, "
              "cite it. Where it's a norm-based guess, flag it for the founder to confirm.")
        return (
            {"success": True, "total_budget": total, "grounded_in_performance": grounded,
             "allocation": out, "status": "Measured shift" if grounded else "Proposed - confirm",
             "instruction": ("Present the split. It's weighted by REAL campaign performance - cite "
                             "the numbers." if grounded else
                             "Present the split as a STARTING PROPOSAL - we have no performance data "
                             "yet, so it's channel norms, not measured ROI. Say so plainly.")},
            {"type": "allocate_budget", "grounded": grounded, "agent": self.ROLE},
        )

    def _forecast_channel(self, args: dict):
        change = (args.get("change") or "").strip()
        if not change:
            return {"error": "change required"}, {"type": "error", "tool": "forecast_channel"}
        metric = args.get("metric") or "leads and traffic"

        # Any real history to anchor a projection.
        leads = self._leads_snapshot(30)
        perf = []
        try:
            from app.repositories.campaign_repository import CampaignRepository
            for c in CampaignRepository().list_for_company(self.company_id):
                if c.get("last_metrics"):
                    perf.append({"channel": c.get("channel") or c.get("platform"), **(c.get("last_metrics") or {})})
        except Exception:
            pass
        have_history = bool(perf) or bool(leads.get("leads_this_period"))
        out = self._synthesise(
            f"Project the likely effect of: {change}. Metric(s): {metric}.\n"
            + ("Real data to anchor it:\nLEADS: " + json.dumps(leads) + "\nCAMPAIGNS: " + json.dumps(perf)
               if have_history else
               "We have NO performance history to anchor this, so give a clearly-labelled directional "
               "projection with the assumptions stated - NOT a precise ROI, and never a fabricated number.")
            + "\n\nState the projected direction and rough magnitude, the assumptions behind it, and "
              "your confidence. Be explicit that a forecast is a projection, not a promise.")
        return (
            {"success": True, "change": change, "anchored_in_data": have_history,
             "forecast": out, "status": "Projection - not a guarantee",
             "instruction": ("Present the projection anchored in our real history - cite it, and "
                             "state assumptions + confidence." if have_history else
                             "Present as a DIRECTIONAL projection only - we have no history to anchor "
                             "it. State the assumptions, give no false precision, and say what data "
                             "would sharpen it.")},
            {"type": "forecast_channel", "anchored": have_history, "agent": self.ROLE},
        )

    def _publish_table_safe(self, title: str, headers: list, rows: list) -> None:
        """Directors have no file service of their own; publish through a specialist's
        deliverable writer if available, else skip silently - the data is in the reply."""
        try:
            from app.services.analytics.research_deliverable_service import ResearchDeliverableService
            ResearchDeliverableService().write_table(
                self.company_id, agent_role=self.ROLE, department_id=self._dept_id,
                title=title, headers=headers, rows=rows)
        except Exception as e:
            log.debug(f"director table publish skipped: {e}")

    # ── internal ──────────────────────────────────────────────────────────────

    def _synthesise(self, instruction: str) -> str:
        try:
            resp = llm(
                [{"role": "system", "content": "You are a sharp marketing analyst. Be concise and concrete."},
                 {"role": "user", "content": instruction}],
                None, GROQ_TEMPERATURE_CHAT)
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"synthesise failed: {e}")
            return instruction[:400]
