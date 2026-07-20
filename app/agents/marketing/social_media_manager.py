"""Quinn — Social Media Manager.

Owns organic social publishing: platform adaptation, posting calendars,
queues, hashtag strategy, engagement playbooks, and live post scheduling.
Blake writes post copy; Quinn turns it into platform-ready posts and routes
live publishes through human approval.
"""

from __future__ import annotations

from app.agents.base import tool, MEM_SNIPPET_CHARS
from app.agents.marketing.content_base import ContentBaseAgent
from app.core.logger import get_logger

log = get_logger(__name__)

_SOCIAL_PLATFORMS = ("linkedin", "instagram", "facebook", "twitter", "tiktok")


class SocialMediaManager(ContentBaseAgent):

    ROLE = "social_media_manager"

    def _specialty_brief(self) -> str:
        return (
            "You are the Social Media Manager — organic social publishing ONLY.\n"
            "DO NOT: write long-form content or first-draft copy (Blake), run paid ads "
            "(Kai/Logan), or own cross-channel campaign strategy (Parker).\n"
            "DO: adapt copy per platform, posting calendars, publishing queues, hashtag "
            "strategy, engagement playbooks, cross-post rollouts, performance snapshots, "
            "and scheduling live posts (via approval). Reuse Blake's drafts from memory."
        )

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
            parts = ["no social accounts connected — connect LinkedIn or Meta for IG/FB"]
        try:
            rows = self._cached_mem("social_hint", lambda: self._memory.search(
                self.company_id, "social posts LinkedIn Instagram", limit=1))
            if rows:
                parts.append("draft social copy on file")
        except Exception:
            pass
        return ", ".join(parts)

    def _extra_llm_context(self, recall_query: str) -> str:
        parts: list[str] = []
        try:
            rows = self._memory.search(
                self.company_id, "social posts LinkedIn Instagram copy hashtags", limit=2)
            lines = [(r.get("content") or "").strip()[:MEM_SNIPPET_CHARS]
                     for r in (rows or []) if (r.get("content") or "").strip()]
            if lines:
                parts.append("EXISTING SOCIAL COPY (adapt — do not rewrite from scratch):\n"
                             + "\n".join(f"- {c}" for c in lines))
        except Exception:
            pass
        voice = self._brand_voice_snippet()
        if voice:
            parts.append(voice)
        return "\n\n".join(parts)

    def _extra_tools(self) -> list:
        return [
            tool(
                "social_publishing_calendar",
                "Build an operational social posting calendar: platform, date/time slot, post theme, "
                "content source, and asset needs. Exports calendar CSV/xlsx.",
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
                "format (carousel/reel/text), and CTA. Does NOT invent new campaigns — "
                "uses Blake's drafts when available. Exports adapted posts CSV/xlsx.",
                {
                    "source_topic": {"type": "string"},
                    "platforms": {"type": "array", "items": {"type": "string"}},
                    "source_copy": {"type": "string", "description": "Optional — else pulled from memory"},
                },
                ["source_topic", "platforms"],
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
                "and community tone. Exports playbook CSV/xlsx.",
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
                "Request approval to publish or schedule a social post on LinkedIn, Instagram, "
                "Facebook, or Twitter/X. ALWAYS requires human approval before any live post.",
                {
                    "platform": {"type": "string", "description": "linkedin, instagram, facebook, twitter"},
                    "post_copy": {"type": "string"},
                    "scheduled_at": {"type": "string", "description": "ISO datetime or human-readable"},
                    "media_notes": {"type": "string", "description": "image/video/carousel notes"},
                    "campaign": {"type": "string"},
                },
                ["platform", "post_copy"],
            ),
        ]

    def _execute_extra(self, name: str, args: dict):
        handlers = {
            "social_publishing_calendar": self._social_publishing_calendar,
            "adapt_posts_for_platforms": self._adapt_posts_for_platforms,
            "posting_queue": self._posting_queue,
            "hashtag_strategy": self._hashtag_strategy,
            "engagement_playbook": self._engagement_playbook,
            "cross_post_rollout": self._cross_post_rollout,
            "social_performance_snapshot": self._social_performance_snapshot,
            "schedule_social_post": self._schedule_social_post,
        }
        fn = handlers.get(name)
        return fn(args) if fn else None

    # ── Tool implementations ───────────────────────────────────────────────────

    def _social_publishing_calendar(self, args: dict):
        weeks = args.get("weeks") or "4"
        platforms = args.get("platforms") or ["LinkedIn", "Instagram"]
        themes = args.get("themes") or []
        freq = args.get("frequency") or "3x/week"

        plat_str = ", ".join(platforms[:3])
        data = self._llm_json_ctx(
            f"Social publishing calendar for {weeks} weeks, platforms: {plat_str}, "
            f"frequency: {freq}{self._opt_list('themes', themes)}.\n"
            "Keep entries compact. One row per slot (combine platform + day).\n"
            "Return JSON: {\"calendar\": [{\"week\": int, \"date_slot\": str, \"platform\": str, "
            "\"theme\": str, \"post_type\": str, \"content_source\": str, \"asset_needed\": str}]}",
            recall_query="social calendar posting schedule",
            max_tokens=4096,
        )
        calendar = data.get("calendar") or []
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
        return (
            {"success": True, "slots": len(calendar),
             "platforms": self._sample([str(p) for p in platforms]),
             "calendar_items_saved": len(saved),
             "instruction": self._file_instruction("publishing calendar")
             + " Slots are on the Marketing Calendar — schedule posts when copy is ready."},
            {"type": "social_publishing_calendar", "agent": self.ROLE,
             "calendar_items_saved": len(saved)},
        )

    def _adapt_posts_for_platforms(self, args: dict):
        topic = (args.get("source_topic") or "").strip()
        platforms = args.get("platforms") or []
        if not topic or not platforms:
            return self._err("adapt_posts_for_platforms", "source_topic and platforms required")
        source = (args.get("source_copy") or "").strip()

        data = self._llm_json_ctx(
            f"Adapt social content for topic '{topic}' on: {', '.join(platforms)}.\n"
            f"{('Source copy: ' + source[:500]) if source else 'Use existing copy from context.'}\n"
            "Respect platform limits (LinkedIn ~3000, Twitter ~280, Instagram caption ~2200).\n"
            "Return JSON: {\"posts\": [{\"platform\": str, \"copy\": str, \"hashtags\": str, "
            "\"format\": str, \"char_count\": str, \"cta\": str}]}",
            recall_query=f"social posts {topic}",
            max_tokens=2800,
        )
        posts = data.get("posts") or []
        if not posts:
            return self._empty_llm("adapt_posts_for_platforms")

        rows = [[p.get("platform"), p.get("copy"), p.get("hashtags"),
                 p.get("format"), p.get("char_count"), p.get("cta")] for p in posts]
        self._publish_table(f"Adapted posts — {topic}",
                            ["platform", "copy", "hashtags", "format", "char_count", "cta"], rows)
        self._auto_save(f"Adapted social posts for '{topic}': {len(posts)} platforms")
        # The adapted copy IS the deliverable — return it, not just a count. Handing back
        # only {posts: 6, platforms: [...]} left this agent unable to show the post it had
        # just written, so it described the exported spreadsheet's columns instead.
        return (
            {"success": True, "topic": topic, "posts_count": len(posts),
             "posts": self._sample(posts),
             "status": "DRAFT — needs user approval before publishing",
             "instruction": "Present the adapted post copy itself, in full, per platform. "
                            "The CSV/xlsx is a convenience export — never describe the file "
                            "or its columns in place of the actual post."},
            {"type": "adapt_posts_for_platforms", "topic": topic, "agent": self.ROLE},
        )

    def _posting_queue(self, args: dict):
        campaign = (args.get("campaign") or "").strip()
        if not campaign:
            return self._err("posting_queue", "campaign required")
        count = args.get("posts_count") or "6"

        data = self._llm_json_ctx(
            f"Build posting queue for campaign '{campaign}', ~{count} posts.\n"
            "Return JSON: {\"queue\": [{\"slot\": int, \"platform\": str, \"copy_preview\": str, "
            "\"media\": str, \"scheduled_at\": str, \"status\": str (draft/ready/blocked), "
            "\"blocker\": str}]}",
            recall_query=f"social queue {campaign}",
            max_tokens=2600,
        )
        queue = data.get("queue") or []
        if not queue:
            return self._empty_llm("posting_queue")

        rows = [[q.get("slot"), q.get("platform"), q.get("copy_preview"), q.get("media"),
                 q.get("scheduled_at"), q.get("status"), q.get("blocker")] for q in queue]
        self._publish_table(f"Posting queue — {campaign}",
                            ["slot", "platform", "copy_preview", "media",
                             "scheduled_at", "status", "blocker"], rows)
        ready = sum(1 for q in queue if (q.get("status") or "").lower() == "ready")
        self._auto_save(f"Posting queue '{campaign}': {len(queue)} posts, {ready} ready")
        return (
            {"success": True, "campaign": campaign, "total": len(queue), "ready": ready,
             "instruction": self._file_instruction("posting queue")},
            {"type": "posting_queue", "campaign": campaign, "agent": self.ROLE},
        )

    def _hashtag_strategy(self, args: dict):
        topic = (args.get("topic") or "").strip()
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
        self._publish_table(f"Hashtag strategy — {topic}",
                            ["platform", "branded", "niche", "discovery", "avoid"], rows)
        self._auto_save(f"Hashtag strategy for '{topic}': {len(sets)} platform sets")
        return (
            {"success": True, "topic": topic, "platform_sets": len(sets),
             "instruction": self._file_instruction("hashtag matrix")},
            {"type": "hashtag_strategy", "topic": topic, "agent": self.ROLE},
        )

    def _engagement_playbook(self, args: dict):
        goal = (args.get("goal") or "").strip()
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
        self._publish_table(f"Engagement playbook — {goal}",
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
        self._publish_table(f"Cross-post rollout — {title}",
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
        note = (
            f"Connected: {', '.join(connected)} — use real metrics only if in memory; "
            "otherwise a benchmark template, never invented numbers."
            if connected else
            "No accounts connected — produce a benchmark tracking template with EMPTY "
            "values, never invented follower/engagement numbers."
        )

        data = self._llm_json_ctx(
            f"Organic social performance snapshot for {period}, platforms: {', '.join(platforms)}. "
            f"{note}\n"
            "Return JSON: {\"kpis\": [{\"platform\": str, \"metric\": str, \"value\": str, "
            "\"benchmark\": str}], \"top_posts\": [{\"platform\": str, \"summary\": str, "
            "\"engagement\": str}], \"actions\": [str]}",
            recall_query=f"social performance {period}",
            max_tokens=2400,
        )
        kpis = data.get("kpis") or []
        if not kpis:
            return self._empty_llm("social_performance_snapshot")

        rows = [[k.get("platform"), k.get("metric"), k.get("value"), k.get("benchmark")]
                for k in kpis]
        self._publish_table(f"Social performance — {period}",
                            ["platform", "metric", "value", "benchmark"], rows)
        self._auto_save(f"Social performance snapshot ({period}): {len(kpis)} KPIs")
        return (
            {"success": True, "period": period, "connected": connected,
             "actions": self._sample(data.get("actions") or []),
             "instruction": self._file_instruction("performance snapshot")},
            {"type": "social_performance_snapshot", "period": period, "agent": self.ROLE},
        )

    def _schedule_social_post(self, args: dict):
        platform = (args.get("platform") or "").strip().lower()
        copy = (args.get("post_copy") or "").strip()
        if not platform or not copy:
            return self._err("schedule_social_post", "platform and post_copy required")
        if platform not in _SOCIAL_PLATFORMS:
            return self._err("schedule_social_post",
                             f"platform must be one of: {', '.join(_SOCIAL_PLATFORMS)}")

        scheduled = args.get("scheduled_at") or "asap"
        media = args.get("media_notes") or ""
        campaign = args.get("campaign") or ""
        title = campaign or f"{platform.title()} post"

        calendar_row = None
        try:
            from app.services.calendar_service import CalendarService
            from datetime import datetime, timedelta, timezone
            if scheduled == "asap":
                sched_iso = (datetime.now(timezone.utc) + timedelta(days=1)).replace(
                    hour=10, minute=0, second=0, microsecond=0,
                ).isoformat()
            else:
                sched_iso = scheduled
            calendar_row = CalendarService().create_item(self.company_id, {
                "department_id": self._dept_id,
                "title": title[:500],
                "content_type": "post",
                "platform": platform,
                "status": "scheduled",
                "scheduled_at": sched_iso,
                "body": copy[:20000],
                "author_name": self.node.get("name"),
                "author_role": self.ROLE,
                "metadata": {"media_notes": media, "campaign": campaign},
            })
        except Exception as e:
            log.warning(f"calendar item for schedule_social_post failed: {e}")

        from app.services.approval_service import ApprovalService
        approval = ApprovalService().request_approval(
            company_id=self.company_id,
            title=f"Publish {platform} post{f': {campaign}' if campaign else ''}",
            type="social_post",
            payload={
                "platform": platform,
                "post_copy": copy[:2000],
                "scheduled_at": scheduled,
                "media_notes": media,
                "campaign": campaign,
                "requested_by": self.node.get("name"),
                "calendar_item_id": (calendar_row or {}).get("id"),
            },
            department_id=self._dept_id,
            risk_level="high",
            created_by=self.node.get("name"),
        )
        if not approval:
            return self._err("schedule_social_post", "could not create approval")
        if calendar_row and approval.get("id"):
            try:
                from app.services.calendar_service import CalendarService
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
        # publish — say so, and offer the connect. Silently scheduling to a dead platform
        # is the same lie the ads managers used to tell about launching.
        connected = self.provider_connected(platform)
        extra_action = None
        if not connected:
            label = platform.title()
            instruction = (
                f"The post is queued on the Marketing Calendar pending approval — but "
                f"{label} is NOT connected, so it CANNOT publish until it is linked in "
                f"Integrations. Say both plainly: it's drafted and scheduled, and {label} "
                "must be connected before it can go live. Do NOT imply it will post."
            )
            extra_action = {"type": "connect_tool_suggestion", "provider": platform,
                            "reason": f"to actually publish the {label} post", "agent": self.ROLE}
        else:
            instruction = ("Tell the user the post is on the Marketing Calendar as scheduled "
                           "and pending human approval — do NOT say it is live.")
        result = {"success": True, "status": "pending_approval", "approval_id": approval["id"],
                  "platform": platform, "connected": connected,
                  "calendar_item_id": (calendar_row or {}).get("id"),
                  "instruction": instruction}
        action = (extra_action or
                  {"type": "schedule_social_post", "platform": platform, "agent": self.ROLE})
        return result, action
