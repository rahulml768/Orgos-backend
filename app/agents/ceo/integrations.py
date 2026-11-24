"""Reaching another system - is it connected, and may we act through it.

Every tool here stands between Alex and somebody else's software, which is why they are one
group: the questions are always the same three, in the same order - is this provider
connected, is the data real enough to send, and has the founder already said yes to an
action of this kind.

The rule that matters most is a REFUSAL, in `_has_placeholder_data`. A message still
carrying [Partner Name] or {{date}} is not a draft, it is a form, and sending it puts
half-finished work in a real person's inbox over the founder's signature. It matches on the
SHAPE of an unfilled slot rather than on a list of placeholder words - the list version
missed exactly the one that shipped.

A mixin, because these are Alex's own tools using her company_id and her integrations. The
scheduling half calls two of them, which still works: one agent, one `self`.
"""

from __future__ import annotations

import json
import re

from app.core.logger import get_logger
from app.utils.provider_utils import (
    is_email_provider, is_provider_connected, normalize_provider,
    resolve_connected_integration,
)

log = get_logger(__name__)


class IntegrationsMixin:
    """Connection checks, action drafting, and the placeholder refusal. Mixed into CeoAgent."""

    # Platforms that REQUIRE a Agentra connection to actually execute (post/send/ads).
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
        "gmail": ("Gmail - one-to-one email from the founder's own mailbox to people they "
                  "name (correspondence, replies, outreach to a person)"),
        "mailchimp": ("Mailchimp - email that goes to a list or audience segment: welcome or "
                      "nurture sequences, newsletters, campaigns, blasts. A mailbox cannot send "
                      "these; this is the platform they need"),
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

    def _recent_founder_words(self, turns: int = 8) -> str:
        """What the founder has said across the last few exchanges.

        Not the last message alone. A request is often named once and confirmed later -
        "our next X and LinkedIn post", then "yes, make them anyway" - and reading only
        the newest line found a confirmation with no destination in it and concluded the
        founder had asked for nothing. The window is short on purpose: a platform named
        three exchanges ago is still this conversation, one named twenty ago is not.
        """
        out: list[str] = []
        try:
            for m in (getattr(self, "_chat_history", None) or [])[-turns:]:
                if (m.get("role") or "") == "user":
                    text = (m.get("content") or "").strip()
                    if text:
                        out.append(text[:800])
        except Exception as e:
            log.debug(f"no founder messages available: {e}")
        return chr(10).join(out[-3:])

    def restore_named_platforms(self, task: str) -> str:
        """Put back a destination the founder named and the task summary dropped.

        Asked for "our next X and LinkedIn post", Alex delegated "Make the copy and the
        images for the LinkedIn post", and every check downstream then reasoned correctly
        about a task that had already lost X - including the director's own instruction
        that Twitter must not be dropped when LinkedIn is, which sat one line under
        "REQUIRED PLATFORMS: LinkedIn". A guard below the drop cannot catch it.

        A summary is allowed to be shorter than the request. It is not allowed to be
        shorter in the one field that says where the work goes.
        """
        said = self._recent_founder_words()
        if not said or not task:
            return task
        try:
            wanted = (self._llm_task_platforms(said) or {}).get("mentioned") or []
            if not wanted:
                return task
            carried = (self._llm_task_platforms(task) or {}).get("mentioned") or []
        except Exception as e:
            log.debug(f"platform restore unavailable: {e}")
            return task
        missing = [p for p in wanted if p not in carried]
        if not missing:
            return task
        names = ", ".join(p.replace("_", " ") for p in missing)
        log.info(f"task dropped a platform the founder named - restoring: {names}")
        # SAID AS COVERAGE, NOT AS POSTING. Worded "the founder asked for this on X as
        # well", the restored line read as publish intent and re-armed the connection
        # gate on a platform the founder had just said they would post themselves - a
        # restore that blocked the very work it was restoring.
        return (f"{task}\n\nThe deliverable covers {names} too: the founder named them, "
                f"so each gets its own version. This restores what the summary dropped "
                f"and says nothing about whether anything is published.")

    def _recent_exchange(self, turns: int = 6) -> str:
        """The last few things said in this chat, for a gate that would otherwise judge
        a task summary written before the founder answered it."""
        out: list[str] = []
        try:
            for m in (getattr(self, "_chat_history", None) or [])[-turns:]:
                text = (m.get("content") or "").strip()
                if text:
                    out.append(f"{m.get('role') or 'user'}: {text[:600]}")
        except Exception as e:
            log.debug(f"no conversation available to the integration gate: {e}")
        return "\n".join(out)

    def _llm_task_platforms(self, task: str) -> dict | None:
        """One LLM call that understands the task's platform needs - robust to typos
        ('lonka'→linkedin), slang ('insta'), 'meta'→meta_ads, and other languages.

        Returns {"publish": [...], "mentioned": [...], "work_tools": [...]} or None on
        failure. Memoized per task: the hard gate (_detect_missing_integrations) and the
        advisory pre-flight (_detect_platforms_in_task) run on the same task string, so
        the second lookup is free."""
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import _llm_call_resilient, GROQ_MODEL, _use_primary_provider, _llm_call
        # Keyed on the conversation too. Memoised on the task alone, the answer from
        # before the founder replied would be served back after they replied - which is
        # the exact bug this context was added to fix.
        recent = self._recent_exchange()
        key = (task.strip().lower()[:1500], hash(recent))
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
            "THE FOUNDER'S LATEST WORD DECIDES WHERE THIS GOES. The task summary is "
            "written from their first request and does not get rewritten when they say "
            "something new, so it can still read like a publishing job long after it "
            "stopped being one. If the conversation shows they have said they will post "
            "or send it themselves, or that they were told a platform is not connected "
            "and asked for the work anyway, then nothing is published from here and "
            '"publish" is []. Read what they actually said rather than matching phrases: '
            "it is the same decision however they word it.\n"
            'THIS EMPTIES "publish" ONLY. "mentioned" is a record of which platforms were '
            "NAMED as somewhere this work goes, and a founder posting it themselves has "
            "still named them - X is still a destination when they are the one pressing "
            "send. Emptying both is how a request for an X post and a LinkedIn post "
            "became a LinkedIn post: nothing downstream could tell X had ever been "
            "asked for.\n\n"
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
                          {"role": "user",
                           "content": ((f"The conversation so far:\n{recent}\n\n"
                                        if recent else "")
                                       + f"The task as summarised:\n{task[:1500]}")}],
                temperature=0,
                max_tokens=400,
                response_format={"type": "json_object"},
            )
            try:
                # Was a direct Groq call with a keyword fallback behind it, so a
                # Groq outage silently became keyword matching while other
                # providers sat idle. _llm_call_resilient walks the chain and
                # still raises at the end, so the keyword path stays as the last
                # resort it was meant to be.
                resp = _llm_call_resilient(model=GROQ_MODEL, **_kwargs)
            except Exception:
                resp = _llm_call(_use_primary_provider(), model=GROQ_MODEL, grok_fast=True, **_kwargs)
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
        from app.services.social.social_comments_service import (PLATFORMS,
                                                                  SocialCommentsService)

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
            # Markdown link labels are complete prose, not fill-in slots:
            # [Explore the registry](https://...) used to trip the same bracket
            # detector as [Partner Name], producing placeholder_leak on finished copy.
            slot_text = re.sub(r"!?\[[^\]\n]+\]\([^)]+\)", "", value)
            slot = self._SLOT_RE.search(slot_text)
            if slot:
                log.warning(f"Unfilled slot in {key}: {slot.group(0)[:40]!r}")
                return True
            fake = self._FAKE_EMAIL_RE.search(value)
            if fake:
                log.warning(f"Undeliverable address in {key}: {fake.group(0)[:40]!r}")
                return True
        return False
