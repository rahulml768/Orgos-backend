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


def infer_adapt_from_task(task: str) -> tuple[str, list[str]]:
    """Pull topic + platforms from 'adapt X for Instagram' so Quinn doesn't ask."""
    t = (task or "").strip()
    low = t.lower()
    aliases = (
        (r"\binstagram\b|\binstgram\b|\binsta\b|\big\b", "Instagram"),
        (r"\blinkedin\b|\blinkdin\b", "LinkedIn"),
        (r"\btwitter\b", "Twitter"),
        (r"\bfacebook\b|\bfb\b", "Facebook"),
        (r"\btiktok\b", "TikTok"),
    )
    found: list[tuple[int, str]] = []
    import re
    for pattern, name in aliases:
        for match in re.finditer(pattern, low):
            found.append((match.start(), name))
    # Standalone X is a channel only in a social-shaped task. This avoids reading
    # "1200 x 628" as Twitter.
    if re.search(r"\b(post|tweet|thread|social|platform|channel)\b", low):
        for match in re.finditer(r"(?<![/\w])x(?![/\w])", low):
            found.append((match.start(), "Twitter"))
    found.sort()
    platforms: list[str] = []
    for _, name in found:
        if name not in platforms:
            platforms.append(name)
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
    found: list[dict] = []

    def walk(actions, delegations) -> None:
        for a in actions or []:
            if not isinstance(a, dict):
                continue
            for p in a.get("social_posts") or []:
                if isinstance(p, dict) and (p.get("copy") or "").strip():
                    card = {"platform": p.get("platform") or "social",
                            "copy": str(p["copy"]).strip()}
                    # Carried, not re-derived. This is the last point where the real
                    # copy exists before the reply is written about it.
                    asset = str(p.get("asset_id") or "").strip()
                    if asset:
                        card["asset_id"] = asset
                    found.append(card)
        for d in delegations or []:
            if isinstance(d, dict):
                walk(d.get("actions"), d.get("delegations"))

    walk(result.get("actions"), result.get("delegations"))
    return found or None
