"""Quinn - Social Media Manager.

Owns organic social publishing: platform adaptation, posting calendars,
queues, hashtag strategy, engagement playbooks, and live post scheduling.
Blake writes post copy; Quinn turns it into platform-ready posts and routes
live publishes through human approval.
"""

from __future__ import annotations

import re


from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.marketing.content_base import ContentBaseAgent
from app.agents.marketing.quinn_prompt import DELEGATED_SUFFIX, SPECIALTY_BRIEF
from app.core.logger import get_logger

log = get_logger(__name__)

_SOCIAL_PLATFORMS = ("linkedin", "instagram", "facebook", "twitter", "tiktok")
#: The channels Quinn runs today. Instagram, Facebook and TikTok are still recognised (so a
#: request naming them gets a clear answer) but not offered: the product promotes on LinkedIn
#: and X. Widen this to bring a channel back.
ACTIVE_PLATFORMS = ("linkedin", "twitter")
_NOT_RUN = ("Only LinkedIn and X are set up right now - Instagram, Facebook and TikTok are not. "
            "Say so plainly and offer the post for LinkedIn or X instead.")
#: A holding reply ("I don't have a confirmed price - I'll check") reached a week's
#: Approve-all card as a tweet. It is an answer to a person, never a caption.
_NOT_A_POST = ("That copy is a holding reply, not a post - nothing was queued for it. Write "
               "the post from what is on file, or tell the founder which fact is missing.")

#: News is written from the founder's facts. A transition post went out of the content-first
#: brief saying where the account had gone but not where the old project now lives, nor what
#: the company does - the two things a follower of the old account needs.
_NEWS_BRIEF = (
    "THIS POST IS THE FOUNDER'S NEWS, IN THE FOUNDER'S FACTS. Read their request for what "
    "changed. If it changes something people followed us for - a project that moved, a name "
    "that changed, a new direction - the first thing those people learn is where that thing "
    "is now, with every address the founder gave for it. Then say what this company is now: "
    "one plain sentence of what the product does for a reader, from the company's own "
    "sources - and let that sentence carry what SETS US APART, below, so the news also says "
    "why we are worth following. Never name or compare a competitor. End on the link to our "
    "own site. Nothing else - no feature list, no figures, "
    "no claim that the request and the sources do not hold. The lengths above are ceilings "
    "for this post, not targets: say it and stop. One post per platform unless the founder "
    "asked for more.\n")

#: An introduction is the company's own story, told in its own words. Written without this,
#: one opened on the company's name and a category label ("Meet X: an AI-driven ...
#: platform"), while the site it was read from leads with the reader's problem in one line
#: and names who does each job.
_INTRO_BRIEF = (
    "THIS POST INTRODUCES THE COMPANY. Tell it the way the company's own site does - THE "
    "SITE'S OWN WORDS above hold what it sells at heart, how it is organised, its lines, its "
    "team and its offer. Open with the problem or the line the site leads with, never with a "
    "category label: the strategy's category says which box we are filed in, not what a "
    "reader meets first, and 'Meet X, an AI-driven ... platform' is the opening every rival "
    "has. The post carries the site's core idea - what it sells at heart and how it differs - "
    "and, where the site describes how it is organised, that shape, never a bare list of "
    "deliverables. Its spine is what SETS US APART, below: a reader who knows the alternatives "
    "comes away knowing what we do that they do not - shown through what we do, never by "
    "naming or comparing a competitor. Then make it concrete: what "
    "actually happens for the reader, and who does it, by the names and jobs the site gives. "
    "End on the offer exactly as the site states it, when it states one, and the link to our "
    "own site. Quote the site's lines where they say it best; never add a claim they do not "
    "make. The lengths above are ceilings. One post per platform unless the founder asked "
    "for more.\n")

#: A string shaped like a file is a claim that the file exists.
_FILENAME_RE = re.compile(
    r"\S+\.(jpg|jpeg|png|gif|webp|svg|mp4|mov|pdf)\b", re.IGNORECASE)


def name_no_invented_files(media: str, real_assets: list[dict]) -> str:
    """Let the queue say what visual is NEEDED, never that one already exists.

    A posting queue is a PLAN, and its media column is written by the model as free text.
    Asked for an Instagram post with an image, it filled that column with
    'agentra_ai_department_image.jpg' - a filename for a file nobody had made, in a row
    marked ready, next to a post that could not be published without it. The founder read
    a queue that looked complete and had no image in it.

    Quinn cannot generate images at all, so in her hands EVERY filename here is invented
    unless it names an asset actually produced in this run. Rewriting it to what it is -
    a visual still to be made - keeps the plan useful and stops it claiming work that has
    not happened.
    """
    text = (media or "").strip()
    if not text or not _FILENAME_RE.search(text):
        return text
    known = {str(a.get("asset_id") or "") for a in (real_assets or [])}
    known |= {str(a.get("url") or "") for a in (real_assets or [])}
    if any(k and k in text for k in known):
        return text
    return _FILENAME_RE.sub("(visual still to be created)", text)


class SocialMediaManager(ContentBaseAgent):

    ROLE = "social_media_manager"

    def _specialty_brief(self) -> str:
        return SPECIALTY_BRIEF

    def _delegated_task_suffix(self) -> str:
        return DELEGATED_SUFFIX

    def _connected_platforms(self) -> list[str]:
        out: list[str] = []
        if self.provider_connected("linkedin"):
            out.append("LinkedIn")
        if self.provider_connected("instagram"):
            out.append("Instagram")
        if self.provider_connected("facebook"):
            out.append("Facebook")
        if self.provider_connected("twitter"):
            out.append("X/Twitter")
        if self.provider_connected("tiktok"):
            out.append("TikTok")
        if self.provider_connected("canva"):
            out.append("Canva")
        return out

    def _role_status_extra(self) -> str:
        connected = self._connected_platforms()
        if connected:
            parts = [f"connected: {', '.join(connected)}"]
        else:
            # Not connected describes the LIVE feed and says nothing about the record.
            # Said alone it was read as "there is nothing", and a founder asking who
            # commented about pricing was told we could not know - while the comment sat
            # in the table, tagged, with a lead already built from it. The count is what
            # stops that: it is either zero, and the plain answer is right, or it is not,
            # and the work is there to be reported.
            parts = ["no social accounts connected - nothing NEW can arrive until one is; "
                     "connect LinkedIn or Meta for IG/FB"]
            waiting = self._interactions_on_file()
            if waiting:
                parts.append(f"BUT {waiting} comment/DM record(s) already on file from "
                             f"earlier - report those when asked rather than saying we "
                             f"have nothing")
        try:
            rows = self._cached_mem("social_hint", lambda: self._memory.search(
                self.company_id, "social posts LinkedIn Instagram", limit=1))
            if rows:
                parts.append("draft social copy on file")
        except Exception:
            pass
        return ", ".join(parts)

    def _interactions_on_file(self) -> int:
        """How many comments and DMs are recorded, whatever is connected today.

        Cheap and deliberately blunt: the only thing the caller needs is whether the
        record is empty, because that is the difference between "we have nothing" being
        true and being a way of hiding work that was already done.
        """
        try:
            from app.db.client import supabase

            rows = (supabase.table("social_interactions").select("id")
                    .eq("company_id", self.company_id)
                    .limit(50).execute().data) or []
            return len(rows)
        except Exception:
            return 0

    def _extra_llm_context(self, recall_query: str) -> str:
        # Social posts and community replies are customer-facing, so they carry the company
        # strategy (category + worldview) first, then the voice and any existing copy to
        # adapt - the positioning is what stops a post reading like generic brand filler.
        parts: list[str] = []
        bp = self._brand_profile_block()
        if bp:
            parts.append(bp.strip())
        try:
            from app.services.content.ended import is_refusal, passed_dates
            rows = self._memory.search(
                self.company_id, "social posts LinkedIn Instagram copy hashtags", limit=2)
            lines = [c for c in ((r.get("content") or "").strip()[:MEM_SNIPPET_CHARS] for r in (rows or []))
                     if c and not is_refusal(c) and not passed_dates(c)]
            if lines:
                # Earlier copy for its angles, not its claims: "adapt - do not rewrite" carried an
                # ended offer and a delivery promise into new posts as if they were current.
                parts.append("EARLIER SOCIAL COPY (adapt its angles - do not rewrite from scratch; "
                             "it is not a source of facts: an offer, price, date or delivery promise in "
                             "it is used only when the company's facts state it today):\n"
                             + "\n".join(f"- {c}" for c in lines))
        except Exception:
            pass
        voice = self._brand_voice_snippet()
        if voice:
            parts.append(voice)
        return "\n\n".join(parts)

    def _product_fact_sources(self) -> str:
        """Facts we may assert on a public reply — never our own earlier drafts.

        Measured live: an invented 'Slack integration' reply was saved to memory,
        then handed back as CONTEXT on the next turn, so the gate treated Slack
        as on file and let the same lie through.
        """
        return "\n".join(
            p.strip() for p in (
                self._brand_profile_block() or "",
                self._brand_voice_snippet() or "",
            ) if p and p.strip()
        )

    def _llm_json_ctx(self, instruction: str, evidence: str = "", **kwargs):
        reply_comment = kwargs.pop("reply_comment", None)
        blob = f"{self._task or ''} {instruction}"
        from app.agents.marketing.reply_claims import (
            comment_from_task, gate_payload, looks_like_reply_work,
        )
        # The critic grades voice. Live it "improved" a reply by adding a Slack
        # integration example we do not have. Skip it on community work.
        if looks_like_reply_work(blob):
            kwargs["critique_copy"] = False
        data = super()._llm_json_ctx(instruction, evidence, **kwargs)
        if looks_like_reply_work(blob):
            # Gate against the comment, not the instruction. The prompt itself
            # says "never invent a price" — treating that as the comment turned
            # a Slack question into a price hold.
            comment = (reply_comment if reply_comment is not None else
                       comment_from_task(self._task or "") or (self._task or ""))
            data = gate_payload(comment, data, self._product_fact_sources())
        return data

    def _capability_families(self) -> dict:
        """Group the 15 social tools by the JOB, open the family the task needs, keep the
        rest one open_toolkit call away. Matched on what the founder asked for, not tool
        names; a tool that does two jobs (the engagement playbook plans AND guides replies)
        is listed in both so scoping never hides it."""
        return {
            "STRATEGY": (
                "deciding what to post and where - the social strategy, the posting "
                "calendar, hashtags, trends worth riding, what rivals are publishing and "
                "what is working for them, influencers to work with, and the engagement "
                "playbook",
                ("social_strategy", "social_publishing_calendar", "hashtag_strategy",
                 "trend_analyzer", "competitor_post_teardown", "influencer_discovery",
                 "engagement_playbook"),
            ),
            "PRODUCE": (
                "turning content into platform-ready posts and getting them out - adapt "
                "copy per platform, GET THE IMAGE for a post, build the publish queue, "
                "plan a cross-platform rollout, recycle evergreen copy by category, and "
                "schedule a post (through approval)",
                ("adapt_posts_for_platforms", "request_image", "posting_queue", "cross_post_rollout",
                 "schedule_social_post", "submit_campaign_for_approval",
                 "evergreen_recycle"),
            ),
            "ENGAGE": (
                "listening to and replying in the community - sweep comments AND "
                "Instagram/Facebook DMs into a safe / escalate / ignore inbox, pull "
                "name/email/phone from those messages onto a contacts sheet, check "
                "where we were tagged, draft a reply in brand voice, scan one post's "
                "comments for risk, post an approved reply",
                ("community_sweep", "check_mentions", "community_reply", "crisis_monitor",
                 "reply_on_linkedin", "engagement_playbook"),
            ),
            "REPORT": (
                "measuring social - the organic health snapshot and the founder-facing "
                "report from what actually went out",
                ("social_performance_snapshot", "social_report"),
            ),
        }

    def _extra_tools(self) -> list:
        return [
            tool(
                "social_publishing_calendar",
                "Build an operational social posting calendar: platform, date/time slot, post theme, "
                "content source, and asset needs. Times come from published posts on file, or an "
                "unmeasured plan — never an invented 10am peak. Also answers cadence / best-time "
                "asks with that same honest card. Exports calendar CSV/xlsx when a week is asked.",
                {
                    "weeks": {"type": "string", "description": "e.g. 2, 4"},
                    "platforms": {"type": "array", "items": {"type": "string"},
                                  "description": "LinkedIn, Instagram, Facebook, Twitter/X"},
                    "themes": {"type": "array", "items": {"type": "string"}},
                    "frequency": {"type": "string", "description": "e.g. daily, 3x/week"},
                },
                ["weeks"],
            ),
            tool(
                "adapt_posts_for_platforms",
                "Adapt source copy for each platform: char limits, tone tweaks, hashtags, "
                "format (carousel/reel/text), and CTA. Does NOT invent new campaigns - "
                "uses Blake's drafts or company memory when the founder did not paste copy. "
                "Never ask them to paste first. A missing Instagram image is a note, not a "
                "reason to skip the caption. Exports adapted posts CSV/xlsx.",
                {
                    "source_topic": {"type": "string"},
                    "platforms": {"type": "array", "items": {"type": "string"}},
                    "source_copy": {"type": "string", "description": "Optional - else pulled from memory"},
                    "target_length": {"type": "integer",
                                      "description": "Characters per post, ONLY when the "
                                                     "founder named a length or asked for "
                                                     "longer or shorter posts. Their number "
                                                     "beats our default. Leave unset "
                                                     "otherwise - do not guess one."},
                    "announcement": {"type": "boolean",
                                     "description": "true when the post IS our news - a launch, "
                                                    "a first post on a new account, something "
                                                    "that just went live. Then the post opens "
                                                    "with what we are and what happened, "
                                                    "instead of with the industry."},
                    "posts_per_platform": {
                        "type": "integer",
                        "description": "How many DIFFERENT posts to write for each platform "
                                       "named. Set it only when the founder asked for more "
                                       "than one - one per platform is what nearly every "
                                       "request means, and extra posts nobody asked for "
                                       "cost them review time.",
                    },
                },
                [],
            ),
            tool(
                "request_image",
                "Get the branded image for a post you have written. Goes straight to the "
                "creative designer with your exact words - no plan, no hand-off, no "
                "summary in between - and returns the asset id to attach to the post. "
                "Use it whenever a post needs a picture; you no longer have to hand the "
                "whole request to the director to get one.",
                {
                    "headline": {"type": "string",
                                 "description": "The exact words for the image. Two short "
                                                "lines, separated by a newline, reads best. "
                                                "This is NOT the post copy - it is the line "
                                                "on the picture. English, unless the founder "
                                                "asked for Hindi or Hinglish copy."},
                    "subline": {"type": "string",
                                "description": "One supporting line. Say something concrete "
                                               "in the company's own language."},
                    "post_copy": {"type": "string",
                                  "description": "The finished caption this image accompanies. "
                                                 "The designer uses its subject and claim "
                                                 "to choose a relevant visual."},
                    "platform": {"type": "string",
                                 "description": "linkedin, twitter, instagram - decides the "
                                                "dimensions."},
                    "request": {"type": "string",
                                "description": "The FOUNDER's own words about the PICTURE, "
                                               "if they said any - 'a real photo behind the "
                                               "words', 'no picture, just type'. Leave out "
                                               "otherwise; asking for a graphic says nothing "
                                               "about what should be in it."},
                    "style_from": {"type": "string",
                                   "description": "Asset id of an approved creative to "
                                                  "match, so a set of posts looks like a set."},
                },
                ["headline", "platform"],
            ),
            tool(
                "posting_queue",
                "Build a ready-to-publish queue: platform, copy, media notes, scheduled time, "
                "status (draft/ready/blocked). Exports queue CSV/xlsx.",
                {
                    "campaign": {"type": "string", "description": "e.g. product launch, thought leadership"},
                    "posts_count": {"type": "string", "description": "e.g. 5, 10"},
                },
                ["campaign"],
            ),
            tool(
                "evergreen_recycle",
                "Sort copy already on file into SocialBee-style categories "
                "(educational, promo, proof, culture, engagement, curated) and "
                "queue a recycle after a rest period. Does not invent posts. "
                "Does not publish. Empty library → say so.",
                {
                    "recycle_after_days": {
                        "type": "integer",
                        "description": "Days to rest a published post before recycling. Default 21.",
                    },
                },
                [],
            ),
            tool(
                "hashtag_strategy",
                "Platform-specific hashtag sets: branded, niche, trending-safe, and banned tags. "
                "Exports hashtag matrix CSV/xlsx.",
                {
                    "topic": {"type": "string"},
                    "platforms": {"type": "array", "items": {"type": "string"}},
                    "geo": {"type": "string"},
                },
                ["topic"],
            ),
            tool(
                "engagement_playbook",
                "Engagement plan: comment prompts, reply templates, escalation rules, "
                "and community tone. Exports playbook CSV/xlsx. Do NOT use this when the "
                "founder asked you to draft one specific comment reply — use community_reply.",
                {
                    "platforms": {"type": "array", "items": {"type": "string"}},
                    "goal": {"type": "string", "description": "e.g. grow followers, drive traffic"},
                },
                ["goal"],
            ),
            tool(
                "cross_post_rollout",
                "Plan multi-platform rollout for one piece of content: stagger order, "
                "platform-specific hooks, and timing. Exports rollout plan CSV/xlsx.",
                {
                    "content_title": {"type": "string"},
                    "platforms": {"type": "array", "items": {"type": "string"}},
                    "launch_date": {"type": "string"},
                },
                ["content_title", "platforms"],
            ),
            tool(
                "social_performance_snapshot",
                "Summarise organic social health: reach, engagement rate, top posts, "
                "underperformers, and next actions. Uses connected platforms when available; "
                "otherwise a tracking template. Exports snapshot CSV/xlsx.",
                {
                    "period": {"type": "string", "description": "e.g. last 30 days"},
                    "platforms": {"type": "array", "items": {"type": "string"}},
                },
                ["period"],
            ),
            tool(
                "schedule_social_post",
                "Request approval to publish or schedule ONE social post on LinkedIn, Instagram, "
                "Facebook, or Twitter/X. For a week plan / multiple days of posts, use "
                "submit_campaign_for_approval instead (one Approve-all card). "
                "INSTAGRAM REQUIRES AN IMAGE - pass the asset_id of a generated visual, or ask "
                "Jordan (creative_designer) for one first; the API has no text-only post there.",
                {
                    "platform": {"type": "string", "description": "linkedin, instagram, facebook, twitter"},
                    "post_copy": {"type": "string"},
                    "scheduled_at": {"type": "string",
                                     "description": "YYYY-MM-DDTHH:MM on the company's own clock, "
                                                    "or 'asap' for the next good slot"},
                    "asset_id": {"type": "string",
                                 "description": "Id of an image Jordan generated. The real "
                                                "picture that gets posted - required for "
                                                "Instagram, optional elsewhere."},
                    "media_notes": {"type": "string", "description": "notes about media, NOT the media itself"},
                    "campaign": {"type": "string"},
                },
                ["platform", "post_copy"],
            ),
            tool(
                "submit_campaign_for_approval",
                "Submit a BATCH of social posts (e.g. a 1-week LinkedIn + Instagram calendar) "
                "as ONE approval. The founder reviews/edits once and hits Approve all — posts "
                "then go out on their scheduled dates without daily re-approval. Prefer this "
                "over schedule_social_post whenever there are 2+ dated posts. Instagram slots "
                "need asset_id or they are skipped with a note.",
                {
                    "campaign": {"type": "string",
                                 "description": "Short name, e.g. reputation recovery week"},
                    "posts": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "platform": {"type": "string"},
                                "post_copy": {"type": "string"},
                                "scheduled_at": {"type": "string",
                                                 "description": "YYYY-MM-DDTHH:MM on the company's "
                                                                "own clock, or 'asap'"},
                                "asset_id": {"type": "string"},
                                "title": {"type": "string"},
                            },
                            "required": ["platform", "post_copy", "scheduled_at"],
                        },
                        "description": "Every post in the campaign, one object per slot",
                    },
                },
                ["campaign", "posts"],
            ),
            tool(
                "social_strategy",
                "Decide the social strategy for a goal: which platforms to be on, the audience and "
                "content angle for each, and the posting rhythm - matched to where this company's "
                "buyers actually are (a B2B tool leans LinkedIn, not TikTok). A proposal for the "
                "founder to confirm, not measured fact.",
                {"goal": {"type": "string"}, "audience": {"type": "string"},
                 "platforms": {"type": "array", "items": {"type": "string"}, "description": "Optional, else recommended"}},
                ["goal"],
            ),
            tool(
                "community_reply",
                "Draft a reply to a real comment or DM, in the brand voice - answering the question "
                "honestly, not deflecting. Paste the actual message when you have it. If the founder "
                "only described the comment (pricing, Slack, a complaint) without pasting it, still "
                "draft for that topic - do not ask them to paste first. For a product/feature "
                "question it says what's true, and flags anything it can't confirm rather than "
                "promising a feature that may not exist.",
                {"message": {"type": "string", "description": "The comment/DM, or the founder's description of it"},
                 "platform": {"type": "string"}, "context": {"type": "string", "description": "Optional context"}},
                [],
            ),
            tool(
                "trend_analyzer",
                "Find what's actually trending in the niche right now - from live research and any "
                "tracked competitor movements - and suggest which trends this brand should post "
                "about, with the angle. Grounds each suggestion in a real trend, not a guess; if "
                "nothing relevant is trending it says so rather than inventing a bandwagon.",
                {"niche": {"type": "string"}, "platform": {"type": "string"}},
                ["niche"],
            ),
            tool(
                "competitor_post_teardown",
                "Read what named competitors actually PUBLISH and turn it into what we "
                "should post. Covers what they return to, how their pieces open, whether "
                "they lead with their product or the reader's world, and anything of "
                "theirs that visibly got picked up elsewhere - then the angle they are "
                "leaving open for us.\n"
                "It does NOT read their engagement: we have no access to their analytics, "
                "so there are no like counts here and it says so rather than estimating "
                "any. Defaults to the competitors already on file.",
                {"competitors": {"type": "array", "items": {"type": "string"},
                                 "description": "Leave empty to use the ones on file"},
                 "platform": {"type": "string", "description": "linkedin, twitter, ..."}},
                [],
            ),
            tool(
                "social_report",
                "The social report for the founder, grounded in what actually happened: how many "
                "posts went out and were scheduled this period, by platform and status, plus "
                "engagement pulled from LinkedIn comments where a post is given. Recommendations "
                "based on the real activity. Reach/follower analytics are stated as unavailable "
                "(the platform APIs don't expose them) rather than filled with invented numbers.",
                {"period_days": {"type": "integer", "description": "Window, default 7"}},
                [],
            ),
            tool(
                "crisis_monitor",
                "Read the real comments on a LinkedIn post and flag anything that needs attention - "
                "negative sentiment, complaints, hard questions, PR risk - with a suggested "
                "response for each. Pulls actual comments via the connected LinkedIn account, so "
                "this is real community listening, not a guess. Give the post URL or its URN.",
                {"post_url": {"type": "string", "description": "LinkedIn post URL or urn:li:activity:... / urn:li:share:..."},
                 "max": {"type": "integer", "description": "How many comments to pull, default 50"}},
                ["post_url"],
            ),
            tool(
                "community_sweep",
                "Go through recent posts AND Instagram/Facebook DMs on every connected "
                "platform. Returns a Sprout-shaped inbox: safe drafts, escalate (needs a "
                "person), ignore (spam / no reply). Pulls name/email/phone out of those "
                "messages onto a contacts spreadsheet when anyone left a way to reach "
                "them. Chat does not auto-post — safe items stay drafts. LinkedIn DMs "
                "cannot be read (no messaging API). Never invent comments when a "
                "platform is not connected; name it and include waiting drafts already "
                "on file.",
                {"platforms": {"type": "array", "items": {"type": "string"},
                               "description": "Optional - defaults to all connected."},
                 "auto_reply": {"type": "boolean",
                                "description": "True only to post safe replies now. "
                                               "Default false — drafts in the inbox."}},
                [],
            ),
            tool(
                "check_mentions",
                "Find posts where someone tagged US - which the comment sweep never sees, "
                "because that only reads our own posts. Brings back what was said with a "
                "suggested reply; nothing is posted. Instagram and Facebook only: LinkedIn "
                "has no mentions API.",
                {"platforms": {"type": "array", "items": {"type": "string"}}},
                [],
            ),
            tool(
                "reply_on_linkedin",
                "Post a reply to a LinkedIn comment - through human approval, never directly. Pair "
                "with community_reply to draft the text first. Creates an approval the founder "
                "confirms before anything goes live; nothing is posted by this tool itself.",
                {"comment_urn": {"type": "string", "description": "The comment/post URN to reply under"},
                 "reply_text": {"type": "string"}},
                ["comment_urn", "reply_text"],
            ),
            tool(
                "influencer_discovery",
                "Find real influencers, creators, podcasts and communities in a niche that could "
                "amplify the brand - via live research, with why each fits and how to approach. "
                "Returns real, findable names, never invented handles; says when the research is "
                "thin rather than padding the list.",
                {"niche": {"type": "string"}, "platform": {"type": "string"},
                 "audience": {"type": "string"}},
                ["niche"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "social_publishing_calendar": self._social_publishing_calendar,
            "adapt_posts_for_platforms": self._adapt_posts_for_platforms,
            "request_image": self._request_image,
            "posting_queue": self._posting_queue,
            "evergreen_recycle": self._evergreen_recycle,
            "hashtag_strategy": self._hashtag_strategy,
            "engagement_playbook": self._engagement_playbook,
            "cross_post_rollout": self._cross_post_rollout,
            "social_performance_snapshot": self._social_performance_snapshot,
            "schedule_social_post": self._schedule_social_post,
            "submit_campaign_for_approval": self._submit_campaign_for_approval,
            "social_strategy": self._social_strategy,
            "community_reply": self._community_reply,
            "trend_analyzer": self._trend_analyzer,
            "competitor_post_teardown": self._competitor_post_teardown,
            "influencer_discovery": self._influencer_discovery,
            "crisis_monitor": self._crisis_monitor,
            "reply_on_linkedin": self._reply_on_linkedin,
            "community_sweep": self._community_sweep,
            "check_mentions": self._check_mentions,
            "social_report": self._social_report,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    def _subject(self, args: dict, *keys: str) -> str:
        """The thing this tool is about, from the arguments or else from the task itself.

        Several of these tools open by refusing when a scene-setting argument is missing -
        the goal of a strategy, the niche of a trend scan, the topic for hashtags. Those
        refusals were written for a caller that had wandered off, but the caller here is a
        model that has just been handed the request in words, and when it names the subject
        in the task and not in the argument the tool stops dead. What the founder sees is
        not an error: it is Alex quietly falling back to a search of existing files and
        answering in two lines, which reads as the tool having nothing to say.

        The task is always present and always says what the work is about, so it is a
        better default than a dead end. This is only for the soft, scene-setting arguments.
        The ones that identify a specific object in the world - the post being scanned, the
        comment being answered, the copy being published - keep their guard: inventing those
        from the task would act on the wrong thing, which is worse than refusing.
        """
        for k in keys:
            v = (args.get(k) or "").strip()
            if v:
                return v
        return (self._task or "").strip()

    def _social_report(self, args: dict):
        """Grounded in real posting activity from the calendar - counts of what went out and
        what's scheduled, by platform and status. Reach/followers/engagement-rate come from
        platform analytics APIs we don't have, so they are reported as unavailable, never
        invented. Recommendations follow from what the activity actually shows."""
        from datetime import datetime, timezone, timedelta
        days = int(args.get("period_days") or 7)
        now = datetime.now(timezone.utc)
        start = (now - timedelta(days=days)).isoformat()
        end = (now + timedelta(days=days)).isoformat()  # include upcoming scheduled too

        posts = []
        try:
            from app.services.scheduling.calendar_service import CalendarService
            posts = CalendarService().list_range(self.company_id, start, end, content_type="post")
        except Exception as e:
            log.warning(f"social_report calendar read failed: {e}")

        by_platform: dict[str, dict] = {}
        published = scheduled = 0
        for p in posts:
            plat = (p.get("platform") or "unspecified")
            st = (p.get("status") or "").lower()
            d = by_platform.setdefault(plat, {"published": 0, "scheduled": 0, "draft": 0})
            if st in ("published", "posted", "live"):
                d["published"] += 1
                published += 1
            elif st in ("scheduled", "approved"):
                d["scheduled"] += 1
                scheduled += 1
            else:
                d["draft"] += 1

        connected = self._connected_platforms()
        rows = [[plat, v["published"], v["scheduled"], v["draft"]] for plat, v in by_platform.items()]
        if rows:
            self._publish_table(f"Social report - last {days} days",
                                ["platform", "published", "scheduled", "drafts"], rows)

        recs = []
        if published == 0 and scheduled == 0:
            recs.append("Nothing was published or scheduled this period - the cadence has stalled; "
                        "build a posting queue to get consistent again.")
        elif published == 0:
            recs.append(f"{scheduled} posts are scheduled but none published yet - make sure the "
                        "approvals are cleared so they actually go live.")
        if by_platform:
            top = max(by_platform.items(), key=lambda x: x[1]["published"] + x[1]["scheduled"])
            recs.append(f"Most activity is on {top[0]} - keep the momentum there, and check whether "
                        "the quieter platforms are worth the effort.")
        recs.append("Reach, followers and engagement-rate need the platform analytics APIs, which "
                    "aren't connected/available - connect them (or a social analytics tool) to add "
                    "those to this report. Until then it covers activity, not audience metrics.")

        return (
            {"success": True, "period_days": days, "posts_total": len(posts),
             "published": published, "scheduled": scheduled, "by_platform": by_platform,
             "connected_platforms": connected, "recommendations": recs,
             "analytics_available": False,
             "instruction": "Present the real posting activity (published/scheduled by platform), "
                            "then the recommendations. Be explicit that reach/follower/engagement "
                            "metrics are NOT available (no analytics API) - do not present or invent "
                            "them. This report covers what we did, honestly, not vanity numbers we "
                            "can't measure."},
            {"type": "social_report", "posts": len(posts), "agent": self.ROLE},
        )

    # ── Crisis monitoring + reply (real LinkedIn comments) ──────────────────────

    @staticmethod
    def _extract_urn(text: str) -> str:
        """Pull a LinkedIn URN out of a post URL or accept a raw URN. LinkedIn post URLs
        embed the activity URN (…/urn:li:activity:123/ or …-activity-123-…)."""
        import re
        m = re.search(r"urn:li:(?:activity|share|ugcPost):\d+", text)
        if m:
            return m.group(0)
        m = re.search(r"activity[:-](\d{6,})", text)
        if m:
            return f"urn:li:activity:{m.group(1)}"
        return text.strip()

    def _community_sweep(self, args: dict):
        """The daily community pass, on demand — returned as an inbox, not a count.

        Chat used to get answered=N plus a needs_you sample. Ignored comments
        vanished. Sprout's job is the queue: every item in a bucket, drafts for
        the safe ones, nothing posted unless auto_reply is explicitly True
        (the unattended daily pass calls the service directly).

        DMs ride the same inbox. The heartbeat already read them; chat did not,
        so a founder asking "DMs check kar, naam email nikaal, excel bana" got
        comments only and no sheet.
        """
        from app.agents.marketing.community_inbox import (
            combine_comment_and_dm_sweeps, format_community_inbox_card,
            inbox_from_sweep,
        )
        from app.services.social.social_comments_service import PLATFORMS, SocialCommentsService

        svc = SocialCommentsService(self.company_id)
        # Chat default: drafts in the inbox. Daily cron keeps auto_reply=True on
        # the service itself — Quinn only posts from chat if the founder asked
        # for that and the tool arg is actually True.
        task_l = (self._task or "").lower()
        founder_named = tuple(p for p in PLATFORMS if p in task_l)
        auto = args.get("auto_reply") is True
        comment_plats = founder_named or PLATFORMS
        comments = svc.sweep(platforms=comment_plats, auto_reply=auto)
        # LinkedIn has no messaging API. Sweeping it would list it as not
        # connected and look like an account problem rather than a platform limit.
        dm_plats = tuple(p for p in comment_plats if p in ("instagram", "facebook"))
        if not founder_named:
            dm_plats = ("instagram", "facebook")
        dms = {"replied": [], "waiting": [], "not_connected": []}
        if dm_plats:
            dms = svc.sweep_dms(platforms=dm_plats, auto_reply=auto)
        out = combine_comment_and_dm_sweeps(comments, dms)
        pending = []
        try:
            pending = svc.pending(limit=20)
        except Exception:
            pending = []
        inbox = inbox_from_sweep(
            out, sources=self._product_fact_sources(), pending=pending)
        card = format_community_inbox_card(inbox)
        replied, waiting = out.get("replied") or [], out.get("waiting") or []

        leads_out = {"created": [], "updated": [], "signals": [], "asked": []}
        try:
            from app.services.social.social_lead_service import SocialLeadService
            leads_out = SocialLeadService(self.company_id).sweep(
                ask_for_contact=auto,
                company_name=self._company_name() or "",
            )
        except Exception as e:
            log.warning(f"social lead linking skipped in chat sweep: {e}")

        sheet = self._export_social_contacts_sheet()
        instruction = (
            "The inbox card is the deliverable for comments and DMs. Quote the three "
            "bucket counts. Do not rewrite drafts or invent comments. Safe drafts "
            "are NOT posted. LinkedIn DMs cannot be read — name that limit, do not "
            "treat it as an empty inbox. Name any other platform that is not connected."
        )
        if sheet:
            instruction += (
                " A contacts spreadsheet is attached for people who left an email or "
                "phone in a comment or DM. Point the founder at that file for names "
                "and emails — do not retype the sheet into the reply."
            )
        else:
            instruction += (
                " Nobody left an email or phone this pass, so there is no contacts "
                "sheet. Do not invent one."
            )

        return (
            {"success": True,
             "answered": len(replied), "waiting": len(waiting),
             "campaign_dms": len(out.get("dms_sent") or []),
             "spam_flagged": len(out.get("spam") or []),
             "ignored": len(out.get("ignored") or []),
             "not_connected": out.get("not_connected") or [],
             "community_inbox": inbox,
             "leads": {
                 "created": len(leads_out.get("created") or []),
                 "updated": len(leads_out.get("updated") or []),
                 "signals": len(leads_out.get("signals") or []),
             },
             "contacts_file": bool(sheet),
             "deliverable": card,
             "needs_you": self._sample(waiting),
             "instruction": instruction},
            {"type": "community_sweep", "answered": len(replied), "agent": self.ROLE,
             "community_inbox": inbox},
        )

    def _export_social_contacts_sheet(self):
        """Excel of social leads that have an email or phone. Empty → nothing."""
        from app.repositories.lead_repository import LeadRepository
        from app.services.social.social_lead_intent import contact_sheet_rows

        try:
            leads = LeadRepository().list_social_contacts(self.company_id)
        except Exception as e:
            log.debug(f"social contacts list unavailable: {e}")
            return None
        rows = contact_sheet_rows(leads)
        if not rows:
            return None
        return self._publish_table(
            "Social contacts from comments and DMs",
            ["name", "email", "phone", "where", "message"],
            rows,
        )

    def _check_mentions(self, args: dict):
        """Where we were tagged in somebody else's post."""
        from app.services.social.social_comments_service import SocialCommentsService

        wanted = tuple(p.strip().lower() for p in (args.get("platforms") or []) if str(p).strip())
        out = SocialCommentsService(self.company_id).sweep_mentions(
            platforms=wanted or ("instagram", "facebook"))
        found = out.get("mentions") or []
        return (
            {"success": True, "count": len(found), "mentions": self._sample(found),
             "not_connected": out.get("not_connected") or [],
             "instruction": (
                 "Present each mention with what was said and the suggested reply. Nothing "
                 "was posted - replying under someone else's post is their space, so it "
                 "waits for the founder even when the mention is friendly."
                 if found else
                 "Say plainly that nothing new tagged us, and name any platform that is "
                 "not connected.")},
            {"type": "check_mentions", "count": len(found), "agent": self.ROLE},
        )

    def _crisis_monitor(self, args: dict):
        post = (args.get("post_url") or "").strip()
        if not post:
            return self._err("crisis_monitor", "post_url required")
        if not self.provider_connected("linkedin"):
            return self._err("crisis_monitor", "LinkedIn isn't connected - connect it to read comments.")
        urn = self._extract_urn(post)
        mx = min(int(args.get("max") or 50), 100)

        import asyncio, json as _json
        from app.services.integrations.integration_action_service import IntegrationActionService
        try:
            res = asyncio.run(IntegrationActionService().execute(
                self.company_id, "linkedin", "linkedin-retrieve-comments-shares",
                {"entityUrn": urn, "max": mx}))
        except Exception as e:
            return self._err("crisis_monitor", f"Could not read comments: {str(e)[:120]}")
        if not res.get("success", True) and res.get("error"):
            return self._err("crisis_monitor",
                             f"LinkedIn returned: {res.get('error')}. Check the post URN is correct "
                             "and the account can see this post's comments.")

        # The raw payload shape varies; hand it to the model to extract + classify rather
        # than hard-coding LinkedIn's nesting. It reasons ONLY over what was returned.
        raw = _json.dumps(res.get("data") or res.get("result") or res, default=str)[:8000]
        data = self._llm_json_ctx(
            "Below is the raw LinkedIn API response of comments on one of our posts. Extract the "
            "actual comments and flag any that need attention: negative sentiment, a complaint, a "
            "hard/critical question, or PR risk. For each flagged comment give a suggested reply in "
            "a calm brand voice. Use ONLY comments present in the data - invent nothing. If there "
            "are no comments or none need attention, return empty lists and say the thread is calm.\n\n"
            f"RAW:\n{raw}\n\n"
            "Return JSON: {\"total_comments\": int, \"flagged\": [{\"comment\": str, \"issue\": str "
            "(negative/complaint/question/pr_risk), \"priority\": str (high/medium/low), "
            "\"suggested_reply\": str}], \"summary\": str}",
            recall_query="product features", max_tokens=2000)
        flagged = (data or {}).get("flagged") or []
        rows = [[f.get("comment"), f.get("issue"), f.get("priority"), f.get("suggested_reply")] for f in flagged]
        if rows:
            self._publish_table(f"Crisis monitor - {urn[-12:]}",
                                ["comment", "issue", "priority", "suggested reply"], rows)
        return (
            {"success": True, "post": urn, "total_comments": (data or {}).get("total_comments"),
             "flagged": flagged, "summary": (data or {}).get("summary"),
             "instruction": "Present what needs attention, highest priority first, each with the "
                            "real comment and a suggested reply. These are ACTUAL comments pulled "
                            "from LinkedIn - if none need attention, say the thread is calm rather "
                            "than manufacturing a crisis. To actually post a reply, use "
                            "reply_on_linkedin (it goes through approval)."},
            {"type": "crisis_monitor", "flagged": len(flagged), "agent": self.ROLE},
        )

    def _reply_on_linkedin(self, args: dict):
        urn = (args.get("comment_urn") or "").strip()
        reply = (args.get("reply_text") or "").strip()
        if not urn or not reply:
            return self._err("reply_on_linkedin", "comment_urn and reply_text required")
        if not self.provider_connected("linkedin"):
            return self._err("reply_on_linkedin", "LinkedIn isn't connected.")
        # Never posts here - queues an approval the human confirms. The actual create-comment
        # call runs only when the approval is approved, so nothing goes live unreviewed.
        from app.services.workflow.approval_service import ApprovalService
        approval = ApprovalService().request_approval(
            company_id=self.company_id,
            title=f"Reply to LinkedIn comment {urn[-12:]}",
            type="social_post",
            payload={"platform": "linkedin", "action": "linkedin-create-comment",
                     "urnToComment": urn, "message": reply[:2000],
                     "post_copy": reply[:2000],  # so the approval card shows the text
                     "requested_by": self.node.get("name")},
            department_id=self._dept_id, risk_level="high", created_by=self.node.get("name"))
        if not approval:
            return self._err("reply_on_linkedin", "could not create approval")
        return (
            {"success": True, "status": "pending_approval", "approval_id": approval["id"],
             "reply_preview": reply[:200],
             "instruction": "Tell the user the reply is QUEUED for their approval - it will not post "
                            "until they approve it on the Approvals page. Show the reply text so they "
                            "can review it. Nothing has gone live."},
            {"type": "reply_on_linkedin", "approval_id": approval["id"], "agent": self.ROLE},
        )

    # ── Strategy / community / trends / influencers ─────────────────────────────

    def _social_strategy(self, args: dict):
        goal = self._subject(args, "goal")
        if not goal:
            return self._err("social_strategy", "goal required")
        audience = args.get("audience") or ""
        platforms = args.get("platforms") or []
        data = self._llm_json_ctx(
            f"Design a social media strategy for: {goal}"
            + (f", audience: {audience}" if audience else "")
            + (f", platforms: {', '.join(platforms)}" if platforms else "") + ".\n"
            "Pick platforms by where THIS audience actually is - do not spread across every "
            "platform for its own sake. For each: the audience there, the content angle, and a "
            "realistic posting rhythm. This is a PROPOSAL to confirm, not measured performance.\n"
            "Return JSON: {\"platforms\": [{\"platform\": str, \"audience\": str, \"content_angle\": str, "
            "\"cadence\": str}], \"not_recommended\": [str (platforms to skip and why)], \"rationale\": str}",
            recall_query=f"social strategy {goal}", max_tokens=1600)
        if not data:
            return self._empty_llm("social_strategy")
        plats = data.get("platforms") or []
        rows = [[p.get("platform"), p.get("audience"), p.get("content_angle"), p.get("cadence")] for p in plats]
        self._publish_table(f"Social strategy - {goal[:40]}",
                            ["platform", "audience", "content angle", "cadence"], rows)
        return (
            {"success": True, "goal": goal, "platforms": plats,
             "not_recommended": data.get("not_recommended"), "status": "Proposed - confirm",
             "instruction": "Present the platform strategy as a PROPOSAL. Say which platforms to "
                            "skip and why - focus beats spreading thin. It's a plan to confirm, not "
                            "a measured result."},
            {"type": "social_strategy", "goal": goal, "agent": self.ROLE},
        )

    def _community_reply(self, args: dict):
        from app.agents.marketing.reply_claims import (
            comment_from_task, format_community_reply_card, gate_community_reply,
            specific_comment_reply_task,
        )
        # Live: sweep + "jawab do" also called community_reply, which treated the
        # founder's ask as the comment and drafted a LinkedIn hold. Sweep is the inbox.
        task = self._task or ""
        if "sweep" in task.lower() and not specific_comment_reply_task(task):
            return self._community_sweep(args)
        message = (args.get("message") or "").strip() or comment_from_task(task)
        if not message:
            return self._err("community_reply", "message (the comment/DM) required")
        platform = args.get("platform") or "social"
        context = args.get("context") or ""
        job = getattr(self, "_job", None)
        brief = job.render(viewer="Quinn") if job is not None else task
        # Tool arguments sometimes contain the agent's proposed reply instead of the
        # customer's comment. Keep the founder's brief beside the actual writing call,
        # and use the same comment context for both claim checks.
        comment = comment_from_task(task) or message
        data = self._llm_json_ctx(
            f"Draft a reply to this {platform} message, in our brand voice:\n\n\"{message}\"\n"
            + (f"\nContext: {context}\n" if context else "") +
            "\nRules: answer the actual question, warm and human, brand-aligned. If the "
            "founder described a comment (pricing, a feature) without pasting the exact "
            "text, still draft for that topic — do not ask them to paste it. If it asks "
            "whether we do/support something and you cannot confirm it from the product "
            "facts in context, do NOT promise it - say we'll check and come back. Never "
            "invent a feature, price, date or integration to sound helpful.\n"
            f"\nFOUNDER'S REPLY BRIEF (takes precedence over the tool's paraphrase):\n{brief}\n"
            "Follow the brief's exact ending, word limit and language. If the quoted customer "
            "demands an unsupported discount or guaranteed return, politely decline that promise "
            "and address the requested workflow question; do not replace this with a price lookup. "
            "Preserve the exact final question, not a paraphrase.\n"
            "Return JSON: {\"reply\": str, \"needs_human_check\": bool, \"why\": str (if it needs a check)}",
            recall_query=f"product features {message[:60]}", max_tokens=800,
            reply_comment=comment)
        if not data or not data.get("reply"):
            return self._empty_llm("community_reply")
        gated, needs_check, why = gate_community_reply(
            comment, str(data.get("reply") or ""), self._product_fact_sources())
        if why:
            log.info(f"community_reply gated: {why}")
        card = format_community_reply_card(
            gated, needs_check=bool(data.get("needs_human_check") or needs_check),
            why=why or str(data.get("why") or ""), platform=platform)
        return (
            {"success": True, "platform": platform, "reply": gated,
             "needs_human_check": bool(data.get("needs_human_check") or needs_check),
             "why": why or data.get("why"),
             "deliverable": card,
             "instruction": "Show the drafted reply VERBATIM. Do not rewrite it into a "
                            "yes, an integration, or a price. If needs_human_check is true, "
                            "flag that a human should confirm before it posts. Never "
                            "override a gated holding line with a yes."},
            {"type": "community_reply", "platform": platform, "agent": self.ROLE,
             "reply": gated,
             "needs_human_check": bool(data.get("needs_human_check") or needs_check),
             "why": why or data.get("why") or ""},
        )

    def _trend_analyzer(self, args: dict):
        niche = self._subject(args, "niche")
        if not niche:
            return self._err("trend_analyzer", "niche required")
        platform = args.get("platform") or ""
        research = self.web_research([
            f"{niche} trending topics {platform} 2026",
            f"{niche} viral discussion this week",
            f"trending hashtags {niche} {platform}",
        ])
        # Tracked competitor movements, if any are watched.
        import json as _json
        signals = ""
        try:
            from app.repositories.watch_repository import SignalRepository
            moved = SignalRepository().recent(self.company_id, limit=8)
            if moved:
                signals = "\nWATCHED MOVEMENTS: " + _json.dumps(
                    [{"entity": s.get("entity_name"), "headline": s.get("headline")} for s in moved])
        except Exception:
            pass
        data = self._llm_json_ctx(
            f"From the research below, identify what is ACTUALLY trending in the '{niche}' niche "
            f"right now{(' on ' + platform) if platform else ''}, and which trends THIS brand should "
            "post about with what angle. Ground each in the research - if nothing relevant is "
            "genuinely trending, return an empty list rather than inventing a trend.\n"
            "Return JSON: {\"trends\": [{\"trend\": str, \"why_now\": str, \"our_angle\": str, "
            "\"source\": str}], \"note\": str}",
            evidence=research + signals, recall_query=f"trends {niche}", max_tokens=1600)
        trends = (data or {}).get("trends") or []
        if not trends:
            return ({"success": True, "niche": niche, "trends": [],
                     "instruction": "Nothing relevant is genuinely trending in the research right now. "
                                    "Say so - do not invent a trend to have something to post."},
                    {"type": "trend_analyzer", "count": 0, "agent": self.ROLE})
        rows = [[t.get("trend"), t.get("why_now"), t.get("our_angle")] for t in trends]
        self._publish_table(f"Trends - {niche[:40]}", ["trend", "why now", "our angle"], rows)
        return (
            {"success": True, "niche": niche, "trends": trends,
             "instruction": "Present the real trends and the angle for each. Every one is grounded in "
                            "current research - offer to draft a post on the strongest fit. Don't "
                            "chase a trend that doesn't suit the brand just because it's hot."},
            {"type": "trend_analyzer", "count": len(trends), "agent": self.ROLE},
        )

    def _influencer_discovery(self, args: dict):
        niche = self._subject(args, "niche")
        if not niche:
            return self._err("influencer_discovery", "niche required")
        platform = args.get("platform") or ""
        audience = args.get("audience") or ""
        research = self.web_research([
            f"top {niche} influencers creators {platform}",
            f"best {niche} podcasts newsletters communities",
            f"{niche} thought leaders {audience}",
        ])
        data = self._llm_json_ctx(
            f"From the research below, list REAL influencers, creators, podcasts or communities in "
            f"the '{niche}' niche{(' on ' + platform) if platform else ''} that could amplify this "
            "brand. Only names that appear in the research - never invent a handle or a follower "
            "count. For each: what they are, why they fit, and how to approach.\n"
            "Return JSON: {\"prospects\": [{\"name\": str, \"type\": str (influencer/podcast/community), "
            "\"why_fit\": str, \"approach\": str}], \"note\": str (say if the research was thin)}",
            evidence=research, recall_query=f"influencers {niche}", max_tokens=1600)
        prospects = (data or {}).get("prospects") or []
        if not prospects:
            return ({"success": True, "niche": niche, "prospects": [],
                     "instruction": "The research didn't surface concrete, verifiable names. Say so "
                                    "and suggest a manual search rather than inventing influencers."},
                    {"type": "influencer_discovery", "count": 0, "agent": self.ROLE})
        rows = [[p.get("name"), p.get("type"), p.get("why_fit"), p.get("approach")] for p in prospects]
        self._publish_table(f"Influencer prospects - {niche[:40]}",
                            ["name", "type", "why fit", "approach"], rows)
        return (
            {"success": True, "niche": niche, "prospects": prospects, "note": (data or {}).get("note"),
             "instruction": "Present the prospects with why each fits and how to approach. These came "
                            "from research - if any looks unfamiliar, say it's worth verifying before "
                            "outreach. Never present an invented handle as real."},
            {"type": "influencer_discovery", "count": len(prospects), "agent": self.ROLE},
        )

    # ── Tool implementations ───────────────────────────────────────────────────

    def _social_publishing_calendar(self, args: dict):
        from app.agents.marketing.best_times import (
            format_best_times_card, looks_like_cadence_only, pack_for_company,
            stamp_slots,
        )

        weeks = args.get("weeks") or "4"
        platforms = args.get("platforms") or ["LinkedIn", "Instagram"]
        themes = args.get("themes") or []
        freq = args.get("frequency") or "3x/week"
        pack = pack_for_company(self.company_id, [str(p) for p in platforms])
        pack["card_only"] = looks_like_cadence_only(self._task or "")
        card = format_best_times_card(pack)

        if pack["card_only"]:
            return (
                {"success": True, "slots": 0, "best_times": pack, "deliverable": card,
                 "instruction": (
                     "The times card is the deliverable. Quote its basis. Do not invent "
                     "a peak, a 10am, or a four-week spreadsheet. Unknown means we do "
                     "not know — unmeasured plan slots are not a best time."
                 )},
                {"type": "social_publishing_calendar", "agent": self.ROLE,
                 "best_times": pack, "calendar_items_saved": 0},
            )

        plat_str = ", ".join(str(p) for p in platforms[:3])
        times_note = (
            "TIMES: use only the hours on this card. If basis is unknown, write "
            "'unmeasured plan' next to the slot — never 'best time' or 10:00.\n"
            + card
        )
        data = self._llm_json_ctx(
            f"Social publishing calendar for {weeks} weeks, platforms: {plat_str}, "
            f"frequency: {freq}{self._opt_list('themes', themes)}.\n"
            f"{times_note}\n"
            "Keep entries compact. One row per slot (combine platform + day).\n"
            "Return JSON: {\"calendar\": [{\"week\": int, \"date_slot\": str, \"platform\": str, "
            "\"theme\": str, \"post_type\": str, \"content_source\": str, \"asset_needed\": str}]}",
            recall_query="social calendar posting schedule",
            max_tokens=4096,
        )
        calendar = stamp_slots(data.get("calendar") or [], pack, company_id=self.company_id)
        if not calendar:
            return self._empty_llm("social_publishing_calendar")

        rows = [[c.get("week"), c.get("date_slot"), c.get("platform"), c.get("theme"),
                 c.get("post_type"), c.get("content_source"), c.get("asset_needed")]
                for c in calendar]
        self._publish_table("Social publishing calendar",
                            ["week", "date_slot", "platform", "theme", "post_type",
                             "content_source", "asset_needed"], rows)
        self._auto_save(f"Social calendar: {len(calendar)} slots over {weeks} weeks")
        saved = self._push_to_product_calendar(calendar, default_status="draft")
        # AND THE FIRST SLOT GETS WRITTEN. A calendar names what will be posted and holds
        # no copy - the tool returns week, date, platform, theme, nothing to publish. Told
        # in the brief to write the first post anyway, the answer described "ready-to-copy
        # captions" that existed only as prose in the reply: nothing stored, nothing to
        # approve, nothing an image could attach to. `_store_drafts` is reached from one
        # path in this file, so anything that skips it is a sentence rather than a post.
        first_posts = self._write_first_slot(calendar)
        first_written = bool(first_posts)
        return (
            {"success": True, "slots": len(calendar),
             "first_post_written": first_written,
             "platforms": self._sample([str(p) for p in platforms]),
             "calendar_items_saved": len(saved),
             "best_times": pack,
             "deliverable": card,
             "instruction": self._file_instruction("publishing calendar")
             + " Slots are on the Marketing Calendar. Quote the times card: measured "
               "or unknown — never call an unmeasured plan a peak."},
            {"type": "social_publishing_calendar", "agent": self.ROLE,
             "calendar_items_saved": len(saved), "best_times": pack,
             # HARVESTED FROM HERE. `harvest_social_posts` walks the actions looking for
             # this key; without it the post exists in the database, has a picture, and
             # reaches nobody.
             "social_posts": first_posts},
        )

    # Platform limits, the markdown strip and the measuring all live on
    # ContentBase now: Blake writes social copy too, and a rule kept beside one
    # caller is a rule the other caller ships without.

    #: Where a teardown lives. Its own type, so the post writer can ask for exactly this
    #: and not be handed a competitor intel row about their pricing page instead.
    RIVAL_POSTS_MEMORY_TYPE = "rival_post_teardown"

    #: How many recent drafts to show the writer. Enough to reveal a habit, few enough
    #: that the prompt is not mostly old copy.
    _RECENT_OPENINGS = 8

    def _recent_openings(self) -> list[str]:
        """The first line of each post this company has recently drafted or published.

        Sameness is a property of the SET, and one generation cannot see the set: eight
        posts opened with the identical sentence because each call was blind to the last.
        Read from the marketing calendar, where every post this agent writes already
        lands. Failure is silent - variety is worth asking for and never worth failing a
        draft over.
        """
        try:
            from app.db.client import supabase
            rows = (supabase.table("marketing_calendar_items")
                    .select("body,created_at")
                    .eq("company_id", self.company_id)
                    .order("created_at", desc=True)
                    .limit(self._RECENT_OPENINGS * 3).execute()).data or []
        except Exception as e:
            log.debug(f"recent openings unavailable: {e}")
            return []
        seen: set[str] = set()
        out: list[str] = []
        for r in rows:
            body = str(r.get("body") or "").strip()
            if not body:
                continue
            first = body.splitlines()[0].strip()
            # Compared on the opening CLAUSE, not the whole line: two posts that begin
            # "Agentra - the marketplace that turns..." and "Agentra - the marketplace
            # where..." are the same habit, and a whole-line match calls them different.
            key = first[:60].lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(first[:120])
            if len(out) >= self._RECENT_OPENINGS:
                break
        return out

    def _competitor_post_teardown(self, args: dict):
        """What rivals publish, what appears to travel, and what we should do differently."""
        names = [str(c).strip() for c in (args.get("competitors") or []) if str(c).strip()]
        if not names:
            # The ones already researched at signup. Asking the founder to retype names
            # the workspace already holds is how a tool goes unused.
            try:
                from app.services.memory.contextual_search import ContextualSearch
                names = [str(c) for c in
                         (ContextualSearch().profile(self.company_id) or {}).get("competitors") or []]
            except Exception as e:
                log.debug(f"competitor list unavailable: {e}")
        names = names[:3]
        if not names:
            return self._err(
                "competitor_post_teardown",
                "No competitors on file and none given. Name two or three and I will read "
                "what they publish.")

        platform = (args.get("platform") or "").strip()
        # THE PLATFORM NARROWS, IT MUST NOT DOMINATE. Asked with platform="linkedin",
        # every query anchored on LinkedIn - which is barely indexed - and the whole
        # research came back empty, so the teardown had nothing to say about companies
        # that publish constantly. Run without it, the same three rivals produced real
        # subject matter. So the broad questions always run and the platform is one extra
        # query on top, never a filter on all of them.
        queries: list[str] = []
        for n in names:
            queries.append(f"{n} blog OR news what they published recently")
            queries.append(f"{n} announcement launch 2026 what they are telling developers")
            if platform:
                queries.append(f"{n} {platform} posts 2026")
        research = self.web_research(queries)

        data = self._llm_json_ctx(
            "Read the research below and work out what these companies PUBLISH and how: "
            f"{', '.join(names)}"
            f"{(' on ' + platform) if platform else ''}.\n"
            "Separate what you can SEE from what you are guessing. You have no access to "
            "their like counts, impressions or follower numbers - never state or estimate "
            "one. Evidence of reach is a piece being picked up, quoted or written about "
            "elsewhere; say which piece and where.\n"
            "For each: what subjects they return to, how a typical piece OPENS, whether "
            "they lead with their product or with the reader's world, and anything of "
            "theirs that visibly travelled.\n"
            "Then the part that matters: what should WE do differently. Not 'post more' - "
            "a specific angle or subject they are leaving alone that we can own, given "
            "who we are.\n"
            "Ground every line in the research. If it says too little about a company, "
            "say so for that company rather than filling the gap.\n"
            'Return JSON: {"rivals": [{"competitor": str, "posts_about": str, '
            '"typical_opening": str, "leads_with": "product|reader|unclear", '
            '"what_travelled": str, "evidence": str}], '
            '"our_move": [{"angle": str, "why_open": str}], "thin_on": [str]}',
            evidence=research,
            recall_query=f"competitor posts {' '.join(names[:2])}",
            max_tokens=2600,
        )
        rivals = [r for r in (data.get("rivals") or []) if isinstance(r, dict)]
        moves = data.get("our_move") or []
        read_any = any(str(r.get("posts_about") or "").strip()
                       or str(r.get("typical_opening") or "").strip() for r in rivals)
        if not rivals and not moves:
            return self._empty_llm("competitor_post_teardown")

        rows = [[r.get("competitor"), r.get("posts_about"), r.get("typical_opening"),
                 r.get("leads_with"), r.get("what_travelled"), r.get("evidence")]
                for r in rivals if isinstance(r, dict)]
        if rows:
            self._publish_table(
                "What our rivals publish",
                ["competitor", "posts about", "typical opening", "leads with",
                 "what travelled", "evidence"], rows)

        # KEPT, not just shown. A teardown read once in a chat and dropped is a teardown
        # that changes nothing about the next post - which is the whole reason it was
        # asked for.
        # ONLY WHAT WE ACTUALLY LEARNED. A rival the research said nothing about came out
        # as "Virtuals Protocol: posts about . Opens like: . Leads with the unclear." -
        # scaffolding with no content in it, stored and then fed to the post writer as
        # though it were a finding. An empty answer is worth keeping as silence, not as a
        # sentence with the nouns missing.
        keep: list[str] = []
        for r in rivals:
            if not isinstance(r, dict):
                continue
            about = str(r.get("posts_about") or "").strip()
            opening = str(r.get("typical_opening") or "").strip()
            leads = str(r.get("leads_with") or "").strip().lower()
            if not about and not opening:
                continue
            line = f"{r.get('competitor')}: posts about {about}." if about else f"{r.get('competitor')}:"
            if opening:
                line += f" Opens like: {opening}."
            if leads and leads != "unclear":
                line += f" Leads with the {leads}."
            keep.append(line)
        keep += [f"OUR MOVE - {m.get('angle')}: {m.get('why_open')}"
                 for m in moves if isinstance(m, dict)]
        if keep:
            try:
                self._memory.save(
                    company_id=self.company_id,
                    memory_type=self.RIVAL_POSTS_MEMORY_TYPE,
                    title="What rivals publish, and our opening",
                    content="\n".join(keep),
                    source=self.ROLE,
                )
            except Exception as e:
                log.warning(f"could not store teardown: {e}")

        return (
            {"success": True, "rivals": rivals, "our_move": moves,
              "thin_on": data.get("thin_on") or [],
              "measured": False,
              # Said plainly, because "we found nothing about them" and "they publish
              # nothing" are opposite findings and only one of them is ours to report.
              "read_their_content": read_any,
              "instruction": (
                  "Give the founder the angles first - that is what they can act on - then "
                  "what each rival publishes. Be explicit that engagement numbers were NOT "
                  "read: we have no access to their analytics, and what we have is what "
                  "they publish plus anything of theirs that got picked up elsewhere. If "
                  "the research was thin on a company, say which - and if read_their_content "
                  "is false, say we could not read what they publish rather than implying "
                  "they publish nothing.")},
            {"type": "competitor_post_teardown", "agent": self.ROLE,
              "competitors": names, "angles": len(moves)},
        )

    def _handoff_assets(self) -> dict:
        """Every image this run can attach to a post, by the platform it was made for.

        Two sources, and the order between them is the point:

        1. Images made in THIS run, by asking the designer from inside the post
           (`request_image`). They were drawn from this exact copy.
        2. Ids appended to the task text, which is how the director hands down images it
           had made before the writing started.

        Only the second existed. When routing changed so that one post is one call and
        Quinn asks the designer itself, the ids stopped arriving through the task text -
        so every draft was stored with asset_id None while its picture sat in a separate
        list, and nothing said the two belonged together.
        """
        by_platform: dict = {}
        spare: list[str] = []
        seen: set[str] = set()

        def _claim(asset_id, platform) -> None:
            aid = str(asset_id or "").strip()
            if not aid or aid in seen:
                return
            seen.add(aid)
            plat = self._norm_platform(platform)
            # "general" and "social" name no feed - they are as good for one post as the
            # next, so they wait in spare rather than claiming a platform they were not
            # made for.
            if plat and plat not in ("general", "social"):
                by_platform.setdefault(plat, []).append(aid)
            else:
                spare.append(aid)

        for a in (getattr(self, "_generated_assets", None) or []):
            if isinstance(a, dict):
                _claim(a.get("asset_id"), a.get("platform"))

        import re as _re
        ids = _re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                          str(self._task or ""), _re.I)
        ids = [i for i in dict.fromkeys(ids)
               if i not in seen]
        if ids:
            try:
                from app.services.content.asset_generation_service import AssetGenerationService
                rows = AssetGenerationService()._db.table("creative_assets").select(
                    "id,platform").in_("id", ids).execute().data or []
            except Exception as e:
                log.debug(f"could not read handed-down assets: {e}")
                rows = []
            for r in rows:
                _claim(r.get("id"), r.get("platform"))

        if spare:
            by_platform["_spare"] = spare
        return by_platform

    #: Actions that mean this turn PLANNED publishing. A plan from any of these and no
    #: post to show is the gap - which door the plan came through does not matter.
    _PLANNING_ACTIONS = ("social_strategy", "social_publishing_calendar",
                         "hashtag_strategy", "content_pillars", "evergreen_recycle")

    def _result(self, output: str, actions: list, delegations: list) -> dict:
        """Before the turn is packed up: a publishing plan with no post is half a job.

        Hooked here rather than on each planning tool because the end of the turn is the
        only place that can see what the whole turn produced. The calendar grew its own
        hook first and the very next run planned via `social_strategy` instead, so nothing
        fired - a per-tool hook only ever covers the door it is nailed to.

        Runs BEFORE the base packs the result: it is built from `actions`, and a post
        appended after that is one nobody harvests.
        """
        try:
            self._ensure_a_post_exists(actions)
        except Exception as e:
            log.warning(f"turn-end post check skipped: {e}")
        try:
            output = self._posts_as_written(output, actions, delegations)
            output = self._say_what_became_of_the_picture(output)
        except Exception as e:
            log.warning(f"turn-end picture line skipped: {e}")
        try:
            output = self._leave_for_sign_off(output, actions)
        except Exception as e:
            log.warning(f"turn-end sign-off skipped: {e}")
        return super()._result(output, actions, delegations)

    #: Actions a turn that only wrote posts can carry. Anything else - a queue, a strategy,
    #: a calendar - has prose of its own worth reading, and the summary stays.
    _POSTS_ONLY = frozenset({"adapt_posts_for_platforms", "asset_generated", "error",
                             "connect_tool_suggestion",
                             # Reading and noting leave nothing of their own to present.
                             "memory_recalled", "learning_saved", "web_searched"})

    def _posts_as_written(self, output: str, actions: list, delegations: list) -> str:
        """The posts this turn wrote, exactly, with what the tool measured about them.

        A turn that only wrote posts is answered with them, not with the loop's summary of
        them: three runs of one transition post came back with a LinkedIn post in the
        summary that no tool had written ("back to the core platform", a form in the bio
        that does not exist) - unchecked, and quoted to the founder as the deliverable."""
        shown = [p for p in (getattr(self, "_preview_this_turn", None)
                             or getattr(self, "_posts_this_turn", None) or [])
                 if isinstance(p, dict) and str(p.get("copy") or "").strip()]
        kinds = {str(a.get("type") or "") for a in (actions or []) if isinstance(a, dict)}
        if not shown or delegations or not kinds <= self._POSTS_ONLY:
            return output
        parts = []
        for p in shown:
            plat = self.canonical_social_platform(p.get("platform")) or "social"
            parts.append(f"**{'X' if plat == 'twitter' else plat.title()} post**\n"
                         f"{str(p['copy']).strip()}")
        parts += [str(n) for n in (getattr(self, "_adapt_notes", None) or []) if str(n).strip()]
        return "\n\n".join(parts)

    #: "No image is needed for X", "image optional" - in a sentence or a table cell.
    _NO_PICTURE_LINE = re.compile(
        r"[^.!?\n|]*\b(?:no|not)\b[^.!?\n|]*\b(?:image|picture|graphic|visual)s?\b"
        r"[^.!?\n|]*\b(?:needed|required|necessary)\b[^.!?\n|]*[.!?]?"
        r"|[^.!?\n|]*\b(?:image|picture|graphic|visual)s?\b[^.!?\n|]*\boptional\b[^.!?\n|]*[.!?]?",
        re.I)

    def _say_what_became_of_the_picture(self, output: str) -> str:
        """A picture drawn and rejected is said, never written off as not needed.

        Twice the summary called a post's picture unnecessary ("No image is required for X")
        minutes after the designer had drawn one for it and review had turned it down - the
        result carried the reason and the summary was written past it."""
        rejected = [str(r) for r in (getattr(self, "_picture_rejections", None) or []) if str(r).strip()]
        bare = list(dict.fromkeys(
            str(p.get("platform") or "social") for p in (getattr(self, "_posts_this_turn", None) or [])
            if isinstance(p, dict) and str(p.get("copy") or "").strip()
            and not str(p.get("asset_id") or "").strip()))
        if not rejected or not bare or not (output or "").strip():
            return output
        lines = []
        for line in output.split("\n"):
            if line.lstrip().startswith("|"):
                line = self._NO_PICTURE_LINE.sub(" picture did not pass review ", line)
            else:
                line = self._NO_PICTURE_LINE.sub("", line)
                if line.strip() in ("-", "*", "•"):
                    continue
            lines.append(re.sub(r"[ \t]{2,}", " ", line).rstrip())
        out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        if re.search(r"(?i)did not pass|didn't pass|rejected", output):   # already said, before our edits
            return out
        why = rejected[-1].split(". The post this image was for")[0].strip().rstrip(".")
        which = " and ".join(bare)
        return (f"{out}\n\nPicture: the designer drew one for the {which} "
                f"post{'s' if len(bare) > 1 else ''} and it did not pass review ({why}), so "
                f"{'it has' if len(bare) == 1 else 'they have'} no picture yet. It can be drawn again.")

    def _ensure_a_post_exists(self, actions: list) -> None:
        """Write one post when this turn planned publishing and produced none."""
        rows = [a for a in (actions or []) if isinstance(a, dict)]
        # Or the founder asked for a post and no tool wrote one: the loop then writes it in
        # its own summary, where none of the checks reach - emoji, an invented retirement,
        # a demo nobody offered, all quoted to the founder as the post.
        if not (any(str(a.get("type") or "") in self._PLANNING_ACTIONS for a in rows)
                or self._founder_intent().get("post") is True):
            return
        for a in rows:
            for p in (a.get("social_posts") or []):
                if isinstance(p, dict) and str(p.get("copy") or "").strip():
                    return
        topic = (self._task or "").strip()[:160]
        if not topic:
            return
        log.info("turn planned publishing and produced no post - writing the first one")
        out = self._adapt_posts_for_platforms({"source_topic": topic,
                                               "posts_per_platform": 1})
        got, action = (out if isinstance(out, tuple) and len(out) == 2 else (out, {}))
        if isinstance(got, dict) and got.get("success") and isinstance(action, dict):
            actions.append(action)
            log.info(f"turn-end post written: "
                     f"{len(action.get('social_posts') or [])} to surface")

    def _check_queue_copy(self, queue: list) -> list:
        """Put queue copy through the rules a post goes through, and say what failed.

        Three things, in the order they cost: the emoji come out because that rule holds
        everywhere else in this file; an unfilled placeholder is named rather than shipped,
        since the reply checker already spots `[link]` and nothing acted on it; and the
        claims are checked against what is actually on file, which is a call and the only
        one of the three a founder cannot catch by eye.
        """
        from app.services.content.claim_checks import placeholders_left

        posts = []
        for row in (queue or []):
            if not isinstance(row, dict):
                continue
            copy = str(row.get("copy_preview") or "").strip()
            if not copy:
                continue
            clean = self._no_emoji(copy)
            gaps = placeholders_left(clean)
            if gaps:
                log.warning(f"queue slot {row.get('slot')} still has {gaps} - "
                            f"marking it blocked rather than shipping it")
                row["status"] = "blocked"
                row["blocker"] = ("copy has an unfilled placeholder: "
                                  + ", ".join(gaps[:3]))
            row["copy_preview"] = clean
            posts.append({"platform": row.get("platform") or "social", "copy": clean})
        if not posts:
            return []
        try:
            return self.strip_unsourced(posts) or []
        except Exception as e:
            log.debug(f"queue grounding check unavailable: {e}")
            return []

    def _write_first_slot(self, calendar: list) -> list:
        """Write the first slot on a new calendar as a real post, through the real path.

        A plan the founder cannot act on is homework. This turns the first row into an
        actual stored draft with its picture, so the turn ends with the plan AND the first
        thing on it.

        Only the first. A four-week calendar is twenty-odd posts, and writing them all is a
        different job nobody asked for - what matters is that starting has started.
        """
        first = next((c for c in (calendar or []) if isinstance(c, dict)), None)
        if not first:
            return []
        theme = str(first.get("theme") or first.get("post_type") or "").strip()
        platform = str(first.get("platform") or "").strip()
        if not theme:
            return []
        try:
            out = self._adapt_posts_for_platforms({
                "source_topic": theme,
                "platforms": [platform] if platform else [],
                "posts_per_platform": 1,
            })
        except Exception as e:
            log.warning(f"first calendar slot could not be written: {e}")
            return []
        # THE POST ITSELF, NOT WHETHER IT WORKED. Returning a boolean here is what made
        # the whole thing invisible: posts are harvested off the ACTIONS an agent emits,
        # and an internal call emits none. Handing the copy back lets the calendar's own
        # action carry it, which is the only way it reaches the founder.
        got, action = (out if isinstance(out, tuple) and len(out) == 2 else (out, {}))
        posts = list((action or {}).get("social_posts") or []) if isinstance(action, dict) else []
        ok = bool(isinstance(got, dict) and got.get("success"))
        log.info(f"first calendar slot ({platform or 'no platform'} / {theme[:40]}): "
                 f"{'written' if ok else 'not written'}, {len(posts)} post(s) to surface")
        return posts if ok else []

    def _store_drafts(self, topic: str, posts: list) -> None:
        """Put the drafted copy on the calendar, where posts live.

        It used to be returned and dropped. That cost two things: a founder who liked a
        post had nowhere to find it again, and the next run could not see what the last
        one wrote - which is why eight posts opened with the same sentence. Stored as
        `draft`; nothing about this schedules or publishes anything.
        """
        try:
            from app.db.client import supabase
        except Exception:
            return
        assets = self._handoff_assets()
        spare = list(assets.get("_spare") or [])
        self._draft_row_ids = {}
        from app.services.content.ended import is_refusal
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            copy = str(p.get("copy") or "").strip()
            # Stored, a holding reply is handed to the next run as copy already written.
            if len(copy) < 8 or is_refusal(copy):
                continue
            tags = str(p.get("hashtags") or "").strip()
            body = copy if (not tags or tags.lower() in copy.lower()) else f"{copy}\n\n{tags}"
            plat = str(p.get("platform") or "").strip().lower() or None
            # This platform's own image, or one nobody has claimed - never another
            # platform's. The post carries it too, so what the founder is shown and what
            # was stored are the same thing. Looked up under the normalised name, because
            # an "X" post and a "twitter" image are the same feed.
            platform_assets = assets.get(self._norm_platform(plat)) or []
            asset_id = (p.get("asset_id")
                        or (platform_assets.pop(0) if platform_assets else None)
                        or (spare.pop(0) if spare else None))
            if asset_id:
                p["asset_id"] = asset_id
            try:
                saved = supabase.table("marketing_calendar_items").insert({
                    "company_id": self.company_id,
                    "title": topic[:200],
                    "body": body,
                    "platform": plat,
                    "content_type": "social_post",
                    "status": "draft",
                    "author_role": self.ROLE,
                    "department_id": self._dept_id,
                    "metadata": {"asset_id": asset_id} if asset_id else {},
                }).execute()
                row = (getattr(saved, "data", None) or [{}])[0]
                if isinstance(row, dict) and row.get("id"):
                    self._draft_row_ids[id(p)] = row["id"]
            except Exception as e:
                log.debug(f"could not store draft: {e}")
                return

    def _founder_request(self) -> str:
        """The founder's own words for this request (the job file's), or ""."""
        job = getattr(self, "_job", None)
        return str(getattr(job, "request", "") or "").strip()

    def _founder_intent(self) -> dict:
        """Two things only the founder's request can say, asked of it once a turn: is the
        post news about their own company, and did they ask for it to be put on a schedule.

        Their words only - a colleague's brief about them is not the founder declaring
        news or asking for a date. {} when there is no request, or nobody could read it."""
        if getattr(self, "_intent", None) is not None:
            return self._intent
        said = self._founder_request()
        intent: dict = {}
        if said:
            try:
                out = self.llm_json(
                    "Read the founder's request and answer these questions.\n"
                    # A CHANGE, not a launch: "introduce <us>" was read as news one run in
                    # two, and the introduction got the brief written for a project that moved.
                    "news - are they asking for a post that tells people about a CHANGE to "
                    "THEIR OWN company: a move to a new address or name, a project that moved "
                    "or ended, a change in what the company does or who an account is for? "
                    "Introducing the company or launching it is not news - that is introduce. "
                    "A post about their field, their customers' problems or their product's "
                    "benefits is not news either.\n"
                    "schedule - did they ask for the post to be published, scheduled, queued or "
                    "planned on a calendar, in any language? Asking for a post to be written or "
                    "drafted is not asking for a schedule.\n"
                    "sign_off - did they ask for the finished post to be left waiting for their "
                    "approval, as something they will approve or turn down? Asking only to see "
                    "or be shown a draft is not that. Saying it must not be published yet does "
                    "not change the answer.\n"
                    "post - did they ask for one or more social media posts to be written?\n"
                    "introduce - are they asking for a post that introduces or launches THEIR "
                    "OWN company or product: who it is and what it does?\n"
                    'Return JSON: {"news": true|false, "schedule": true|false, '
                    '"sign_off": true|false, "post": true|false, "introduce": true|false}',
                    f"THE FOUNDER'S REQUEST:\n{said[:2000]}", max_tokens=600)
                if isinstance(out, dict):
                    intent = {k: out[k] for k in ("news", "schedule", "sign_off", "post", "introduce")
                              if isinstance(out.get(k), bool)}
            except Exception as e:
                log.info(f"could not read the founder's intent: {e}")
        self._intent = intent
        return intent

    @staticmethod
    def _without_rivals(posts: list, rivals: list[str]) -> list:
        """Take out every sentence that names a competitor the playbook lists.

        The difference is ours to show, not theirs to be named in: a post that says "unlike
        X" hands the reader a competitor and claims something about it we cannot back.
        """
        names = [r for r in rivals if r]
        if not names:
            return posts
        rx = re.compile(r"(?<![\w.])(" + "|".join(re.escape(n) for n in names) + r")(?![\w])", re.I)
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            copy = str(p.get("copy") or "")
            if not rx.search(copy):
                continue
            kept = []
            for para in copy.split("\n"):
                kept.append(" ".join(s for s in re.split(r"(?<=[.!?])\s+", para)
                                     if not rx.search(s)).rstrip())
            p["copy"] = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
            log.info("a competitor was named in a post - that sentence was taken out")
        return posts

    def _founder_gave(self, copy: str) -> bool:
        """Whether this copy is the founder's own text, typed into their request."""
        norm = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()  # noqa: E731
        said, text = norm(self._founder_request()), norm(copy)
        return bool(said and text) and text[:60] in said

    def _founder_card_led(self) -> bool:
        """Is the picture for this post mostly words - news, or the company introducing itself?

        Drawn, an introduction came back as an invented app window with a stock face, a
        "Reviewing data" bubble and, on the first try, "Get 20 qualified leads this week";
        two drawings and $0.26 for a picture that said less than the post. Set as a card,
        the words are the post's own and cannot be misspelt."""
        intent = self._founder_intent()
        return intent.get("news") is True or intent.get("introduce") is True

    def _founder_announces(self, topic: str) -> bool:
        """Is the founder asking for a post that tells people news about their own company?

        Asked of the founder's request because the agent loop that passes `announcement`
        did not pass it for "create a transition post for our system"."""
        return (self._founder_intent().get("news") is True
                and not self.brief_rules_out_announcement(f"{self._founder_request()}\n{topic}"))

    _RAISES_APPROVAL = frozenset({"schedule_social_post", "submit_campaign_for_approval"})

    def _wants_sign_off(self) -> bool:
        """The posts this turn wrote wait in Approvals: the founder asked for that, or nobody is watching.
        A plan step run overnight left three X posts in a table, which can be neither approved nor published."""
        return self._founder_intent().get("sign_off") is True or bool(getattr(self, "_hold_sends", False))

    def _leave_for_sign_off(self, output: str, actions: list) -> str:
        """The founder asked for the post to wait for their approval: put it there and say so.

        Measured: "show me the draft and put it up for my approval" came back with the draft
        and nothing in Approvals, and nobody said so. Done at the end of the turn, from the
        posts as shown, because the agent loop does not reliably take the last step itself."""
        if not self._wants_sign_off() or getattr(self, "_approval_raised", False):
            return output
        posts = [p for p in (getattr(self, "_preview_this_turn", None) or [])
                 if isinstance(p, dict) and str(p.get("copy") or "").strip()]
        if not posts:
            return output
        packed = [{"platform": p.get("platform"), "post_copy": p["copy"],
                   "asset_id": p.get("asset_id")} for p in posts]
        many = len(packed) > 1

        def queue(rows: list) -> tuple[dict, dict | None]:
            out = (self._schedule_social_post(rows[0]) if not many else
                   self._submit_campaign_for_approval(
                       {"campaign": (self._task or "Social posts").strip()[:80], "posts": rows}))
            got, act = out if isinstance(out, tuple) and len(out) == 2 else (out, None)
            return (got if isinstance(got, dict) else {}), act

        result, action = queue(packed)
        no_picture = ""
        if not result.get("approval_id") and any(p["asset_id"] for p in packed):
            # A picture that cannot be attached must not cost the approval they asked for.
            log.warning(f"queueing without the picture: {result.get('error')}")
            result, action = queue([{**p, "asset_id": None} for p in packed])
            no_picture = " The picture could not be attached, so this is the text only."
        left_out = [s for s in (result.get("skipped") or []) if isinstance(s, dict)]
        if not result.get("approval_id"):
            why = str(result.get("error") or "it could not be queued").strip().rstrip(".")
            log.warning(f"sign-off asked for and not raised: {why}")
            line = f"This is saved as a draft, but it is NOT in your approvals yet: {why}."
            action = {"type": "sign_off_not_raised", "agent": self.ROLE}
        else:
            when = str(result.get("when_local") or "").strip()
            line = (f"{'These are' if many else 'This is'} waiting in your Approvals. "
                    "Nothing goes out unless you approve"
                    + (f"; if you do, it is posted {when}." if when and not many else ".")
                    + no_picture)
            if left_out:
                line += (f" {len(left_out)} could not be added: "
                         + "; ".join(str(s.get("reason") or "") for s in left_out[:3]) + ".")
        # Carried as data as well as said: whoever relays this reply may shorten the prose.
        actions.append({**(action if isinstance(action, dict) else {"type": "sign_off"}),
                        "tell_founder": line})
        return f"{output}\n\n{line}".strip()

    def _calendar_row(self, cal, platform: str, copy: str, fields: dict) -> dict:
        """Put a post on the calendar: on the row this turn already stored for it, if there is one.

        Every draft is stored as it is written, and queueing the same post made a second row -
        the planner showed each one twice, once awaiting approval and once as a loose draft."""
        norm = lambda s: re.sub(r"[^a-z0-9]+", "", str(s or "").lower())  # noqa: E731
        used = self.__dict__.setdefault("_queued_rows", set())
        for p in getattr(self, "_posts_this_turn", None) or []:
            row_id = (getattr(self, "_draft_row_ids", None) or {}).get(id(p))
            if (not row_id or row_id in used
                    or self.canonical_social_platform(p.get("platform")) != platform):
                continue
            own = norm(p.get("copy"))
            if norm(copy) in (own, own + norm(p.get("hashtags"))):
                try:
                    # The draft keeps its own title: the topic says more than "Twitter post".
                    row = cal.update_item(self.company_id, row_id,
                                          {k: v for k, v in fields.items() if k != "title"})
                    used.add(row_id)
                    return row
                except Exception as e:
                    log.info(f"could not queue the stored draft, adding a row instead: {e}")
                    break
        return cal.create_item(self.company_id, fields)

    def _schedule_not_asked(self, tool: str):
        """The error for a schedule the founder did not ask for, or None to go ahead.

        Asked for "a transition post", the turn built a two-week calendar and a campaign
        waiting for approval, slots on Tuesday and Thursday. Held only when the founder's
        request was read and said no - a run with no request (a director's plan, a scheduled
        job) or an unreadable one keeps the tool."""
        if self._founder_intent().get("schedule") is not False:
            return None
        # Asked to leave it for their approval: the two tools that raise one are that request.
        if self._wants_sign_off() and tool in self._RAISES_APPROVAL:
            return None
        return self._err(tool, (
            "The founder asked for the post, not for it to be scheduled or queued - nothing "
            "was planned. Show the post; they publish it from its preview, or ask for a time."))

    def _picture_for_the_set(self, topic: str, posts: list) -> bool:
        """Start the requested visuals with one channel's own post and buyer angle.

        The line ON the card is written here because it is not the post: a caption is a
        paragraph with hashtags and a card carries two short lines. Failing to write one
        means no picture and the reminder below stands - the fallback is not removed by
        this, only put second.
        """
        if self._remaining_image_count() == 0:
            return False
        candidates = [p for p in posts if isinstance(p, dict) and p.get("copy")
                      and not p.get("asset_id")]
        # Instagram needs media to publish; start there when the pack's count is limited.
        first = next((p for p in candidates
                      if self.canonical_social_platform(p.get("platform")) == "instagram"),
                     candidates[0] if candidates else None)
        if not first:
            return False
        try:
            out = self._llm_json_ctx(
                "Write the two lines that go ON a branded card for this post.\n"
                "Not the caption - the caption is already written and sits beside the "
                "card. This is the headline a reader sees in the image: short, concrete, "
                "in the company's own words, no hashtags, no emoji, no quotation marks, "
                "no web address - the caption carries the link. "
                "Two lines, the second continuing the first.\n"
                "The subline is one supporting sentence, also concrete.\n"
                + self.social_channel_brief([first.get("platform")]) + "\n"
                'Return JSON: {"line1": str, "line2": str, "subline": str}',
                evidence=f"TOPIC: {topic}\n\nTHE POST:\n{str(first.get('copy'))[:900]}",
                # Words a reader sees, so the copy model writes them: on gpt-oss a transition
                # post's card said the company had moved when only its old project had.
                max_tokens=300, critique_copy=False, writing=True)
        except Exception as e:
            log.info(f"could not write the line for the set's picture: {e}")
            return False
        if not isinstance(out, dict):
            return False
        # An address on the card is checked against the company's own and fails when it is
        # any other - a transition card headlined with the old project's address was
        # rejected twice for words the caption already carried. Taken out here, in code.
        def _no_address(text: str) -> str:
            # The word that pointed at it goes too: "moved to" with nothing after it reads as cut.
            marked = self._SOCIAL_URL_RE.sub("\x00", str(text or ""))
            marked = re.sub(r"(?:\s+(?:at|on|via|visit|here|from|to))?[ \t]*\x00", "", marked, flags=re.I)
            return re.sub(r"\s{2,}", " ", marked).strip(" ,.-:")
        line1 = _no_address((out or {}).get("line1"))
        line2 = _no_address((out or {}).get("line2"))
        if not line1:
            return False
        res = self._request_image({
            "headline": (line1 + "\n" + line2).strip(),
            "post_copy": str(first.get("copy") or ""),
            "subline": str((out or {}).get("subline") or "").strip(),
            "platform": str(first.get("platform") or "linkedin").strip().lower(),
            # The exact visual brief reaches the designer with this channel's copy.
            "request": (self._task or "").strip(),
        })
        got = res[0] if isinstance(res, tuple) else res
        ok = bool(isinstance(got, dict) and got.get("success"))
        # Kept so the result can say WHY there is no picture: told only "no picture yet",
        # the writer called it optional ("no image is required for X") after the designer's
        # picture had been drawn and rejected.
        self._set_picture_refused = "" if ok or not isinstance(got, dict) else str(
            got.get("error") or "")[:500]
        log.info(f"picture for the set: {'made' if ok else 'not made'} - {topic[:60]}")
        return ok

    def _adapt_posts_for_platforms(self, args: dict):
        from app.agents.marketing.social_preview import infer_adapt_from_task, posts_for_founder
        topic = (args.get("source_topic") or "").strip()
        platforms = args.get("platforms") or []
        inf_topic, inf_plats = infer_adapt_from_task(self._task or "")
        topic = topic or inf_topic
        platforms = platforms or inf_plats
        if isinstance(platforms, str):
            platforms = [platforms]
        if not isinstance(platforms, list) or any(not isinstance(p, str) for p in platforms):
            return self._err("adapt_posts_for_platforms", "platforms must be a list of channel names")
        platforms = list(dict.fromkeys(self.canonical_social_platform(p) for p in platforms))
        # One place that is not a feed does not cancel the feeds beside it: handed
        # ["twitter", "website"], this refused both, and the loop wrote the tweet itself -
        # emoji, a retirement nobody announced - past every check below.
        feeds = [p for p in platforms if p in _SOCIAL_PLATFORMS]
        if not feeds:
            return self._err("adapt_posts_for_platforms", "Unsupported social platform requested")
        if len(feeds) != len(platforms):
            log.info(f"not social feeds, left out: {[p for p in platforms if p not in feeds]}")
        platforms = feeds
        # THE FOUNDER'S OWN WORDS OUTRANK THE MODEL'S CHOICE OF CHANNEL. Asked for "a
        # LinkedIn post", this came back with four posts - twitter, linkedin, instagram
        # and facebook - because the model passed four platforms and the only filter
        # downstream compares what it RETURNED against what it ASKED FOR. Both were four.
        #
        # Narrowing only. A founder who named a channel did not ask for the others; a
        # founder who named none is not overruled here.
        # What they NAMED, which is empty when they named nothing - not what
        # infer_adapt_from_task falls back to when it has to pick somewhere to publish.
        from app.agents.marketing.social_preview import platforms_named_in
        spoken = platforms_named_in(self._task or "")
        if spoken and platforms:
            named = {self.canonical_social_platform(p) for p in spoken}
            kept = [p for p in platforms
                    if self.canonical_social_platform(p) in named]
            if len(kept) != len(platforms):
                dropped = [p for p in platforms
                           if self.canonical_social_platform(p) not in named]
                log.info(f"founder named {sorted(named)} - dropping {dropped}")
                platforms = kept or [self.canonical_social_platform(p) for p in spoken]
        # Channels that are not run today drop out - after the founder's own words have had
        # their say; asked ONLY for those, say so.
        asked = list(platforms)
        platforms = [p for p in platforms if p in ACTIVE_PLATFORMS]
        if asked and not platforms:
            return self._err("adapt_posts_for_platforms", _NOT_RUN)
        if not topic or not platforms:
            return self._err("adapt_posts_for_platforms", "source_topic and platforms required")
        source = (args.get("source_copy") or "").strip()

        # The founder's own signal, not a guess from the words. A launch is theirs to
        # declare: everything reads a bit like news to whoever wrote it.
        # Asked of their request when the flag was not passed: "create a transition post"
        # declared it, the agent loop never set the flag, and the news went through the
        # content-first brief and every rewrite.
        # The loop's flag does not turn an introduction into news: asked to introduce the
        # company, it passed announcement=true and the post got the transition brief.
        intent = self._founder_intent()
        introducing = intent.get("introduce") is True and intent.get("news") is not True
        announce = ((bool(args.get("announcement")) and not introducing)
                    or self._founder_announces(topic))
        # Unless they asked for posts that are NOT about us - see
        # ContentBase.brief_rules_out_announcement.
        if announce and self.brief_rules_out_announcement(
                f"{getattr(self, '_task', '') or ''}\n{topic}"):
            log.info("announcement dropped: the brief asks for posts not about us")
            announce = False
        # The picture for news is a card, not a product screen - see _request_image.
        self._announcing = announce
        # The company introducing itself: told from the site's own words, and like news, not
        # rewritten after the draft - see _INTRO_BRIEF.
        introduce = (not announce and self._founder_intent().get("introduce") is True
                     and not self.brief_rules_out_announcement(f"{self._founder_request()}\n{topic}"))
        faithful = announce or introduce
        # The loop's own draft is not a source for news or an introduction. Handed one
        # ("Introducing X - your AI-powered ...") the writer polished it,
        # category label first, past the site's own words. Copy the founder gave stays.
        if faithful and source and not self._founder_gave(source):
            log.info("source copy set aside: the loop wrote it, not the founder")
            source = ""
        # What the playbook says sets us apart, and the competitors it names - the spine of
        # news and an introduction, and the names neither may carry. See stand_apart.
        apart, rivals = ("", [])
        if faithful:
            try:
                from app.services.departments.marketing_foundation import stand_apart
                apart, rivals = stand_apart(self.company_id)
            except Exception as e:
                log.debug(f"stand-apart unavailable: {e}")
        # A length the founder named. Sanity-bounded rather than trusted outright: this
        # is a target, so a wrong one costs a badly-sized post, and the platform cap is
        # applied on top of it by post_targets either way.
        try:
            asked_len = int(args.get("target_length") or 0)
        except (TypeError, ValueError):
            asked_len = 0
        asked_len = asked_len if 80 <= asked_len <= 25000 else 0
        bands = self.post_targets(asked_len or None)
        recent = self._recent_openings()
        # social_shape_brief already reads and includes rival research.
        caps = self.account_post_limits()
        hard = ("HARD limits, counted with the hashtags you write: "
                + ", ".join(f"{name} {caps.get(key, dflt)}" for key, name, dflt in
                            (("linkedin", "LinkedIn", 3000), ("twitter", "Twitter", 280),
                             ("instagram", "Instagram", 2200)))
                + f".\n")
        if caps.get("twitter", 280) <= 280:
            # True of a free account and false of a paid one, so it is said only where
            # it is true. Told this about a 25,000-character account, the writer cut a
            # post it had all the room in the world to finish.
            hard += ("The Twitter one is small - write to it, do not write a LinkedIn "
                     f"post and call it a tweet.\n")
        # HOW MANY, AND WHAT MAKES THEM DIFFERENT. Asked for two LinkedIn posts this
        # returned one - there was no count in the tool's shape, so the request could not
        # be expressed at all. And saying "write two" without saying what the second one
        # is FOR produces the same post reworded, which is worse than one post.
        try:
            per = max(1, min(5, int(args.get("posts_per_platform") or 1)))
        except (TypeError, ValueError):
            per = 1
        # A NUMBER THE FOUNDER WROTE OUTRANKS ONE THE MODEL INFERRED. The parameter above
        # exists and is honoured, and asked for "two LinkedIn posts" the model still sent
        # one - so the count is read from their sentence the same way the channel is.
        # Upward only: never trims a larger number the model chose for itself.
        from app.agents.marketing.social_preview import posts_asked_for
        spoken_count = posts_asked_for(self._task or "")
        if spoken_count > per:
            log.info(f"founder asked for {spoken_count} posts - model sent {per}")
            per = spoken_count
        many = ("" if per == 1 else
                f"Write {per} DIFFERENT posts for each platform named. Each takes a "
                f"different angle and could stand alone - its own point, its own opening, "
                f"its own reason to be read. Posts that say the same thing in different "
                f"words are one post twice; if there is genuinely only one thing to say, "
                f"say it once and return one.\n"
                # PLAN THE SET BEFORE WRITING IT. Asked for three, this returned three
                # posts with one skeleton - pain, "Alex routes it to the departments",
                # integrations, payoff - because each was written as if it were the only
                # one. A social manager decides what each post is FOR first.
                f"Plan the set the way a social media manager would, before writing a "
                f"word: give each post a different job - a sharp point of view, what the "
                f"product actually does in one specific situation, a problem the reader "
                f"recognises in their own week - and a different shape to match. A "
                f"situation is told as the reader's own or as what the product does, never "
                f"as a customer, founder or company that told us something - unless that "
                f"story is in the context above, no such person exists. How the "
                f"product works is explained in at most one of them; the others trust it. "
                f"Open each with a line that earns the click before LinkedIn's 'see more'. "
                f"The post that carries the image is the one whose idea is most visual.\n")

        # WRITTEN ONCE A TURN. The agent called this twice for the same feed and the founder,
        # who asked for one post, got two tweets - the second carrying a feature nobody
        # mentioned - and a second picture that cost another two minutes.
        earlier = [p for p in (getattr(self, "_posts_this_turn", None) or [])
                   if isinstance(p, dict) and str(p.get("copy") or "").strip()]
        have: dict = {}
        for p in earlier:
            k = self.canonical_social_platform(p.get("platform"))
            have[k] = have.get(k, 0) + 1
        if earlier and all(have.get(self.canonical_social_platform(p), 0) >= per for p in platforms):
            return ({"success": True, "already_written": True, "posts": self._sample(earlier),
                     "instruction": "These posts were already written this turn for the same "
                                    "platforms. Show them as they are - do not write another set, "
                                    "and do not call this tool again for them."},
                    {"type": "adapt_posts_for_platforms", "topic": topic, "agent": self.ROLE})

        from app.agents.language_pref import publish_language_instruction

        data = self._llm_json_ctx(
            f"Adapt social content for topic '{topic}' on: {', '.join(platforms)}.\n"
            + many
            + (f"Source copy: {source[:500]}\n" if source else
               # News and introductions are written new. Told to "use existing copy", the
               # turn-end intro took an earlier post out of memory - category label and all -
               # while the same brief written fresh opened on the site's own line.
               "Write it new, from the founder's request and the company's own words - not "
               "from any earlier post in the context.\n" if faithful else
               "Use existing copy from context.\n")
            # One brief for both writers - see ContentBase.social_shape_brief.
            + self.social_shape_brief(recent=recent, announcement=announce,
                                      target_len=asked_len or None, topic=topic) + "\n\n"
            + (_NEWS_BRIEF if announce else _INTRO_BRIEF if introduce else "")
            + (f"WHAT SETS US APART (our playbook's competitor analysis - say it in our own "
               f"and the site's words; never name a competitor):\n{apart}\n\n" if apart else "")
            + publish_language_instruction(self._task or "", topic) + "\n"
            # THE CEILINGS THIS ACCOUNT HAS. This sentence used to name 3000/280/2200
            # while the brief above it named whatever the account actually has - two
            # different numbers for one platform in a single prompt, and on a Premium X
            # account the more specific-looking one was the wrong one.
            + hard
            + "Say only what this company has actually said about itself. The context above "
            "is what we know; anything absent from it is not ours to assert, and that "
            "includes what is unfinished. A post claiming parts of the product are 'in "
            "beta' or 'in development' is a claim about their roadmap, and if they did "
            "not say it, we do not know it.\n"
            "Return JSON: {\"posts\": [{\"platform\": str, \"copy\": str, \"hashtags\": str, "
            "\"format\": str, \"char_count\": str, \"cta\": str}]" + self.NEEDS_SPEC + "}",
            # No earlier posts recalled for news or an introduction: see the source line above.
            recall_query="" if faithful else f"social posts {topic}",
            max_tokens=2800, writing="draft", critique_copy=False,
        )
        gaps = self.founder_gap(data)
        if gaps:
            log.info(f"post needs the founder first: {gaps}")
            return self.founder_gap_error("adapt_posts_for_platforms", gaps)
        generated = data.get("posts") if isinstance(data, dict) else None
        posts = [p for p in (generated if isinstance(generated, list) else [])
                 if isinstance(p, dict) and isinstance(p.get("copy"), str) and p["copy"].strip()]
        if not posts:
            return self._empty_llm("adapt_posts_for_platforms")

        # ONLY THE PLATFORMS THAT WERE ASKED FOR. Handed a sub-task reading "Adapt copy
        # for X platform" - where X is the platform's actual name and also the letter a
        # summariser uses for a placeholder - this produced an Instagram post nobody
        # wanted, carrying an agent's own hedge about pricing as its caption. The
        # requested list is known here and is not a matter of interpretation.
        # X and Twitter are one platform under two names, and the two names arrive from
        # different places - the founder writes X, the tool schema says twitter. Compared
        # raw, the filter drops exactly the post it was asked to keep.
        # A REFUSAL IS NOT A POST. "I don't have a confirmed price I can quote here" is
        # the right thing to say to a person who asked us for one; as a caption it is
        # nothing. One reached the drafts table, was recalled as context on the next run,
        # and opened a brand new LinkedIn post - a bad draft that is kept becomes an
        # example. Dropped here so it is never stored, never shown, never learned from.
        from app.agents.marketing.reply_claims import is_holding_line
        real = [p for p in posts
                if not is_holding_line(str((p or {}).get("copy") or ""))]
        if len(real) != len(posts):
            log.warning(f"dropped {len(posts) - len(real)} post(s) that were a holding "
                        f"reply rather than copy")
            posts = real
        if not posts:
            return self._err("adapt_posts_for_platforms",
                             "every draft came back as a refusal to guess rather than "
                             "copy - nothing was written")
        # AN OFFER THAT HAS ENDED IS NOT A CALL TO ACTION. Written in November, a post closed on
        # "extra 15% off if you order by Oct 5" - read off the site, or off an old draft. The
        # sentence that names a date that has passed is taken out; the rest of the post stands.
        from app.services.content.ended import passed_dates, without_ended
        for p in posts:
            if passed_dates(p["copy"]):
                log.warning(f"post: took out a sentence naming a passed date {passed_dates(p['copy'])[:2]}")
                p["copy"] = without_ended(p["copy"])
        posts = [p for p in posts if len(p["copy"].strip()) >= 8]
        if not posts:
            return self._err("adapt_posts_for_platforms",
                             "every draft was built on an offer or date that has passed - nothing "
                             "current was left to post")

        asked = {self.canonical_social_platform(p) for p in platforms if str(p).strip()}
        if asked:
            kept = [p for p in posts if self.canonical_social_platform(p.get("platform")) in asked]
            dropped = len(posts) - len(kept)
            if dropped:
                log.info(f"dropped {dropped} post(s) for platforms nobody asked for: "
                         f"wanted {sorted(asked)}")
                posts = kept

        # AS MANY AS WERE ASKED FOR, NOT AS MANY AS CAME BACK. Asked for "one LinkedIn post
        # and one X post", the draft returned two of each and the founder got two LinkedIn
        # posts. The count was only ever raised to meet the ask, never held to it.
        per_platform: dict = {}
        capped = []
        for p in posts:
            k = self.canonical_social_platform(p.get("platform"))
            per_platform[k] = per_platform.get(k, 0) + 1
            if per_platform[k] <= per:
                capped.append(p)
        if len(capped) != len(posts):
            log.info(f"kept {per} post(s) per platform of {len(posts)} drafted")
            posts = capped

        url_source = f"{getattr(self, '_task', '')}\n{self._founder_request()}\n{topic}\n{source}"
        posts = self.ensure_social_platforms(posts, platforms, topic=topic)
        # NEWS IS SAID ONCE, IN THE FOUNDER'S FACTS, AND LEFT ALONE. Every pass below writes
        # prose: on a transition post they gave the second tweet a "different angle" (a
        # product feature nobody asked about), grew the post to a target length with claims
        # to fill it, and re-edited the story until the old project's new address was gone.
        # The draft is the strongest writer's; what follows it on news is the checks only.
        if not faithful:
            posts = self.differentiate_social_posts(posts, topic=topic)
        posts = self.ground_social_urls(posts, url_source)

        if not faithful:
            # SHORT POSTS ARE REWRITTEN ONE AT A TIME - see grow_thin. Sent the batch and
            # told which post was short, the writer grew the wrong one.
            posts = self.grow_thin(posts, bands, topic)
            # Humanised AFTER growing - every stage that writes prose puts the tells back -
            # and before the URL, language and limit checks, which then run on what ships.
            posts = self.humanize_social(posts)
        posts = self.dedupe_within_platform(posts)
        # Read as a set once it is all written - see edit_social_set.
        # The critic reads each post once, finished - not the draft and then the grown copy again -
        # and before the set's editor and judge, so the last word is the stronger reader's.
        if not faithful:
            if not self._task_targets_foreign_site():   # judged against who WE are, so not for another brand
                posts = self._improve_copy_fields(posts, topic=topic, claims=False)
            posts = self.edit_social_set(posts, topic)
        posts = self.strip_social_dashes(posts)   # the editor writes them back in
        if rivals:
            posts = self._without_rivals(posts, rivals)
        posts = self.ground_social_urls(posts, url_source)
        posts = self.ensure_publish_language(posts, topic)

        # ONE RE-ASK, WITH THE REAL NUMBERS. The instruction to respect the limit is in
        # the prompt above and was ignored; a measured overage is harder to argue with
        # than a guideline. If the second attempt is still over, the founder is told
        # rather than handed a post that silently cannot be published.
        trimmed: list = []
        over = self.enforce_post_limits(posts, self.account_post_limits())
        if over:
            detail = "; ".join(f"{o['platform']} is {o['actual']} characters against a {o['limit']} limit"
                               for o in over)
            posts = self.rewrite_over_limit(posts, topic)   # sent alone and put back by index
            over = self.enforce_post_limits(posts, self.account_post_limits())
            if over:
                # The rewrite has had its turn and the post still cannot be published.
                # Whole sentences come off the end until it fits - see fit_to_limit -
                # and the founder is told what came off, because that is the only part
                # of this they can actually judge.
                log.warning(f"posts still over limit after one rewrite: {detail}")
                trimmed = self.fit_to_limit(posts, self.account_post_limits())
                over = self.enforce_post_limits(posts, self.account_post_limits())

        # Figures and waitlists we hold nothing for are cut, not just reported.
        removed_claims = self.drop_invented_specifics(posts)
        # The same check Blake's path runs - see ContentBase.strip_unsourced - and what it flags is
        # rewritten out once before anyone sees it (ensure_sourced).
        unsourced = self.ensure_sourced(posts, topic)
        # That rewrite is a writer too, and ran after the last clean-up: it put non-breaking
        # hyphens back into a published brand name.
        posts = self.strip_social_dashes(posts)

        # Later rewrites must not reintroduce the same caption under different labels.
        from app.services.content.social_channel_strategy import duplicate_channel_posts
        repeated = duplicate_channel_posts(posts)
        if repeated:
            return self._err("adapt_posts_for_platforms",
                             "Channel adaptation still repeats the same caption. Rewrite the "
                             "affected channels with distinct angles before saving the batch.")
        present = {self.canonical_social_platform(p.get("platform")) for p in posts
                   if str(p.get("copy") or "").strip()}
        if not asked.issubset(present):
            return self._err("adapt_posts_for_platforms",
                             "The draft is incomplete for: " + ", ".join(sorted(asked - present)))

        self.fill_post_fields(posts)
        # Stored first: _store_drafts is what pairs each post with its image, and the
        # preview card should show the same pairing that was saved.
        self._store_drafts(topic, posts)
        preview = posts_for_founder(posts)
        # KEPT SO A LATER IMAGE CAN FIND THEM. The model decides whether it writes the
        # post or asks for the picture first, and the pairing has to work either way -
        # see _record_asset_from_designer.
        self._posts_this_turn = posts
        self._preview_this_turn = preview

        rows = [[p.get("platform"), p.get("copy"), p.get("hashtags"),
                 p.get("format"), p.get("char_count"), p.get("cta")] for p in posts]
        self._publish_table(f"Adapted posts - {topic}",
                            ["platform", "copy", "hashtags", "format", "char_count", "cta"], rows)
        self._auto_save(f"Adapted social posts for '{topic}': {len(posts)} platforms")
        # The adapted copy IS the deliverable - return it, not just a count. Handing back
        # only {posts: 6, platforms: [...]} left this agent unable to show the post it had
        # just written, so it described the exported spreadsheet's columns instead.
        # The post exists and has nowhere to go. This is the moment to say so - the
        # founder has just read copy they like, and finding out at APPROVAL time that
        # nothing can publish it is a wasted trip. Naming it here also makes the offer
        # concrete: connect this, and this specific post goes out.
        wanted = [str(p).strip().lower() for p in platforms if str(p).strip()]
        missing = [p for p in wanted
                   if p in ACTIVE_PLATFORMS and not self.provider_connected(p)]

        # THE POSTS THAT HAVE NO PICTURE, named here rather than left to a step in the
        # brief. Measured across ten founder messages: the step holds on a long turn and
        # slips on a short one - four platform posts came back with two pictures, a single
        # LinkedIn post came back with none. A gap is acted on when it is put in front of
        # someone at the moment it opens, which is what this result already does for
        # unsupported claims and unconnected platforms.
        bare = [str(p.get("platform") or "?") for p in posts
                if isinstance(p, dict) and not str(p.get("asset_id") or "").strip()]

        result = {"success": True, "topic": topic, "posts_count": len(posts),
                  "posts": self._sample(posts),
                  "without_picture": bare or None,
                  "over_limit": over or None,
                  "trimmed_to_fit": trimmed or None,
                  "unsourced_claims": unsourced or None,
                  "removed_claims": removed_claims or None,
                  "status": "DRAFT - needs user approval before publishing",
                  "instruction": "REPRODUCE THIS COPY, DO NOT REWRITE IT. The text in "
                                 "`posts` is the deliverable, and it has already been "
                                 "checked for length, for markdown, for emoji and for "
                                 "claims we cannot support. Re-wording undoes all of it: "
                                 "a clean stored draft reached a founder as an "
                                 "emoji-laden paraphrase nobody had checked. Quote it "
                                 "exactly, per platform. The CSV/xlsx is a convenience "
                                 "export - never describe the file or its columns in "
                                 "place of the post. A feed preview card is shown next "
                                 "to your reply — do not re-type the caption as a wall "
                                 "of text."}

        if bare and len(bare) == len(posts):
            # NOT ONE OF THEM HAS A PICTURE, so this is not a judgement call and it is not
            # left to the agent to remember. Measured: the notice below was delivered on
            # the largest request and no image followed - on that turn `request_image` was
            # never even planned. A reminder holds on a short turn and slips on a long one.
            made = self._picture_for_the_set(topic, posts)
            if made:
                bare = [str(p.get("platform") or "?") for p in posts
                        if isinstance(p, dict) and not str(p.get("asset_id") or "").strip()]
                result["without_picture"] = bare or None
        remaining_images = self._remaining_image_count()
        refused = str(getattr(self, "_set_picture_refused", "") or "").strip() if bare else ""
        if refused:
            # DRAWN AND REJECTED, NOT MISSING. Asking for another one here re-ran the whole
            # set - a second post and a second rejected picture, five minutes for one post.
            result["picture_not_passed"] = refused
            result["instruction"] += (
                f" The designer drew a picture for these posts and it did not pass review: "
                f"{refused} Never call the picture optional or not needed, and do not ask "
                f"for another one this turn.")
        elif bare and remaining_images:
            # Logged so a run that produced no picture can be read afterwards: whether
            # this notice was ever put in front of the agent, or the posts came from
            # somewhere else entirely, are different faults with different fixes.
            log.info(f"posts without a picture: {bare} - telling the agent to ask")
            # SAID WITH THE POSTS, NOT BEFORE THEM. The founder asked for something to be
            # said, and a picture is part of saying it - they rarely think to ask for one
            # and should not have to.
            result["instruction"] += (
                f" These posts have no picture yet: {', '.join(bare[:6])}. Call "
                f"`request_image` for up to {remaining_images} of them, respecting any "
                f"channel the founder specified. Use each post's own words, buyer problem "
                f"and channel-specific visual treatment. Never exceed the requested count.")
        if any(self.canonical_social_platform(p.get("platform")) == "instagram"
               and not p.get("asset_id") for p in posts):
            result["instruction"] += (
                " Instagram copy without an image/video is a draft only; say that media "
                "is required before publishing it as a feed post.")

        if unsourced:
            # SAID BEFORE THE POST, NOT AFTER IT. A founder who has already read a post
            # they like will publish it; the moment to say "these two sentences are not
            # backed by anything we hold" is before they decide, not as a footnote.
            quoted = "; ".join(
                f"{u.get('platform')}: " + " | ".join(str(c) for c in (u.get('claims') or [])[:3])
                for u in unsourced if isinstance(u, dict))
            result["instruction"] = (
                "BEFORE the post, say plainly that some of it is not supported by "
                "anything on file, and quote the exact phrases: " + quoted[:600] +
                ". Do not soften this into 'you may want to verify' - name the sentences "
                "and say we could not source them, so they can fix or cut them. THEN give "
                "the post. " + result["instruction"])

        if removed_claims:
            cut = "; ".join(" | ".join(r["removed"][:3]) for r in removed_claims)
            result["instruction"] = (
                "BEFORE the post, say that you cut these sentences because nothing on file "
                "backs them (a figure or a waitlist we do not have), and quote them: "
                + cut[:600] + ". THEN give the post. " + result["instruction"])

        if trimmed:
            # Said plainly, once, after the post. A cut nobody mentions is how a founder
            # publishes a shorter post than they approved.
            cut = "; ".join(f"{t['platform']} ({t['was']} -> {t['now']} of {t['limit']})"
                            for t in trimmed)
            result["instruction"] += (
                f" THEN say, in one line after the post, that it would not fit and the "
                f"last sentence was cut to make it publishable: {cut}. Quote what was "
                f"removed so they can put it back a different way if it mattered.")

        actions = {"type": "adapt_posts_for_platforms", "topic": topic, "agent": self.ROLE,
                   "social_posts": preview}

        # What the founder must be told beside the posts, kept for the end of the turn - see
        # _posts_as_written. Each is a fact this tool measured, not a sentence to be written.
        notes: list[str] = []
        for u in unsourced or []:
            if isinstance(u, dict) and u.get("claims"):
                notes.append(f"Not backed by anything on file ({u.get('platform')}): "
                             + " | ".join(str(c) for c in u["claims"][:3]))
        for r in removed_claims or []:
            if isinstance(r, dict) and r.get("removed"):
                notes.append("Taken out, nothing on file backs it: " + " | ".join(r["removed"][:3]))
        for t in trimmed or []:
            notes.append(f"Cut to fit {t['platform']}: {t['was']} -> {t['now']} characters "
                         f"of {t['limit']}.")
        if missing:
            notes.append(", ".join(m.replace("_", " ").title() for m in missing)
                         + " is not connected yet, so the post cannot go out there until it is.")
        self._adapt_notes = notes

        if missing:
            names = ", ".join(m.replace("_", " ").title() for m in missing)
            result["not_connected"] = missing
            result["instruction"] += (
                f" THEN say plainly that {names} is not connected yet, so this post cannot "
                f"go out there - and that connecting takes a moment and this same post can "
                f"then be scheduled. A Connect button is shown below; do not describe the "
                f"steps, and never imply the post is already scheduled."
            )
            # Keep the captions on this action. Replacing it with a bare Connect card
            # is how the founder got a setup wall and never saw the post.
            actions = {"type": "connect_tool_suggestion", "provider": missing[0],
                       "reason": f"Connect {missing[0].replace('_', ' ').title()} to publish "
                                 f"this post - the copy is ready.",
                       "agent": self.ROLE,
                       "social_posts": preview}
        return (result, actions)

    def _posting_queue(self, args: dict):
        held = self._schedule_not_asked("posting_queue")
        if held:
            return held
        campaign = self._subject(args, "campaign")
        if not campaign:
            return self._err("posting_queue", "campaign required")
        count = args.get("posts_count") or "6"

        data = self._llm_json_ctx(
            f"Build posting queue for campaign '{campaign}', ~{count} posts.\n"
            "Do not invent a best time or 10:00. Leave scheduled_at as a day; the "
            "clock is stamped from published history or an unmeasured plan.\n"
            "Return JSON: {\"queue\": [{\"slot\": int, \"platform\": str, \"copy_preview\": str, "
            "\"media\": str, \"scheduled_at\": str, \"status\": str (draft/ready/blocked), "
            "\"blocker\": str}]}",
            recall_query=f"social queue {campaign}",
            max_tokens=2600,
        )
        from app.agents.marketing.best_times import pack_for_company, stamp_slots
        pack = pack_for_company(self.company_id)
        queue = stamp_slots(data.get("queue") or [], pack, company_id=self.company_id)
        if not queue:
            return self._empty_llm("posting_queue")
        # THE SAME BAR AS A POST, because the founder reads it as one. Called a preview
        # and shown as the copy, this went out with "Learn more 👉 [link]", with emoji the
        # rules strip everywhere else, and describing a one-stop shop of pre-made agents -
        # which is not this company. `_adapt_posts_for_platforms` checks all of that and
        # the queue went around it.
        queue_unsourced = self._check_queue_copy(queue)

        if queue_unsourced:
            log.warning(f"queue copy carries {len(queue_unsourced)} unsupported claim(s)")
        real_assets = getattr(self, "_generated_assets", None) or []
        rows = [[q.get("slot"), q.get("platform"), q.get("copy_preview"),
                 name_no_invented_files(q.get("media"), real_assets),
                 q.get("scheduled_at"), q.get("status"), q.get("blocker")] for q in queue]
        self._publish_table(f"Posting queue - {campaign}",
                            ["slot", "platform", "copy_preview", "media",
                             "scheduled_at", "status", "blocker"], rows)
        ready = sum(1 for q in queue if (q.get("status") or "").lower() == "ready")
        self._auto_save(f"Posting queue '{campaign}': {len(queue)} posts, {ready} ready")
        return (
            {"success": True, "campaign": campaign, "total": len(queue), "ready": ready,
             "best_times": pack,
             "instruction": self._file_instruction("posting queue")
             + " Times are measured from our posts or an unmeasured plan — never a 10am peak."
             # A queue is a plan of the posts: a step's three X posts sat in a table with nothing to approve.
             + " The queue publishes nothing and the founder cannot approve it: posts meant for their"
               " review go to Approvals with submit_campaign_for_approval."},
            {"type": "posting_queue", "campaign": campaign, "agent": self.ROLE,
             "best_times": pack},
        )

    def _evergreen_recycle(self, args: dict):
        """SocialBee: categories + rotation of copy already on file. Nothing is posted."""
        from app.agents.marketing.evergreen import format_evergreen_card, pack_for_company
        from app.agents.marketing.social_preview import posts_for_founder

        days = args.get("recycle_after_days")
        try:
            days = int(days) if days is not None else None
        except (TypeError, ValueError):
            days = None
        pack = pack_for_company(self.company_id, rest_days=days)
        card = format_evergreen_card(pack)
        preview = []
        for cat in pack.get("categories") or []:
            for p in cat.get("posts") or []:
                if p.get("kind") in ("recycle", "first_post") and (p.get("copy") or "").strip():
                    preview.append({"platform": p.get("platform"), "copy": p["copy"]})
        preview = posts_for_founder(preview)[:6]
        return (
            {"success": True, "evergreen": pack, "deliverable": card,
             "empty": bool(pack.get("empty")),
             "instruction": (
                 "The evergreen card is the deliverable. Quote the categories and "
                 "whether each item is a recycle, a first post, or too soon. Do not "
                 "invent posts. Nothing was published from chat."
             )},
            {"type": "evergreen_recycle", "agent": self.ROLE, "evergreen": pack,
             "social_posts": preview},
        )

    def _hashtag_strategy(self, args: dict):
        topic = self._subject(args, "topic")
        if not topic:
            return self._err("hashtag_strategy", "topic required")
        platforms = args.get("platforms") or ["LinkedIn", "Instagram"]
        geo = args.get("geo") or ""

        evidence = self._search_web(f"hashtags {topic} {geo} social media".strip())
        data = self._llm_json_ctx(
            f"Hashtag strategy for '{topic}' on {', '.join(platforms)}"
            f"{self._opt('geo', geo)}.\n"
            "Return JSON: {\"sets\": [{\"platform\": str, \"branded\": str, \"niche\": str, "
            "\"discovery\": str, \"avoid\": str}]}",
            evidence=evidence,
            recall_query=f"hashtags {topic}",
            max_tokens=2200,
        )
        sets = data.get("sets") or []
        if not sets:
            return self._empty_llm("hashtag_strategy")

        rows = [[s.get("platform"), s.get("branded"), s.get("niche"),
                 s.get("discovery"), s.get("avoid")] for s in sets]
        self._publish_table(f"Hashtag strategy - {topic}",
                            ["platform", "branded", "niche", "discovery", "avoid"], rows)
        self._auto_save(f"Hashtag strategy for '{topic}': {len(sets)} platform sets")
        return (
            {"success": True, "topic": topic, "platform_sets": len(sets),
             "instruction": self._file_instruction("hashtag matrix")},
            {"type": "hashtag_strategy", "topic": topic, "agent": self.ROLE},
        )

    def _engagement_playbook(self, args: dict):
        from app.agents.marketing.reply_claims import (
            comment_from_task, specific_comment_reply_task,
        )
        # Live: Quinn planned playbook + community_reply for one Slack comment. The
        # playbook file is what Alex quoted as "the reply you can post", Slack OAuth
        # and all. A single comment is a reply, not a rules file.
        if specific_comment_reply_task(self._task or ""):
            return self._community_reply({
                "message": comment_from_task(self._task or "") or (args.get("goal") or ""),
                "platform": (args.get("platform") or ""),
                "context": "one comment — draft the reply, do not write a playbook",
            })
        goal = self._subject(args, "goal")
        if not goal:
            return self._err("engagement_playbook", "goal required")
        platforms = args.get("platforms") or ["LinkedIn", "Instagram"]

        data = self._llm_json_ctx(
            f"Engagement playbook for goal: {goal}, platforms: {', '.join(platforms)}.\n"
            "Return JSON: {\"rules\": [{\"scenario\": str, \"response_template\": str, "
            "\"tone\": str, \"escalate_if\": str}]}",
            recall_query=f"social engagement {goal}",
            max_tokens=2400,
        )
        rules = data.get("rules") or []
        if not rules:
            return self._empty_llm("engagement_playbook")

        rows = [[r.get("scenario"), r.get("response_template"), r.get("tone"), r.get("escalate_if")]
                for r in rules]
        self._publish_table(f"Engagement playbook - {goal}",
                            ["scenario", "response_template", "tone", "escalate_if"], rows)
        self._auto_save(f"Engagement playbook ({goal}): {len(rules)} scenarios")
        return (
            {"success": True, "goal": goal, "scenarios": len(rules),
             "instruction": self._file_instruction("engagement playbook")},
            {"type": "engagement_playbook", "goal": goal, "agent": self.ROLE},
        )

    def _cross_post_rollout(self, args: dict):
        title = (args.get("content_title") or "").strip()
        platforms = args.get("platforms") or []
        if not title or not platforms:
            return self._err("cross_post_rollout", "content_title and platforms required")
        launch = args.get("launch_date") or "TBD"

        data = self._llm_json_ctx(
            f"Cross-post rollout for '{title}' on {', '.join(platforms)}, launch: {launch}.\n"
            "Return JSON: {\"steps\": [{\"order\": int, \"platform\": str, \"delay\": str, "
            "\"hook\": str, \"format\": str, \"notes\": str}]}",
            recall_query=f"cross post {title}",
            max_tokens=2400,
        )
        steps = data.get("steps") or []
        if not steps:
            return self._empty_llm("cross_post_rollout")

        rows = [[s.get("order"), s.get("platform"), s.get("delay"),
                 s.get("hook"), s.get("format"), s.get("notes")] for s in steps]
        self._publish_table(f"Cross-post rollout - {title}",
                            ["order", "platform", "delay", "hook", "format", "notes"], rows)
        self._auto_save(f"Cross-post rollout for '{title}': {len(steps)} steps")
        return (
            {"success": True, "content_title": title, "steps": len(steps),
             "instruction": self._file_instruction("cross-post rollout plan")},
            {"type": "cross_post_rollout", "title": title, "agent": self.ROLE},
        )

    def _social_performance_snapshot(self, args: dict):
        period = (args.get("period") or "last 30 days").strip()
        platforms = args.get("platforms") or ["LinkedIn", "Instagram"]
        connected = self._connected_platforms()

        # Ask the platforms what actually happened, before asking a model to describe it.
        # Instagram and Facebook both expose account insights, and until this was wired a
        # connected account still produced a template - because the only figures on offer
        # were ones the model supplied, which is to say none.
        measured: list[str] = []
        try:
            from app.services.social.social_comments_service import SocialCommentsService

            svc = SocialCommentsService(self.company_id)
            for plat in ("instagram", "facebook"):
                got = svc.account_insights(plat)
                if got.get("ok"):
                    measured.append(f"{plat}: {str(got.get('data'))[:900]}")
        except Exception as e:
            log.debug(f"insights unavailable: {e}")

        note = (
            "Use ONLY the real figures below as values. Any metric not in them keeps an "
            "EMPTY value - never estimate one to fill the row."
            if measured else
            "Nothing measurable is connected - produce a tracking template with EMPTY "
            "values, never invented follower/engagement numbers."
        )
        measured_block = ("\n\nREAL FIGURES, pulled from the platforms just now:\n"
                          + "\n".join(measured)) if measured else ""

        # DO NOT ASK FOR WHAT CANNOT EXIST. `top_posts` needs engagement figures, and with
        # nothing measurable the model can only invent them - then the answer is thrown
        # away, because the payload below never carries it. Timed at ~45s for this single
        # call: the invention was paid for in full, discarded, and left sitting in the
        # model's own context while it wrote everything else in the snapshot.
        shape = ("{\"kpis\": [{\"platform\": str, \"metric\": str, \"value\": str, "
                 "\"benchmark\": str}], \"actions\": [str]}")
        if measured:
            shape = ("{\"kpis\": [{\"platform\": str, \"metric\": str, \"value\": str, "
                     "\"benchmark\": str}], \"top_posts\": [{\"platform\": str, "
                     "\"summary\": str, \"engagement\": str}], \"actions\": [str]}")
        data = self._llm_json_ctx(
            f"Organic social performance snapshot for {period}, platforms: {', '.join(platforms)}. "
            f"{note}{measured_block}\n"
            f"Return JSON: {shape}",
            recall_query=f"social performance {period}",
            max_tokens=2400 if measured else 1200,
        )
        kpis = data.get("kpis") or []
        if not kpis:
            return self._empty_llm("social_performance_snapshot")

        # The prompt above asks for empty values when no account is connected. Asking is
        # not enough - whatever the model returned went straight into the table, which is
        # the same defect the email snapshot had: a follower count nobody measured,
        # printed beside a benchmark, reads as measured.
        def value_of(k: dict) -> str:
            return str(k.get("value") or "") if measured else ""

        rows = [[k.get("platform"), k.get("metric"), value_of(k), k.get("benchmark")]
                for k in kpis]
        # Named for what it is. "Social performance" over a column of blanks reads as
        # broken; nothing is broken, there is simply nothing connected to measure it.
        title = (f"Social performance - {period}" if measured
                 else f"Social metrics to track - {period} (nothing connected to measure them)")
        self._publish_table(title, ["platform", "metric", "value", "benchmark"], rows)
        self._auto_save(f"Social performance snapshot ({period}): {len(kpis)} KPIs")
        return (
            {"success": True, "period": period, "connected": connected,
             "actions": self._sample(data.get("actions") or []),
             "instruction": (self._file_instruction("performance snapshot") if measured
                             else self._unmeasured_instruction(connected))},
            {"type": "social_performance_snapshot", "period": period, "agent": self.ROLE},
        )

    @staticmethod
    def _unmeasured_instruction(connected: list) -> str:
        """What to say when there are no figures - which is not the same as no account.

        `measured` is built only from Instagram and Facebook account insights, because
        those are the two that expose them. On a workspace where LinkedIn is connected and
        neither of those is, the old line told Alex to say "no social account is connected"
        while the same payload carried connected: ["LinkedIn"]. Two different facts had
        been folded into one sentence, and the founder was told the false half about an
        account they had just finished connecting.
        """
        names = [str(c) for c in (connected or []) if str(c).strip()]
        if not names:
            return ("SAY PLAINLY that no social account is connected, so these are the "
                    "metrics to track and not results. Do not present any of it as "
                    "performance. Offer to connect an account.")
        joined = ", ".join(names)
        return (f"{joined} IS connected - say so, and do not offer to connect it again. "
                f"What is missing is FIGURES: nothing here exposes follower, reach or "
                f"engagement numbers we can read, so everything below is a metric to track "
                f"and not a result. Present no number as measured performance.")

    def _schedule_social_post(self, args: dict):
        held = self._schedule_not_asked("schedule_social_post")
        if held:
            return held
        platform = self.canonical_social_platform(args.get("platform"))
        copy = (args.get("post_copy") or "").strip()
        if not platform or not copy:
            return self._err("schedule_social_post", "platform and post_copy required")
        if platform not in ACTIVE_PLATFORMS:
            return self._err("schedule_social_post", _NOT_RUN)
        from app.services.content.ended import is_refusal
        if is_refusal(copy):
            return self._err("schedule_social_post", _NOT_A_POST)

        # One time, settled before anything is written: the calendar, the approval and the
        # reply all carry this same moment - see _resolve_when.
        sched_iso, when_note, when_err = self._resolve_when(platform, args.get("scheduled_at"))
        if when_err:
            return self._err("schedule_social_post", when_err)
        media = args.get("media_notes") or ""
        campaign = args.get("campaign") or ""
        title = campaign or f"{platform.title()} post"

        # Posts a person approves pass the same checks as adapted ones - see _finish_written.
        checked = [{"platform": platform, "copy": copy}]
        notes = self._finish_written(checked, campaign or title)
        over = notes["over"]
        copy = checked[0]["copy"]
        changed = self._what_changed(notes)
        if not copy:
            return self._err("schedule_social_post", "Post copy is empty after review")
        if over:
            return self._err("schedule_social_post",
                             f"Post is {over[0]['actual']} characters against {platform}'s "
                             f"{over[0]['limit']} limit. Shorten it and submit again.")

        # A real picture, not a note about one. `media_notes` was always prose - "carousel,
        # 3 slides" - so nothing an approval carried could ever be published with an image.
        image_url = ""
        asset_id = (args.get("asset_id") or "").strip()
        if asset_id:
            from app.services.content.social_media_upload import publishable_url
            staged = publishable_url(self.company_id, asset_id)
            if not staged.get("ok"):
                return self._err("schedule_social_post",
                                 f"that image can't be published: {staged.get('error')}")
            image_url = staged["url"]

        # Instagram has NO text-only post. Queueing one produces an approval a founder
        # signs off and a publish that cannot succeed - the failure arrives last, after
        # they have been told it is scheduled.
        if platform == "instagram" and not image_url:
            return self._err(
                "schedule_social_post",
                "Instagram posts must have an image - the API has no text-only post. Ask "
                "Jordan for a visual, then schedule this with its asset_id.")

        calendar_row = None
        try:
            from app.services.scheduling.calendar_service import CalendarService
            calendar_row = self._calendar_row(CalendarService(), platform, copy, {
                "department_id": self._dept_id,
                "title": title[:500],
                "content_type": "post",
                "platform": platform,
                "status": "scheduled",
                "scheduled_at": sched_iso,
                "body": copy,
                "author_name": self.node.get("name"),
                "author_role": self.ROLE,
                "metadata": {"media_notes": media, "campaign": campaign,
                             "asset_id": asset_id or None, "image_url": image_url or None},
            })
        except Exception as e:
            log.warning(f"calendar item for schedule_social_post failed: {e}")

        from app.services.workflow.approval_service import ApprovalService
        approval = ApprovalService().request_approval(
            company_id=self.company_id,
            title=f"Publish {platform} post{f': {campaign}' if campaign else ''}",
            type="social_post",
            payload={
                "platform": platform,
                "post_copy": copy,
                # The slot itself, never "asap": approving holds the post until this moment.
                # As "asap" the planner showed tomorrow 09:00 and approving published at once.
                "scheduled_at": sched_iso,
                "media_notes": media,
                "campaign": campaign,
                # What the publisher actually posts. The link is signed and short-lived,
                # so an approval left sitting for a day needs it re-staged rather than
                # silently posting from a dead URL.
                "asset_id": asset_id or None,
                "image_url": image_url or None,
                "requested_by": self.node.get("name"),
                "calendar_item_id": (calendar_row or {}).get("id"),
            },
            department_id=self._dept_id,
            risk_level="high",
            created_by=self.node.get("name"),
        )
        if not approval:
            return self._err("schedule_social_post", "could not create approval")
        self._approval_raised = True
        if calendar_row and approval.get("id"):
            try:
                from app.services.scheduling.calendar_service import CalendarService
                CalendarService().update_item(
                    self.company_id, calendar_row["id"],
                    {"approval_id": approval["id"], "metadata": {
                        **(calendar_row.get("metadata") or {}),
                        "approval_id": approval["id"],
                    }},
                )
            except Exception:
                pass
        self._auto_save(f"Social post on {platform} queued for approval"
                        f"{f' ({campaign})' if campaign else ''}")
        # If the platform isn't linked, the post can be queued and approved but CANNOT
        # publish - say so, and offer the connect. Silently scheduling to a dead platform
        # is the same lie the ads managers used to tell about launching.
        connected = self.provider_connected(platform)
        extra_action = None
        if not connected:
            label = platform.title()
            instruction = (
                f"The post is queued on the Marketing Calendar pending approval - but "
                f"{label} is NOT connected, so it CANNOT publish until it is linked in "
                f"Integrations. Say both plainly: it's drafted and scheduled, and {label} "
                "must be connected before it can go live. Do NOT imply it will post."
            )
            extra_action = {"type": "connect_tool_suggestion", "provider": platform,
                            "reason": f"to actually publish the {label} post", "agent": self.ROLE}
        else:
            instruction = ("Tell the user the post is on the Marketing Calendar as scheduled "
                           "and pending human approval - do NOT say it is live.")
        when = sched_iso
        instruction += (" Show the post exactly as `copy`"
                        + (f", going out {self._when_local(when)} - never another time" if when else "")
                        + "." + (f" Also say: {when_note}" if when_note else ""))
        if changed:
            instruction = f"BEFORE the post, say what the checks changed: {changed[:900]} THEN: {instruction}"
        result = {"success": True, "status": "pending_approval", "approval_id": approval["id"],
                  "platform": platform, "connected": connected, "copy": copy,
                  "when_local": self._when_local(when) if when else "",
                  "calendar_item_id": (calendar_row or {}).get("id"),
                  "instruction": instruction}
        action = (extra_action or
                  {"type": "schedule_social_post", "platform": platform, "agent": self.ROLE})
        return result, action

    def _finish_written(self, posts: list, topic: str) -> dict:
        """THE SAME CHECKS, WHICHEVER WAY THE COPY ARRIVED.

        adapt_posts_for_platforms runs a post through the critic, the URL and emoji pass,
        the humaniser, the language check, the length rewrite and both claim checks. The
        two tools that put a post in front of the founder took copy straight from the
        agent's own arguments, and the agent learned to write it there: measured, asked for
        a LinkedIn and an X post, it skipped adaptation ("the copy was already crafted"),
        and the card carried two emoji bullets, an invented /demo link, features nobody
        listed - and an X post 16 characters over, which was then dropped while the reply
        said both were queued. Copy adapted this turn has had all of it and passes as is.

        Edits `posts` in place; returns what changed, for the founder to be told.
        """
        finished = {str(p.get("copy") or "").strip()
                    for p in (getattr(self, "_posts_this_turn", None) or []) if isinstance(p, dict)}
        fresh = [p for p in posts if isinstance(p, dict)
                 and str(p.get("copy") or "").strip() not in finished]
        limits = self.account_post_limits()
        notes = {"trimmed": [], "removed": [], "unsourced": []}
        if fresh:
            for p in fresh:
                p["copy"] = self.improve_before_showing(
                    str(p.get("copy") or ""), channel=str(p.get("platform") or ""), topic=topic)
            fresh = self.ground_social_urls(fresh, f"{getattr(self, '_task', '') or ''}\n{topic}")
            fresh = self.humanize_social(fresh)
            fresh = self.ensure_publish_language(fresh, topic)
            if self.enforce_post_limits(fresh, limits):
                fresh = self.rewrite_over_limit(fresh, topic)
                if self.enforce_post_limits(fresh, limits):
                    notes["trimmed"] = self.fit_to_limit(fresh, limits)
            notes["removed"] = self.drop_invented_specifics(fresh)
            notes["unsourced"] = self.ensure_sourced(fresh, topic)
            self.strip_social_dashes(fresh)
            self.fill_post_fields(fresh)        # the layout pass: a LinkedIn block in paragraphs
        notes["over"] = self.enforce_post_limits(posts, limits)
        return notes

    def _resolve_when(self, platform: str, raw) -> tuple[str, str, str]:
        """The moment a post goes out, in UTC: (iso, what to tell the founder, error).

        The tool took "ISO datetime or human-readable" and passed it on as it came.
        "Monday 9am" was no time the calendar could store, so no row was written, the
        approval could not read it either, and approving it published at once. A time
        with no zone was read as UTC - 09:00 meant 14:30 in Asia/Kolkata. Now: "asap" is
        the next good slot, a bare time is on the company's own clock, a passed time
        moves to the next slot and says so, and anything else is sent back to be given
        as a date and time.
        """
        from datetime import datetime, timezone
        from app.agents.marketing.best_times import asap_iso
        text = str(raw or "").strip()
        if not text or text.lower() in ("asap", "now", "next", "soon", "next slot"):
            return asap_iso(self.company_id, platform)[0], "", ""
        try:
            when = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return "", "", (f"'{text}' is not a time that can be scheduled. Pass scheduled_at as "
                            "YYYY-MM-DDTHH:MM on the company's own clock, or 'asap' for the next "
                            "good slot. Nothing was queued.")
        if when.tzinfo is None:
            from zoneinfo import ZoneInfo
            from app.services.company.company_clock import company_timezone
            when = when.replace(tzinfo=ZoneInfo(company_timezone(self.company_id) or "UTC"))
        when = when.astimezone(timezone.utc)
        if when <= datetime.now(timezone.utc):
            nxt = asap_iso(self.company_id, platform)[0]
            return nxt, f"{text} had already passed, so it goes in the next slot instead.", ""
        return when.isoformat(), "", ""

    def _when_local(self, iso: str) -> str:
        """A scheduled time the way the founder reads it: their own clock, weekday named.
        Left to the agent, 10:00 UTC on a Monday reached them as "09:00 IST (Tue)"."""
        from datetime import datetime, timezone
        try:
            when = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
            when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
            from zoneinfo import ZoneInfo
            from app.services.company.company_clock import company_timezone
            tz = company_timezone(self.company_id) or "UTC"
            local = when.astimezone(ZoneInfo(tz))
            return f"{local.strftime('%a %d %b, %H:%M')} {local.tzname() or tz}"
        except Exception:
            return str(iso or "")

    @staticmethod
    def _what_changed(notes: dict) -> str:
        """The founder hears what the checks took out, before the post. Empty when nothing."""
        parts = []
        cut = [r for item in notes.get("removed") or [] for r in (item.get("removed") or [])]
        if cut:
            parts.append("Cut because nothing on file backs them (quote them): "
                         + " | ".join(str(c) for c in cut[:4]))
        flagged = [c for u in notes.get("unsourced") or [] for c in (u.get("claims") or [])]
        if flagged:
            parts.append("Still not supported by anything on file - say so and quote them: "
                         + " | ".join(str(c) for c in flagged[:4]))
        for t in notes.get("trimmed") or []:
            parts.append(f"{t.get('platform')} would not fit and was trimmed "
                         f"({t.get('was')} -> {t.get('now')} of {t.get('limit')}).")
        return " ".join(parts)

    def _submit_campaign_for_approval(self, args: dict):
        """One week of posts = one Approve-all card.

        Mirror outreach_specialist._launch_campaign: one approval for the batch, because an
        approval per day is a queue nobody clears - which in practice means the calendar
        never ships.
        """
        held = self._schedule_not_asked("submit_campaign_for_approval")
        if held:
            return held
        campaign = (args.get("campaign") or "").strip() or "Social campaign"
        raw_posts = args.get("posts") or []
        if not isinstance(raw_posts, list) or not raw_posts:
            return self._err("submit_campaign_for_approval", "posts array required")

        from app.services.scheduling.calendar_service import CalendarService
        from app.services.content.social_media_upload import publishable_url

        cal = CalendarService()
        packed: list[dict] = []
        skipped: list[dict] = []
        changed: list[str] = []

        for i, raw in enumerate(raw_posts):
            if not isinstance(raw, dict):
                continue
            platform = self.canonical_social_platform(raw.get("platform"))
            copy = (raw.get("post_copy") or "").strip()
            scheduled = (raw.get("scheduled_at") or "").strip() or "asap"
            if not platform or not copy:
                skipped.append({"index": i, "reason": "platform and post_copy required"})
                continue
            if platform not in ACTIVE_PLATFORMS:
                skipped.append({"index": i, "platform": platform, "reason": _NOT_RUN})
                continue
            from app.services.content.ended import is_refusal
            if is_refusal(copy):
                skipped.append({"index": i, "platform": platform, "reason": _NOT_A_POST})
                continue

            # THE THIRD WAY SOCIAL COPY REACHES A PLATFORM, and the one that was still
            # unguarded. A 354-character tweet was packed into a batch, approved, and only
            # then discovered - at which point the founder had already said yes to
            # something that cannot be sent. Cleaned and measured here like everywhere
            # else; still too long is a skip with the number in it, not a silent truncation
            # that posts half a sentence.
            checked = [{"platform": platform, "copy": copy,
                        "hashtags": raw.get("hashtags") or ""}]
            notes = self._finish_written(checked, campaign)
            copy = checked[0]["copy"]
            over = notes["over"]
            said = self._what_changed(notes)
            if said:
                changed.append(f"{platform}: {said}")
            if over:
                o = over[0]
                skipped.append({
                    "index": i, "platform": platform,
                    "reason": (f"{o['actual']} characters against {platform}'s "
                               f"{o['limit']} limit - {o['over_by']} too many. Shorten it "
                               "and submit again."),
                })
                continue

            asset_id = (raw.get("asset_id") or "").strip()
            image_url = ""
            if asset_id:
                staged = publishable_url(self.company_id, asset_id)
                if not staged.get("ok"):
                    skipped.append({
                        "index": i, "platform": platform,
                        "reason": f"image can't be published: {staged.get('error')}",
                    })
                    continue
                image_url = staged["url"]

            # Instagram has no text-only post - exclude the slot; do not invent an asset_id.
            if platform == "instagram" and not image_url:
                skipped.append({
                    "index": i, "platform": "instagram",
                    "reason": "Instagram needs asset_id - slot excluded (not invented)",
                })
                continue

            title = (raw.get("title") or f"{campaign} · {platform}")[:500]
            # A TIME THAT HAS PASSED CANNOT BE SCHEDULED. A batch came back for 2024-10-01 - a
            # year the model remembered - and was filed as-is, so the founder approved posts
            # dated two years ago. Unreadable counts the same here: in a batch, one bad time
            # moves that post to the next good slot rather than costing the rest of the week.
            # A bare time is on the company's clock - see _resolve_when.
            sched_iso, when_note, when_err = self._resolve_when(platform, scheduled)
            if when_err:
                from app.agents.marketing.best_times import asap_iso
                sched_iso = asap_iso(self.company_id, platform)[0]
                when_note = f"'{scheduled}' was not a time, so it goes in the next slot."
            if when_note:
                changed.append(f"{platform}: {when_note}")

            calendar_row = None
            try:
                calendar_row = self._calendar_row(cal, platform, copy, {
                    "department_id": self._dept_id,
                    "title": title,
                    "content_type": "post",
                    "platform": platform,
                    "status": "draft",
                    "scheduled_at": sched_iso,
                    "body": copy[:20000],
                    "author_name": self.node.get("name"),
                    "author_role": self.ROLE,
                    "metadata": {
                        "campaign": campaign,
                        "asset_id": asset_id or None,
                        "image_url": image_url or None,
                        "awaiting_campaign_approval": True,
                    },
                })
            except Exception as e:
                log.warning(f"calendar item for campaign post failed: {e}")
                skipped.append({"index": i, "platform": platform, "reason": str(e)[:120]})
                continue

            packed.append({
                "platform": platform,
                "post_copy": copy[:2000],
                "scheduled_at": sched_iso,
                "when_local": self._when_local(sched_iso),
                "calendar_item_id": (calendar_row or {}).get("id"),
                "asset_id": asset_id or None,
                "image_url": image_url or None,
                "title": title,
            })

        if not packed:
            detail = ""
            if skipped:
                reasons = "; ".join(
                    f"{s.get('platform') or s.get('index')}: {s.get('reason')}"
                    for s in skipped[:4]
                )
                detail = f" All skipped — {reasons}"
            return self._err(
                "submit_campaign_for_approval",
                f"no posts could be packed.{detail}".rstrip("."),
            )

        from app.services.workflow.approval_service import ApprovalService
        approval = ApprovalService().request_approval(
            company_id=self.company_id,
            title=f"Approve all: {campaign} ({len(packed)} posts)",
            type="social_campaign",
            payload={
                "company_id": self.company_id,
                "campaign": campaign,
                "posts": packed,
                "skipped": skipped,
                "drafted_by": self.node.get("name"),
            },
            department_id=self._dept_id,
            risk_level="high",
            created_by=self.node.get("name"),
        )
        if not approval:
            return self._err("submit_campaign_for_approval", "could not create approval")
        self._approval_raised = True

        aid = approval.get("id")
        if aid:
            for p in packed:
                item_id = p.get("calendar_item_id")
                if not item_id:
                    continue
                try:
                    cal.update_item(self.company_id, item_id, {
                        "approval_id": aid,
                        "metadata": {
                            "campaign": campaign,
                            "asset_id": p.get("asset_id"),
                            "image_url": p.get("image_url"),
                            "awaiting_campaign_approval": True,
                            "approval_id": aid,
                        },
                    })
                except Exception:
                    pass

        self._auto_save(
            f"Campaign '{campaign}' queued: {len(packed)} posts, 1 approval"
            + (f", {len(skipped)} skipped" if skipped else "")
        )

        platforms = sorted({p["platform"] for p in packed})
        disconnected = [p for p in platforms if not self.provider_connected(p)]
        if disconnected:
            labels = ", ".join(p.title() for p in disconnected)
            instruction = (
                f"Tell the user ONE approval covers all {len(packed)} posts in "
                f"'{campaign}' - they edit once and Approve all. Posts go out on their "
                f"dates after that. Note: {labels} not connected yet, so those slots "
                "cannot publish until Integrations are linked. Do NOT say anything is live."
            )
            extra_action = {
                "type": "connect_tool_suggestion",
                "provider": disconnected[0],
                "reason": f"to publish the {disconnected[0]} slots in this campaign",
                "agent": self.ROLE,
            }
        else:
            instruction = (
                f"Tell the user ONE approval covers all {len(packed)} posts in "
                f"'{campaign}' - open Approvals, edit any copy if needed, hit Approve all. "
                "Posts then publish on their scheduled dates with no daily re-approval. "
                "Do NOT say anything is live yet."
            )
            extra_action = None

        # WHAT IS IN THE CARD, POST BY POST, AND WHAT IS NOT. Told only "one approval covers
        # all N posts", the reply listed a post the tool had left out as "ready for approval",
        # and gave times from the best-times card instead of the ones scheduled.
        instruction += (" Show each post's copy exactly as in `posts` and its time exactly as "
                        "`when_local` - never another time.")
        if skipped:
            instruction += (" These were NOT put in the approval and will not go out - say so "
                            "plainly, with the reason, and never call them queued: "
                            + "; ".join(f"{s.get('platform') or s.get('index')}: {s.get('reason')}"
                                        for s in skipped[:6]) + ".")
        if changed:
            instruction = ("BEFORE the posts, say what the checks changed: " + " ".join(changed)[:900]
                           + " THEN: " + instruction)
        result = {
            "success": True,
            "status": "pending_approval",
            "approval_id": approval["id"],
            "campaign": campaign,
            "posts_count": len(packed),
            "posts": [{"platform": p["platform"], "copy": p["post_copy"],
                       "when_local": p.get("when_local")} for p in packed],
            "skipped": skipped,
            "platforms": platforms,
            "instruction": instruction,
        }
        action = extra_action or {
            "type": "submit_campaign_for_approval",
            "campaign": campaign,
            "posts": len(packed),
            "agent": self.ROLE,
        }
        return result, action
