"""The post the founder should SEE — Buffer/Later's job, not a spreadsheet.

Quinn already writes per-platform copy. Chat used to hide it behind a CSV, or
show a feed card only when Jordan had made an image. Text-only LinkedIn then
looked like a paragraph in Alex's bubble, not a post. This shapes the copy into
cards the UI can render without guessing from Blake's essay.
"""
from __future__ import annotations


def posts_for_founder(posts) -> list[dict]:
    """Full captions for the preview card — never the truncated tool sample."""
    out: list[dict] = []
    seen: set[str] = set()
    for p in posts or []:
        if not isinstance(p, dict):
            continue
        copy = str(p.get("copy") or p.get("caption") or "").strip()
        if len(copy) < 8:
            continue
        plat = str(p.get("platform") or "social").strip() or "social"
        tags = str(p.get("hashtags") or "").strip()
        if tags and tags.lower() not in copy.lower():
            copy = f"{copy.rstrip()}\n\n{tags}"
        key = f"{plat.lower()}|{copy[:80]}"
        if key in seen:
            continue
        seen.add(key)
        card = {"platform": plat, "copy": copy}
        # The image belongs to the post, not to the reply. Dropped here, both posts in a
        # two-platform answer ended up showing the same graphic - whichever id the model
        # happened to repeat.
        asset = str(p.get("asset_id") or "").strip()
        if asset:
            card["asset_id"] = asset
        out.append(card)
    return out


#: How a founder writes each channel. "tweet" belongs here as much as "twitter" - a
#: request saying "and a tweet" names a channel, and without it that channel could be
#: dropped when narrowing a request down to what was actually asked for.
_PLATFORM_ALIASES = (
    (r"\binstagram\b|\binstgram\b|\binsta\b|\big\b", "Instagram"),
    (r"\blinkedin\b|\blinkdin\b|\blinked\s?in\b", "LinkedIn"),
    (r"\btwitter\b|\btweets?\b", "Twitter"),
    (r"\bfacebook\b|\bfb\b", "Facebook"),
    (r"\btiktok\b", "TikTok"),
)


#: Counts a founder writes, as digits or as words. Small numbers only: nobody asks for
#: "fifteen LinkedIn posts" in a chat message, and reading a large number out of a
#: sentence is far more likely to be a year or a price than a post count.
_COUNT_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5,
                "a couple of": 2, "a pair of": 2}


def posts_asked_for(task: str) -> int:
    """How many posts the founder asked for, or 0 when they did not say.

    Zero, not one, because "they did not say" and "they said one" lead to different
    behaviour: the first leaves the model's own choice alone.
    """
    import re
    low = (task or "").strip().lower()
    if not low:
        return 0
    # The number has to be attached to posts - "two LinkedIn posts", "3 tweets" - and not
    # merely present, or "seven agents live on the registry" would ask for seven posts.
    subject = r"(?:\w+\s+){0,3}?(?:posts?|tweets?|captions?|updates?)\b"
    for word, n in _COUNT_WORDS.items():
        if re.search(rf"\b{re.escape(word)}\s+{subject}", low):
            return n
    m = re.search(rf"\b([2-5])\s+{subject}", low)
    return int(m.group(1)) if m else 0


def platforms_named_in(task: str) -> list[str]:
    """The channels the founder actually named, in the order they wrote them.

    EMPTY when they named none, which is the whole reason this is separate from
    infer_adapt_from_task: that function defaults to LinkedIn because its caller needs
    somewhere to publish, and a default read as intent turns every unspecified request
    into a LinkedIn request.
    """
    import re
    low = (task or "").strip().lower()
    found: list[tuple[int, str]] = []
    for pattern, name in _PLATFORM_ALIASES:
        for m in re.finditer(pattern, low):
            found.append((m.start(), name))
    # Standalone X is a channel only in a social-shaped task. This avoids reading
    # "1200 x 628" as Twitter.
    if re.search(r"\b(post|tweet|thread|social|platform|channel)\b", low):
        for m in re.finditer(r"(?<![/\w])x(?![/\w])", low):
            found.append((m.start(), "Twitter"))
    found.sort()
    out: list[str] = []
    for _, name in found:
        if name not in out:
            out.append(name)
    return out


def infer_adapt_from_task(task: str) -> tuple[str, list[str]]:
    """Pull topic + platforms from 'adapt X for Instagram' so Quinn doesn't ask."""
    t = (task or "").strip()
    low = t.lower()
    platforms = platforms_named_in(t)
    topic = t
    if "adapt " in low:
        topic = t[low.find("adapt ") + len("adapt "):].strip()
    elif "reshape " in low:
        topic = t[low.find("reshape ") + len("reshape "):].strip()
    for p in (" for instagram", " for linkedin", " for twitter", " for x",
              " for facebook", " for tiktok", " to instagram", " to twitter",
              " to x", " to facebook", " to linkedin", " to tiktok"):
        if topic.lower().endswith(p):
            topic = topic[: -len(p)].strip()
    topic = topic.strip(" .") or "existing social copy"
    return topic[:160], platforms or ["LinkedIn"]


def harvest_social_posts(result: dict | None) -> list[dict] | None:
    if not isinstance(result, dict):
        return None
    # ONE POST PER POST. The walk below recurses into nested delegations, and a post
    # riding on both a specialist's action and the delegation wrapping it was collected
    # twice - a founder saw the same LinkedIn post three times, byte for byte. Keyed by
    # platform and copy, so genuinely different posts for the same platform still both
    # survive.
    found: dict = {}

    def walk(actions, delegations) -> None:
        for a in actions or []:
            if not isinstance(a, dict):
                continue
            for p in a.get("social_posts") or []:
                if not (isinstance(p, dict) and (p.get("copy") or "").strip()):
                    continue
                copy = str(p["copy"]).strip()
                plat = p.get("platform") or "social"
                key = (str(plat).strip().lower(), copy)
                card = found.get(key) or {"platform": plat, "copy": copy}
                # Carried, not re-derived. This is the last point where the real copy
                # exists before the reply is written about it. Only one of a set of
                # duplicates carries the asset id, and which one arrived first was a
                # matter of ordering - so the id is taken from whichever copy has it,
                # which is why the image went missing from a post that had one.
                asset = str(p.get("asset_id") or "").strip()
                if asset and not card.get("asset_id"):
                    card["asset_id"] = asset
                found[key] = card
        for d in delegations or []:
            if isinstance(d, dict):
                walk(d.get("actions"), d.get("delegations"))

    walk(result.get("actions"), result.get("delegations"))
    return list(found.values()) or None
