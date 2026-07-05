"""
Marketing workflow template definitions — seeded into workflow_templates (DB).

The executor never imports this at runtime except during sync/seed.
Add or edit workflows here; call sync_marketing_workflows() to upsert.
"""

from __future__ import annotations

from app.workflows.types import (
    STEP_AGENT, STEP_APPROVAL, STEP_PARALLEL, STEP_DISCUSSION, STEP_REVIEW, STEP_HUMAN_TASK,
    STEP_SPLIT_TASK,
)
from app.workflows.phases import (
    infer_phase_for_role, PHASE_REVIEW, PHASE_STRATEGY, PHASE_CREATE,
)


def _inp(key: str, label: str, *, required: bool = True, type_: str = "string") -> dict:
    return {"key": key, "label": label, "required": required, "type": type_}


def _agent(
    step_id: str, role: str, task: str, *,
    depends: list[str] | None = None,
    phase: str | None = None,
) -> dict:
    s = {
        "id": step_id,
        "kind": STEP_AGENT,
        "role": role,
        "task": task,
        "phase": phase or infer_phase_for_role(role, task),
    }
    if depends:
        s["depends_on"] = depends
    return s


def _parallel(
    step_id: str, branches: list[dict], *,
    depends: list[str] | None = None,
    phase: str | None = None,
) -> dict:
    first = branches[0] if branches else {}
    s = {
        "id": step_id,
        "kind": STEP_PARALLEL,
        "branches": branches,
        "phase": phase or infer_phase_for_role(first.get("role"), first.get("task") or ""),
    }
    if depends:
        s["depends_on"] = depends
    return s


def _approval(
    step_id: str, title: str, *,
    depends: list[str] | None = None,
    risk: str = "high",
    approval_type: str = "workflow_gate",
    phase: str = PHASE_REVIEW,
) -> dict:
    s = {
        "id": step_id,
        "kind": STEP_APPROVAL,
        "title": title,
        "approval_type": approval_type,
        "risk_level": risk,
        "phase": phase,
    }
    if depends:
        s["depends_on"] = depends
    return s


def _human_task(
    step_id: str, task: str, *,
    depends: list[str] | None = None,
    phase: str = PHASE_REVIEW,
) -> dict:
    """A real teammate does this manually — no AI agent call. `assigned_to` is
    deliberately not set here: whoever runs/approves the workflow assigns it at
    run time to a real member of the department (not baked into the template)."""
    s = {
        "id": step_id,
        "kind": STEP_HUMAN_TASK,
        "task": task,
        "phase": phase,
    }
    if depends:
        s["depends_on"] = depends
    return s


def _split_task(
    step_id: str, task: str, *,
    depends: list[str] | None = None,
    phase: str = PHASE_REVIEW,
) -> dict:
    """Divisible bulk work (e.g. "10 blogs") shared across AI + real teammates.
    Who does how much is decided at run time by a dynamic planner that reasons
    over the department's actual AI agents and real people — not authored here."""
    s = {
        "id": step_id,
        "kind": STEP_SPLIT_TASK,
        "task": task,
        "phase": phase,
    }
    if depends:
        s["depends_on"] = depends
    return s


def _discussion(
    step_id: str, question: str, participants: list[str], lead: str, *,
    depends: list[str] | None = None,
    phase: str = PHASE_STRATEGY,
) -> dict:
    """Roundtable: participants propose, `lead` synthesises one agreed approach."""
    s = {
        "id": step_id,
        "kind": STEP_DISCUSSION,
        "question": question,
        "participants": participants,
        "lead": lead,
        "phase": phase,
    }
    if depends:
        s["depends_on"] = depends
    return s


def _review(
    step_id: str, role: str, reviewer: str, task: str, *,
    rounds: int = 1,
    depends: list[str] | None = None,
    phase: str = PHASE_CREATE,
) -> dict:
    """Critique loop: `role` does the task, `reviewer` critiques, `role` revises."""
    s = {
        "id": step_id,
        "kind": STEP_REVIEW,
        "role": role,
        "reviewer": reviewer,
        "task": task,
        "rounds": rounds,
        "phase": phase,
    }
    if depends:
        s["depends_on"] = depends
    return s


def _wf(slug: str, name: str, description: str, inputs: list[dict], steps: list[dict]) -> dict:
    return {
        "slug": slug,
        "name": name,
        "description": description,
        "version": 1,
        "inputs": inputs,
        "steps": steps,
    }


# Shared input bundles
_GOAL_AUD = [_inp("goal", "Campaign / initiative goal"), _inp("audience", "Target audience")]
_GOAL = [_inp("goal", "Goal / topic")]
_ACCOUNT = [_inp("account_name", "Account name"), _inp("goal", "Objective", required=False)]


MARKETING_WORKFLOW_SEEDS: list[dict] = [
    # ── Campaign & launch ───────────────────────────────────────────────────────
    _wf(
        "campaign_launch_full",
        "Full Campaign Launch",
        "Paid + organic campaign end-to-end with spend approval.",
        _GOAL_AUD + [_inp("budget", "Budget (INR)", required=False)],
        [
            _agent("brief", "marketing_director",
                   "Create campaign brief: goal={{goal}}, audience={{audience}}, budget={{budget}}."),
            _agent("research", "research_analyst",
                   "Market research for campaign. Context: {{brief.output}}", depends=["brief"]),
            _discussion(
                "discuss_angle",
                "What is the strongest campaign angle for {{goal}} targeting {{audience}}? "
                "Weigh positioning, hook, and channel fit. Research: {{research.output}}",
                ["campaign_manager", "content_writer", "brand_voice_specialist"],
                "campaign_manager",
                depends=["research"],
            ),
            _agent("plan", "campaign_manager",
                   "Structured campaign plan + channel mix. Agreed approach: {{discuss_angle.output}}. "
                   "Call out what still needs a real human's eyes before spend "
                   "(e.g. confirming creative looks right live, checking a physical placement).",
                   depends=["discuss_angle"]),
            _parallel("content_brand", [
                {"id": "copy", "role": "content_writer",
                 "task": "Core campaign copy and angles. Approach: {{discuss_angle.output}}"},
                {"id": "visuals", "role": "creative_designer",
                 "task": "Campaign visuals: social graphics + ad creatives. Brief: {{brief.output}}"},
                {"id": "voice", "role": "brand_voice_specialist",
                 "task": "Review brand alignment for campaign. Brief: {{brief.output}}"},
            ], depends=["plan"]),
            _review(
                "review_copy", "content_writer", "brand_voice_specialist",
                "Refine the campaign ad copy so it is on-brand and high-converting for {{goal}}. "
                "Draft copy: {{copy.output}}",
                depends=["content_brand"],
            ),
            _parallel("paid", [
                {"id": "meta", "role": "meta_ads_manager",
                 "task": "Meta ads structure + creative direction. Plan: {{plan.output}}"},
                {"id": "google", "role": "google_ads_manager",
                 "task": "Google ads structure + keywords. Plan: {{plan.output}}"},
            ], depends=["review_copy"]),
            _human_task(
                "field_check",
                "Final field verification before spend, based on the plan: {{plan.output}}",
                depends=["paid"],
            ),
            _approval("approve_spend", "Approve campaign spend: {{goal}}", depends=["field_check"]),
            _agent("report", "marketing_director",
                   "Synthesise launch package for the user. Plan: {{plan.output}}", depends=["approve_spend"]),
        ],
    ),
    _wf(
        "campaign_launch_organic_only",
        "Organic Campaign Launch",
        "No paid spend — SEO, content, social, email cadence.",
        _GOAL_AUD,
        [
            _agent("brief", "marketing_director", "Organic campaign brief: {{goal}} for {{audience}}."),
            _parallel("organic_core", [
                {"id": "seo", "role": "seo_specialist", "task": "Keyword + content gaps for {{goal}}."},
                {"id": "copy", "role": "content_writer", "task": "Organic content pack for {{goal}}."},
                {"id": "visuals", "role": "creative_designer",
                 "task": "Social graphics for organic campaign: {{goal}}. Match brand identity."},
            ], depends=["brief"]),
            _agent("social", "social_media_manager",
                   "Social publishing calendar. Content: {{copy.output}}", depends=["organic_core"]),
            _agent("email", "email_marketing_manager",
                   "Email cadence plan. Goal: {{goal}}", depends=["organic_core"]),
            _approval("approve_organic", "Approve organic campaign launch: {{goal}}",
                      depends=["social", "email"], risk="medium"),
            _agent("report", "marketing_director", "Organic launch summary.", depends=["approve_organic"]),
        ],
    ),
    _wf(
        "product_launch_30_day",
        "30-Day Product Launch",
        "New product/feature launch over 30 days.",
        _GOAL_AUD + [_inp("product", "Product name")],
        [
            _agent("research", "research_analyst", "Market landscape for {{product}}."),
            _agent("voice", "brand_voice_specialist", "Launch messaging guardrails for {{product}}.",
                   depends=["research"]),
            _parallel("content_visuals", [
                {"id": "content", "role": "content_writer",
                 "task": "Landing page + email + social drafts for {{product}}."},
                {"id": "visuals", "role": "creative_designer",
                 "task": "Launch visuals: hero image, social graphics, email header for {{product}}."},
            ], depends=["voice"]),
            _agent("calendar", "campaign_manager", "30-day launch calendar for {{product}}.",
                   depends=["content_visuals"]),
            _parallel("distribute", [
                {"id": "social", "role": "social_media_manager",
                 "task": "Adapt launch posts per platform. Copy: {{content.output}}"},
                {"id": "email", "role": "email_marketing_manager",
                 "task": "Launch email sequence ops plan."},
            ], depends=["calendar"]),
            _approval("approve_launch", "Approve product launch comms: {{product}}", depends=["distribute"]),
            _agent("report", "marketing_director", "Launch readiness report.", depends=["approve_launch"]),
        ],
    ),
    _wf(
        "flash_sale_weekend",
        "Flash Sale (Weekend)",
        "Short urgent promo — fast copy, ads, social.",
        _GOAL + [_inp("budget", "Ad budget (INR)")],
        [
            _agent("plan", "campaign_manager", "Weekend flash sale plan: {{goal}}, budget {{budget}}."),
            _parallel("copy_visuals", [
                {"id": "copy", "role": "content_writer", "task": "Urgency copy for flash sale: {{goal}}."},
                {"id": "visuals", "role": "creative_designer",
                 "task": "Flash sale graphics: bold, urgent, eye-catching. Goal: {{goal}}."},
            ], depends=["plan"]),
            _parallel("ads", [
                {"id": "meta", "role": "meta_ads_manager", "task": "Meta flash ad structure."},
                {"id": "google", "role": "google_ads_manager", "task": "Google flash ad structure."},
            ], depends=["copy_visuals"]),
            _agent("social", "social_media_manager", "Social blast queue for flash sale.",
                   depends=["copy_visuals"]),
            _approval("approve_flash", "Approve flash sale spend: {{goal}}", depends=["ads", "social"]),
        ],
    ),
    _wf(
        "campaign_post_mortem",
        "Campaign Post-Mortem",
        "After campaign ends — learnings and next steps.",
        [_inp("campaign_name", "Campaign name")],
        [
            _agent("performance", "campaign_manager", "Performance recap for {{campaign_name}}."),
            _agent("competitive", "research_analyst",
                   "Competitor moves during campaign.", depends=["performance"]),
            _agent("learnings", "marketing_director",
                   "Post-mortem + recommendations.", depends=["competitive"]),
            _approval("approve_postmortem", "Approve post-mortem findings: {{campaign_name}}",
                      depends=["learnings"], risk="low"),
        ],
    ),
    # ── Content & brand ───────────────────────────────────────────────────────
    _wf(
        "blog_to_everywhere",
        "Blog → Everywhere",
        "One blog post repurposed across channels.",
        _GOAL + [_inp("keyword", "Target keyword", required=False)],
        [
            _agent("keywords", "seo_specialist", "Keyword brief for {{goal}}."),
            _parallel("blog_visuals", [
                {"id": "blog", "role": "content_writer",
                 "task": "Full blog post. Keyword: {{keyword}}. SEO: {{keywords.output}}."},
                {"id": "header", "role": "creative_designer",
                 "task": "Blog header image for: {{goal}}. Professional, on-brand."},
            ], depends=["keywords"]),
            _agent("voice", "brand_voice_specialist", "Voice review of blog draft.",
                   depends=["blog_visuals"]),
            _parallel("distribute", [
                {"id": "social", "role": "social_media_manager",
                 "task": "Adapt blog for social platforms."},
                {"id": "social_graphics", "role": "creative_designer",
                 "task": "Social graphics (LinkedIn, Instagram, Twitter) for blog: {{goal}}."},
                {"id": "email", "role": "email_marketing_manager",
                 "task": "Email promo snippet for blog."},
            ], depends=["voice"]),
            _approval("approve_publish", "Approve publishing: {{goal}}", depends=["distribute"]),
        ],
    ),
    _wf(
        "weekly_content_calendar",
        "Weekly Content Calendar",
        "Plan a week of content across channels.",
        [_inp("weeks", "Weeks to plan", required=False)],
        [
            _agent("themes", "marketing_director", "Weekly content themes and priorities."),
            _agent("calendar", "content_writer", "Content calendar for {{weeks}} weeks.",
                   depends=["themes"]),
            _agent("social", "social_media_manager", "Social slots for calendar.",
                   depends=["calendar"]),
            _agent("seo", "seo_specialist", "SEO topic priorities for calendar.",
                   depends=["calendar"]),
            _approval("approve_calendar", "Approve weekly content calendar",
                      depends=["social", "seo"], risk="low"),
        ],
    ),
    _wf(
        "brand_voice_refresh",
        "Brand Voice Refresh",
        "Update how the company sounds.",
        [_inp("company_name", "Company name"), _inp("audience", "Primary audience")],
        [
            _agent("competitive", "research_analyst",
                   "Competitor voice scan for {{company_name}}."),
            _agent("guide", "brand_voice_specialist",
                   "Updated brand voice guide.", depends=["competitive"]),
            _agent("samples", "content_writer",
                   "Sample rewrites using new voice.", depends=["guide"]),
            _approval("approve_voice", "Approve brand voice update", depends=["samples"], risk="medium"),
        ],
    ),
    _wf(
        "case_study_pipeline",
        "Case Study Pipeline",
        "Customer story → content → distribution.",
        [_inp("client_name", "Client name"), _inp("goal", "Story angle")],
        [
            _agent("context", "account_manager", "Account context for {{client_name}}."),
            _agent("study", "content_writer", "Case study draft. Context: {{context.output}}.",
                   depends=["context"]),
            _agent("voice", "brand_voice_specialist", "Review case study tone.", depends=["study"]),
            _agent("social", "social_media_manager", "Social posts for case study.",
                   depends=["voice"]),
            _approval("approve_case", "Approve case study publish: {{client_name}}", depends=["social"]),
        ],
    ),
    # ── SEO ───────────────────────────────────────────────────────────────────
    _wf(
        "seo_audit_monthly",
        "Monthly SEO Audit",
        "Organic health check + content gaps.",
        [_inp("domain", "Domain or site", required=False)],
        [
            _agent("audit", "seo_specialist", "SEO audit for {{domain}}."),
            _agent("briefs", "content_writer", "Content briefs from gaps: {{audit.output}}.",
                   depends=["audit"]),
            _agent("priorities", "marketing_director", "SEO priority recommendations.",
                   depends=["briefs"]),
            _approval("approve_seo_audit", "Approve SEO audit priorities: {{domain}}",
                      depends=["priorities"], risk="low"),
        ],
    ),
    _wf(
        "keyword_to_ranking",
        "Keyword → Ranking",
        "Target one keyword with content + distribution.",
        [_inp("keyword", "Target keyword"), _inp("goal", "Business goal", required=False)],
        [
            _agent("research", "seo_specialist", "Keyword research for {{keyword}}."),
            _agent("article", "content_writer", "SEO article for {{keyword}}.",
                   depends=["research"]),
            _agent("distribute", "social_media_manager", "Distribution plan for article.",
                   depends=["article"]),
            _agent("track", "seo_specialist", "Ranking tracking plan.", depends=["distribute"]),
            _approval("approve_keyword_article", "Approve article + distribution: {{keyword}}",
                      depends=["track"], risk="medium"),
        ],
    ),
    # ── Paid ads ──────────────────────────────────────────────────────────────
    _wf(
        "meta_ads_setup",
        "Meta Ads Setup",
        "Facebook/Instagram campaign structure with creatives.",
        _GOAL_AUD + [_inp("budget", "Budget (INR)")],
        [
            _agent("brief", "campaign_manager", "Meta campaign brief: {{goal}}."),
            _agent("audience", "research_analyst", "Audience insights.", depends=["brief"]),
            _agent("structure", "meta_ads_manager", "Ad set structure.", depends=["audience"]),
            _parallel("creatives", [
                {"id": "copy", "role": "content_writer", "task": "Meta ad copy variants."},
                {"id": "visuals", "role": "creative_designer",
                 "task": "Meta ad creatives: 2-3 A/B variations (1080x1080 feed, 1080x1920 stories)."},
            ], depends=["structure"]),
            _approval("approve_meta", "Approve Meta ads: {{goal}}", depends=["creatives"]),
        ],
    ),
    _wf(
        "google_ads_setup",
        "Google Ads Setup",
        "Search/Display campaign structure with display creatives.",
        _GOAL_AUD + [_inp("budget", "Budget (INR)")],
        [
            _agent("brief", "campaign_manager", "Google campaign brief: {{goal}}."),
            _agent("keywords", "seo_specialist", "Keyword clusters.", depends=["brief"]),
            _agent("structure", "google_ads_manager", "Campaign structure.", depends=["keywords"]),
            _parallel("creatives", [
                {"id": "copy", "role": "content_writer", "task": "Google ad copy."},
                {"id": "display", "role": "creative_designer",
                 "task": "Google Display ad creatives: responsive banners (1200x628)."},
            ], depends=["structure"]),
            _approval("approve_google", "Approve Google ads: {{goal}}", depends=["creatives"]),
        ],
    ),
    _wf(
        "ads_optimize_weekly",
        "Weekly Ads Optimization",
        "Review and optimise live paid campaigns.",
        [_inp("goal", "Focus (e.g. lower CPA)", required=False)],
        [
            _agent("overview", "campaign_manager", "Cross-channel performance overview."),
            _parallel("channels", [
                {"id": "meta", "role": "meta_ads_manager", "task": "Meta optimisation recommendations."},
                {"id": "google", "role": "google_ads_manager", "task": "Google optimisation recommendations."},
            ], depends=["overview"]),
            _approval("approve_changes", "Approve budget/bid changes", depends=["channels"], risk="high"),
        ],
    ),
    # ── Email ─────────────────────────────────────────────────────────────────
    _wf(
        "email_nurture_series",
        "Email Nurture Series",
        "Segmentation + copy + send plan.",
        _GOAL + [_inp("audience", "Audience segment")],
        [
            _agent("segments", "email_marketing_manager", "Segments for {{goal}}."),
            _agent("copy", "content_writer", "Nurture email sequence copy.", depends=["segments"]),
            _agent("ops", "email_marketing_manager",
                   "Automation flow + cadence. Copy ready: {{copy.output}}", depends=["copy"]),
            _approval("approve_send", "Approve email nurture send: {{goal}}", depends=["ops"]),
        ],
    ),
    _wf(
        "newsletter_weekly",
        "Weekly Newsletter",
        "Curate, write, schedule newsletter.",
        [_inp("theme", "Newsletter theme", required=False)],
        [
            _agent("trends", "research_analyst", "Relevant trends for newsletter theme {{theme}}."),
            _agent("draft", "content_writer", "Newsletter draft.", depends=["trends"]),
            _agent("voice", "brand_voice_specialist", "Tone check.", depends=["draft"]),
            _agent("schedule", "email_marketing_manager", "Segment + schedule plan.",
                   depends=["voice"]),
            _approval("approve_newsletter", "Approve newsletter send", depends=["schedule"]),
        ],
    ),
    # ── Social ────────────────────────────────────────────────────────────────
    _wf(
        "social_weekly_publish",
        "Weekly Social Publish",
        "Draft → visuals → adapt → queue → approve.",
        [_inp("theme", "Weekly theme")],
        [
            _agent("drafts", "content_writer", "Social post drafts for theme: {{theme}}."),
            _agent("visuals", "creative_designer",
                   "Social graphics for weekly posts. Theme: {{theme}}. "
                   "Generate one image per platform (LinkedIn, Instagram, Twitter).",
                   depends=["drafts"]),
            _agent("queue", "social_media_manager",
                   "Platform-adapted posting queue with visuals.", depends=["visuals"]),
            _approval("approve_social", "Approve weekly social posts: {{theme}}", depends=["queue"]),
        ],
    ),
    _wf(
        "social_post_with_media",
        "Social Post with Image/Video",
        "Create a social post with visual media (image or video) — full pipeline.",
        [_inp("topic", "Post topic/message"),
         _inp("platforms", "Platforms (LinkedIn, Instagram, etc.)", required=False),
         _inp("media_type", "Media type: image, video, or carousel", required=False)],
        [
            _agent("copy", "content_writer",
                   "Write social post copy for: {{topic}}. Platforms: {{platforms}}. Human tone, no AI fluff."),
            _agent("visuals", "creative_designer",
                   "Create {{media_type}} for social post about: {{topic}}. "
                   "Platforms: {{platforms}}. Match brand identity. Generate actual image(s).",
                   depends=["copy"]),
            _agent("adapt", "social_media_manager",
                   "Adapt post for each platform. Copy: {{copy.output}}. Visuals ready.",
                   depends=["visuals"]),
            _approval("approve_post", "Approve social post: {{topic}}", depends=["adapt"]),
        ],
    ),
    _wf(
        "thought_leadership_linkedin",
        "LinkedIn Thought Leadership",
        "Founder/brand LinkedIn presence with visuals.",
        _GOAL + [_inp("author", "Author name", required=False)],
        [
            _agent("trends", "research_analyst", "Trending topics for thought leadership."),
            _agent("posts", "content_writer", "LinkedIn post drafts.", depends=["trends"]),
            _parallel("polish", [
                {"id": "voice", "role": "brand_voice_specialist", "task": "Voice polish."},
                {"id": "visuals", "role": "creative_designer",
                 "task": "LinkedIn graphics/carousels for thought leadership posts. Professional style."},
            ], depends=["posts"]),
            _agent("queue", "social_media_manager", "LinkedIn-ready queue.", depends=["polish"]),
            _approval("approve_linkedin", "Approve LinkedIn posts", depends=["queue"]),
        ],
    ),
    # ── Account ───────────────────────────────────────────────────────────────
    _wf(
        "key_account_renewal",
        "Key Account Renewal",
        "Retention campaign for renewing account.",
        _ACCOUNT + [_inp("renewal_date", "Renewal date")],
        [
            _agent("health", "account_manager", "Health + churn risk for {{account_name}}."),
            _agent("content", "content_writer", "Value recap content.", depends=["health"]),
            _agent("campaign", "campaign_manager", "Renewal campaign plan.", depends=["health"]),
            _agent("email", "email_marketing_manager", "Renewal email track.", depends=["campaign"]),
            _agent("qbr", "account_manager", "QBR outline.", depends=["email"]),
            _agent("summary", "marketing_director", "Executive renewal summary.",
                   depends=["qbr"]),
            _approval("approve_renewal", "Approve renewal comms: {{account_name}}", depends=["summary"]),
        ],
    ),
    _wf(
        "account_expansion_play",
        "Account Expansion Play",
        "Upsell/cross-sell marketing play.",
        _ACCOUNT + [_inp("expansion_goal", "Expansion goal")],
        [
            _agent("map", "account_manager", "Stakeholder map for {{account_name}}."),
            _agent("research", "research_analyst", "Whitespace research.", depends=["map"]),
            _agent("play", "account_manager", "Expansion marketing play.", depends=["research"]),
            _agent("campaign", "campaign_manager", "Targeted campaign brief.", depends=["play"]),
            _agent("proof", "content_writer", "Proof points content.", depends=["play"]),
            _approval("approve_expansion", "Approve expansion campaign: {{account_name}}",
                      depends=["campaign", "proof"]),
        ],
    ),
]
