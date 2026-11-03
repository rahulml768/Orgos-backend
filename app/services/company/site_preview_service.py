"""What a visitor sees after typing their website on the homepage, before any signup.

The point is to show them their own business understood: what we read they sell, a few
checks on the site that are facts rather than opinions, and what four of the team would
start on this week. It runs for anyone on the internet, so it is deliberately small - one
page read, robots.txt and llms.txt, one cheap model call - and every fetch goes through
site_reader's public-only, redirect-checked GET.
"""

from __future__ import annotations

import re
import time
from urllib.parse import urlparse

from app.core.logger import get_logger
from app.services.analytics import site_reader
from app.services.seo.ai_visibility_service import AI_CRAWLERS, root_blocked

log = get_logger(__name__)

#: The four people whose first week the preview shows - one per thing a visitor recognises.
PLAN_PEOPLE = [
    ("reese", "Reese", "SEO Specialist"),
    ("blake", "Blake", "Content Writer"),
    ("quinn", "Quinn", "Social Media Manager"),
    ("sales-casey", "Casey", "Outreach Specialist"),
]

#: The rest of the team, shown cycling under the plan so the four are not mistaken for all of
#: it. Same call, a line each, held to the same rules as the plan.
ALSO_PEOPLE = [
    ("taylor", "Taylor", "Marketing Director"),
    ("jordan", "Jordan", "Creative Designer"),
    ("elliot", "Elliot", "Email Marketing Manager"),
    ("noa", "Noa", "Marketing Analyst"),
    ("sales-dana", "Dana", "Sales Director"),
    ("sales-sam", "Sam", "Sales Analyst"),
]

#: Marketing's leads, between Taylor and the specialists (orgChart: Sienna over Reese, Cora
#: over Blake, Sasha over Quinn) - each with a line on what they decide and hand down.
LEAD_PEOPLE = [
    ("sienna", "Sienna", "SEO Lead"),
    ("cora", "Cora", "Content Lead"),
    ("sasha", "Sasha", "Social Lead"),
]

# The engines a visitor has heard of, so a block reads as a consequence and not a bot name.
_ENGINE_OF = {"GPTBot": "ChatGPT", "OAI-SearchBot": "ChatGPT", "ClaudeBot": "Claude",
              "PerplexityBot": "Perplexity", "Google-Extended": "Gemini"}

_CACHE_SECONDS = 24 * 3600
_cache: dict[str, tuple[float, dict]] = {}


def site_host(website: str) -> str:
    w = (website or "").strip()
    if not w:
        return ""
    if "://" not in w:
        w = "https://" + w
    host = (urlparse(w).hostname or "").lower().removeprefix("www.")
    return host if "." in host else ""


def _key(host: str, focus: str = "") -> str:
    return f"{host}|{focus.lower()}" if focus else host


def cached(host: str, focus: str = "") -> dict | None:
    hit = _cache.get(_key(host, focus))
    return hit[1] if hit and time.time() - hit[0] < _CACHE_SECONDS else None


#: The site as read - so choosing a different goal re-plans without fetching it again.
_pages: dict[str, tuple[float, dict]] = {}


def _small_text(url: str) -> tuple[int, str]:
    try:
        r = site_reader.get_public(url, 300_000, timeout=10)
        return r.status_code, r.text
    except Exception:
        return 0, ""


def _checks(page: dict, base: str) -> list[dict]:
    title = (page.get("title") or "").strip()
    desc = (page.get("description") or "").strip()
    out = []

    if not title:
        out.append({"id": "title", "label": "Search title", "ok": False,
                    "note": "The homepage has no title, so Google makes one up."})
    elif len(title) > 65:
        out.append({"id": "title", "label": "Search title", "ok": False,
                    "note": f"The title is {len(title)} characters and Google cuts it at about 60."})
    else:
        out.append({"id": "title", "label": "Search title", "ok": True, "note": title})

    if not desc:
        out.append({"id": "description", "label": "Search description", "ok": False,
                    "note": "No meta description, so Google picks a random line from the page."})
    elif len(desc) < 50 or len(desc) > 165:
        out.append({"id": "description", "label": "Search description", "ok": False,
                    "note": f"The description is {len(desc)} characters; about 120 to 160 reads best."})
    else:
        out.append({"id": "description", "label": "Search description", "ok": True, "note": desc})

    status, robots = _small_text(base + "/robots.txt")
    robots = robots if status == 200 and "<html" not in robots[:500].lower() else ""
    blocked = [a for a, _ in AI_CRAWLERS if robots and root_blocked(robots, a)]
    engines = sorted({_ENGINE_OF[a] for a in blocked if a in _ENGINE_OF})
    if blocked:
        out.append({"id": "ai_crawlers", "label": "AI search can read the site", "ok": False,
                    "note": "robots.txt blocks " + (", ".join(engines) if engines else ", ".join(blocked[:3]))
                            + ", so those answers cannot recommend you."})
    else:
        out.append({"id": "ai_crawlers", "label": "AI search can read the site", "ok": True,
                    "note": "ChatGPT, Claude, Perplexity and Gemini are all allowed in."})

    status, llms = _small_text(base + "/llms.txt")
    has_llms = status == 200 and "<html" not in llms[:500].lower() and len(llms.strip()) > 20
    # A newer, optional file that only some AI tools read - worth knowing about, never a fault.
    out.append({"id": "llms_txt", "label": "llms.txt", "ok": has_llms, "optional": True,
                "note": "There is a summary for AI tools." if has_llms
                        else "Optional. A short summary file some AI tools read; nice to have, not required."})

    # read_site parses the HTML as served, without running scripts - which is what most AI
    # crawlers see too.
    words = sum(len(b.split()) for b in (page.get("text_blocks") or []))
    words += sum(len(h.split()) for h in (page.get("headings") or []))
    out.append({"id": "no_js", "label": "Readable without JavaScript", "ok": words >= 120,
                "note": f"About {words} words load before any script runs." if words >= 120
                        else "The homepage is almost empty until JavaScript runs, and most AI crawlers do not run it."})
    return out


def _read_business(page: dict, host: str, failing: list[str], focus: str = "",
                   photos: list[str] | None = None) -> dict:
    from app.services.departments.marketing_setup import ask_json
    text = "\n".join(page.get("text_blocks") or [])[:3500]
    people = "\n".join(f'- "{slug}": {name}, {role}' for slug, name, role in PLAN_PEOPLE)
    also = "\n".join(f'- "{slug}": {name}, {role}' for slug, name, role in ALSO_PEOPLE)
    prompt = (
        "You are reading a company's homepage for a short preview. Use ONLY what the page says. "
        "Never invent customers, numbers, results, prices or awards. If the page does not say "
        "something, leave that field empty.\n\n"
        f"Website: {host}\nTitle: {page.get('title') or ''}\n"
        f"Description: {page.get('description') or ''}\n"
        f"Headings: {' | '.join(page.get('headings') or [])[:800]}\nPage text:\n{text}\n\n"
        f"Problems found on the site: {'; '.join(failing) or 'none'}\n\n"
        + (f"The founder chose the goal for the team: {focus!r}. Set \"goal\" to it, tidied into "
           "under 8 words, and make every line below serve it - a founder comparing goals should "
           "see the plan change, not the same tasks under a new heading.\n\n" if focus else "")
        + (("Photos on the site, by number, with what each seems to show:\n"
            + "\n".join(f"{i}: {h}" for i, h in enumerate(photos)) + "\n"
            "If a photo shows a specific product, prefer writing the post about that product "
            "and give its number; never give the number of a photo of something the post does "
            "not mention.\n\n") if photos else "")
        + "Return JSON:\n"
        '{"name": "the company name as the page writes it",\n'
        ' "sells": "one plain sentence, under 20 words: what they sell and what it does",\n'
        ' "audience": "who it is for, under 10 words, empty if the page does not say",\n'
        ' "plan": {"<slug>": "what this person starts on this week"},\n'
        ' "also": {"<slug>": "what this person picks up, under 14 words"},\n'
        ' "leads": {"<slug>": "what this lead decides and hands their specialist, under 12 words"},\n'
        ' "goal": "what the whole team works toward, under 8 words, no numbers, '
        'e.g. Grow <company>\'s online sales",\n'
        ' "target": {"number": <a whole number a small team could reach in a month>, '
        '"unit": "what it counts, 1-3 words, e.g. qualified leads, trial sign-ups, online orders", '
        '"audience": ["who it comes from, 1-3 short labels, e.g. Agencies, Founders & ops leads"], '
        '"basis": "one sentence, under 24 words: the team activity the number assumes, e.g. 3 '
        'posts a week and 100 outreach emails a month - never a result or rate the page does not state"},\n'
        ' "why": {"marketing": "how this week\'s marketing work moves the goal, under 16 words", '
        '"sales": "how this week\'s sales work moves the goal, under 16 words"},\n'
        ' "first_post": {"channel": "LinkedIn or Instagram, whichever quinn picked", '
        '"text": "the post itself", "headline": "the post\'s hook for the picture, at most 8 '
        'words", "photo": <number of the photo that shows what the post is about, or -1 if none '
        'does>},\n'
        ' "facts": [{"claim": "a price, offer, shipping, delivery, returns, discount or guarantee '
        'the post states", "quote": "the exact words on the page that say it, copied character '
        'for character"}]}\n\n'
        "first_post is a real post the company could publish today, written as the company "
        "('we'), 55 to 90 words, short paragraphs. Build it ONLY from what the page says - no "
        "numbers, customers, results, prices, offers or dates that are not on the page. Every "
        "price, offer, shipping, delivery, returns, discount or guarantee in it needs an entry in "
        "facts with the page's exact words; if you cannot copy the exact words, leave the claim "
        "out. Never mention delays, waiting times, fees, limits or anything that makes the brand "
        "look worse - it is a promotional post. Shape: the first line is a hook naming the "
        "buyer's problem in their words; then ONE specific benefit of the product, taken from "
        "the page (what it does for them, not a slogan); then a clear call to action - the offer "
        "the page states (e.g. a free trial) only if it states one, otherwise where to see it "
        f"({host}). At most two hashtags, no emojis, no exclamation marks, no 'game-changer', "
        "'revolutionize', 'unlock', 'seamless' or 'elevate'.\n\n"
        f"The plan has exactly these people:\n{people}\n"
        "Each task is one sentence under 18 words, specific to THIS business (name its product, "
        "its buyers or its topic), starting with a verb. No hype words, no exclamation marks.\n"
        "- reese: if a problem was found, fix the most important one, in plain words (e.g. "
        "'Shorten the homepage description so Google stops cutting it off'). Otherwise name a "
        "search phrase its buyers would type and the page that should rank for it.\n"
        "- blake: the title of one article its buyers would search for, in quotes.\n"
        "- quinn: one post idea and the channel that fits (LinkedIn for selling to businesses, "
        "Instagram for consumer products).\n"
        "- sales-casey: who to reach and why this product suits them. Never promise a discount, "
        "trial, listing or anything else the page does not offer. For a shop selling to the "
        "public, reach buyers whose orders land on its own website - corporate or team orders, "
        "creators whose audience buys online - not stores, unless the goal is stockists.\n\n"
        f"\"also\" has exactly these people, one line each, same rules:\n{also}\n"
        "- taylor: the one focus for the month. - jordan: the visual to make first. "
        "- elliot: the first email and who gets it. - noa: what to start measuring. "
        "- sales-dana: which buyers sales goes after first. - sales-sam: the list to build.\n\n"
        "\"leads\" has exactly these people, one line each, same rules - the decision each makes "
        "that turns Taylor's focus into their specialist's task above:\n"
        "- sienna (SEO Lead, over reese): which search intent to win first.\n"
        "- cora (Content Lead, over blake): the content angle and who it is for.\n"
        "- sasha (Social Lead, over quinn): the channel and the message to lead with.\n\n"
        "Every task, in plan and also, must move the goal, and \"why\" says how for each "
        "department. If a department's usual work does not serve the goal (stores and wholesale "
        "do not grow online sales), choose the part that does - buyers who order online, at "
        "volume - instead of drifting to another channel."
    )
    try:
        data = ask_json(prompt, tokens=1900) or {}
    except Exception as e:
        log.warning(f"site preview: model call failed for {host}: {e}")
        data = {}
    plan_text = data.get("plan") if isinstance(data.get("plan"), dict) else {}
    plan = [{"slug": slug, "name": name, "role": role, "task": str(plan_text.get(slug) or "").strip()}
            for slug, name, role in PLAN_PEOPLE]
    page_text = " ".join([page.get("title") or "", page.get("description") or "",
                          *(page.get("headings") or []), text])
    facts = _verified_facts(data.get("facts"), page_text, page.get("url") or f"https://{host}")
    post = _grounded_post(data.get("first_post"), page_text, facts)
    photo = _photo_choice(data.get("first_post"), len(photos or [])) if post else None
    if post:
        # The post is already on the card above the plan - Quinn's line says where it stands
        # rather than asking for the same post again.
        for p in plan:
            if p["slug"] == "quinn":
                p["task"] = f"First {post['channel']} post drafted - waiting for your approval."
                p["ready"] = True
    return {
        "name": str(data.get("name") or "").strip()[:80],
        "sells": str(data.get("sells") or "").strip()[:220],
        "audience": str(data.get("audience") or "").strip()[:120],
        "plan": [p for p in plan if p["task"]],
        "also": _also(data.get("also")),
        "leads": _lines(data.get("leads"), LEAD_PEOPLE),
        # No figure in the goal the model made up - only ones the founder typed themselves.
        "goal": " ".join(re.sub(r"\d+", lambda m: m.group(0) if m.group(0) in focus else "",
                                str(data.get("goal") or "")).split()).strip(" .")[:80],
        "why": _why(data.get("why")),
        "target": _target(data.get("target")),
        "first_post": post,
        "photo": photo,
    }


def _target(raw) -> dict | None:
    """The goal as something countable - a monthly number, what it counts and who from. A
    proposal the page labels as illustrative, so it is only kept when it is a sane whole
    number with a unit; anything else is dropped rather than shown."""
    if not isinstance(raw, dict):
        return None
    try:
        number = int(raw.get("number"))
    except (TypeError, ValueError):
        return None
    unit = " ".join(str(raw.get("unit") or "").split())[:30]
    audience = [" ".join(str(a).split())[:40] for a in (raw.get("audience") or []) if str(a).strip()][:3]
    if not (1 <= number <= 10000 and unit):
        return None
    # What the estimate assumes - activity the team would do, never a promised rate. A basis
    # with a percentage in it is the model claiming a conversion rate, so it is left out.
    basis = " ".join(str(raw.get("basis") or "").split())[:180]
    if "%" in basis or "percent" in basis.lower():
        basis = ""
    return {"number": number, "unit": unit, "audience": audience, "basis": basis}


def _why(raw) -> dict:
    """One line per department on how its work moves the goal; missing ones are left out."""
    lines = raw if isinstance(raw, dict) else {}
    return {k: " ".join(str(lines.get(k) or "").split())[:140] for k in ("marketing", "sales")
            if str(lines.get(k) or "").strip()}


def clean_focus(raw) -> str:
    """A goal the visitor picked or typed: one line, plain text, short."""
    text = " ".join(re.sub(r"[^\w\s'&,.-]", " ", str(raw or "")).split())
    return text[:80]


def _lines(raw, people: list[tuple[str, str, str]]) -> list[dict]:
    """One line per person the model was asked about, in roster order; empty or runaway
    lines and anyone it was not asked about are left out."""
    lines = raw if isinstance(raw, dict) else {}
    out = []
    for slug, name, role in people:
        task = " ".join(str(lines.get(slug) or "").split())
        if task and len(task) <= 140:
            out.append({"slug": slug, "name": name, "role": role, "task": task})
    return out


def _also(raw) -> list[dict]:
    return _lines(raw, ALSO_PEOPLE)


#: Claims a buyer acts on. In a post they must be backed by the page's own words.
_COMMERCIAL = re.compile(
    r"[$€£₹]|\bfree\b|shipping|\bship\b|deliver|return|refund|exchange|discount|% ?off|\bsale\b|"
    r"price|pricing|offer|guarantee|warranty|trial|coupon|promo", re.I)
#: Never in a promotional post, whatever the page says.
_NEGATIVE = re.compile(
    r"\bdelay|\bwait(?:ing)? times?\b|\blate\b|backorder|out of stock|up to \d+ (?:business )?days", re.I)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_WEB_ADDRESS = re.compile(r"(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:/\S*)?", re.I)


def _verified_facts(raw, page_text: str, source: str) -> list[dict]:
    """Facts whose quote really is on the page, word for word give or take punctuation."""
    from app.services.departments.marketing_setup import _squash
    on_page = _squash(page_text)
    out = []
    for f in raw if isinstance(raw, list) else []:
        if not isinstance(f, dict):
            continue
        quote, claim = str(f.get("quote") or "").strip(), str(f.get("claim") or "").strip()
        q = _squash(quote).strip(" .")
        if len(q) >= 8 and q in on_page and claim:
            out.append({"claim": claim[:120], "quote": quote[:200], "source": source})
    return out


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def _keywords(text: str) -> set[str]:
    return {m.lower().replace(" ", "") for m in _COMMERCIAL.findall(text)}


def _grounded_post(post, page_text: str, facts: list[dict] | None = None) -> dict | None:
    """The post goes out under the visitor's name if they copy it, so it may only say what
    their page says. Any number not on the page drops the post. A sentence making a price,
    offer, shipping, returns or similar claim stays only if a verified quote backs it - every
    number of the sentence in that quote, and a commercial word in common. Anything negative
    (delays, waiting times) is cut whatever the page says."""
    if not isinstance(post, dict):
        return None
    body = str(post.get("text") or "").strip()
    on_page = set(_NUMBER.findall(page_text))
    # Web addresses are not claims: the 2 in "shop at 2girlsgarage.com" is the shop's name.
    if any(n not in on_page for n in _NUMBER.findall(_WEB_ADDRESS.sub(" ", body))):
        return None
    kept, used = [], []
    for s in _sentences(body):
        if _NEGATIVE.search(s):
            continue
        if _COMMERCIAL.search(s):
            # Every number and every commercial word of the sentence has to be in the quotes
            # backing it - "free shipping over $100 and free returns" needs both covered.
            backing = [f for f in facts or [] if all(n in f["quote"] for n in _NUMBER.findall(s))]
            covered = set().union(*(_keywords(f["quote"]) for f in backing)) if backing else set()
            if not backing or not _keywords(s) <= covered:
                continue
            used += [f for f in backing if f not in used]
        kept.append(s)
    text = "\n".join(kept)
    if not 15 <= len(text.split()) <= 140:
        return None
    channel = "Instagram" if "insta" in str(post.get("channel") or "").lower() else "LinkedIn"
    # The picture's line: eight words at most, held to the post's own rules - no number the
    # page does not have, nothing negative, no unbacked offer. Otherwise the page uses the
    # post's opening words.
    headline = " ".join(str(post.get("headline") or "").split()).strip(" .")
    if (len(headline.split()) > 8 or _NEGATIVE.search(headline) or _COMMERCIAL.search(headline)
            or any(n not in on_page for n in _NUMBER.findall(_WEB_ADDRESS.sub(" ", headline)))):
        headline = ""
    return {"channel": channel, "text": text, "facts": used, "headline": headline}


_NOT_A_PICTURE = re.compile(
    r"logo|icon|sprite|badge|payment|flag|avatar|favicon|pixel|tracking|placeholder|\.svg|\.gif", re.I)


_LEGAL_WORDS = re.compile(r"\b(?:llc|inc|ltd|limited|corp|co|pvt|plc|gmbh)\b\.?", re.I)


def _squeezed(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _is_brand_mark(alt: str, page: dict) -> bool:
    """A logo that gave no sign of it in its file name: its alt text says "logo", or is just
    the company's name - the name on its own in the title ("... | Two Girls Garage"), the site
    name, or the domain. A photo is described by what it shows, so "Premium auto parts" under
    the title "Premium Auto Parts Supplier Cincinnati" stays."""
    alt = str(alt or "")
    if re.search(r"\blogo\b", alt, re.I):
        return True
    name = _squeezed(_LEGAL_WORDS.sub(" ", alt))
    if not name:
        return False
    parts = re.split(r"\s[|\-–—:·]\s|[|:]", str(page.get("title") or ""))
    names = {_squeezed(p) for p in parts} | {_squeezed(str(page.get("site_name") or ""))}
    host = _squeezed((urlparse(str(page.get("url") or "")).hostname or "").removeprefix("www.").split(".")[0])
    # The whole domain only: "Bike" on carandbike.com may well be a photo of a bike.
    return name in names or name == host


def _creative_images(page: dict) -> list[str]:
    """Pictures from their own site a post could use - the share image first, then photos.
    Shown for them to choose from; nothing is downloaded or posted."""
    out = []
    for i in page.get("image_candidates") or []:
        url = str(i.get("url") or "")
        if not url.startswith("https://") or i.get("source") == "site icon" or _NOT_A_PICTURE.search(url) \
                or _is_brand_mark(i.get("alt"), page):
            continue
        # Shops serve thumbnails (Shopify's width=300); ask the same CDN for a size a post can use.
        url = re.sub(r"([?&](?:width|w)=)(\d+)(?=&|$)",
                     lambda m: m.group(1) + ("1080" if int(m.group(2)) < 600 else m.group(2)), url)
        if url not in out:
            out.append(url)
    return out[:10]


def _usable_photo(url: str) -> bool:
    """A picture a post could carry: big enough, not a banner strip, and not a logo or flat
    graphic. Measured on real sites - a logo is small or very wide, or mostly transparent with
    few colours; a hero background or icon is a handful of flat colours."""
    from app.services.analytics.site_reader import load_image
    img = load_image(url)
    if img is None:
        return False
    try:
        w, h = img.size
        if w < 400 or h < 300 or not 0.5 <= w / h <= 2.2:
            return False
        small = img.convert("RGBA").resize((64, 64))
        clear = sum(1 for a in small.getchannel("A").getdata() if a < 40) / 4096
        colours = len(small.convert("RGB").quantize(colors=256, method=2).getcolors(4096) or [])
        return colours >= 20 and not (clear > 0.6 and colours < 60)
    except Exception:
        return False


def _photo_choice(post, count: int) -> int | None:
    """The photo the model says shows what its post is about; None when it names none."""
    try:
        i = int((post or {}).get("photo"))
    except (TypeError, ValueError, AttributeError):
        return None
    return i if 0 <= i < count else None


_NOT_WORDS = re.compile(r"^(?:\d+x\d+|[0-9a-f]{6,}|\d+|v|w|q|px|width|height|desktop|mobile|"
                        r"img|image|photo|pdp|left|right|hero|homepage|site|copy|final|large|small)$", re.I)


def photo_hint(url: str, page: dict) -> str:
    """What a photo seems to show, for the model to match a post to: its alt text when the
    site wrote one, else the words of its file name (RE_Himalayan_750_Specifications.png ->
    "RE Himalayan Specifications") - never the picture itself, which is not sent anywhere."""
    from urllib.parse import unquote
    bare = url.split("?")[0]
    for c in page.get("image_candidates") or []:
        if str(c.get("url", "")).split("?")[0] == bare and str(c.get("alt") or "").strip():
            return " ".join(str(c["alt"]).split())[:80]
    names = re.findall(r"([^/=?&]+)\.(?:jpe?g|png|webp|avif)", unquote(unquote(url)), re.I)
    words = [w for w in re.split(r"[\s_\-+.,]+", names[-1] if names else "")
             if w and not _NOT_WORDS.match(w)]
    return " ".join(words)[:80] or "no description"


def _photos(page: dict) -> list[str]:
    """The candidates that are real photos, checked in parallel, in the site's own order."""
    from concurrent.futures import ThreadPoolExecutor
    urls = _creative_images(page)
    if not urls:
        return []
    with ThreadPoolExecutor(max_workers=6) as pool:
        keep = list(pool.map(_usable_photo, urls))
    return [u for u, ok in zip(urls, keep) if ok][:6]


def _brand(page: dict, base: str) -> dict:
    """Their logo and colour, so the card reads as theirs. Only https pictures (the page is
    https), and no colour so pale it would vanish on the card."""
    icons = [i["url"] for i in page.get("image_candidates") or []
             if i.get("source") == "site icon" and str(i.get("url", "")).startswith("https://")]
    # Apple touch icons are the big square ones; a plain favicon is often 16px.
    icons.sort(key=lambda u: ("apple" not in u.lower(), ".ico" in u.lower()))
    color = (page.get("theme_color") or "").strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", color):
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
        if 0.2126 * r + 0.7152 * g + 0.0722 * b > 225:
            color = ""
    else:
        color = ""
    return {"logo": icons[0] if icons else base + "/favicon.ico", "color": color,
            "site_name": (page.get("site_name") or "").strip()[:80]}


_THIN_WORDS = 120


def _with_indexed_text(page: dict, host: str) -> dict:
    """A homepage built in the browser (a client-side Next.js or React app) arrives nearly
    empty - its words are fetched after load, not even in the framework's data in the HTML.
    Search engines render JavaScript when they index, so one search limited to the site's own
    domain returns its words as indexed. Only for a thin page, once per site (the read is
    cached), and the text is still only the site's own - nothing from any other domain."""
    words = sum(len(b.split()) for b in page.get("text_blocks") or [])
    if words >= _THIN_WORDS:
        return page
    try:
        from app.core.tavily_client import web_search
        results = web_search(host, max_results=5, depth="basic", include_domains=[host]) or []
    except Exception as e:
        log.info(f"site preview: no indexed text for {host}: {e}")
        return page
    borrowed = [" ".join(str(r.get("content") or "").split())[:600] for r in results
                if site_host(str(r.get("url") or "")) == host and str(r.get("content") or "").strip()]
    if not borrowed:
        return page
    return {**page, "text_blocks": [*(page.get("text_blocks") or []), *borrowed], "indexed_text": True}


def _read(host: str) -> dict:
    """The homepage. A site that refuses the plain request gets one more, from a bot that says
    who it is - and if it refuses that too, we say so rather than dress up as a browser.
    A host that does not answer at all gets one try at www."""
    from app.services.content.web_content_service import _POLITE_UA
    page: dict = {}
    for url in ("https://" + host, "https://www." + host):
        for headers in (None, {"User-Agent": _POLITE_UA}):
            page = site_reader.read_site(url, max_blocks=40, headers=headers)
            if page.get("success"):
                return page
            if not any(f"returned {code}" in str(page.get("error")) for code in (401, 403, 429)):
                break
        if "could not load" not in str(page.get("error")):
            return page
    return page


def preview(website: str, focus: str = "") -> dict:
    """{"domain", "name", "sells", "audience", "goal", "why", "logo", "color", "checks", "plan",
    "also", "first_post", "images", "focus"} or {"error"}. A focus re-plans the same read of
    the site around the goal the visitor chose."""
    host = site_host(website)
    if not host:
        return {"error": "That does not look like a website address - try yourcompany.com"}
    focus = clean_focus(focus)
    hit = cached(host, focus)
    if hit:
        return hit
    read = _pages.get(host)
    if read and time.time() - read[0] < _CACHE_SECONDS:
        site = read[1]
    else:
        page = _read(host)
        if not page.get("success"):
            # Refused, too big, down or misspelled all leave the visitor with the same two moves.
            log.info(f"site preview: could not read {host}: {page.get('error')}")
            return {"error": f"We could not read {host} from here. Check the address, or sign up "
                             "and Alex will ask you about the business instead."}
        final = urlparse(page.get("url") or "https://" + host)
        base = f"{final.scheme}://{final.netloc}"
        # Checks first: they report the homepage as served, before any words are borrowed.
        checks = _checks(page, base)
        page = _with_indexed_text(page, host)
        site = {"page": page, "checks": checks, "brand": _brand(page, base), "images": _photos(page)}
        _pages[host] = (time.time(), site)
    page, checks, brand = site["page"], site["checks"], site["brand"]
    failing = [c["note"] for c in checks if not c["ok"] and not c.get("optional")]
    images = list(site.get("images") or [])
    business = _read_business(page, host, failing, focus, [photo_hint(u, page) for u in images])
    photo = business.pop("photo", None)
    # The photo that shows what the post is about goes first. With none, image_fits is false
    # and the page leads with the design card rather than an unrelated product.
    if photo is not None:
        images.insert(0, images.pop(photo))
    result = {"domain": host, **business, "name": business["name"] or brand["site_name"] or host,
              "logo": brand["logo"], "color": brand["color"], "checks": checks, "focus": focus,
              "images": images, "image_fits": photo is not None}
    # A failed model call leaves an empty plan - not worth keeping for a day.
    if result["plan"]:
        _cache[_key(host, focus)] = (time.time(), result)
    return result
