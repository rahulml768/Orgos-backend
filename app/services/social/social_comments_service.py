"""Replying to comments on our own posts, across the platforms we publish to.

What existed before was one tool, on one platform, that a founder had to ask for and hand
a post URL to. That is fine for a crisis and useless for the actual job: a post picks up
comments for days, most of them are "great post" or "where can I get this", and nobody is
going to open the app and paste a URL every morning to answer them.

So the loop runs on its own, over recent posts, on LinkedIn, Instagram and Facebook.

THE LINE IS THE COMMENT, NOT THE PLATFORM. A public reply cannot be unsent, so the
question is never "auto or manual" - it is which comments can be answered without a human
reading them first. Praise, a simple where-do-I-buy, a thank-you: those go. A complaint, a
factual question about price or availability, anything angry, anything mentioning a
refund, a lawyer or a competitor: those stop and wait, with a draft ready. Getting that
split wrong in the safe direction costs a slow reply; getting it wrong the other way
argues with a customer in public, in the company's name.

WHAT IT WILL NOT DO. It never invents a fact to answer with - no price, no delivery date,
no "yes we support that". If answering needs a fact we do not hold, that is not a safe
comment however friendly it sounds, and it goes to the founder. This is the same rule the
rest of the product runs on, and comments are where it is easiest to break: the reply is
short, public, and reads as an official answer.
"""

from __future__ import annotations

import json

from app.core.logger import get_logger

log = get_logger(__name__)

#: Platforms this can watch. LinkedIn reads through Pipedream and replies through either -
#: see the capability map. The rest is uniform.
PLATFORMS = ("linkedin", "instagram", "facebook")

#: How many recent posts to look at per platform, and comments per post. Small on purpose:
#: this runs unattended every day, and a founder's reaction to a runaway agent is to turn
#: the whole thing off.
MAX_POSTS = 5
MAX_COMMENTS = 50

#: Replies sent without asking, per run, across everything. A cap is not a substitute for
#: the classifier - it is what stops a misclassification becoming forty of them.
MAX_AUTO_REPLIES = 15

#: How much of the comment batch fits in one classification prompt. Not a truncation
#: point any more - a budget the batcher works to, so nothing is dropped for being last.
_CLASSIFY_PAYLOAD_CHARS = 6000


def _batched(items: list[dict], budget: int) -> list[list[dict]]:
    """Split into groups whose JSON fits the budget, keeping order.

    One oversized item still goes out alone rather than being dropped: a single very long
    comment is exactly the kind that carries a real question, and a batch of one is a
    worse prompt but an answer, where skipping it is silence.
    """
    out: list[list[dict]] = []
    batch: list[dict] = []
    size = 2                                        # the enclosing brackets
    for item in items:
        # +2 for the ", " json.dumps writes between list entries. Counting one was
        # enough to push a full batch past the budget it was measured against.
        cost = len(json.dumps(item, default=str)) + 2
        if batch and size + cost > budget:
            out.append(batch)
            batch, size = [], 2
        batch.append(item)
        size += cost
    if batch:
        out.append(batch)
    return out


#: Where each platform hides the person. Nested first, because a nested object is the one
#: place an id is reliably an ID: `{"from": {"id": "17841…"}}` identifies an account,
#: while a bare `"username"` is a handle a person can change tomorrow.
_AUTHOR_OBJECT_KEYS = ("from", "author", "user", "actor", "sender", "commenter")
_AUTHOR_ID_KEYS = ("id", "urn", "user_id", "actor_urn", "author_id")
_AUTHOR_FALLBACK_KEYS = ("author_id", "from_id", "user_id", "actor", "author_urn")


def _author_of(item: dict) -> str:
    """The platform's own id for whoever wrote this, or "" when it did not say.

    Extraction dropped this field entirely, which quietly cost three separate things: no
    way to tell two comments by one person from two people, no key to attach a lead to,
    and a campaign-trigger DM addressed to `author or id` that fell through to the
    COMMENT's id and was therefore sent to nobody.

    An ID is wanted, never a display name: names repeat, change, and are not addressable.
    Returning "" when only a name is on offer is deliberate - an empty author means "we
    cannot tell these people apart", which every caller already handles, whereas a name
    would silently merge two strangers who share one.
    """
    for key in _AUTHOR_OBJECT_KEYS:
        node = item.get(key)
        if isinstance(node, dict):
            for id_key in _AUTHOR_ID_KEYS:
                val = str(node.get(id_key) or "").strip()
                if val:
                    return val[:200]
        elif isinstance(node, str) and node.strip():
            # A bare string here is the platform handing back an id directly.
            return node.strip()[:200]
    for key in _AUTHOR_FALLBACK_KEYS:
        val = str(item.get(key) or "").strip()
        if val:
            return val[:200]
    return ""


class SocialCommentsService:
    """Read comments, decide what is safe, reply to those, hand the rest over."""

    def __init__(self, company_id: str):
        self.company_id = company_id

    # ── Public ───────────────────────────────────────────────────────────────

    def sweep(self, *, platforms: tuple[str, ...] = PLATFORMS,
              auto_reply: bool = True) -> dict:
        """One pass over recent posts. Returns what was answered and what is waiting.

        Never raises: this runs from the daily pass, and one platform being unreachable
        must not cost the others.
        """
        replied: list[dict] = []
        waiting: list[dict] = []
        skipped: list[str] = []
        dms_sent: list[dict] = []
        spam: list[dict] = []
        ignored: list[dict] = []
        triggers = self._triggers()

        for platform in platforms:
            if not self._connected(platform):
                skipped.append(platform)
                continue
            try:
                for post in self._recent_posts(platform):
                    comments = self._comments(platform, post)
                    if not comments:
                        continue
                    # Yesterday's comments are still on yesterday's post. Without this the
                    # sweep answers every one of them again, every morning, in public.
                    handled = self._already_handled(
                        platform, [c.get("id") for c in comments if c.get("id")])
                    comments = [c for c in comments if c.get("id") not in handled]
                    if not comments:
                        continue

                    # Campaign triggers first, and deliberately without the classifier:
                    # the founder published the keyword in their own caption and told
                    # people to type it. Nothing here is being inferred.
                    fired: set = set()
                    for c in comments:
                        t = self._trigger_for(platform, str(post.get("id") or ""),
                                              c.get("text") or "", triggers)
                        if not t:
                            continue
                        fired.add(c.get("id"))
                        ok = self._send_dm(platform, c.get("author") or c.get("id") or "",
                                           t.get("dm_message") or "")
                        self._record(platform, "comment",
                                     {**c, "post_id": post.get("id")},
                                     {"reply": t.get("dm_message"),
                                      "tags": ["campaign_trigger"]},
                                     "dm_sent" if ok else "waiting")
                        (dms_sent if ok else waiting).append(
                            {**c, "platform": platform, "trigger": t.get("keyword")})

                    remaining = [c for c in comments if c.get("id") not in fired]
                    if not remaining:
                        continue

                    by_id = {c.get("id"): c for c in remaining}
                    for verdict in self._classify(platform, post, remaining):
                        item = {**by_id.get(verdict.get("comment_id"), {}),
                                "id": verdict.get("comment_id"),
                                "post_id": post.get("id")}

                        # Spam is FLAGGED, never removed. Delete is the only moderation
                        # action either platform exposes and it cannot be undone - so
                        # deleting a real complaint that was misread as spam is a worse
                        # outcome than leaving spam up for a day.
                        if "spam" in [t.lower() for t in (verdict.get("tags") or [])]:
                            self._record(platform, "comment", item, verdict, "flagged_spam")
                            spam.append({**verdict, "platform": platform})
                            continue

                        if not verdict.get("reply"):
                            self._record(platform, "comment", item, verdict, "ignored")
                            ignored.append({
                                **verdict, "platform": platform,
                                "comment": item.get("text") or verdict.get("comment") or "",
                            })
                            continue
                        # `is True`, not truthiness, and checked HERE rather than trusting
                        # the classifier to have normalised it. This is the line where a
                        # reply becomes public, so it is the line that has to be strict:
                        # "maybe" and "true" are both truthy strings, and a model that
                        # hedges has not decided - which must mean a human looks.
                        if verdict.get("safe") is True and auto_reply \
                                and len(replied) < MAX_AUTO_REPLIES:
                            if self._reply(platform, post, verdict):
                                replied.append({**verdict, "platform": platform})
                                self._record(platform, "comment", item, verdict, "replied")
                            else:
                                waiting.append({**verdict, "platform": platform,
                                                "reason": "reply failed - needs a human"})
                                self._record(platform, "comment", item, verdict, "waiting")
                        else:
                            waiting.append({**verdict, "platform": platform})
                            self._record(platform, "comment", item, verdict, "waiting")
            except Exception as e:
                log.warning(f"comment sweep failed on {platform}: {e}")
                skipped.append(platform)

        return {"replied": replied, "waiting": waiting, "dms_sent": dms_sent,
                "spam": spam, "ignored": ignored, "not_connected": skipped}

    def sweep_dms(self, *, platforms: tuple[str, ...] = ("instagram", "facebook"),
                  auto_reply: bool = True) -> dict:
        """The same judgement, applied to the inbox.

        DMs are where the buying question actually arrives - "how much", "do you ship to
        X", "is this in stock" - which is exactly the category that must NOT be answered
        unattended, because every one of those needs a fact. So in practice this sends
        fewer unattended replies than the comment sweep does, and that is the correct
        outcome rather than a disappointing one.

        LinkedIn is absent because it exposes no messaging tool at all. Offering a
        LinkedIn DM reply would be a switch that silently does nothing.
        """
        replied: list[dict] = []
        waiting: list[dict] = []
        skipped: list[str] = []

        for platform in platforms:
            if not self._connected(platform):
                skipped.append(platform)
                continue
            try:
                listed = self._run(platform, f"social.list_dms.{platform}",
                                   {"limit": MAX_POSTS})
                if self._unread_failed(listed):
                    # Pipedream has no list-DMs action; Composio does. Walking a
                    # failed payload as conversations yields [], which used to
                    # mean "inbox empty" rather than "we could not look".
                    log.warning(
                        f"{platform} DMs not readable: "
                        f"{str(listed.get('error') or listed.get('detail') or 'read failed')[:160]}")
                    skipped.append(platform)
                    continue
                convos = self._extract(listed, kind="conversations")[:MAX_POSTS]
                for convo in convos:
                    thread = self._run(platform, f"social.read_dm.{platform}",
                                       {"conversation_id": convo.get("id")})
                    if self._unread_failed(thread):
                        log.warning(
                            f"{platform} DM thread {str(convo.get('id') or '')[:24]} "
                            f"not readable: {str(thread.get('error') or 'read failed')[:120]}")
                        continue
                    msgs = self._extract(thread, kind="messages")[:MAX_COMMENTS]
                    if not msgs:
                        continue
                    handled = self._already_handled(
                        platform, [m.get("id") for m in msgs if m.get("id")])
                    msgs = [m for m in msgs if m.get("id") not in handled]
                    if not msgs:
                        continue

                    by_id = {m.get("id"): m for m in msgs}
                    for verdict in self._classify(platform, {"text": "direct message"}, msgs):
                        item = {**by_id.get(verdict.get("comment_id"), {}),
                                "id": verdict.get("comment_id")}
                        if not verdict.get("reply"):
                            self._record(platform, "dm", item, verdict, "ignored")
                            continue
                        if verdict.get("safe") is True and auto_reply                                 and len(replied) < MAX_AUTO_REPLIES:
                            ok = self._send_dm(platform, convo.get("id") or "",
                                               verdict["reply"])
                            if ok:
                                replied.append({**verdict, "platform": platform})
                                self._record(platform, "dm", item, verdict, "replied")
                                continue
                            verdict = {**verdict, "reason": "reply failed - needs a human"}
                        waiting.append({**verdict, "platform": platform})
                        self._record(platform, "dm", item, verdict, "waiting")
            except Exception as e:
                log.warning(f"dm sweep failed on {platform}: {e}")
                skipped.append(platform)

        return {"replied": replied, "waiting": waiting, "not_connected": skipped}

    def sweep_mentions(self, *, platforms: tuple[str, ...] = ("instagram", "facebook"),
                       auto_reply: bool = False) -> dict:
        """Posts where someone tagged US, which the comment sweep cannot see.

        The comment sweep walks OUR posts. A customer praising you in their own post, or
        complaining about you in theirs, never appears there - and those are the ones that
        travel. This is the blind spot, and closing it needs a different call per platform
        rather than a different filter.

        Auto-reply is OFF by default here, and the asymmetry is deliberate: a comment under
        our own post is a conversation we started, while a reply under a stranger's post is
        us walking into theirs. That deserves a human eye even when the words are kind.

        LinkedIn is absent because it exposes no mentions tool at all - a watcher that
        silently sees nothing is worse than one that says it cannot look.
        """
        found: list[dict] = []
        skipped: list[str] = []
        for platform in platforms:
            if not self._connected(platform):
                skipped.append(platform)
                continue
            try:
                posts = self._extract(
                    self._run(platform, f"social.mentions.{platform}", {"limit": MAX_POSTS}),
                    kind="posts")[:MAX_POSTS]
                if not posts:
                    continue
                handled = self._already_handled(
                    platform, [p.get("id") for p in posts if p.get("id")])
                posts = [p for p in posts if p.get("id") not in handled]
                by_id = {p.get("id"): p for p in posts}
                for verdict in self._classify(platform, {"text": "we were tagged"}, posts):
                    item = {**by_id.get(verdict.get("comment_id"), {}),
                            "id": verdict.get("comment_id")}
                    self._record(platform, "mention", item, verdict,
                                 "waiting" if verdict.get("reply") else "ignored")
                    if verdict.get("reply"):
                        found.append({**verdict, "platform": platform})
            except Exception as e:
                log.warning(f"mention sweep failed on {platform}: {e}")
                skipped.append(platform)
        return {"mentions": found, "not_connected": skipped}

    def account_insights(self, platform: str) -> dict:
        """What the platform says actually happened - reach, impressions, engagement.

        Worth having for its own sake, and worth having for what it removes: a performance
        snapshot with nothing connected has to print an empty template, because the only
        alternative is a number nobody measured. With this, a connected account gets its
        real figures and the template stops being the best we can do.
        """
        if platform not in ("instagram", "facebook"):
            return {"ok": False, "error": f"{platform} exposes no insights tool"}
        if not self._connected(platform):
            return {"ok": False, "error": f"{platform} is not connected"}
        res = self._run(platform, f"social.account_insights.{platform}", {})
        if not res.get("success"):
            return {"ok": False, "error": str(res.get("error") or "no data")[:160]}
        return {"ok": True, "platform": platform, "data": res.get("data")}

    # ── Acting on what was held back ─────────────────────────────────────────

    def pending(self, limit: int = 20) -> list[dict]:
        """The drafts waiting on a human, newest first."""
        try:
            from app.db.client import supabase
            return (supabase.table("social_interactions")
                    .select("id,platform,kind,external_id,text,reply,tags,sentiment,created_at")
                    .eq("company_id", self.company_id).eq("action", "waiting")
                    .not_.is_("reply", "null")
                    .order("created_at", desc=True).limit(limit).execute().data) or []
        except Exception as e:
            log.warning(f"pending replies unavailable: {e}")
            return []

    def send_pending(self, interaction_id: str, *, reply: str = "") -> dict:
        """Send one held-back draft, optionally rewritten by the founder.

        This is what makes the draft worth writing. Until this existed the daily digest
        listed replies nobody could act on, so the founder read them, went to the app,
        and typed the answer themselves - which is the work the whole feature was meant
        to remove.

        The row is marked `human_approved` on the way out, and that is not bookkeeping:
        it is exactly the sample brand-voice learning reads from. A reply the founder
        edited and sent is the best possible evidence of how this company talks, so
        answering one comment today makes the next draft sound more like them.
        """
        try:
            from app.db.client import supabase
            rows = (supabase.table("social_interactions").select("*")
                    .eq("company_id", self.company_id).eq("id", interaction_id)
                    .limit(1).execute().data) or []
        except Exception as e:
            return {"success": False, "error": f"Could not read that draft: {str(e)[:120]}"}
        if not rows:
            return {"success": False, "error": "No draft with that id."}

        row = rows[0]
        text = (reply or row.get("reply") or "").strip()
        if not text:
            return {"success": False, "error": "There is no reply text to send."}
        platform = row.get("platform") or ""

        if row.get("kind") == "dm":
            ok = self._send_dm(platform, row.get("external_id") or "", text)
        else:
            ok = self._reply(platform, {"id": row.get("post_id")},
                             {"comment_id": row.get("external_id"), "reply": text})
        if not ok:
            return {"success": False, "error": f"{platform} refused the reply."}

        try:
            from app.db.client import supabase
            supabase.table("social_interactions").update({
                "action": "replied", "reply": text, "human_approved": True,
            }).eq("id", interaction_id).execute()
        except Exception as e:
            # It IS sent. Saying otherwise would invite a second copy of the same public
            # reply, which is worse than a row whose status is stale.
            log.warning(f"sent but not recorded ({interaction_id}): {e}")
        return {"success": True, "platform": platform, "reply": text}

    def dismiss_pending(self, interaction_id: str) -> dict:
        """Decide not to answer one. Keeps it out of tomorrow's digest."""
        try:
            from app.db.client import supabase
            supabase.table("social_interactions").update({"action": "ignored"})                 .eq("company_id", self.company_id).eq("id", interaction_id).execute()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)[:120]}

    # ── Memory ───────────────────────────────────────────────────────────────

    def _already_handled(self, platform: str, ids: list[str]) -> set[str]:
        """Which of these we have already acted on.

        The sweep runs daily over recent posts, so it meets yesterday's comments again.
        Without this it answers every one of them again, in public, under a real
        customer's name - the single worst failure this feature could have.
        """
        if not ids:
            return set()
        try:
            from app.db.client import supabase
            rows = (supabase.table("social_interactions").select("external_id")
                    .eq("company_id", self.company_id).eq("platform", platform)
                    .in_("external_id", ids[:200]).execute().data) or []
            return {r["external_id"] for r in rows}
        except Exception as e:
            # Fail CLOSED. If we cannot tell what was answered, answering nothing is a
            # quiet day; answering everything again is a public mess.
            log.warning(f"seen-check failed on {platform}, skipping this pass: {e}")
            return set(ids)

    def _record(self, platform: str, kind: str, item: dict, verdict: dict,
                action: str) -> None:
        """Write down what we saw, what we made of it, and what we did.

        The text is taken from the message, and from the verdict's echo of it when the
        message could not be matched. Callers build `item` by looking the model's
        `comment_id` up in the batch they sent, and a model that returns that id with a
        stray space or quote around it produces a MISS - an empty dict - which used to be
        written as a row with no text at all. That is worse than dropping it: the row
        exists, so the sweep counts the message as handled and never fetches it again,
        and whatever was in it is gone for good. A DM saying "sure, rahul@gmail.com" is
        exactly the message that cannot afford to vanish, so the echo is the safety net.
        """
        text = (item.get("text") or verdict.get("comment") or "")
        if not item.get("text") and verdict.get("comment"):
            log.warning(f"{platform} {kind} {str(item.get('id'))[:40]}: message not matched "
                        f"by id - recording the classifier's echo instead")
        item = {**item, "text": text}
        try:
            from app.db.client import supabase
            supabase.table("social_interactions").upsert({
                "company_id": self.company_id,
                "platform": platform,
                "kind": kind,
                "external_id": str(item.get("id") or "")[:200],
                "post_id": str(item.get("post_id") or "")[:200] or None,
                # The column has existed since 089 and nothing ever filled it, so every
                # row on file says the author is unknown. The sweep has always had this -
                # it hands the same value to _send_dm one branch away - it simply was not
                # written down, which left no way to tell two comments by one person from
                # two people, and no key to attach a lead to.
                "author": str(item.get("author") or "")[:200] or None,
                "text": (item.get("text") or "")[:2000],
                "sentiment": (verdict.get("sentiment") or "")[:40] or None,
                "tags": verdict.get("tags") or [],
                "action": action,
                "reply": (verdict.get("reply") or "")[:2000] or None,
                "human_approved": False,
            }, on_conflict="company_id,platform,external_id").execute()
        except Exception as e:
            log.debug(f"interaction not recorded: {e}")

    def _company_facts(self, questions: str, limit: int = 6) -> str:
        """What this company can actually answer with.

        This is the bottleneck the classifier had, not a nice-to-have. Every comment
        worth answering - "how much", "do you ship to Canada", "does it do X" - needs a
        fact, and with no facts available the only honest verdict was "a human should
        take this". So the valuable half of the inbox was held back by design, and the
        founder still wrote every reply that mattered.

        Nothing new is stored. The company profile, its documents and its memory already
        hold pricing, shipping and product answers; they simply never reached the thing
        deciding what could be said. Searched against the actual comments so an unrelated
        note about last quarter's budget does not become material for a public reply.

        What it must NOT become is a licence to guess. The facts are quoted as the ONLY
        permitted source - if the answer is not among them, the comment still goes to a
        human. A half-remembered price in a public reply is worse than a slow one.
        """
        bits: list[str] = []
        try:
            from app.db.client import supabase
            row = (supabase.table("companies")
                   .select("name,description,website,knowledge")
                   .eq("id", self.company_id).maybe_single().execute())
            company = (row.data if row else None) or {}
            if (company.get("description") or "").strip():
                bits.append(f"About us: {company['description'][:600]}")
            if (company.get("website") or "").strip():
                bits.append(f"Website: {company['website']}")
            knowledge = company.get("knowledge")
            if knowledge:
                bits.append(f"Company facts: {str(knowledge)[:900]}")
        except Exception as e:
            log.debug(f"company profile unavailable: {e}")

        try:
            from app.repositories.memory_repository import MemoryRepository
            for r in (MemoryRepository().search(self.company_id, questions, limit=limit) or []):
                content = (r.get("content") or "").strip()
                if content:
                    bits.append(f"- {content[:300]}")
        except Exception as e:
            log.debug(f"memory search unavailable: {e}")

        if not bits:
            return ("\n\nWE HAVE NO RECORDED FACTS to answer with. Any comment needing a "
                    "price, a date, a policy or a capability must go to the founder.")
        return ("\n\nWHAT WE KNOW - the ONLY facts you may answer with. If an answer is "
                "not in here, the comment is NOT safe, however simple it looks. Never "
                "reason from a fact that is absent, and never soften a gap into a "
                "confident sentence:\n" + "\n".join(bits))

    def _voice_samples(self, limit: int = 8) -> str:
        """How this company actually talks, from replies a human stood behind.

        A described tone of voice is someone's idea of how they sound; approved replies
        are how they sounded. Only `human_approved` rows count - learning from our own
        auto-replies would just teach the model to imitate itself, and any drift in it
        would compound with nobody having agreed to a word of it.
        """
        try:
            from app.db.client import supabase
            rows = (supabase.table("social_interactions")
                    .select("text,reply").eq("company_id", self.company_id)
                    .eq("human_approved", True).not_.is_("reply", "null")
                    .order("created_at", desc=True).limit(limit).execute().data) or []
        except Exception as e:
            log.debug(f"voice samples unavailable: {e}")
            return ""
        pairs = [f'- "{(r.get("text") or "")[:120]}" -> "{(r.get("reply") or "")[:200]}"'
                 for r in rows if (r.get("reply") or "").strip()]
        if not pairs:
            return ""
        return ("\n\nHOW THIS COMPANY ACTUALLY REPLIES - replies its founder approved. "
                "Match this voice, not a generic brand tone:\n" + "\n".join(pairs))

    # ── Campaign triggers ────────────────────────────────────────────────────

    def _triggers(self) -> list[dict]:
        try:
            from app.db.client import supabase
            return (supabase.table("social_comment_triggers").select("*")
                    .eq("company_id", self.company_id).eq("active", True)
                    .execute().data) or []
        except Exception as e:
            log.debug(f"triggers unavailable: {e}")
            return []

    def _trigger_for(self, platform: str, post_id: str, text: str,
                     triggers: list[dict]) -> dict | None:
        """The campaign trigger this comment fired, if any.

        A literal word match, and correct here: the founder published "comment SALE" in
        their own caption and their audience is typing exactly that. It is their trigger,
        not our guess at what someone meant.
        """
        body = (text or "").lower()
        for t in triggers:
            keyword = (t.get("keyword") or "").strip().lower()
            if not keyword or keyword not in body:
                continue
            if t.get("post_id") and t["post_id"] != post_id:
                continue
            if platform not in (t.get("platforms") or []):
                continue
            return t
        return None

    def _send_dm(self, platform: str, recipient: str, message: str) -> bool:
        if not (recipient and message):
            return False
        res = self._run(platform, f"social.send_dm.{platform}",
                        {"recipient_id": recipient, "text": message, "message": message})
        ok = bool(res.get("success"))
        if not ok:
            log.warning(f"{platform} DM not sent: {str(res.get('error'))[:120]}")
        return ok

    # ── Platform I/O ─────────────────────────────────────────────────────────

    def _connected(self, platform: str) -> bool:
        try:
            from app.repositories.integration_repository import IntegrationRepository
            rows = IntegrationRepository().get_active(self.company_id) or []
            return any((r.get("provider") or "") == platform for r in rows)
        except Exception:
            return False

    @staticmethod
    def _unread_failed(res: dict) -> bool:
        """A failed platform read must not look like an empty inbox."""
        if not isinstance(res, dict) or not res:
            return True
        if res.get("success") is False:
            return True
        if res.get("error") and res.get("success") is not True:
            return True
        return False

    def _run(self, platform: str, capability: str, props: dict) -> dict:
        from app.core.async_bridge import run_async
        from app.services.integrations.integration_action_service import IntegrationActionService
        try:
            return run_async(IntegrationActionService().execute(
                self.company_id, platform, capability, props)) or {}
        except Exception as e:
            log.warning(f"{platform} {capability} failed: {e}")
            return {}

    def _recent_posts(self, platform: str) -> list[dict]:
        """Our own recent posts, as {id, text}. LinkedIn has no listing action, so its
        posts come from what we published through here - which is the honest set: a post
        made from someone's phone was never ours to watch."""
        if platform == "linkedin":
            return self._our_published_posts("linkedin")
        res = self._run(platform, f"social.read_posts.{platform}", {"limit": MAX_POSTS})
        return self._extract(res, kind="posts")[:MAX_POSTS]

    def _our_published_posts(self, platform: str) -> list[dict]:
        try:
            from app.db.client import supabase
            rows = (supabase.table("company_documents")
                    .select("summary,name")
                    .eq("company_id", self.company_id)
                    .eq("category", f"{platform}_post")
                    .order("created_at", desc=True)
                    .limit(MAX_POSTS).execute().data) or []
            return [{"id": (r.get("summary") or "").strip(), "text": r.get("name") or ""}
                    for r in rows if (r.get("summary") or "").strip()]
        except Exception as e:
            log.debug(f"published {platform} posts unavailable: {e}")
            return []

    def _comments(self, platform: str, post: dict) -> list[dict]:
        key = "entityUrn" if platform == "linkedin" else "post_id"
        res = self._run(platform, f"social.read_comments.{platform}",
                        {key: post.get("id"), "max": MAX_COMMENTS})
        return self._extract(res, kind="comments")[:MAX_COMMENTS]

    def _reply(self, platform: str, post: dict, verdict: dict) -> bool:
        props = {"comment_id": verdict.get("comment_id"), "message": verdict["reply"]}
        if platform == "linkedin":
            props = {"comment_urn": verdict.get("comment_id") or post.get("id"),
                     "text": verdict["reply"]}
        res = self._run(platform, f"social.reply_comment.{platform}", props)
        ok = bool(res.get("success"))
        if not ok:
            log.warning(f"{platform} reply not sent: {str(res.get('error'))[:120]}")
        return ok

    # ── Judgement ────────────────────────────────────────────────────────────

    def _classify(self, platform: str, post: dict, comments: list[dict]) -> list[dict]:
        """Which comments can be answered unattended, and what to say.

        The model is given the comments and asked to sort them; it is NOT given permission
        to be creative about facts. `safe` has to be earned - the default is that a human
        looks - and anything needing a fact we have not supplied is unsafe by definition,
        however warm the comment is.

        Comments are sent in BATCHES that fit the payload rather than being truncated to
        it. Truncating looked harmless and was not: fifty comments are fetched, about
        thirty-nine fit in six thousand characters, and the last eleven were cut out of
        the prompt. A comment with no verdict is never recorded, so it is fetched again on
        the next pass, cut again, and costs a model call every thirty minutes forever
        without ever being answered - and on a busy post the one carrying an email is as
        likely to be in the cut as anywhere else.
        """
        if len(json.dumps(comments, default=str)) > _CLASSIFY_PAYLOAD_CHARS:
            out: list[dict] = []
            for batch in _batched(comments, _CLASSIFY_PAYLOAD_CHARS):
                out.extend(self._classify(platform, post, batch))
            return out
        payload = json.dumps(comments, default=str)
        prompt = (
            "These are real comments on one of our own social posts. For EACH, decide "
            "whether it can be answered without a human reading it first, and draft the "
            "reply.\n\n"
            "SAFE (answer unattended): thanks, praise, an emoji, a simple question whose "
            "answer is already in the post, someone tagging a friend.\n"
            "A question about price, shipping, policy or a capability IS safe when the "
            "answer is stated in WHAT WE KNOW below - quote it plainly. It is NOT safe "
            "when the answer is missing, close but not quite, or would need you to "
            "combine two facts into a claim neither of them makes.\n"
            "NOT SAFE (a human must see it): any complaint or criticism, anything angry or "
            "sarcastic, a question about price, stock, delivery, refunds or policy, "
            "anything about a competitor, anything legal or medical, a support problem, "
            "and ANY comment whose honest answer needs a fact you have not been given. "
            "If you would have to guess to answer it, it is not safe - say so and leave "
            "the reply as a draft for the founder.\n\n"
            "Replies are short, human, in the company's voice, and never invent a price, "
            "a date, a discount or a capability. Never promise anything.\n\n"
            # The facts first, then the voice. Without the facts, every question worth
            # answering was held back - which left this able to touch only the half of
            # the inbox that did not matter.
            f"{self._company_facts(' '.join(c.get('text') or '' for c in comments)[:400])}"
            f"{self._voice_samples()}\n"
            f"POST: {str(post.get('text') or '')[:400]}\n"
            f"COMMENTS: {payload}\n\n"
            # `tags` and `sentiment` are what turn a pile of replies into a report a
            # founder reads - "12 buying interest, 5 complaints" - and `spam` is the one
            # tag that changes the action rather than the filing.
            'Also tag each comment. Use tags from: praise, question, buying_interest, '
            'complaint, support, spam, competitor, off_topic. Mark spam only for real '
            'junk - bots, unrelated promotion, scams - never for a rude customer, who is '
            'a complaint.\n\n'
            'Return JSON: {"verdicts": [{"comment_id": str, "comment": str, '
            '"safe": bool, "reason": str, "reply": str, "sentiment": '
            '"positive"|"neutral"|"negative", "tags": [str]}]}'
        )
        try:
            # The router's helper: one focused JSON question on the fast model, with the
            # same provider fallback everything else uses.
            from app.agents.intent_router import IntentRouter
            data = IntentRouter._llm_json(prompt, max_tokens=2000) or {}
        except Exception as e:
            log.warning(f"comment classification failed: {e}")
            return []
        out = []
        for v in (data.get("verdicts") or []):
            if not isinstance(v, dict) or not v.get("comment_id"):
                continue
            # `safe` must be exactly true. A model that answers "maybe" or omits the field
            # is a model that has not decided, and undecided means a human looks.
            v["safe"] = v.get("safe") is True
            out.append(v)
        return out

    # ── Shapes ───────────────────────────────────────────────────────────────

    @staticmethod
    def _extract(res: dict, *, kind: str) -> list[dict]:
        """Pull a list out of whatever the platform returned.

        Three vendors nest their payloads three ways and change them without notice, so
        this looks for a list of objects rather than encoding each shape. An unknown shape
        yields nothing, which shows up as "no comments" - never as a crash inside a
        scheduled pass nobody is watching.
        """
        if not isinstance(res, dict):
            return []
        body = res.get("data") if isinstance(res.get("data"), (dict, list)) else res
        seen: list[dict] = []

        def walk(node, depth=0):
            if depth > 4 or len(seen) >= MAX_COMMENTS:
                return
            if isinstance(node, list):
                for item in node:
                    if isinstance(item, dict) and ("id" in item or "text" in item
                                                   or "message" in item):
                        seen.append({
                            "id": str(item.get("id") or item.get("urn") or ""),
                            "text": str(item.get("text") or item.get("message")
                                        or item.get("caption") or ""),
                            "author": _author_of(item),
                        })
                    else:
                        walk(item, depth + 1)
            elif isinstance(node, dict):
                for value in node.values():
                    walk(value, depth + 1)

        walk(body)
        return [s for s in seen if s["id"] or s["text"]]
