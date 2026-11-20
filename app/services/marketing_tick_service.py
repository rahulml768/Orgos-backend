"""What marketing can move on its own, and where it has to stop.

Hiring has `HiringTick`. Its docstring says the thing this service exists to answer:

    "Every other stage in this product has something working on its behalf... Hiring had
    nothing. A requisition only ever advanced because a person opened the chat and asked
    it to."

Marketing was in exactly that position, and worse, because the autonomous pass is
architecturally forbidden from publishing - ProactiveService's tool set excludes anything
that "publishes, sends or spends", and its specialists "research, write and record". So the
loop ran every day, wrote content, recorded it, raised an approval, and stopped. In
production that produced seventeen calendar items with `platform` NULL and `scheduled_at`
NULL, and five publish approvals pending for a month. Content was being manufactured that
had no route to an audience.

Three things were missing, and all three are here:

  PLACE     An item with no channel and no time cannot be published by anything, ever. The
            writer does not decide those - what is CONNECTED decides the channel, and a
            cadence decides the time. Both are facts we hold, so the tick assigns them.

  FAN OUT   One written piece became one item, one channel, one approval - which is why a
            single "Feature Launch" sat behind three separate approvals for linkedin,
            instagram and twitter. One piece now becomes one variant per connected channel,
            all sharing an origin, and they are decided together or not at all.

  PUBLISH   Organic copy that passes the claim checks, on a channel that has published
            before, is waiting on nothing we do not already have. That is HiringTick's test
            verbatim: "not what could be automated, but what is waiting on something we
            already have."

Everything past that line still stops. Paid spend is money and irreversible. The FIRST post
on a newly connected channel waits for a person, because nobody has yet seen this system
speak in public as this company. Copy making a claim we cannot source waits, because the
failure mode is not an ugly post, it is a false one.

Auto-publish is OFF unless a company turns it on (`auto_publish_organic`). Publishing to a
real audience on nine companies' behalf is not a default anybody chose - the machinery is
here, the decision stays theirs.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.repositories.calendar_repository import CalendarRepository
from app.repositories.company_repository import CompanyRepository

log = get_logger(__name__)

#: Channels this tick will place and publish organic posts on. Kept to the social platforms
#: the publisher actually has an action for - email and blog have their own gates and their
#: own idea of an audience, and quietly lumping them in here would send a newsletter because
#: somebody wrote a tweet.
PUBLISHABLE = ("linkedin", "instagram", "facebook", "twitter")

#: Items placed or published per company per tick. The heartbeat wakes 48 times a day, so
#: this is not a throughput limit - it is a blast radius. A company with 40 drafts should not
#: discover that by way of 40 posts inside one minute.
MAX_PER_TICK = 10

#: Hours between one channel's posts. Placing four variants of the same piece at the same
#: minute across four channels reads as a bot, and on a single channel it reads as spam.
CHANNEL_SPACING_HOURS = 20

#: Local hour a placed item is aimed at. Not a guess about the audience - just a working
#: hour, so nothing is scheduled for 3am by accident.
PUBLISH_HOUR = 10

#: Copy shorter than this is a fragment, not a post - almost always a title that was saved
#: into `body` by mistake. Publishing it unattended is how the account posts "Feature Launch".
MIN_BODY_CHARS = 120

#: Values that name a KIND of channel rather than a channel. The content planner writes
#: `platform: "social"`, which is not somewhere a post can go - there is no "social" account
#: and no publisher action for it. Such an item is never connected, so every check that asks
#: "is this platform connected" says no and the item is skipped forever, silently. These are
#: fanned out to the real connected channels instead.
GENERIC_BUCKETS = frozenset({"social", "social_media", "socials", "organic", "all"})

_ORIGIN = "origin_item_id"
_PLACED_BY_TICK = "placed_by_tick"


class MarketingTick:
    """Places, fans out and (optionally) publishes content. Safe to run every tick."""

    def __init__(self) -> None:
        self._calendar = CalendarRepository()
        self._companies = CompanyRepository()

    # ── Entry points ──────────────────────────────────────────────────────────

    def run_for_all_companies(self) -> dict:
        totals = {"placed": 0, "fanned_out": 0, "published": 0, "gated": 0, "skipped": 0}
        try:
            companies = self._companies.get_all()
        except Exception as e:
            log.warning(f"marketing tick: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            try:
                r = self.run_for_company(cid, company=c)
                for k in ("placed", "fanned_out", "published", "gated"):
                    totals[k] += r.get(k, 0)
                totals["skipped"] += 1 if r.get("skipped") else 0
            except Exception as e:
                log.warning(f"marketing tick failed for {cid}: {e}")
        return totals

    def run_for_company(self, company_id: str, *, company: dict | None = None) -> dict:
        if not self._enabled(company_id):
            return {"skipped": True, "reason": "monitoring disabled"}
        connected = self.connected_channels(company_id)
        if not connected:
            # Not an error and not silence either: this is the state where content
            # accumulates forever with nowhere to go, and it is invisible from the app.
            log.info(f"marketing[{company_id[:8]}]: nothing to publish through - no social "
                     f"channel connected. {len(self._unplaced(company_id))} draft(s) waiting.")
            return {"skipped": True, "reason": "no channel connected"}

        placed, fanned = self._place_and_fan_out(company_id, connected, company=company)
        published, gated = self._publish_due(company_id, connected, company=company)
        if placed or fanned or published or gated:
            log.info(f"marketing[{company_id[:8]}]: placed={placed} fanned_out={fanned} "
                     f"published={published} gated={gated}")
        return {"placed": placed, "fanned_out": fanned,
                "published": published, "gated": gated}

    # ── PLACE + FAN OUT ───────────────────────────────────────────────────────

    def _place_and_fan_out(self, company_id: str, connected: list[str],
                           *, company: dict | None = None) -> tuple[int, int]:
        drafts = self._unplaced(company_id)[:MAX_PER_TICK]
        if not drafts:
            return 0, 0

        placed = fanned = 0
        taken = self._slots_taken(company_id)
        for item in drafts:
            body = (item.get("body") or "").strip()
            if not body:
                continue                      # a title with no copy is not content yet
            # Only social posts belong on social channels. A blog or email item fanned out
            # across linkedin and twitter would turn one blog brief into four posts nobody
            # wrote - those content types have their own destination and their own gate.
            if (item.get("content_type") or "post").lower() != "post":
                continue
            origin = item["id"]
            # The item we already have becomes the first channel's variant; the rest are
            # created alongside it, sharing the origin so they are decided as one thing.
            # A time the planner already chose is kept - it knew something about the week
            # that this does not. Only an item with no time gets one computed.
            chosen = _parse(item.get("scheduled_at"))
            for i, platform in enumerate(connected):
                when = (chosen if (i == 0 and chosen)
                        else self._next_slot(platform, taken, company_id, company=company))
                taken.setdefault(platform, []).append(when)
                meta = {**(item.get("metadata") or {}),
                        _ORIGIN: origin, _PLACED_BY_TICK: True}
                patch = {"platform": platform, "scheduled_at": when.isoformat(),
                         "status": "scheduled", "metadata": meta}
                if i == 0:
                    if self._calendar.update_item(origin, company_id, patch):
                        placed += 1
                else:
                    row = self._calendar.create_item({
                        "company_id": company_id,
                        "department_id": item.get("department_id"),
                        "title": item.get("title"),
                        "content_type": item.get("content_type") or "post",
                        "body": body,
                        "author_name": item.get("author_name"),
                        "author_role": item.get("author_role"),
                        **patch,
                    })
                    if row:
                        fanned += 1
        return placed, fanned

    def _unplaced(self, company_id: str) -> list[dict]:
        """Drafts that cannot reach anybody as they stand.

        Two shapes, and the second is the common one in practice:

          * No time on it at all - `list_unscheduled_drafts` asks exactly this.
          * A time, but the platform names a KIND of channel rather than a channel
            (`social`). Nothing is ever "connected to social", so these pass every
            is-it-connected check as a no and are skipped on every tick, forever, without a
            line in any log. They look scheduled in the planner and are unreachable.
        """
        out: list[dict] = []
        seen: set[str] = set()
        try:
            for r in self._calendar.list_unscheduled_drafts(company_id, limit=MAX_PER_TICK * 3):
                out.append(r)
                seen.add(r["id"])
        except Exception as e:
            log.warning(f"marketing tick: draft lookup failed for {company_id}: {e}")
        try:
            rows = (self._calendar._db.table("marketing_calendar_items")
                    .select("*").eq("company_id", company_id)
                    .in_("status", ["draft", "scheduled"])
                    .is_("approval_id", "null")
                    .limit(MAX_PER_TICK * 5).execute()).data or []
            for r in rows:
                if r["id"] in seen:
                    continue
                if (r.get("platform") or "").strip().lower() in GENERIC_BUCKETS:
                    out.append(r)
                    seen.add(r["id"])
        except Exception as e:
            log.warning(f"marketing tick: bucket lookup failed for {company_id}: {e}")
        return out

    def _slots_taken(self, company_id: str) -> dict[str, list[datetime]]:
        """Times already claimed per channel, so placement does not stack two posts on one
        channel at one minute."""
        now = datetime.now(timezone.utc)
        out: dict[str, list[datetime]] = {}
        try:
            rows = self._calendar.list_range(
                company_id, now.isoformat(),
                (now + timedelta(days=60)).isoformat(), status="scheduled") or []
        except Exception:
            return out
        for r in rows:
            when = _parse(r.get("scheduled_at"))
            plat = (r.get("platform") or "").lower()
            if when and plat:
                out.setdefault(plat, []).append(when)
        return out

    def _next_slot(self, platform: str, taken: dict, company_id: str,
                   *, company: dict | None = None) -> datetime:
        """The next free time on this channel, at a sensible local hour."""
        base = self._local_publish_time(company_id, company=company)
        used = sorted(taken.get(platform, []))
        when = base
        while any(abs((when - u).total_seconds()) < CHANNEL_SPACING_HOURS * 3600
                  for u in used):
            when += timedelta(hours=CHANNEL_SPACING_HOURS)
        return when

    @staticmethod
    def _local_publish_time(company_id: str, *, company: dict | None = None) -> datetime:
        """Today at PUBLISH_HOUR where the COMPANY is, or tomorrow if that hour has gone.

        On the company's clock, not the server's - the same rule every other scheduled
        thing here follows. A server-hour slot means a post aimed at a founder's morning
        goes out in their middle of the night.
        """
        from app.services.company.company_clock import local_now

        now = local_now(company_id, company=company)
        target = now.replace(hour=PUBLISH_HOUR, minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return target.astimezone(timezone.utc)

    # ── PUBLISH ───────────────────────────────────────────────────────────────

    def _publish_due(self, company_id: str, connected: list[str],
                     *, company: dict | None = None) -> tuple[int, int]:
        due = self._due_now(company_id, connected)[:MAX_PER_TICK]
        if not due:
            return 0, 0

        # Grouped by origin so one written piece produces ONE decision, not one per channel.
        groups: dict[str, list[dict]] = {}
        for item in due:
            key = (item.get("metadata") or {}).get(_ORIGIN) or item["id"]
            groups.setdefault(key, []).append(item)

        published = gated = 0
        sources = self._sources(company_id, company=company)
        auto = self._auto_publish_allowed(company_id)
        name = str((company or {}).get("name") or "")
        for items in groups.values():
            send_now, hold = [], []
            for item in items:
                reason = self._why_not_unattended(company_id, item, sources,
                                                  auto=auto, company_name=name)
                (hold if reason else send_now).append((item, reason))
            for item, _ in send_now:
                if self._publish_one(company_id, item):
                    published += 1
            if hold:
                # Campaign slots were already Approve-all'd once. Never raise a second
                # approval for them - that is the daily re-ask this flow exists to kill.
                reask = [
                    (i, r) for i, r in hold
                    if not (i.get("metadata") or {}).get("campaign_approved")
                ]
                if reask:
                    gated += self._raise_one_approval(company_id, reask)
        return published, gated

    def _due_now(self, company_id: str, connected: list[str]) -> list[dict]:
        now = datetime.now(timezone.utc)
        try:
            rows = self._calendar.list_range(
                company_id, (now - timedelta(days=30)).isoformat(), now.isoformat(),
                status="scheduled") or []
        except Exception as e:
            log.warning(f"marketing tick: due lookup failed for {company_id}: {e}")
            return []
        out = []
        for r in rows:
            when = _parse(r.get("scheduled_at"))
            plat = (r.get("platform") or "").lower()
            if not when or when > now or plat not in connected:
                continue
            if (r.get("content_type") or "post").lower() != "post":
                continue
            # NOTHING WRITTEN, NOTHING TO PUBLISH OR APPROVE. An empty plan slot marked
            # scheduled became three approvals asking the founder to publish "".
            if not str(r.get("body") or "").strip():
                continue
            meta = r.get("metadata") or {}
            aid = meta.get("approval_id") or r.get("approval_id")
            # Pending multi_channel / social_post approvals stamp approval_id and must wait.
            # social_campaign Approve-all also stamps approval_id, but campaign_approved
            # means the founder already said yes - those must still publish on schedule.
            if aid and not meta.get("campaign_approved"):
                continue
            out.append(r)
        return sorted(out, key=lambda r: r.get("scheduled_at") or "")

    def _why_not_unattended(self, company_id: str, item: dict, sources: str,
                            *, auto: bool, company_name: str = "") -> str | None:
        """Empty means this is waiting on nothing we do not already have. Any string is the
        reason a person has to see it - and it travels into the approval, so the founder is
        told WHY they are being asked rather than just asked."""
        meta = item.get("metadata") or {}
        # Batch Approve-all is the explicit gate - auto_publish_organic can stay off.
        if not auto and not meta.get("campaign_approved"):
            return "auto-publish is off for this workspace"
        body = (item.get("body") or "").strip()
        if len(body) < MIN_BODY_CHARS:
            return f"copy is only {len(body)} characters - too short to post unattended"
        platform = (item.get("platform") or "").lower()
        if not self._has_published_before(company_id, platform):
            return f"nothing has been published to {platform} from here yet"
        try:
            from app.services.content.claim_checks import fabricated_proof, unsourced_claims
            flags = list(unsourced_claims(body, sources)) + list(fabricated_proof(body, sources))
            if flags:
                return "unsourced claim: " + "; ".join(flags[:3])
        except Exception as e:
            # A checker that cannot run is not a pass. Gate, and say so.
            log.warning(f"marketing tick: claim check unavailable: {e}")
            return "claim checks could not run"

        # Safe is not the same as worth publishing. Everything above asks whether the copy
        # is a lie or a fragment; none of it asks whether it says anything - and a post that
        # a competitor could publish unchanged clears every one of those checks. This is the
        # enforcement point on purpose: whichever of the fifteen content agents wrote it, or
        # whether a person pasted it in, publication has one door.
        try:
            from app.services.content.content_critic import ContentCritic

            verdict = ContentCritic().review(
                body, sources=sources, company_name=company_name, channel=platform)
        except Exception as e:
            log.warning(f"marketing tick: content critic unavailable: {e}")
            return "content critic could not run"
        if not verdict.publishable:
            why = "; ".join(verdict.findings[:2]) or "below the quality floor"
            fix = f" Fix: {verdict.fix}" if verdict.fix else ""
            return f"quality {verdict.score}/10 - {why}.{fix}"
        return None

    def _publish_one(self, company_id: str, item: dict) -> bool:
        """Publish through the SAME executor an approved post goes through - so an
        unattended publish and an approved one cannot drift apart."""
        platform = (item.get("platform") or "").lower()
        meta = item.get("metadata") or {}
        try:
            from app.services.workflow.approval_service import ApprovalService
            res = ApprovalService()._execute_social_post({
                "company_id": company_id, "platform": platform,
                "post_copy": (item.get("body") or "").strip(),
                "asset_id": meta.get("asset_id"),
                "image_url": meta.get("image_url"),
                "calendar_item_id": item.get("id"),
            })
        except Exception as e:
            log.error(f"marketing tick: publish raised for {item.get('id')}: {e}")
            return False

        status = res.get("status")
        if status not in ("published", "submitted_unverified", "success", None):
            log.warning(f"marketing[{company_id[:8]}]: {platform} not published - "
                        f"{res.get('error') or res.get('message')}")
            return False
        # `submitted_unverified` is recorded as published but flagged: the executor could
        # not prove it went live, and claiming certainty we do not have is how a silently
        # empty feed looks healthy.
        try:
            self._calendar.update_item(item["id"], company_id, {
                "status": "published",
                "published_at": datetime.now(timezone.utc).isoformat(),
                "metadata": {**(item.get("metadata") or {}),
                             "published_by": "marketing_tick",
                             "publish_status": status,
                             "post_link": res.get("link")},
            })
        except Exception as e:
            log.warning(f"marketing tick: publish not recorded for {item.get('id')}: {e}")
        log.info(f"marketing[{company_id[:8]}]: published to {platform} "
                 f"({status}) - {str(item.get('title'))[:50]}")
        return True

    def _raise_one_approval(self, company_id: str, held: list[tuple[dict, str]]) -> int:
        """ONE approval for the whole variant set.

        A single "Feature Launch" previously sat behind three approvals - linkedin,
        instagram, twitter - so the founder had to make the same decision three times and
        could approve one and forget the rest. They are one piece of content; they are one
        decision.
        """
        variants = [{"platform": (i.get("platform") or "").lower(),
                     "post_copy": (i.get("body") or "").strip(),
                     "calendar_item_id": i["id"]} for i, _ in held]
        title = str(held[0][0].get("title") or "Untitled")[:120]
        where = ", ".join(v["platform"] for v in variants)
        reasons = sorted({r for _, r in held if r})
        try:
            from app.services.workflow.approval_service import ApprovalService
            row = ApprovalService().request_approval(
                company_id,
                f"Publish to {where}: {title}",
                "multi_channel_post",
                {"company_id": company_id, "variants": variants,
                 "why_asked": reasons,
                 "post_copy": variants[0]["post_copy"]},
                risk_level="low",
                created_by="marketing_tick",
            )
        except Exception as e:
            log.warning(f"marketing tick: approval failed for {company_id}: {e}")
            return 0
        if not row:
            return 0
        # Stamped on every variant so the next tick does not raise a second approval for
        # the same set - the check in _due_now reads this.
        for item, _ in held:
            try:
                self._calendar.update_item(item["id"], company_id, {
                    "approval_id": row["id"],
                    "metadata": {**(item.get("metadata") or {}), "approval_id": row["id"]},
                })
            except Exception as e:
                log.debug(f"marketing tick: approval stamp skipped for {item['id']}: {e}")
        log.info(f"marketing[{company_id[:8]}]: 1 approval for {len(variants)} channel(s) "
                 f"- {reasons[0] if reasons else 'held'}")
        return 1

    # ── Facts we hold ─────────────────────────────────────────────────────────

    def connected_channels(self, company_id: str) -> list[str]:
        """Only channels genuinely connected. Placing content on a channel that is not
        connected is how seventeen items ended up with nowhere to go."""
        try:
            from app.repositories.integration_repository import IntegrationRepository
            from app.utils.provider_utils import is_provider_connected
            repo = IntegrationRepository()
            return [p for p in PUBLISHABLE if is_provider_connected(repo, company_id, p)]
        except Exception as e:
            log.warning(f"marketing tick: channel lookup failed for {company_id}: {e}")
            return []

    def _has_published_before(self, company_id: str, platform: str) -> bool:
        """Has anything ever gone out on this channel from here?

        The first post is the one a person should see. Not because the copy is riskier, but
        because nobody has yet watched this system speak in public as this company, and a
        wrong voice is far cheaper to fix before it is the account's first impression.
        """
        try:
            rows = (self._calendar._db.table("marketing_calendar_items")
                    .select("id").eq("company_id", company_id)
                    .eq("platform", platform).eq("status", "published")
                    .limit(1).execute()).data or []
            return bool(rows)
        except Exception:
            return False          # unknown = treat as first = ask

    def _sources(self, company_id: str, *, company: dict | None = None) -> str:
        """What we can actually vouch for, for the claim checks to read against."""
        c = company or {}
        if not c:
            try:
                c = self._companies.find_one(id=company_id) or {}
            except Exception:
                c = {}
        parts = [str(c.get(k) or "") for k in ("name", "industry", "description")]
        try:
            from app.repositories.memory_repository import MemoryRepository
            for row in MemoryRepository().get_by_type(company_id, "company_profile", limit=3):
                parts.append(str(row.get("content") or ""))
        except Exception:
            pass
        return "\n".join(p for p in parts if p)

    def _auto_publish_allowed(self, company_id: str) -> bool:
        """Off unless the workspace says otherwise. Publishing to a real audience is not a
        default anybody chose."""
        try:
            from app.services.company.guardrail_service import GuardrailService
            return bool((GuardrailService().get_guardrails(company_id) or {})
                        .get("auto_publish_organic", False))
        except Exception:
            return False

    def _enabled(self, company_id: str) -> bool:
        try:
            from app.services.company.guardrail_service import GuardrailService
            g = GuardrailService().get_guardrails(company_id) or {}
            return bool(g.get("monitoring_enabled", True))
        except Exception:
            return True


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
