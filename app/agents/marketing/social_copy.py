"""Social post shaping shared by every agent that writes posts: platforms, limits,
publish language, grounding, dedupe and the humanise pass."""

from __future__ import annotations

import re

from app.core.logger import get_logger
from app.services.content.claim_checks import unsourced_claims

log = get_logger(__name__)

#: Where one sentence ends and the next starts: end punctuation, space, a capital or a quote.
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“‘(])")


def paragraphed(text: str) -> str:
    """A LinkedIn post in short paragraphs when the writer handed back one block.

    The brief asks for "three or four short paragraphs, a blank line between", and the draft
    model returned every post as a single run of text; growing it to length then made a
    1,356-character wall. Feeds show the first line or two before "see more", so the hook
    stands alone, the body goes two sentences at a time, and a closing question stands alone.
    Text that already has a line break, or is short, is the writer's layout and is left alone.
    """
    t = str(text or "").strip()
    if "\n" in t or len(t) < 280:
        return t
    sents = [s.strip() for s in _SENTENCE_BREAK.split(t) if s.strip()]
    if len(sents) < 3:
        return t
    paras, rest = [sents[0]], sents[1:]
    closing = rest.pop() if rest[-1].endswith("?") else None
    buf: list[str] = []
    for s in rest:
        buf.append(s)
        if len(buf) == 2 or sum(len(x) for x in buf) > 220:
            paras.append(" ".join(buf))
            buf = []
    if buf:
        paras.append(" ".join(buf))
    if closing:
        paras.append(closing)
    return "\n\n".join(paras)


class SocialCopyMixin:
    """Part of ContentBaseAgent: everything that turns drafted posts into publishable ones."""

    #: What each platform accepts. Here rather than on one agent: it is a property of
    #: where the post is going, and both Blake and Quinn write social copy.
    POST_LIMITS = {"twitter": 280, "x": 280, "linkedin": 3000,
                   "instagram": 2200, "facebook": 5000, "tiktok": 2200}

    #: Markdown emphasis, which no social platform renders and every one shows literally.
    _MD_EMPH = re.compile(r"\*{1,3}(.+?)\*{1,3}", re.S)

    _MD_HEAD = re.compile(r"^\s{0,3}#{1,6}\s+", re.M)

    @classmethod
    def plain_social(cls, text: str) -> str:
        """Strip what a feed will print as punctuation rather than render."""
        out = cls._MD_EMPH.sub(r"\1", str(text or ""))
        # Non-breaking hyphens and spaces: invisible in the draft, odd on the feed, and
        # a tell - "Early\u2011access" is not how anybody types.
        out = (out.replace("\u2011", "-").replace("\u2010", "-")
                  .replace("\u00a0", " ").replace("\u202f", " "))
        out = cls._MD_HEAD.sub("", out)
        return cls._no_stutter(out.replace("`", "").strip())

    _SOCIAL_URL_RE = re.compile(
        r"(?i)(?:https?://|www\.)[^\s<>\]\[()]+"
        r"|\b(?:[a-z0-9-]+\.)+(?:com|co|io|ai|app|live|net|org)"
        r"(?:/[^\s<>\]\[()]*)?"
    )

    @staticmethod
    def canonical_social_platform(value: str) -> str:
        from app.services.content.social_channel_strategy import canonical_platform
        return canonical_platform(value)

    def ensure_social_platforms(
        self, posts: list, requested: list[str], *, topic: str = "",
    ) -> list:
        """Recover a requested channel the batch model silently omitted.

        A combined Twitter + LinkedIn request repeatedly returned LinkedIn only.
        Re-ask only for missing channels, then merge; never regenerate good posts.
        """
        out = [p for p in (posts or []) if isinstance(p, dict)
               and isinstance(p.get("copy"), str) and p["copy"].strip()]
        wanted: list[str] = []
        for platform in requested or []:
            canonical = self.canonical_social_platform(platform)
            if canonical and canonical not in wanted:
                wanted.append(canonical)
        present = {
            self.canonical_social_platform(p.get("platform"))
            for p in out if str(p.get("copy") or "").strip()
        }
        missing = [p for p in wanted if p not in present]
        if not missing:
            return out
        try:
            retry = self._llm_json_ctx(
                f"The requested social batch is missing: {', '.join(missing)}.\n"
                f"Topic: {topic}\n"
                "Write exactly ONE complete post for EACH missing platform. Do not "
                "return any platform already present. Twitter means X. No markdown "
                "emphasis, no invented URL, no decorative launch emoji.\n"
                + self.social_channel_brief(missing) + "\n"
                'Return JSON: {"posts": [{"platform": str, "copy": str, '
                '"hashtags": str, "cta": str, "format": str}]}',
                recall_query=f"social posts {topic}",
                max_tokens=1800, critique_copy=False,
            )
        except Exception as e:
            log.warning(f"missing social platform retry failed: {e}")
            return out
        retry_posts = retry.get("posts") if isinstance(retry, dict) else None
        for post in retry_posts if isinstance(retry_posts, list) else []:
            if not isinstance(post, dict):
                continue
            platform = self.canonical_social_platform(post.get("platform"))
            if platform in missing and isinstance(post.get("copy"), str) and post["copy"].strip():
                fixed = dict(post)
                fixed["platform"] = "Twitter" if platform == "twitter" else platform.title()
                out.append(fixed)
                missing.remove(platform)
        return out

    @staticmethod
    def social_channel_brief(platforms=None) -> str:
        from app.services.content.social_channel_strategy import channel_brief
        return channel_brief(platforms)

    def differentiate_social_posts(self, posts: list, *, topic: str = "") -> list:
        import json
        from app.services.content.social_channel_strategy import duplicate_channel_posts
        indices = duplicate_channel_posts(posts)
        if not indices:
            return posts
        targets = [{"index": i, "platform": posts[i].get("platform"),
                    "copy": posts[i].get("copy")} for i in indices]
        try:
            rewritten = self._llm_json_ctx(
                "These captions repeat another channel's copy. Rewrite only these indices "
                "with a different relevant angle, opening and structure; keep verified "
                "product facts. Changing hashtags alone is insufficient.\n"
                + self.social_channel_brief([p["platform"] for p in targets])
                + '\nReturn JSON: {"posts": [{"index": int, "copy": str, "hashtags": str, "cta": str}]}'
                + self._posts_block(json.dumps(targets, ensure_ascii=False)),
                recall_query=f"social posts {topic}", max_tokens=2200, critique_copy=False)
        except Exception as exc:
            log.warning(f"channel rewrite unavailable: {exc}")
            return posts
        out = [dict(p) for p in posts]
        seen = set()
        rewrites = rewritten.get("posts") if isinstance(rewritten, dict) else None
        for row in rewrites if isinstance(rewrites, list) else []:
            if not isinstance(row, dict):
                continue
            index = row.get("index")
            if (type(index) is not int or index not in indices or index in seen
                    or not isinstance(row.get("copy"), str) or not row["copy"].strip()):
                continue
            seen.add(index)
            out[index].update({key: row[key] for key in ("copy", "hashtags", "cta")
                               if isinstance(row.get(key), str)})
        return out

    def ground_social_urls(self, posts: list, source_text: str = "") -> list:
        """Keep only exact, known destinations in generated social copy.

        Same-host invented paths are replaced with the stored company homepage
        (`agentra.live/registry` → `agentra.live`). Foreign/generated URLs are
        removed unless the founder explicitly supplied that exact URL.
        """
        from urllib.parse import urlsplit

        def clean_url(value: str) -> str:
            return value.rstrip(".,;:!?\"'")

        def parts(value: str) -> tuple[str, str]:
            candidate = value if "://" in value else "https://" + value.lstrip("/")
            parsed = urlsplit(candidate)
            return (parsed.netloc.lower().removeprefix("www."),
                    (parsed.path or "/").rstrip("/") or "/")

        # Compared by host and path: the founder's "https://old.example" and the post's bare
        # "old.example" are one address, and matching the raw text cut it mid-sentence.
        explicit = {
            parts(clean_url(m.group(0)))
            for m in self._SOCIAL_URL_RE.finditer(source_text or "")
        }
        own = clean_url(self._company_website() or "")
        own_host, own_path = parts(own) if own else ("", "/")
        replacement = own.rstrip("/") if own else ""

        grounded: list[dict] = []
        emoji_requested = "emoji" in (source_text or "").lower()
        for post in posts or []:
            if not isinstance(post, dict):
                continue
            fixed = dict(post)
            for key in ("copy", "cta"):
                text = str(fixed.get(key) or "")

                def replace(match) -> str:
                    matched = match.group(0)
                    raw = clean_url(matched)
                    suffix = matched[len(raw):]
                    host, path = parts(raw)
                    if (host, path) in explicit:
                        return raw + suffix
                    # The company's own app or sign-up host is the company's, not a stranger's.
                    if own_host and (host == own_host or host.endswith("." + own_host)):
                        if host == own_host and path == own_path:
                            return raw + suffix
                        return replacement + suffix
                    return "\x00" + suffix

                text = self._SOCIAL_URL_RE.sub(replace, text)
                # A link taken out leaves the word that pointed at it: "Start now at." read as cut.
                text = re.sub(r"(?:\s+(?:at|on|via|visit|here|from|to)\b)?[ \t]*\x00", "", text, flags=re.I)
                fixed[key] = re.sub(r"[ \t]{2,}", " ", text).strip()
            if not emoji_requested:
                for key in ("copy", "cta"):
                    if fixed.get(key):
                        fixed[key] = self._no_emoji(str(fixed[key]))
            grounded.append(fixed)
        return grounded

    #: Pictographic emoji: the emoticon, symbol, transport, supplemental and dingbat
    #: blocks, plus the joiner and variation selector that glue sequences together.
    #: Deliberately NOT a list of the ones seen so far - the next post pads with one that
    #: is not on the list. Currency, arrows, (c)(r)(tm) and typographic dashes are not in
    #: these ranges and are left where they are.
    _EMOJI = re.compile(
        "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u20E3]+")

    @classmethod
    def _no_emoji(cls, text: str) -> str:
        """Take the emoji out and close the gap they leave.

        Removing a character mid-sentence leaves either a double space or a space sitting
        in front of the full stop, and a post with " ." in it reads worse than the emoji
        did.
        """
        out = cls._EMOJI.sub("", text or "")
        out = re.sub(r"[ 	]{2,}", " ", out)
        out = re.sub(r"[ 	]+([.,;:!?)\]])", r"\1", out)
        out = re.sub(r"([(\[])[ 	]+", r"\1", out)
        return re.sub(r"[ 	]+$", "", out, flags=re.MULTILINE).strip()

    #: A run of words repeated immediately after itself. Three words minimum: "had had"
    #: and "that that" are English, "confidence in provenance and confidence in
    #: provenance and" is a fault.
    _STUTTER = re.compile(r"\b(\w+(?:\s+\w+){2,}?)(\s+)\1\b", re.IGNORECASE)

    @classmethod
    def _no_stutter(cls, text: str) -> str:
        """Drop a phrase repeated immediately after itself.

        A writer asked to make a post longer pads, and one way it pads is by saying the
        same clause twice in a row: a LinkedIn post came back with "giving buyers
        confidence in provenance and buyers confidence in provenance and enabling
        secondary trades". Deleting the second copy of an adjacent exact repeat is the
        rare edit that cannot change what a sentence means, so it is done here rather
        than asked for - and asking is what failed, since the prompt already said not to
        repeat itself.

        Deliberately narrow. Only immediate repeats, only three words or more, and
        nothing that spans a sentence end.
        """
        out = str(text or "")
        for _ in range(3):  # a triple repeat needs more than one pass
            cleaned = cls._STUTTER.sub(r"\1", out)
            if cleaned == out:
                break
            out = cleaned
        return out

    #: The kinds of claim someone can come back and hold a company to. Everything else
    #: is description, and description is what marketing copy is made of.
    #:
    #: `named` was added after a post listed seven agents by name - "Agent Alpha",
    #: "Agent Zeta" - none of which exists. The judge saw them and labelled them `other`,
    #: so the filter dropped them as description. A name is not a description: it asserts
    #: that a specific thing exists, and a reader can go and look for it.
    _HELD_TO = frozenset({"guarantee", "roadmap", "number", "named", "capability"})

    def claim_sources(self) -> str:
        """Everything we have actually said about ourselves, for a claim to be checked against."""
        parts: list[str] = []
        # What the founder wrote in THIS request is the company speaking too. Left out, a
        # transition post had its facts - where the old project lives now, that the account
        # stayed the same - taken out as claims nobody had made, by the founder who made them.
        # Their own words only (the job file's request), never a colleague's brief about them.
        # FIRST, because the judges read only the first 12,000 characters: put last, behind the
        # site's text, it was cut off before any judge saw it and the story went again.
        job = getattr(self, "_job", None)
        said_now = str(getattr(job, "request", "") or "").strip()
        if said_now:
            parts.append("WHAT THE FOUNDER SAID IN THIS REQUEST:\n" + said_now[:2000])
        # And what they said earlier in the same conversation, also in their own words: a reply
        # that gives the partner's name is read with the ask it answers, or the announcement it
        # completes is a claim nobody made.
        said_before = [str(r).strip() for r in (getattr(job, "earlier_requests", None) or [])
                       if str(r).strip()]
        if said_before:
            parts.append("WHAT THE FOUNDER SAID EARLIER IN THIS CONVERSATION:\n"
                         + "\n".join(f"- {r[:600]}" for r in said_before[-4:]))
        # What they answered when the team stopped and asked (waiting_work): their words, kept.
        # Measured: given a partner's name and date, the post said them, and this check - which
        # did not count the founder's answers - cut the partnership out as a claim, leaving the
        # general pitch. That was the "generic post" the founder kept getting.
        try:
            from app.repositories.memory_repository import MemoryRepository
            from app.services.company.waiting_work import FOUNDER_ANSWER
            answered = MemoryRepository().of_type(self.company_id, FOUNDER_ANSWER, limit=10)
            if answered:
                parts.append("WHAT THE FOUNDER ANSWERED WHEN THE TEAM ASKED:\n" + "\n".join(
                    f"- {str(r.get('content') or '')[:400]}" for r in answered))
        except Exception as e:
            log.debug(f"founder's answers unavailable to the judge: {e}")
        # The site's own words, second: the writer is given them, so the judge must hold them
        # too, or every line taken from the site is cut as a claim nobody made. Saved copy
        # only - a check that runs on every post does not wait on a browser.
        try:
            from app.services.content.site_story import story_block
            story = story_block(self, fetch=False)
            if story:
                parts.append(story)
        except Exception as e:
            log.debug(f"site story unavailable to the judge: {e}")
        try:
            from app.repositories.agent_repository import AgentRepository
            co = AgentRepository().get_company(self.company_id) or {}
            if co.get("description"):
                parts.append("WHAT THE FOUNDER TOLD US:\n" + str(co["description"])[:1200])
            if co.get("knowledge"):
                # Whole enough to hold the feature list: cut at 2000, a feature named further
                # down the site read as one the copy made up. Without the lines whose date has
                # passed: a promotion read off the site in September was still "on our site" -
                # a source for a post - in November.
                from app.services.content.ended import current_lines
                parts.append("READ OFF OUR OWN SITE:\n" + current_lines(str(co["knowledge"]))[:6000])
        except Exception as e:
            log.debug(f"claim sources unavailable: {e}")
        block = self._brand_profile_block()
        if block:
            parts.append("OUR AGREED STRATEGY:\n" + block[:1500])
        # The founder's own answers are something the company has said: a post retelling one is sourced.
        try:
            from app.services.content import founder_voice
            told = founder_voice.as_source(self.company_id)
            if told:
                parts.append(told)
        except Exception as e:
            log.debug(f"founder answers unavailable: {e}")
        # One hyphen and one space, as the copy has after plain_social. The strategy said
        # "GORE‑TEX" with a non-breaking hyphen, the post said "GORE-TEX", and the judge
        # flagged a brand name the sources hold as one they do not.
        return ("\n\n".join(parts).replace("‑", "-").replace("‐", "-")
                .replace(" ", " ").replace(" ", " "))

    #: Playbook angles per company: (what the documents were when read, when, the angles).
    _ANGLE_CACHE: dict = {}
    #: The playbook sections a post's way in is taken from, per document.
    _ANGLE_SECTIONS = {"marketing_strategy": ("ideal customer", "messaging"),
                       "competitor_analysis": ("stand apart", "how we win", "exposed"),
                       "product_information": ("target customers",)}

    @staticmethod
    def _sections_about(markdown: str, words: tuple, limit: int = 2500) -> str:
        """The "## " sections of a document whose heading names one of `words`."""
        out = []
        for part in re.split(r"(?m)^(?=## )", markdown or ""):
            head = part.split("\n", 1)[0].lower()
            if part.startswith("## ") and any(w in head for w in words):
                out.append(part.strip())
        return "\n\n".join(out)[:limit]

    def post_angles(self, topic: str = "", turn: int = 0) -> list[str]:
        """Ways into a post: the founder's own answers and what the playbook says the buyer feels,
        doubts and weighs, taken in turn so every other post opens on the founder. Posts written from
        the site alone all made the one point the site makes. `turn` moves where each list starts,
        so one set does not open where the last did."""
        founder: list[str] = []
        try:
            from app.services.content import founder_voice
            founder = founder_voice.as_angles(self.company_id)
        except Exception as e:
            log.debug(f"founder answers unavailable: {e}")
        playbook = self._playbook_angles(topic)
        founder = founder[turn % len(founder):] + founder[:turn % len(founder)] if founder else []
        playbook = playbook[turn % len(playbook):] + playbook[:turn % len(playbook)] if playbook else []
        out: list[str] = []
        for i in range(max(len(founder), len(playbook))):
            out += founder[i:i + 1] + playbook[i:i + 1]
        return out[:8]

    def _playbook_angles(self, topic: str = "") -> list[str]:
        import json as _json
        import time
        try:
            from app.repositories.marketing_foundation_repository import MarketingFoundationRepository
            docs = {d.get("document_key"): d for d in MarketingFoundationRepository().list(self.company_id) or []}
        except Exception as e:
            log.debug(f"playbook unavailable for angles: {e}")
            return []
        picked = {k: self._sections_about(str((docs.get(k) or {}).get("content") or ""), words)
                  for k, words in self._ANGLE_SECTIONS.items()}
        picked = {k: v for k, v in picked.items() if v}
        if not picked:
            return []
        stamp = "|".join(f"{k}:{(docs[k] or {}).get('version')}:{(docs[k] or {}).get('updated_at')}" for k in sorted(picked))
        topic = " ".join(str(topic or "").split())[:200]
        hit = self._ANGLE_CACHE.get((self.company_id, topic.lower()))
        if hit and hit[0] == stamp and time.time() - hit[1] < 6 * 3600:
            return hit[2]
        try:
            # Read for the topic: angles read for the company in general were taken over the topic, and two
            # of four posts asked about one feature never mentioned it.
            about = f" about this topic: {topic}. Every angle must be a way into that topic" if topic else ""
            out = self.llm_json(
                f"From these playbook sections, list six different angles a social post for this company{about} could "
                "take. Each is one line naming one: a pain the buyer feels, a doubt the buyer has with its "
                "answer, how this company differs from the kind of alternative the buyer weighs (never a "
                "rival's name), or a messaging pillar. Only what the sections say - no figure or name they do "
                'not give. Return JSON {"angles": [str]}',
                _json.dumps(picked, ensure_ascii=False)[:6500], max_tokens=1500)
            angles = [" ".join(a.split())[:220] for a in (out.get("angles") or []) if isinstance(a, str) and a.strip()][:6]
        except Exception as e:
            log.debug(f"playbook angles not read: {e}")
            angles = []
        self._ANGLE_CACHE[(self.company_id, topic.lower())] = (stamp, time.time(), angles)
        return angles

    def unsourced_claims(self, text: str) -> list[str]:
        """Claims this copy makes about US that our own sources do not support.

        Empty means nothing to answer for - which is the normal case and must stay cheap
        to reach. A judge that fails good copy is abandoned within a week, so the question
        is deliberately narrow: not "is this provable", but "did we say this".
        """
        body = (text or "").strip()
        sources = self.claim_sources()
        if len(body) < 40 or not sources:
            return []
        try:
            out = self.llm_json(
                "You are checking one piece of marketing copy before it is published, "
                "against everything the company has actually said about itself.\n\n"
                f"THE COPY:\n{body[:2000]}\n\n"
                f"{sources[:12000]}\n\n"
                # THE TEST IS WHO COULD BE HELD TO IT. Asked whether a line was
                # "supported by the sources", the judge flagged "the AI-agent market is
                # still stuck on code snippets" - a view about the industry, which no
                # source was ever going to support and which nobody can hold us to.
                # Ownership is the sharper question and the one that matters.
                # SAY WHAT TO RETURN BEFORE ASKING THE QUESTION. Rewriting this to
                # lead with the ownership test lost the word ONLY, and the judge
                # started listing every claim with a note saying it WAS supported -
                # a check that returns the good copy as findings is worse than none.
                "Return ONLY the claims the sources do NOT support. A claim you can find in the sources is not a finding and must not be listed.\n"
                "One question per sentence: could a reader come back to THIS COMPANY "
                "later and say 'you told me this'?\n"
                "That is true of what we build, what it costs, who uses it, what we "
                "promise and what we say is coming - and those must appear in the "
                "sources above.\n"
                "It is NOT true of a view about the industry, a question, an "
                "observation about how the world is changing, or a fresh way of "
                "saying something the sources already cover. A post is allowed an "
                "opinion, and rephrasing our own facts is not a new claim.\n"
                "Two kinds matter most, because a reader really can hold us to them: "
                "what we GUARANTEE, and what we say is COMING. If the sources are "
                "silent on either, saying it is a claim.\n"
                "Be reluctant. When in doubt, leave it out - a check that flags good copy "
                "gets switched off, and then it protects nothing.\n"
                # THE DISTINCTION GOES IN THE OUTPUT, AND THE FILTER GOES IN CODE.
                # Told in prose to leave industry views alone, the judge flagged "the
                # AI-agent market is still stuck on code snippets" twice - correctly
                # observing it was not in our sources, which was never the question.
                # Made to label each line first, it has to decide what KIND of statement
                # it is before deciding whether we can be held to it.
                '"about" says whose statement it is: "us" for our product, price, '
                'customers, promises or roadmap; "world" for anything about the '
                'industry, an opinion, or a question. Label it before you judge it - '
                f'only "us" lines can be claims we owe a source for.\n'
                # NARROWED BY THE OUTPUT SHAPE, not by another plea to be reluctant.
                # "Be careful" lost to "list what is unsupported" and six posts in ten
                # came back flagged - including lines that ARE in the sources. A check
                # that flags most of the work gets switched off, and then it protects
                # nothing. Labelling the KIND forces the distinction to be made before
                # the finding is written, and code keeps only the kinds that can be held
                # against us in public.
                '"kind" is what sort of claim it is:\n'
                '  "guarantee" - a promise about reliability, support, uptime, outcomes\n'
                '  "roadmap"   - what is coming, in beta, in development, planned\n'
                '  "number"    - a price, a count, a percentage, a customer figure\n'
                # A NAME IS NOT A DESCRIPTION. A post listed seven agents by name and not
                # one of them existed; each was labelled "other" and dropped as
                # description. Saying what a product does in fresh words is description.
                # Saying a thing called X exists is a claim a reader can check by going
                # and looking for X.
                '  "named"     - a specific NAME presented as real: a product, feature, '
                'agent, plan, tier, integration or customer. Use this whenever the copy '
                'names a thing and that exact name is not in the sources - even if the '
                'description beside it sounds plausible.\n'
                # WHAT IT DOES, NOT HOW IT IS PUT. A post said our tasks re-plan themselves
                # when the scope changes, another that a named feature tracks the runner's
                # stride; both were "other" and passed, and neither is anywhere in the sources.
                '  "capability" - something the copy says our product DOES - an automation, a '
                'sync, a sensor, a step it takes by itself - that no source says it does. A '
                'fresh wording of something the sources do say it does is "other".\n'
                '  "other"     - anything else\n'
                'Return JSON: {"claims": [{"quote": "the exact words", '
                '"about": "us|world", "kind": "guarantee|roadmap|number|named|other", '
                '"why": "one short sentence"}]}',
                max_tokens=500,
            )
        except Exception as e:
            log.debug(f"claim check unavailable: {e}")
            return []
        found: list[str] = []
        for c in (out.get("claims") or []) if isinstance(out, dict) else []:
            if not isinstance(c, dict):
                continue
            quote = str(c.get("quote") or "").strip()
            why = str(c.get("why") or "").strip()
            if not quote:
                continue
            # Only what we can be held to. The model labels it; this decides on the
            # label, so an industry observation cannot become a finding however
            # unsupported it is - no source was ever going to cover the state of a market.
            if str(c.get("about") or "us").strip().lower() != "us":
                continue
            # Only what a reader can hold us to in public. A description of our own
            # product phrased freshly is not a finding however loosely it maps to a
            # source sentence - it was flagging "Deploy Studio abstracts the blockchain",
            # which is on our own site almost word for word.
            if str(c.get("kind") or "other").strip().lower() not in self._HELD_TO:
                continue
            # A quote the copy does not contain is the model paraphrasing rather than
            # citing, and an instruction to cut words that are not there helps nobody.
            if quote.lower()[:40] not in body.lower():
                continue
            # The founder said it. Typed in a hurry ("bsome blockhcian proejct which is now
            # https://..."), the judge found it one run and missed it the next, and the
            # transition post lost where the old project went - in the founder's own words.
            if self._founder_said(quote):
                continue
            found.append(f'"{quote}" - {why}' if why else f'"{quote}"')
        return found[:4]

    def _founder_said(self, quote: str) -> bool:
        """Whether a flagged line is the founder's own words from this request, typos and all.

        Every address in it must be one they typed, and nearly every word of it must be
        theirs - spelt their way or ours. Judged in code, because a judge reading a message
        full of typos is the part that came and went.
        """
        import difflib

        said = str(getattr(getattr(self, "_job", None), "request", "") or "").lower()
        if not said:
            return False
        url = re.compile(r"(?:https?://)?(?:www\.)?((?:[a-z0-9-]+\.)+[a-z]{2,})(?:/\S*)?", re.I)
        theirs = {m.group(1).lower() for m in url.finditer(said)}
        q = quote.lower()
        if any(m.group(1).lower() not in theirs for m in url.finditer(q)):
            return False
        # A figure is never theirs by resemblance: "40%" is not in "4 of us".
        if any(n not in re.findall(r"\d+", url.sub(" ", said))
               for n in re.findall(r"\d+", url.sub(" ", q))):
            return False
        words = re.findall(r"[a-z]{4,}", url.sub(" ", q))
        if not words:
            return bool(theirs) and bool(url.search(q))
        pool = set(re.findall(r"[a-z]{3,}", url.sub(" ", said)))

        def known(w: str) -> bool:
            return w in pool or any(difflib.SequenceMatcher(None, w, p).ratio() >= 0.8
                                    for p in pool if abs(len(p) - len(w)) <= 2)
        # A retelling adds linking words ("formerly", "moved") the founder never typed: one in
        # three may be new, and one at least when the line carries an address they gave.
        unknown = sum(not known(w) for w in words)
        return unknown * 3 <= len(words) or (unknown <= 1 and bool(url.search(q)))

    def strip_unsourced(self, posts: list) -> list[dict]:
        """Check every post; return what could not be sourced, per post.

        Reported rather than deleted. Cutting a sentence out of someone's copy without
        telling them is how a post goes out saying less than its author meant; the
        founder gets the quote and decides.
        """
        flagged: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            # Read as it will be published: a non-breaking hyphen made "GORE‑TEX" a name the
            # sources do not hold, though they say "GORE-TEX" in so many words.
            claims = self.unsourced_claims(self.plain_social(p.get("copy") or p.get("post_copy") or ""))
            if claims:
                p["unsourced"] = claims
                flagged.append({"platform": p.get("platform"), "claims": claims})
        return flagged

    def ensure_sourced(self, posts: list, topic: str = "") -> list[dict]:
        """Check every post and have the writer take out what its sources do not support.

        The check used to stop at reporting: a post saying "guaranteed" about something the company
        never promised reached the founder with a note underneath and a Publish button beside it.
        The claim is now rewritten out once, and the post is checked again; what is still flagged
        after that is reported exactly as before, so nothing is hidden and nothing unsupported goes
        forward silently.
        """
        import json as _json

        flagged = self.strip_unsourced(posts)
        if not flagged:
            return []
        bad = [p for p in posts if isinstance(p, dict) and p.get("unsourced")]
        if not bad:
            return flagged
        plats = [str(p.get("platform") or "") for p in bad]
        sources = ""
        try:
            # Whole: cut at 3000, the founder's answers at the end were missing from what the rewrite read.
            sources = str(self.claim_sources() or "")[:12000]
        except Exception:
            pass
        log.info("rewriting %s post(s) to remove claims the sources do not support: %s", len(bad),
                 [(p.get("platform"), p.get("unsourced")) for p in bad])
        try:
            retry = self._llm_json_ctx(
                "These posts make claims about the company that its own sources do not support. "
                "Rewrite ONLY these posts. Remove each listed claim, or say only what the sources "
                "say instead - never a stronger version of it. Keep the same point, voice, length band, "
                "hashtags and every sentence that was not flagged. Copy product and brand names exactly "
                "as the sources write them.\n"
                f"THE POSTS AND WHAT TO REMOVE: "
                f"{_json.dumps([{'platform': p.get('platform'), 'copy': p.get('copy'), 'remove': p.get('unsourced')} for p in bad])[:3000]}\n"
                f"{sources}\n"
                'Return JSON: {"posts": [{"platform": str, "copy": str, "hashtags": str}]}',
                recall_query=f"social posts {topic}",
                # The judge found the claim; taking it out is writing, and the model that could not
                # see the claim was the one that kept it in when asked to remove it.
                max_tokens=2800, writing=True, critique_copy=False,
            )
        except Exception as e:
            log.debug(f"sourced rewrite unavailable: {e}")
            return flagged
        rewritten = (retry or {}).get("posts") if isinstance(retry, dict) else None
        if not rewritten:
            return flagged
        before = {id(p): p for p in posts}
        merged = self.merge_rewrite(posts, rewritten, plats,
                                    [i for i, p in enumerate(posts) if isinstance(p, dict) and p.get("unsourced")])
        posts[:] = merged
        for p in posts:
            if isinstance(p, dict) and id(p) not in before:
                p.pop("unsourced", None)
        return self.strip_unsourced(posts)

    def posts_wrong_publish_language(self, posts: list) -> list[dict]:
        """Captions that are not in the language we actually publish in."""
        from app.agents.language_pref import (
            has_devanagari, is_hinglish_latin, publish_register,
        )
        want = publish_register(getattr(self, "_task", "") or "")
        bad: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            copy = str(p.get("copy") or p.get("caption") or "")
            # The SCRIPT is what is wrong, not a mention of the word Hindi: a caption written in
            # Devanagari letters for an English publish used to pass this check.
            if want == "en" and (is_hinglish_latin(copy) or has_devanagari(copy)):
                bad.append(p)
        return bad

    def ensure_publish_language(self, posts: list, topic: str = "") -> list:
        """Rewrite captions that leaked Hinglish into an English publish.

        Prompting was not enough: last turn's Hinglish draft sat in context and came
        back as the new caption even with PUBLISH LANGUAGE: English in the brief.
        """
        import json as _json
        from app.agents.language_pref import publish_language_instruction

        bad = self.posts_wrong_publish_language(posts)
        if not bad:
            return posts
        plats = [str(p.get("platform") or "") for p in bad]
        log.info("rewriting %s post(s) into English publish language", len(bad))
        retry = self._llm_json_ctx(
            publish_language_instruction(getattr(self, "_task", "") or "", topic)
            + "\nThese captions leaked Hinglish/Hindi. Rewrite ONLY those into natural "
              "English. Same facts, same point, same length band. No Roman Hindi, no "
              "Devanagari. Keep hashtags.\n"
            f"The posts: {_json.dumps(bad)[:2500]}\n"
            'Return JSON: {"posts": [{"platform": str, "copy": str, "hashtags": str}]}',
            recall_query=f"social posts {topic}",
            max_tokens=2800, critique_copy=False,
        )
        if retry.get("posts"):
            wrong = {id(p) for p in bad}
            posts = self.merge_rewrite(posts, retry["posts"], plats,
                                       [i for i, p in enumerate(posts) if id(p) in wrong])
        still = self.posts_wrong_publish_language(posts)
        if still:
            log.warning("publish-language rewrite left %s post(s) in Hinglish", len(still))
        return posts

    #: The draft's own word on whether it could say what was asked - a named field code
    #: branches on, not a marker inside the copy. Written into the copy as "Needs your
    #: input: ...", the gap was rewritten by the editing passes into "Agentra and we need
    #: your input:" and shipped as a sentence.
    NEEDS_FIELD = "needs_from_founder"
    # Measured: given the partner's name and the date, the writer still listed what the partner
    # does, the year and a call to action, and wrote nothing - asked for "what the post needs",
    # it listed what would make it fuller. So the field names the narrower thing.
    NEEDS_SPEC = (', "needs_from_founder": [str] (only a fact the founder\'s point cannot be said '
                  'without, that nobody gave; [] when the post can be written from what you have)')

    def founder_gap(self, data) -> list[str]:
        """The facts the draft said it could not write the founder's point without."""
        if not isinstance(data, dict):
            return []
        return [str(n).strip()[:200] for n in (data.get(self.NEEDS_FIELD) or [])
                if str(n).strip()][:5]

    def founder_gap_error(self, tool: str, gaps: list[str]):
        """Stop the post here - before anything is stored, edited or illustrated."""
        return self._err(
            tool,
            "The post cannot say what the founder asked without: " + "; ".join(gaps)
            + ". Nothing was written and no picture was asked for. Ask for it now with "
            "clarify (about='a_fact_only_the_founder_has'). If you cannot ask, say exactly "
            "that in your reply, each one on its own line as 'Needs your input: <what it is>'.")

    def social_shape_brief(self, *, recent: list[str] | None = None,
                           announcement: bool = False,
                           target_len: int | None = None, topic: str = "") -> str:
        """What a company's feed should read like. Shared, because both writers write one.

        Three things, and none of them is a template - a shape, not a script:

        The order of interest. A feed of nothing but our own announcements is a feed
        nobody follows, however well each post is written. Lead with what is true in the
        reader's world; arrive at us.

        What we have already said. Sameness is a property of the SET, and one generation
        cannot see the set - eight posts opened with the identical sentence because each
        call was blind to the last.

        What the neighbours are doing, when anyone has looked. Not to copy: to stay off
        ground they already own.
        """
        # The numbers this account actually has, and the same ones under_target will
        # measure against - see post_targets. Read from there rather than restated,
        # because when the brief and the check each carried their own figure, the brief
        # asked for 900 and nothing enforced anything above 450.
        caps = self.account_post_limits()
        bands = self.post_targets(target_len)
        lengths = ""
        for plat, label, shape in (
                ("twitter", "Twitter", " including hashtags"),
                ("linkedin", "LinkedIn", ", three or four short paragraphs - it is a "
                                         "place people actually read. Only the first "
                                         "line or two show before '...see more', so the "
                                         "FIRST LINE is one sentence under 150 "
                                         "characters that states the sharpest point - "
                                         "not a greeting, not a question, not a setup. "
                                         "A blank line between paragraphs. End on a "
                                         "real question or a clear next step, not a "
                                         "slogan"),
                ("instagram", "Instagram", "")):
            lo, hi = bands[plat]
            lengths += (f"  {label}: aim {lo}-{hi} characters{shape}. Never over "
                        f"{caps.get(plat, hi)}.\n")
        # A LENGTH THE FOUNDER NAMED IS NOT A SUGGESTION. It outranks our own band:
        # they can see where the post is going and we cannot.
        asked_line = (
            f"The founder asked for posts of about {target_len} characters. That is the "
            f"length to write, on every platform whose limit can hold it.\n"
            if target_len else "")
        # AN ANNOUNCEMENT GETS A DIFFERENT BRIEF. Kept as an exception inside the
        # content-first rule, it lost three times running: a reader who has never heard
        # of us does not need the state of the market, and the writer gave it to them
        # anyway because the rule above the exception was louder.
        if announcement:
            lead = (
                "SAY WHAT HAPPENED, FIRST. This post IS our news - a launch, or the "
                "first thing on an account nobody follows yet. Open with what we are and "
                "what just went live, plainly, in the first sentence. Do not warm up to "
                "your own news with an observation about the industry.\n"
                "One thing per post. A launch post that lists every feature is a "
                "brochure, and nobody reads the second half.\n"
            )
        else:
            lead = (
                "MOST POSTS SHOULD NOT BE ABOUT US. Lead with something true and useful "
                "in the world our buyers work in - what is changing in their field, what "
                "a new release means for them, what people get wrong - and let us arrive "
                "at the end, as what you would do about it. Ours is the last thought, "
                "not the first.\n"
            )

        parts: list[str] = [
            # THE FOUNDER'S POINT IS THE POST. Told to assert only what the company has said,
            # and asked to announce a partner it had not been told the name of, the writer
            # dropped the partnership and wrote the general pitch - the one thing it did
            # know. What the founder asked a post to say is the company saying it; a fact
            # that point needs and nobody gave is marked, and the work waits on that answer.
            "THE FOUNDER'S POINT IS THE POST. What the founder asked this post to say is "
            "theirs to say, and so ours. Where saying it needs a fact nobody has given you - "
            "a name, a date, a number, a decision - do not write around the gap: list that "
            f"fact in {self.NEEDS_FIELD} and write no post. Only a fact the point cannot be "
            "said without counts: a detail that would only make the post fuller is not "
            "missing - write the post from what you have. Never drop the point, and never "
            "put the general company pitch in its place.\n"
            + lead
            + self.social_channel_brief() + "\n"
            # A CAP IS NOT A TARGET. "Twitter 280" told the writer where to stop and
            # nothing about where to aim: tweets came out at 114 characters of an
            # available 280, LinkedIn posts at 250 of an available 3000.
            + "WRITE TO THESE LENGTHS. Targets, not ceilings - a limit says where to "
              "stop, a target says where to aim.\n"
            + lengths
            + asked_line
            + "Short is only better when there is nothing more worth saying. A post far "
              "under its target is usually missing the example, the consequence, or the "
              "reason a reader should care.\n"
            + "Anything you assert about the WORLD - a release, a number, what someone "
              "shipped - has to come from research in context, never from memory."
        ]
        from datetime import datetime as _dt
        parts.append(
            f"TODAY IS {_dt.now():%d %B %Y}. A post goes out TODAY, so a fact that was true on the day "
            "it was recorded may not be now. An offer, sale, discount, launch or deadline whose date is "
            "before today has ended: do not present it as available, and do not put it in the post. "
            "Say nothing of it rather than guess whether it still runs.\n"
            "Copy a product, brand or trademark name exactly as it is written in the facts you were "
            "given - do not shorten, respell or 'fix' it.\n"
            "Join two facts into one claim only when the facts themselves join them: two things "
            "that were listed separately are two claims, and a promise that was never made does not "
            "appear because two true lines sit next to each other.")
        parts.append(
            "MORE THAN ONE POST FOR THE SAME PLATFORM: each is a different post, not the "
            "same one reworded. Different first sentence, different point, different "
            "ending. A tagline or sign-off appears in one of them at most.\n"
            # Two posts on one feature both walked through brief, subtasks, dates, owners, chat
            # and portal; read side by side they were one post, and a list of features is what
            # made each read as functional rather than as worth a buyer's attention.
            "Give each post its own ANGLE, one of: the outcome for the reader's business (time "
            "back, fewer hand-offs, clear ownership); what the problem costs them today; one "
            "concrete scene of the product at work; a proof point the facts give; an objection "
            "answered. When a post is about our product, say the outcome first and the feature "
            "as the reason it happens. Name at most two features in a post, and never walk two "
            "posts through the same steps.")
        # Turned by what went out last, so the next set does not open where the last did. A count of
        # recent posts stops moving once the feed is longer than the window it is read from.
        turn = len(recent or []) + sum(map(ord, str((recent or [""])[0])[:40]))
        try:
            angles = self.post_angles(topic, turn)
        except Exception as e:
            log.debug(f"angles unavailable: {e}")
            angles = []
        if angles:
            # Given as the subject, an angle replaced the topic: two of four posts asked about one
            # feature never mentioned it. Given as a list to pick from "in order, skipping any that does
            # not fit", the founder's sharpest line was skipped in every post: each post is now handed one.
            parts.append(
                "ANGLES - the topic stays what every post is about; an angle is only the way into it, in "
                "place of the general angles above. The first post you return takes angle 1, the second "
                "angle 2, and so on. A founder's angle is taken unless it has nothing to do with the topic, "
                "and the post opens on it: retell or quote the founder's words, never add to them. A "
                "playbook angle that does not fit the topic gives way to the next unused one. Put the number "
                "of the angle each post takes in its \"angle\" field.\n"
                + "\n".join(f"{n}. {a}" for n, a in enumerate(angles, 1)))
        if recent:
            parts.append(
                "These are how our recent posts OPENED. Start differently - a different "
                "angle, a different first noun, a different shape of sentence. Repeating "
                "an opening is how separate posts read as one post sent again:\n"
                + "\n".join(f"- {o}" for o in recent))
        rivals = self.rival_read()
        if rivals:
            parts.append(
                "WHAT OUR RIVALS PUBLISH, and the opening we decided is ours:\n"
                + rivals
                + "\nDo not copy them. Use it to stay off ground they own and to take "
                  "the angle they are leaving alone.")
        return "\n\n".join(parts)

    def rival_read(self) -> str:
        """The competitor teardown, if one has been done. Empty is a normal answer."""
        try:
            from app.agents.marketing.social_media_manager import SocialMediaManager
            rows = self._memory.search_by_type(
                self.company_id, "what rivals publish and our opening",
                SocialMediaManager.RIVAL_POSTS_MEMORY_TYPE, limit=1)
            return (rows[0].get("content") or "").strip()[:1200] if rows else ""
        except Exception as e:
            log.debug(f"rival read unavailable: {e}")
            return ""

    def recent_post_openings(self, limit: int = 8) -> list[str]:
        """How our last posts began, from the calendar every writer's posts land on."""
        try:
            from app.db.client import supabase
            rows = (supabase.table("marketing_calendar_items")
                    .select("body,created_at")
                    .eq("company_id", self.company_id)
                    .order("created_at", desc=True)
                    .limit(limit * 3).execute()).data or []
        except Exception as e:
            log.debug(f"recent openings unavailable: {e}")
            return []
        seen: set = set()
        out: list[str] = []
        for r in rows:
            body = str(r.get("body") or "").strip()
            if not body:
                continue
            first = body.splitlines()[0].strip()
            # Compared on the opening clause: two posts beginning "Agentra - the
            # marketplace that turns..." and "...where..." are the same habit, and a
            # whole-line match would call them different.
            key = first[:60].lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(first[:120])
            if len(out) >= limit:
                break
        return out

    #: What a post on each platform should aim for, as (floor, ceiling) of the target
    #: band. Under the floor is not a failure - it is a post that left most of its room
    #: unused, which on LinkedIn is the difference between a thought and a slogan.
    # LinkedIn aims 700-1300, not 1000-1800. Below the old floor every post was sent to
    # grow_post, whose brief adds "the mechanism" - so in a set of three, all three grew
    # the same paragraph about how Alex routes work, and padding is also where outcomes
    # nobody measured got written in. A strong LinkedIn post is a hook that lands before
    # "see more" and one idea carried through; it rarely needs 1000 characters to do it.
    POST_TARGETS = {"twitter": (200, 260), "x": (200, 260),
                    "linkedin": (700, 1300), "instagram": (400, 900),
                    "facebook": (400, 900), "tiktok": (300, 700)}

    def post_targets(self, asked: int | None = None) -> dict:
        """Where a post should AIM on each platform, for THIS account.

        One source for every place a length is stated - the brief the writer reads and
        the check that measures what came back. They were separate constants and they
        drifted: the brief asked for 900-1500 while nothing complained above 450, so a
        633-character LinkedIn post cleared a 900 target in silence.

        A TARGET IS NOT A CAP, and only the target is open to being asked for. A founder
        who wants a longer post gets one. Nobody moves the ceiling here - founder or
        model - because a post over the platform's limit cannot be published at all.
        """
        caps = self.account_post_limits()
        bands: dict = {}
        for plat, (lo, hi) in self.POST_TARGETS.items():
            cap = caps.get(plat) or hi
            if asked and 0 < asked <= cap:
                # The founder's own number, as a band around it. A single figure is a
                # target nobody hits exactly, and a rewrite loop over one character is
                # noise.
                #
                # Only where the platform can hold it. Clamped instead, "write 1400"
                # became "Twitter: aim 280-280" - a band collapsed onto the ceiling,
                # which is both self-contradictory and a guaranteed over-limit rewrite.
                # A platform too small for their number keeps its own.
                lo, hi = int(asked * 0.9), int(asked * 1.15)
            elif plat in ("twitter", "x") and cap > self.POST_LIMITS.get("twitter", 280):
                # The one platform whose ceiling depends on what the account pays for.
                # Not a fraction of the cap: three-quarters of a Premium 25,000 asked
                # for an 18,000-character tweet. The extra room buys an argument
                # instead of a claim, not an essay.
                lo, hi = 700, min(1500, cap)
            bands[plat] = (min(lo, cap), min(hi, cap))
        return bands

    def grow_thin(self, posts: list, bands: dict, topic: str = "") -> list:
        """Bring every post that came back short up to the length it was asked for.

        One call per short post - see grow_post. Posts already inside their band are not
        sent anywhere, so a batch where only LinkedIn is short costs exactly one extra
        call.
        """
        out = list(posts or [])
        for i, p in enumerate(out):
            if not isinstance(p, dict):
                continue
            band = bands.get(str(p.get("platform") or "").strip().lower())
            if not band:
                continue
            if len(str(p.get("copy") or p.get("post_copy") or "")) < band[0]:
                out[i] = self.grow_post(p, band[0], topic=topic, most=band[1])
        return out

    def grow_post(self, post: dict, minimum: int, topic: str = "",
                  most: int | None = None) -> dict:
        """Rewrite ONE post at the length it should have had.

        Given the whole batch and told which member was short, the writer left the short
        one at 596 characters and lengthened its neighbour to 767 - on a platform whose
        limit is 280. One post per prompt removes the choice.

        Returns the original unchanged if the rewrite comes back no longer than what it
        was given, which is the honest reading of a failed attempt.
        """
        copy = str(post.get("copy") or post.get("post_copy") or "")
        plat = post.get("platform") or "social"
        try:
            out = self._llm_json_ctx(
                f"This {plat} post is {len(copy)} characters long. It must be at least "
                f"{minimum}" + (f" and at most {most}" if most else "")
                + ", and as written it leaves most of the platform's room unused.\n"
                "Rewrite it in full at that length. Keep the point, the voice and the "
                "opening sentence. What is missing is usually the mechanism - how the "
                "thing actually works - the consequence for the reader, or the reason "
                f"they should care.\n"
                "THE EXTRA LENGTH COMES FROM THE CONTEXT, NEVER FROM INVENTION. Asked "
                "once for an example, a writer supplied a customer, a timeframe and a "
                "revenue figure, none of which had happened. If the context holds no "
                "example, explain the mechanism or the consequence instead - both are "
                "true and both take words. Do not pad with adjectives and do not repeat "
                f"a sentence you have already written.\n"
                f"The post:\n{copy}\n"
                'Return JSON: {"copy": str, "hashtags": str}',
                recall_query=f"social post {topic}",
                max_tokens=1800, writing=True, critique_copy=False,
            ) or {}
        except Exception as e:
            log.warning(f"could not lengthen the {plat} post: {e}")
            return post
        grown = self.plain_social(out.get("copy"))
        # PAST THE TOP OF THE BAND IS NOT GROWN, IT IS OVER. Told only "at least 200", a
        # 152-character tweet came back at 592, and the limit rewrite and the trim that
        # followed cut a sentence and added an invented feature on the way. A short post
        # that is true beats a long one that has to be cut back to fit.
        if most and len(grown) > most * 1.1:
            log.info(f"{plat} post grew past its band ({len(grown)} > {most}) - keeping the original")
            return post
        if len(grown) <= len(copy):
            log.info(f"{plat} post came back no longer ({len(grown)} vs {len(copy)}) - "
                     f"keeping the original")
            return post
        merged = dict(post)
        merged["copy"] = grown
        tags = self.plain_social(out.get("hashtags"))
        if tags:
            merged["hashtags"] = tags
        return merged

    @staticmethod
    def merge_rewrite(original: list, rewritten: list, platforms, targets=None) -> list:
        """Keep the rewrite only for the platforms it was asked about.

        A rewrite prompt names the posts that need changing and says to leave the rest
        alone. That held until it did not: told one LinkedIn post was short, the writer
        returned a 1000-character tweet as well, and the 280-character limit was found
        out at publish time. The prompt still asks - this makes the asking true.

        Matched per platform and in order, so two LinkedIn posts in one batch keep their
        own rewrites rather than both taking the first.
        """
        wanted = {str(p).strip().lower() for p in (platforms or [])}
        queues: dict = {}
        for p in rewritten or []:
            if not isinstance(p, dict):
                continue
            plat = str(p.get("platform") or "").strip().lower()
            if plat in wanted:
                queues.setdefault(plat, []).append(p)
        # `targets` are the posts that were sent to be rewritten. Without it, a rewrite of the
        # second of two tweets was put on the first, and the set came back with the same tweet twice.
        eligible = set(targets) if targets is not None else None
        out: list = []
        for i, p in enumerate(original or []):
            plat = (str(p.get("platform") or "").strip().lower()
                    if isinstance(p, dict) else "")
            queue = queues.get(plat) if eligible is None or i in eligible else None
            # Laid over the original, not put in its place: a rewrite asked for the copy
            # returned only the copy, and the post lost its number, format and hashtags.
            out.append({**p, **{k: v for k, v in queue.pop(0).items() if v not in (None, "")}}
                       if queue else p)
        return out

    @staticmethod
    def _posts_block(posts_json: str) -> str:
        """The posts a set-level call works on, inside the instruction. Passed as evidence they went
        after the company's whole context and were cut off with it: the judge and the editor were sent
        no posts at all and returned none."""
        return "\n\nTHE POSTS - the copy to work on; the facts about the company follow as EVIDENCE:\n" + posts_json

    @staticmethod
    def fill_post_fields(posts: list) -> list:
        """Every post numbered within its platform and carrying a format, whichever step wrote it."""
        seen: dict = {}
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            plat = str(p.get("platform") or "").strip().lower()
            if plat == "linkedin" and p.get("copy"):
                p["copy"] = paragraphed(str(p["copy"]))
            seen[plat] = seen.get(plat, 0) + 1
            if not p.get("post_number"):
                p["post_number"] = seen[plat]
            if not p.get("format_hint") and p.get("format"):
                p["format_hint"] = p["format"]
        return posts

    def edit_social_set(self, posts: list, topic: str = "") -> list:
        """One editor's read of the whole set before the founder sees it.

        Each post was written, grown and humanised on its own, and the faults a reader sees
        are in the set: two LinkedIn posts walked through the same five steps, one named four
        features in a row, one joined two clauses with a comma. Rules in the brief did not
        stop it; a read of the finished set does. Nothing the editor adds may be a new fact:
        an edit carrying a figure, name or proof the post and the sources lack is dropped.
        """
        import json as _json
        from app.services.content import prose_model
        from app.services.content.claim_checks import (invented_in_rewrite, unsourced_claims as specifics,
                                                        unsourced_time_amounts as times)
        live = [(i, p) for i, p in enumerate(posts or [])
                if isinstance(p, dict) and str(p.get("copy") or "").strip()]
        # From the copy model only. Rewritten by the routing that runs the checks, a set came back
        # shorter and flatter than it went in: the weaker reader smoothing the stronger writer.
        if not live or not prose_model.COPY_PROVIDERS:
            return posts
        about = " ".join(str(topic or "").split())[:200]
        try:
            data = self._llm_json_ctx(
                "You are the editor reading this set of social posts before the founder sees it. "
                + (f"Every post is about: {about}.\n" if about else "")
                + "Fix only what breaks one of these, and return every post:\n"
                "- Every sentence is complete and grammatical: no comma joining two sentences, "
                "nothing ending on a word like 'and'.\n"
                "- At most two product features named in a post: keep the two that carry its "
                "point and cut the rest.\n"
                "- Every post is about the topic above; one that drifted to something else is brought "
                "back to it.\n"
                "- The first line is one only this company could post. A slogan or an instruction any "
                "company in the field could post unchanged is replaced by the post's own most specific "
                "line: the founder's view, one concrete moment of the product, or what the problem "
                "costs the reader today.\n"
                "- Two posts on the same platform do not make the same point or walk through the "
                "same steps: give the weaker one another angle - the outcome for the reader's "
                "business, what the problem costs them today, one concrete scene, a proof point "
                "from the facts, or an objection answered.\n"
                "- The outcome for the reader comes before the feature that produces it.\n"
                # "One or two tight sentences" took a 210-character tweet down to 108.
                "- LinkedIn reads as short paragraphs with a blank line between them; X as two or "
                "three sentences that use most of its length.\n"
                "Add no fact, number, name, price, offer or link that is not already in the post "
                "or the facts given. Keep each post's platform and length band.\n"
                'Return JSON: {"posts": [{"index": int, "copy": str}]}'
                + self._posts_block(_json.dumps([{"index": i, "platform": p.get("platform"), "copy": p.get("copy")}
                                      for i, p in live], ensure_ascii=False)),
                recall_query=f"social posts {topic}", max_tokens=3200, critique_copy=False, writing=True)
        except Exception as exc:
            log.warning(f"set edit unavailable: {exc}")
            data = {}
        try:
            sources = str(self.claim_sources() or "")
        except Exception:
            sources = ""
        out = [dict(p) if isinstance(p, dict) else p for p in posts]
        indices = {i for i, _ in live}
        for row in (data.get("posts") if isinstance(data, dict) else None) or []:
            if not isinstance(row, dict) or type(row.get("index")) is not int or row["index"] not in indices:
                continue
            before = str(out[row["index"]].get("copy") or "")
            after = self.plain_social(row.get("copy")) if isinstance(row.get("copy"), str) else ""
            if not after.strip() or after == before:
                continue
            added = sorted(set(specifics(after, sources)) - set(specifics(before, sources))
                           | set(times(after, sources)) - set(times(before, sources)))
            made_up = invented_in_rewrite(before, after, sources)
            if added or made_up:
                log.info(f"set edit dropped for post {row['index']}: it added {(added + made_up)[:3]}")
                continue
            out[row["index"]]["copy"] = after
            indices.discard(row["index"])
        return self._sharpen_set(self._fix_set_faults(out, topic, sources), topic, sources)

    #: Out of ten: a post under this goes back once more, with the one change that would raise it most.
    _PREMIUM_SCORE = 8.5
    #: The judge's six questions - the ones a head of content asks of a post before it goes out.
    # ON THE ASK comes first. Measured: asked for one post announcing that an X account had moved
    # from a blockchain project to this company, the first draft said so; the judge, scoring only
    # craft, had it rewritten into the general product pitch, and the founder's point was gone.
    _RUBRIC = ("on_ask (does it say what the founder asked THIS post to say, per the job's own request? "
               "a post that drops or replaces that point with the general company pitch scores 0 here, "
               "however well it reads), hook (would this reader stop scrolling for the first line), "
               "clarity (one point, said plainly), differentiation (could a rival publish it unchanged? "
               "then low), credibility (only what the facts support, nothing hyped), cta (one clear next "
               "step)")

    def _founder_ask_block(self) -> str:
        """The request on_ask is scored against, when no job file already carries it.

        llm_json puts the job's request in front of every tool call - but only when a job
        exists. Reached without one, the judge would score "does it say what the founder
        asked" having never been told what that was."""
        if getattr(self, "_job", None) is not None:
            return ""
        task = str(getattr(self, "_task", "") or "").strip()
        return f"WHAT THE FOUNDER ASKED FOR: {task[:1200]}\n" if task else ""

    @staticmethod
    def _opening(copy: str) -> str:
        """A post's first sentence, or its first line when that line has no full stop."""
        first = (copy or "").strip().split("\n", 1)[0]
        m = re.match(r"(.+?[.!?…])(?=\s|$)", first)
        return (m.group(1) if m else first).strip()

    def _sharpen_set(self, posts: list, topic: str, sources: str) -> list:
        """Three openings for each post, a judge that scores the set and picks the best one, and one
        more pass for a post still under the bar.

        A person writes five first lines and keeps one; the writer wrote one and every later step
        smoothed it. The judge is the copy model, not the routing that runs the checks: a weaker
        reader cannot tell which of three openings is the better one. Nothing it picks or fixes may
        add a fact - an opening or a fix carrying one is not taken."""
        import json as _json
        from app.services.content.claim_checks import invented_in_rewrite, unsourced_claims as specifics
        from app.services.content import prose_model
        live = [(i, p) for i, p in enumerate(posts) if isinstance(p, dict) and str(p.get("copy") or "").strip()]
        # Only with a copy model to judge with: on the routing that runs the checks, the judge and its
        # fixes would be the weaker reader rewriting the stronger writer. And only when switched on
        # (SOCIAL_JUDGE=1): measured once, it more than doubled a set's cost, opened three of four posts
        # on the same angle, and one picked opening carried a time saving no source gives.
        import os
        if not live or not prose_model.COPY_PROVIDERS or os.getenv("SOCIAL_JUDGE", "").strip() != "1":
            return posts

        def adds_a_fact(before: str, after: str) -> bool:
            return bool(set(specifics(after, sources)) - set(specifics(before, sources))
                        or invented_in_rewrite(before, after, sources))

        options: dict[int, list[str]] = {}
        try:
            hooks = self._llm_json_ctx(
                "For each post, write three different opening lines that could replace its first line. Each "
                "says the post's own point to this reader in one sentence under 150 characters, and each takes "
                "a different way in: the outcome for them, what the problem costs them today, a question about "
                "their working day, or a plain truth most people in their field get wrong. No statistic, name, "
                "offer or claim the post does not already make.\n"
                'Return JSON: {"posts": [{"index": int, "hooks": [str, str, str]}]}'
                + self._posts_block(_json.dumps([{"index": i, "platform": p.get("platform"), "copy": p.get("copy")}
                                      for i, p in live], ensure_ascii=False)),
                recall_query=f"social posts {topic}", max_tokens=2000, critique_copy=False, writing=True)
            for row in (hooks.get("posts") if isinstance(hooks, dict) else None) or []:
                if isinstance(row, dict) and type(row.get("index")) is int:
                    options[row["index"]] = [self.plain_social(h) for h in row.get("hooks") or []
                                             if isinstance(h, str) and h.strip()][:3]
        except Exception as exc:
            log.debug(f"openings unavailable: {exc}")
        try:
            verdict = self._llm_json_ctx(
                "You are the head of content reading social posts before the founder sees them. Score each "
                f"post 0-10 on {self._RUBRIC}; 'score' is the average of the six. Pick the best of its "
                "'openings' (0 is the post's own first line) - an opening that loses the founder's point is "
                "never the best. When the score is under "
                f"{self._PREMIUM_SCORE}, write 'fix': the one concrete change that would raise it most, using "
                "only the facts given; when on_ask is low, the fix is to say the founder's point.\n"
                + self._founder_ask_block() +
                'Return JSON: {"posts": [{"index": int, "best_opening": int, "on_ask": number, "hook": number, '
                '"clarity": number, "differentiation": number, "credibility": number, "cta": number, '
                '"score": number, "fix": str}]}'
                + self._posts_block(_json.dumps([{"index": i, "platform": p.get("platform"), "copy": p.get("copy"),
                                       "openings": [self._opening(p["copy"])] + options.get(i, [])}
                                      for i, p in live], ensure_ascii=False)),
                recall_query=f"social posts {topic}", max_tokens=2400, critique_copy=False, writing="judge")
        except Exception as exc:
            log.warning(f"set judge unavailable: {exc}")
            return posts
        to_fix: dict[int, str] = {}
        for row in (verdict.get("posts") if isinstance(verdict, dict) else None) or []:
            i = row.get("index") if isinstance(row, dict) else None
            if type(i) is not int or not 0 <= i < len(posts) or not isinstance(posts[i], dict):
                continue
            copy = str(posts[i].get("copy") or "")
            pick = row.get("best_opening")
            if type(pick) is int and 1 <= pick <= len(options.get(i, [])):
                opened = copy.replace(self._opening(copy), options[i][pick - 1], 1)
                if opened != copy and not adds_a_fact(copy, opened):
                    posts[i]["copy"] = opened
            try:
                score = float(row.get("score"))
            except (TypeError, ValueError):
                score = None
            log.info(f"set judge: post {i} scored {score}")
            if score is not None and score < self._PREMIUM_SCORE and str(row.get("fix") or "").strip():
                to_fix[i] = str(row["fix"]).strip()[:400]
        if not to_fix:
            return posts
        try:
            data = self._llm_json_ctx(
                "Each post below scored under the bar for going to the founder. Make the change in its 'fix' "
                "and nothing else: keep its opening line, platform, length band, every fact it states and "
                "the point the founder asked it to make - never trade that point for the general company "
                "pitch. Add no fact, number, name, price, offer or link.\n"
                + self._founder_ask_block() +
                'Return JSON: {"posts": [{"index": int, "copy": str}]}'
                + self._posts_block(_json.dumps([{"index": i, "platform": posts[i].get("platform"), "copy": posts[i].get("copy"),
                                       "fix": fix} for i, fix in to_fix.items()], ensure_ascii=False)),
                recall_query=f"social posts {topic}", max_tokens=3200, critique_copy=False, writing=True)
        except Exception as exc:
            log.warning(f"judge fix unavailable: {exc}")
            return posts
        for row in (data.get("posts") if isinstance(data, dict) else None) or []:
            if not isinstance(row, dict) or row.get("index") not in to_fix:
                continue
            before = str(posts[row["index"]].get("copy") or "")
            after = self.plain_social(row.get("copy")) if isinstance(row.get("copy"), str) else ""
            if after.strip() and not adds_a_fact(before, after):
                posts[row["index"]]["copy"] = after
        return posts

    #: Under this share of its platform's target, a post is sent back to be written to length. The
    #: editor and the claim rewrite each cut posts that grow_thin had grown: a tweet ended at 108 of 200.
    _SHORT_SHARE = 0.8

    @staticmethod
    def _said_twice(live: list, common: str = "") -> dict[int, str]:
        """Per post, a phrase it shares with an earlier post on the same platform: two LinkedIn posts in
        one set both ended "no credit card required to start" and both said "review and adjust every
        detail before finalizing". Words of the topic and the company's name are expected in every post
        and do not count; a phrase counts when it carries two words of its own."""
        skip = set(re.findall(r"[a-z0-9$']+", (common or "").lower()))
        out: dict[int, str] = {}
        seen: dict[str, list] = {}
        for i, p in live:
            words = re.findall(r"[a-z0-9$']+", str(p.get("copy") or "").lower())
            plat = str(p.get("platform") or "").strip().lower()
            for earlier in seen.get(plat, []):
                grams = {tuple(earlier[k:k + 4]) for k in range(len(earlier) - 3)}
                hit = [k for k in range(len(words) - 3) if tuple(words[k:k + 4]) in grams
                       and sum(len(w) > 3 and w not in skip for w in words[k:k + 4]) >= 2]
                spans: list[str] = []
                for k in hit:
                    if k - 1 not in hit:      # the start of a run of shared four-word steps
                        end = k
                        while end + 1 in hit:
                            end += 1
                        spans.append(" ".join(words[k:end + 4]))
                if spans:
                    out[i] = '" and "'.join(sorted(spans, key=lambda t: -len(t.split()))[:2])
                    break
            seen.setdefault(plat, []).append(words)
        return out

    #: Feature names per company, read off its own material: (what that material was, when, the names).
    _FEATURE_CACHE: dict = {}

    @staticmethod
    def _feature_key(text: str) -> str:
        """A feature name as compared: lower case, each word without a trailing s ("Kanban board" is
        "Kanban Boards")."""
        return " ".join(w[:-1] if len(w) > 3 and w.endswith("s") else w
                        for w in re.findall(r"[a-z0-9]+", (text or "").lower()))

    def product_features(self, material: str) -> list[str]:
        """The names of the product's features, as the company's own material writes them. Read once and
        kept: counting what a post names is then the same count every time, which a model reading each
        post was not - in one run it found no feature in a post naming four."""
        import hashlib
        import time
        material = (material or "").strip()
        if not material:
            return []
        stamp = hashlib.sha1(material.encode("utf-8")).hexdigest()
        hit = self._FEATURE_CACHE.get(getattr(self, "company_id", ""))
        if hit and hit[0] == stamp and time.time() - hit[1] < 6 * 3600:
            return hit[2]
        try:
            out = self.llm_json(
                "List the names of this product's features as the material below writes them. A feature is a "
                "part of the product a buyer could use on its own: a named tool or module, or an integration "
                "with another product. Not a plan, a price, a benefit, or the company's or product's own name. "
                'Return JSON: {"features": [str]}', material[:8000], max_tokens=1200)
            names = [" ".join(str(n).split())[:60] for n in (out.get("features") or []) if str(n).strip()][:40]
        except Exception as exc:
            log.debug(f"feature names not read: {exc}")
            names = []
        self._FEATURE_CACHE[getattr(self, "company_id", "")] = (stamp, time.time(), names)
        return names

    def _features_in(self, copy: str, features: list[str]) -> list[str]:
        """The features from `features` that `copy` names, each once."""
        text = f" {self._feature_key(copy)} "
        out: list[str] = []
        for name in features:
            key = self._feature_key(name)
            if key and f" {key} " in text and name not in out:
                out.append(name)
        return out

    def _fix_set_faults(self, posts: list, topic: str, sources: str) -> list:
        """The faults a read of the finished set keeps finding, shown to the writer instead of asked about.

        Told "at most two features" in the brief and again by the editor, a post still named five; told
        the topic, one of four posts about a feature never named it; the editor and the claim rewrite
        each cut posts the brief had sized. A rule the writer is given is weaker than a fault it is shown.
        So the features a post names are counted against the company's own list of them; a cheap read
        finds the names it gives and whether it is on the topic; its length, any amount of time it
        states without a source and any phrase it repeats from a post on the same platform are measured;
        and only a post with a fault is written again, told which. A fix that names more features than
        the post did is not taken: told to write a short post to length, the writer filled it with them.
        Each read is logged, so a fault that gets through can be traced to the step that let it.

        Whether a first line is one any company could post is left to the editor. Asked here, the cheap
        read called the founder's own story a slogan in two runs of three."""
        import json as _json
        from app.services.content.claim_checks import (invented_in_rewrite, unsourced_claims as specifics,
                                                        unsourced_time_amounts)
        live = [(i, p) for i, p in enumerate(posts) if isinstance(p, dict) and str(p.get("copy") or "").strip()]
        if not live:
            return posts
        about = " ".join(str(topic or "").split())[:200]
        try:
            read = self.llm_json(
                ((f"For each post, 'on_topic' is false when the post is not about this topic: {about}. ")
                 if about else "For each post, ")
                + "'names' lists every other company, product, app or person the post names by name.\n"
                'Return JSON: {"posts": [{"index": int, "on_topic": bool, "names": [str]}]}',
                _json.dumps([{"index": i, "copy": p.get("copy")} for i, p in live], ensure_ascii=False),
                max_tokens=1500)
        except Exception as exc:
            log.debug(f"set read unavailable: {exc}")
            read = {}
        rows = {r["index"]: r for r in (read.get("posts") if isinstance(read, dict) else None) or []
                if isinstance(r, dict) and type(r.get("index")) is int}
        bands, caps = self.post_targets(), self.account_post_limits()
        aims: dict[int, tuple] = {}
        # The features are the company's: the founder's answers tell the story of the tools it replaced.
        try:
            from app.services.content import founder_voice
            told = founder_voice.as_source(self.company_id)
        except Exception:
            told = ""
        features = self.product_features((sources or "").replace(told, "") if told else (sources or ""))
        main = [f for f in features if f" {self._feature_key(f)} " in f" {self._feature_key(about)} "]
        try:
            ours = str(getattr(self, "_company_name", lambda: "")() or "").strip().lower()
        except Exception:
            ours = ""
        said_twice = self._said_twice(live, f"{about} {ours}")
        everything = f"{sources or ''} {about}".lower()
        faults: dict[int, list[str]] = {}
        for i, p in live:
            row, copy = rows.get(i) or {}, str(p.get("copy") or "")
            named = self._features_in(copy, features)
            plat = str(p.get("platform") or "").strip().lower()
            lo, hi = bands.get(plat) or (0, 0)
            # Counted as published, hashtags and all: a tweet written to its band went over 280 with its tags,
            # and the cut that followed was made by the weaker reader and flattened its first line.
            cap, tags = caps.get(plat) or 0, str(p.get("hashtags") or "").strip()
            published = self._published_length(copy, tags)
            room = int(cap * 0.9) - (published - len(copy)) if cap else 0
            if hi:
                aims[i] = (min(lo, room), min(hi, room)) if room > 0 else (lo, hi)
            found = []
            if cap and published > cap:
                found.append(f"It is {published} characters with its hashtags and the limit is {cap}. Cut a sentence "
                             f"so it lands under {int(cap * 0.9)} with them; keep the hashtags and the first line.")
            if len(named) > 2:
                keep = f" - {main[0]} first -" if main and main[0] in named else ""
                found.append(f"It names {len(named)} features: {', '.join(named)}. Keep the two that best carry "
                             f"its point{keep} and say what they do for the reader; cut the others whole - no "
                             "list of them, no 'and more'.")
            for said in unsourced_time_amounts(copy, sources)[:1]:
                found.append(f"It says \"{said}\", an amount of time no fact gives. Say what happens without "
                             "putting a time on it.")
            # The founder wrote "a chat app" and the post said a real one's name. The read finds names; whether
            # one is ours to say is decided here, against what the company and the founder actually wrote.
            strange = [str(n).strip() for n in row.get("names") or []
                       if str(n).strip() and str(n).strip().lower() not in everything and copy.count(str(n).strip())]
            if strange:
                found.append(f"It names {', '.join(strange[:3])}, which no fact gives. Say it without the name.")
            if said_twice.get(i):
                found.append(f"It repeats \"{said_twice[i]}\" from another post on the same platform. Say that part "
                             "differently or leave it to the other post.")
            if about and row.get("on_topic") is False:
                found.append(f"It is not about the topic: {about}. Bring it back to that topic.")
            if lo and len(copy) < lo * self._SHORT_SHARE:
                found.append(f"It is {len(copy)} characters and this platform aims for {lo}-{hi}. Write it to "
                             "that length with what it is missing - a moment from the reader's day, or what the "
                             "problem costs them - not with another feature and not with filler.")
            log.info(f"set read: post {i} {p.get('platform')} angle={p.get('angle')} chars={len(copy)} "
                     f"features={named} on_topic={row.get('on_topic')} names={strange} "
                     f"repeats={said_twice.get(i, '')!r} faults={len(found)} opens={copy[:70]!r}")
            if found:
                faults[i] = found
        if not faults:
            return posts
        try:
            # The aim goes with each post: a post cut down to two features came back at 426 of a 700 aim.
            data = self._llm_json_ctx(
                "Each post below has the faults listed under 'fix'. Make those changes and nothing else: keep its "
                "platform, its opening line and every fact that stays, and land it inside its 'aim' in "
                "characters. Name no feature the post does not already name. Add no fact, number, name, price, "
                "offer or link that is not in the post or the facts given.\n"
                'Return JSON: {"posts": [{"index": int, "copy": str}]}'
                + self._posts_block(_json.dumps([{"index": i, "platform": posts[i].get("platform"), "copy": posts[i].get("copy"),
                                       "fix": found, **({"aim": f"{aims[i][0]}-{aims[i][1]}"} if aims.get(i) else {})}
                                      for i, found in faults.items()], ensure_ascii=False)),
                recall_query=f"social posts {topic}", max_tokens=3200, critique_copy=False, writing=True)
        except Exception as exc:
            log.warning(f"set fix unavailable: {exc}")
            return posts
        for row in (data.get("posts") if isinstance(data, dict) else None) or []:
            if not isinstance(row, dict) or row.get("index") not in faults:
                continue
            before = str(posts[row["index"]].get("copy") or "")
            after = self.plain_social(row.get("copy")) if isinstance(row.get("copy"), str) else ""
            if not after.strip():
                continue
            added = sorted(set(specifics(after, sources)) - set(specifics(before, sources)))
            made_up = invented_in_rewrite(before, after, sources)
            now = self._features_in(after, features)
            more = [f for f in now if f not in self._features_in(before, features)]
            # Told to reach its length with "a moment from the reader's day", a fix wrote "you spent an hour".
            took = [t for t in unsourced_time_amounts(after, sources) if t not in unsourced_time_amounts(before, sources)]
            if added or made_up or took or (more and len(now) > 2):
                log.info(f"set fix dropped for post {row['index']}: it added {(added + made_up + took + more)[:3]}")
                continue
            posts[row["index"]]["copy"] = after
        return posts

    def rewrite_over_limit(self, posts: list, topic: str = "") -> list:
        """One rewrite of the posts over their platform's limit, sent alone and put back by index.

        Sent as the whole set cut at 2,500 characters, the last tweet of four fell off the end: the model
        rewrote the tweet it could see, that went back in the missing one's place, and the set went out
        with the same tweet twice, both numbered 1. Run after enforce_post_limits has marked them."""
        import json as _json
        limits = self.account_post_limits()
        idx = [i for i, p in enumerate(posts or []) if isinstance(p, dict) and p.get("over_limit_by")]
        if not idx:
            return posts
        items = []
        for i in idx:
            cap = limits.get(str(posts[i].get("platform") or "").strip().lower()) or 0
            # AIM UNDER THE CAP: asked to fit 280, a rewrite came back at 301, then 288.
            items.append({"index": i, "platform": posts[i].get("platform"), "copy": posts[i].get("copy"),
                          "hashtags": posts[i].get("hashtags"), "length_with_hashtags": posts[i].get("char_count"),
                          **({"write_under": int(cap * 0.9)} if cap else {})})
        try:
            data = self._llm_json_ctx(
                "These posts are too long to publish: each is over its platform's limit counted WITH its hashtags. "
                "Rewrite each to land under its 'write_under' characters with its hashtags, keeping the same point "
                "and the same voice - the point the founder asked the post to make is the last thing cut, and "
                "the general company pitch the first. Do not drop the hashtags to make room - cut a sentence.\n"
                + self._founder_ask_block() +
                'Return JSON: {"posts": [{"index": int, "copy": str, "hashtags": str}]}'
                + self._posts_block(_json.dumps(items, ensure_ascii=False)),
                recall_query=f"social posts {topic}", max_tokens=2800, critique_copy=False)
        except Exception as exc:
            log.warning(f"over-limit rewrite unavailable: {exc}")
            return posts
        out = list(posts)
        for row in (data.get("posts") if isinstance(data, dict) else None) or []:
            if not isinstance(row, dict) or row.get("index") not in idx or not str(row.get("copy") or "").strip():
                continue
            tags = row.get("hashtags")
            out[row["index"]] = {**out[row["index"]], "copy": row["copy"],
                                 **({"hashtags": tags} if isinstance(tags, str) and tags.strip() else {})}
        log.info(f"over-limit rewrite for post(s) {idx}")
        return self.strip_social_dashes(out)

    def account_post_limits(self) -> dict:
        """Platform limits for THIS workspace: the defaults, with any override applied.

        A method rather than a constant because the answer is per company. Read once per
        call and never from a tool argument - a writer that can raise its own ceiling has
        no ceiling.
        """
        limits = dict(self.POST_LIMITS)
        try:
            from app.services.company.guardrail_service import GuardrailService
            rails = GuardrailService().get_guardrails(self.company_id) or {}
        except Exception as e:
            log.debug(f"post limit override unavailable: {e}")
            return limits
        for plat in ("twitter", "linkedin", "instagram", "facebook"):
            raw = rails.get(f"post_char_limit_{plat}")
            try:
                value = int(raw) if raw else 0
            except (TypeError, ValueError):
                continue
            if value > 0:
                limits[plat] = value
                if plat == "twitter":
                    limits["x"] = value
        return limits

    @classmethod
    def enforce_post_limits(cls, posts: list, limits: dict | None = None) -> list[dict]:
        """Clean each post, record its REAL length, and return the ones still too long.

        Counted as it will be published - caption plus hashtags - because that is the
        string the platform measures. A model asked for its own character count reports
        what it believed: one came back claiming 272 for copy that was 337.
        """
        over: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            plat = str(p.get("platform") or "").strip().lower()
            p["copy"] = copy = cls.plain_social(p.get("copy"))
            p["hashtags"] = tags = cls.plain_social(p.get("hashtags"))
            joined = copy if (not tags or tags.lower() in copy.lower()) else f"{copy}\n\n{tags}"
            p["char_count"] = str(len(joined))
            cap = (limits or cls.POST_LIMITS).get(plat)
            if cap and len(joined) > cap:
                p["over_limit_by"] = len(joined) - cap
                over.append({"platform": p.get("platform"), "limit": cap,
                             "actual": len(joined), "over_by": len(joined) - cap})
        return over

    #: Where one sentence ends and the next begins, or a line break of any size. The
    #: separator is captured so re.split hands back the exact whitespace to rejoin with.
    _SENTENCE_SPLIT = re.compile(r"((?<=[.!?\u2026])[ \t]*\n+|(?<=[.!?\u2026])[ \t]+|\n+)")

    #: Words a sentence cannot end on: cut after one, it reads as cut.
    _DANGLING = frozenset(
        "and or but nor so yet with without to the a an of for in on at by from into onto "
        "where when while which that who whose your our their its his her my as than then "
        "is are was were be will can".split())

    @classmethod
    def _end_at_clause(cls, cut: str, whole: str = "") -> str:
        """`cut` (text already short enough) ended as a sentence: at its last clause break past
        the whole sentences kept, else at its last word, with no word a sentence cannot end on."""
        cut = cut.rstrip()
        floor = len(whole)
        clause = max(cut.rfind(", "), cut.rfind("; "), cut.rfind(": "), cut.rfind(" - "))
        if clause > floor + 20:
            cut = cut[:clause]
        elif " " in cut[floor:]:
            cut = cut.rsplit(" ", 1)[0]
        words = cut.rstrip(" ,;:-—").split(" ")
        while len(words) > 1 and words[-1].lower().strip(",;:.") in cls._DANGLING:
            words.pop()
        out = " ".join(words).rstrip(" ,;:-—")
        if out and out[-1] not in ".!?…":
            out += "."
        return out if len(out) > len(whole) else whole

    @classmethod
    def _published_length(cls, copy: str, tags: str) -> int:
        """Length as the platform counts it - see enforce_post_limits."""
        joined = copy if (not tags or tags.lower() in copy.lower()) else f"{copy}\n\n{tags}"
        return len(joined)

    @classmethod
    def fit_to_limit(cls, posts: list, limits: dict | None = None) -> list[dict]:
        """Cut whole sentences off the end until the post can actually be published.

        The last thing tried, after the rewrite has already had its turn. Nothing here is
        reworded and nothing is added: the only operation is removing text from the end,
        which cannot change what the sentences that remain mean.

        Hashtags are kept - they are cheap, they are the part a founder notices missing,
        and the rewrite prompt already says to cut the sentence rather than the tags. If a
        single sentence is itself longer than the whole allowance it is cut at the last
        word that fits, because a short post publishes and a long one does not.

        Returns one entry per post it touched, so the caller can say so out loud.
        """
        trimmed: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict):
                continue
            plat = str(p.get("platform") or "").strip().lower()
            cap = (limits or cls.POST_LIMITS).get(plat)
            copy = str(p.get("copy") or "")
            tags = str(p.get("hashtags") or "")
            before = cls._published_length(copy, tags)
            if not cap or before <= cap:
                continue

            # CHEAPEST REMOVAL FIRST. A trailing hashtag costs about twelve characters
            # and says the least of anything in the post; a sentence costs sixty and
            # carries an idea. Over by one character, cutting the sentence was both the
            # larger loss and the wrong one.
            dropped_tags: list = []
            tag_list = tags.split()
            if len(tag_list) > 1 and tags.lower() not in copy.lower():
                keep = list(tag_list)
                floor_n = max(1, len(tag_list) // 2)
                while (len(keep) > floor_n
                       and cls._published_length(copy, " ".join(keep)) > cap):
                    dropped_tags.append(keep.pop())
                if cls._published_length(copy, " ".join(keep)) <= cap:
                    p["hashtags"] = tags = " ".join(keep)
                    p["char_count"] = str(cls._published_length(copy, tags))
                    p.pop("over_limit_by", None)
                    trimmed.append({"platform": p.get("platform"), "limit": cap,
                                    "was": before, "now": cls._published_length(copy, tags),
                                    "removed": " ".join(reversed(dropped_tags))[:300]})
                    continue
                # Not enough on its own - put them back and cut the caption instead.
                dropped_tags = []

            # The room the caption itself has, once the hashtags are paid for.
            room = cap - (0 if (not tags or tags.lower() in copy.lower())
                          else len(tags) + 2)

            # Ending on a full stop is the nicer cut, so it is tried first.
            bits = cls._SENTENCE_SPLIT.split(copy)
            whole = ""
            for i in range(0, len(bits), 2):
                sep = bits[i - 1] if i else ""
                candidate = whole + sep + bits[i]
                if cls._published_length(candidate.strip(), tags) <= cap:
                    whole = candidate
                else:
                    break
            whole = whole.strip()

            # NICER IS NOT THE SAME AS BETTER. A post whose first sentence is two words
            # has a sentence boundary right at the start, and taking it threw away four
            # hundred characters to save a full stop - 415 in, 13 out, under the cap and
            # no longer a post. Whole sentences are kept while they fill most of the room;
            # past that, the next sentence is ended at its last clause, never mid-phrase:
            # cut at a word, a post was published ending "right where your team chats and."
            kept = whole
            if len(whole) < 0.5 * room:
                kept = cls._end_at_clause(copy[:max(room, 0)], whole)

            removed = copy[len(kept):].strip()
            p["copy"] = kept
            p["char_count"] = str(cls._published_length(kept, tags))
            p.pop("over_limit_by", None)
            trimmed.append({"platform": p.get("platform"), "limit": cap,
                            "was": before, "now": cls._published_length(kept, tags),
                            "removed": removed[:300]})
        return trimmed

    def _humanize_items(self, items: list[str], *, destination: str = "blog") -> list[str]:
        """Humanise several SHORT pieces (a cold-email sequence, LinkedIn steps) in one pass.

        Why a batch: each piece is a few hundred characters - below the length where the
        prose gate even engages, and running the full gate per item would cost N times the
        calls for copy that is mostly subject lines. But this is exactly the copy where
        sounding like AI is fatal: a cold email that reads generated gets deleted, not
        replied to. So they go through together, keeping a consistent voice across the
        sequence.

        Guarded: if the rewrite doesn't come back as the same number of pieces, the
        originals are kept. A sequence with its emails merged or reordered is worse than
        one that reads slightly stiff.
        """
        clean = [(s or "").strip() for s in items]
        if not any(clean):
            return items
        sep = "\n\n@@@ITEM@@@\n\n"
        joined = sep.join(clean)
        tone = {
            "cold_email": "a real person typing a short, direct note - not a marketing sequence",
            "linkedin": "a peer sending a short message, not a pitch",
            "social_post": ("someone who knows the field posting in their own feed - plain "
                            "words, specific, no guru voice, no motivational wrap-up"),
        }.get(destination, "natural and human")
        try:
            from app.agents.base import llm
            resp = llm(
                [{"role": "system", "content":
                    f"Rewrite each piece to read like {tone}. Keep the meaning, the offer and "
                    "any real facts EXACTLY. Plain words a person would actually write to "
                    "this reader; no corporate voice and no set-piece opening line. Do NOT "
                    "invent names, numbers, companies or results.\n"
                    "Keep each piece about the same length, its line breaks, any links and "
                    "hashtags, and its language and script - a Hindi piece stays Hindi.\n"
                    "No em dashes or en dashes.\n"
                    "Vary the pieces - if every one opens the same way it reads generated, which "
                    "is the whole problem you are solving. No two pieces may start with the same "
                    "words.\n"
                    f"The pieces are separated by {sep.strip()}. Return EXACTLY the same number "
                    "of pieces, in the same order, separated by that same marker. No preamble, "
                    "no numbering, no commentary."},
                 {"role": "user", "content": joined}],
                None, 0.9, 4000,
            )
            out = (resp.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning(f"batch humanise failed, keeping originals: {e}")
            return items
        parts = [p.strip() for p in out.split(sep.strip())]
        if len(parts) != len(clean) or not all(parts):
            log.warning(
                f"batch humanise returned {len(parts)} pieces for {len(clean)} inputs - "
                "keeping originals rather than shipping a scrambled sequence",
            )
            return items
        return parts

    #: "Not an ad", "useful for founders", "teach" - the founder asking for posts that are
    #: not about us. That outranks the announcement brief, whose first rule is to open
    #: with our news: told "mostly useful for founders, not ads about us" for a launch
    #: week, all three posts opened "Early-access launch is live: Agentra...".
    _NOT_ABOUT_US_RE = re.compile(
        r"\bnot (?:an? )?(?:ads?|adverts?|advertisements?|pitch\w*|promo\w*|sales\w*)\b"
        r"|\bnot about us\b|\buseful for\b|\bvalue[- ]first\b|\beducational\b"
        r"|\bteach\w*\b|\blessons?\b",
        re.I)

    @classmethod
    def brief_rules_out_announcement(cls, text: str) -> bool:
        return bool(cls._NOT_ABOUT_US_RE.search(text or ""))

    #: How to get the product is the other thing a post invents. A waitlist on a product
    #: with open sign-up sends every reader who acts on the post to something that does
    #: not exist. Kept only when our own sources mention one.
    _WAITLIST_RE = re.compile(r"\bwait[\s-]?list\b", re.I)

    @staticmethod
    def _drop_sentences(text: str, needles: list[str]) -> tuple[str, list[str]]:
        """Remove every sentence containing one of `needles`; keep paragraph breaks."""
        removed: list[str] = []
        paras: list[str] = []
        for para in (text or "").split("\n"):
            keep = []
            for sent in re.split(r"(?<=[.!?])\s+", para):
                if sent.strip() and any(n and n in sent for n in needles):
                    removed.append(sent.strip())
                else:
                    keep.append(sent)
            paras.append(" ".join(keep).rstrip())
        out = re.sub(r"\n{3,}", "\n\n", "\n".join(paras)).strip()
        return out, removed

    def drop_invented_specifics(self, posts: list) -> list[dict]:
        """Cut the sentences carrying a number or a waitlist our sources do not have.

        Reporting them was not enough. "In our early-access cohort, the AI organisation
        boosted lead generation by 35% in the first month" reached the founder's preview
        with nothing said about it - a customer result for customers that do not exist.
        A figure that is not on file is not a draft decision; it goes, and the founder is
        told exactly what went. The narrower LLM claim check still runs after this.
        """
        sources = f"{self.claim_sources()}\n{getattr(self, '_task', '') or ''}"
        allow_waitlist = bool(self._WAITLIST_RE.search(sources))
        report: list[dict] = []
        for p in posts or []:
            if not isinstance(p, dict) or not str(p.get("copy") or "").strip():
                continue
            copy = str(p["copy"])
            needles = [c.split(": ", 1)[1] for c in unsourced_claims(copy, sources)
                       if ": " in c]
            # An offer whose date has passed is cut too, however well sourced: it was true the
            # day the site was read.
            from app.services.content.claim_checks import ended_offers
            needles += ended_offers(copy)
            if not allow_waitlist:
                needles += [m.group(0) for m in self._WAITLIST_RE.finditer(copy)]
            if not needles:
                continue
            new, removed = self._drop_sentences(copy, needles)
            if removed and new:
                p["copy"] = new
                report.append({"platform": p.get("platform"), "removed": removed})
        return report

    @classmethod
    def dedupe_within_platform(cls, posts: list) -> list:
        """A sentence already used in an earlier post for the same platform is cut.

        Three LinkedIn posts in one set all closed on the same tagline. Across platforms
        a repeat is the point - one idea adapted per feed - so it is only checked within
        one platform's posts.
        """
        seen: dict[str, set[str]] = {}
        for p in posts or []:
            if not isinstance(p, dict) or not p.get("copy"):
                continue
            plat = cls.canonical_social_platform(str(p.get("platform") or ""))
            used = seen.setdefault(plat, set())
            keys = {}
            for sent in re.split(r"(?<=[.!?])\s+|\n", str(p["copy"])):
                key = re.sub(r"[^a-z0-9]+", " ", sent.lower()).strip()
                if len(key) >= 12:
                    keys[key] = sent.strip()
            repeats = [s for k, s in keys.items() if k in used]
            if repeats:
                new, _ = cls._drop_sentences(str(p["copy"]), repeats)
                if new:
                    p["copy"] = new
            used.update(keys)
        return posts

    #: Posts per humanise call. A batch of ten LinkedIn posts is ~18k characters and
    #: overruns the rewrite's token budget; the count check then keeps every original,
    #: so nothing gets humanised at all. Small batches keep each call well inside it.
    _SOCIAL_HUMANISE_BATCH = 3

    def humanize_social(self, posts: list) -> list:
        """The human-touch pass for social captions, which never had one.

        Blog posts, emails and LinkedIn DMs all went through a humaniser; the posts that
        go out on the company's own feed - the copy most people actually see - went out
        as the first draft. Only `copy` is rewritten; platform, hashtags and CTA are left
        alone. A failed or mismatched rewrite keeps the originals (see _humanize_items).
        """
        rows = [p for p in (posts or [])
                if isinstance(p, dict) and str(p.get("copy") or "").strip()]
        step = self._SOCIAL_HUMANISE_BATCH
        for i in range(0, len(rows), step):
            chunk = rows[i:i + step]
            out = self._humanize_items([str(p["copy"]) for p in chunk],
                                       destination="social_post")
            for p, text in zip(chunk, out):
                p["copy"] = text
        return self.strip_social_dashes(posts)

    @classmethod
    def strip_social_dashes(cls, posts: list) -> list:
        """No em or en dash ships in a caption. Deterministic, so it runs last - after
        every rewrite that could put one back."""
        for p in posts or []:
            if isinstance(p, dict) and p.get("copy"):
                p["copy"] = cls.plain_social(cls._strip_em_dashes(str(p["copy"])))
        return posts
