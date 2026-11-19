"""
Social Research Service - YouTube transcripts and Reddit discussion, for the analyst.

YouTube needs no key: it reads the video's caption track. Reddit does - Reddit closed
its anonymous JSON endpoint (returns 403 to servers), so this uses Reddit's official
app-only OAuth (a free "script" app: client id + secret). Without those credentials the
Reddit tools say so plainly rather than pretending.
"""

from __future__ import annotations

import re
import time
from urllib.parse import urlparse, parse_qs

import httpx

from app.core.config import REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET
from app.core.logger import get_logger

log = get_logger(__name__)

_MAX_TRANSCRIPT = 40_000
_UA = "AgentraResearchBot/1.0 (research assistant; +https://agentra.live/bot)"


# ── YouTube ──────────────────────────────────────────────────────────────────

def _video_id(url_or_id: str) -> str | None:
    """Pull the 11-char video id out of any YouTube URL form, or accept a bare id."""
    s = (url_or_id or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return s
    try:
        p = urlparse(s)
    except Exception:
        return None
    host = (p.hostname or "").lower().removeprefix("www.")
    if host == "youtu.be":
        vid = p.path.lstrip("/").split("/")[0]
        return vid if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else None
    if host in ("youtube.com", "m.youtube.com", "music.youtube.com"):
        if p.path == "/watch":
            vid = (parse_qs(p.query).get("v") or [""])[0]
            return vid if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else None
        m = re.match(r"/(?:shorts|embed|v)/([A-Za-z0-9_-]{11})", p.path)
        if m:
            return m.group(1)
    return None


def youtube_transcript(url_or_id: str) -> dict:
    """Fetch a YouTube video's transcript (caption track). No API key required."""
    vid = _video_id(url_or_id)
    if not vid:
        return {"success": False, "error": "that doesn't look like a YouTube video URL"}
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        from youtube_transcript_api._errors import (
            TranscriptsDisabled, NoTranscriptFound, VideoUnavailable,
        )
    except Exception as e:
        return {"success": False, "error": f"transcript library unavailable: {e}"}

    try:
        fetched = YouTubeTranscriptApi().fetch(vid)
    except TranscriptsDisabled:
        return {"success": False, "error": "this video has captions disabled - no transcript to read"}
    except NoTranscriptFound:
        return {"success": False, "error": "no transcript is available for this video"}
    except VideoUnavailable:
        return {"success": False, "error": "the video is unavailable (private, deleted, or region-locked)"}
    except Exception as e:
        return {"success": False, "error": f"couldn't get the transcript: {e}"}

    segments = list(fetched)
    text = " ".join((getattr(s, "text", "") or "").strip() for s in segments).strip()
    text = re.sub(r"\s+", " ", text)
    if not text:
        return {"success": False, "error": "the transcript came back empty"}
    duration = 0.0
    try:
        last = segments[-1]
        duration = float(getattr(last, "start", 0)) + float(getattr(last, "duration", 0))
    except Exception:
        pass
    return {
        "success": True,
        "video_id": vid,
        "segments": len(segments),
        "duration_seconds": int(duration),
        "text": text[:_MAX_TRANSCRIPT],
        "truncated": len(text) > _MAX_TRANSCRIPT,
    }


# ── Reddit ───────────────────────────────────────────────────────────────────

_reddit_token: dict = {"value": None, "expires": 0.0}


def _reddit_configured() -> bool:
    return bool(REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET)


def _reddit_token_get() -> str | None:
    """App-only OAuth token (client-credentials). Cached until it expires."""
    if not _reddit_configured():
        return None
    if _reddit_token["value"] and time.time() < _reddit_token["expires"] - 30:
        return _reddit_token["value"]
    try:
        resp = httpx.post(
            "https://www.reddit.com/api/v1/access_token",
            data={"grant_type": "client_credentials"},
            auth=(REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET),
            headers={"User-Agent": _UA},
            timeout=20,
        )
        if resp.status_code >= 400:
            log.error(f"Reddit token error {resp.status_code}: {resp.text[:120]}")
            return None
        data = resp.json()
        _reddit_token["value"] = data.get("access_token")
        _reddit_token["expires"] = time.time() + float(data.get("expires_in") or 3600)
        return _reddit_token["value"]
    except Exception as e:
        log.error(f"Reddit token fetch failed: {e}")
        return None


def _reddit_get(path: str, params: dict) -> tuple[dict | None, str | None]:
    token = _reddit_token_get()
    if not token:
        return None, "not_configured"
    try:
        resp = httpx.get(
            f"https://oauth.reddit.com{path}",
            params=params,
            headers={"Authorization": f"Bearer {token}", "User-Agent": _UA},
            timeout=25,
        )
        if resp.status_code >= 400:
            return None, f"Reddit API {resp.status_code}"
        return resp.json(), None
    except Exception as e:
        return None, f"Reddit request failed: {e}"


_NEEDS_SETUP = {
    "success": False,
    "needs_setup": True,
    "error": (
        "Reddit isn't set up. Reddit now requires an app for API access - create a free "
        "'script' app at reddit.com/prefs/apps and set REDDIT_CLIENT_ID and "
        "REDDIT_CLIENT_SECRET in the backend .env. (YouTube and web/PDF research work "
        "without this.)"
    ),
}


def _reddit_search_via_web(query: str, subreddit: str = "") -> dict:
    """Fallback when the Reddit API isn't set up (or reddit.com is network-blocked):
    surface real Reddit threads through the web-search index, which crawls Reddit
    independently. No live scores/comment trees, but real posts + snippets + links."""
    try:
        from app.core.tavily_client import web_search
    except Exception as e:
        return {"success": False, "error": f"web search unavailable: {e}"}
    sub = (subreddit or "").strip().lstrip("r/").strip("/")
    scope = f" subreddit:{sub}" if sub else ""
    hits = web_search(f"{query}{scope} site:reddit.com", max_results=12) or []
    if not hits:
        # An empty answer from a search that was refused is not "no threads exist": say why.
        from app.core.tavily_client import unavailable_reason
        why = unavailable_reason()
        if why:
            return {"success": False, "error": why}
    posts = []
    for h in hits:
        url = h.get("url") or ""
        if "reddit.com" not in url or "/comments/" not in url:
            continue
        posts.append({
            "title": (h.get("title") or "").replace(" : r/", " - r/").strip(),
            "url": url,
            "snippet": (h.get("content") or "")[:300],
            "score": None,        # not available without the API
            "comments": None,
        })
    return {
        "success": True, "query": query, "subreddit": sub or None,
        "posts": posts[:10], "via": "web_index",
        "note": ("Found via the web index (Reddit API not set up) - these are real "
                 "threads, but without live vote/comment counts.")
        if posts else "No Reddit threads found in the web index for this query.",
    }


def reddit_search(query: str, subreddit: str = "", sort: str = "relevance",
                  limit: int = 10) -> dict:
    """Search Reddit posts. Optionally scope to a subreddit. Returns posts with scores.

    Uses Reddit's API when configured (live scores + comment counts); otherwise falls
    back to the web index so it still works when reddit.com is blocked or unset up.
    """
    if not _reddit_configured():
        return _reddit_search_via_web(query, subreddit)
    sub = (subreddit or "").strip().lstrip("r/").strip("/")
    path = f"/r/{sub}/search" if sub else "/search"
    params = {"q": query, "sort": sort, "limit": min(int(limit or 10), 25),
              "type": "link", "raw_json": 1}
    if sub:
        params["restrict_sr"] = "true"
    data, err = _reddit_get(path, params)
    if err == "not_configured":
        return dict(_NEEDS_SETUP)
    if err or not data:
        return {"success": False, "error": err or "no data from Reddit"}
    posts = []
    for c in (data.get("data", {}).get("children") or []):
        d = c.get("data", {})
        posts.append({
            "title": d.get("title"),
            "subreddit": d.get("subreddit_name_prefixed"),
            "score": d.get("score"),
            "comments": d.get("num_comments"),
            "url": f"https://reddit.com{d.get('permalink', '')}",
            "snippet": (d.get("selftext") or "")[:300],
            "created_utc": d.get("created_utc"),
        })
    if not posts:
        return {"success": True, "query": query, "posts": [],
                "note": "no matching Reddit posts found"}
    return {"success": True, "query": query, "subreddit": sub or None, "posts": posts}


def reddit_thread(url: str, top_comments: int = 15) -> dict:
    """Read a Reddit thread: the post plus its top comments."""
    if not _reddit_configured():
        return dict(_NEEDS_SETUP)
    try:
        path = urlparse(url).path
    except Exception:
        return {"success": False, "error": "malformed Reddit URL"}
    if "/comments/" not in path:
        return {"success": False, "error": "that isn't a Reddit thread URL (needs /comments/…)"}
    data, err = _reddit_get(path.rstrip("/") + ".json",
                            {"limit": min(int(top_comments or 15), 50), "raw_json": 1})
    if err == "not_configured":
        return dict(_NEEDS_SETUP)
    if err or not data or not isinstance(data, list):
        return {"success": False, "error": err or "no data from Reddit"}
    try:
        post = data[0]["data"]["children"][0]["data"]
    except (KeyError, IndexError):
        return {"success": False, "error": "couldn't read the thread"}
    comments = []
    try:
        for c in data[1]["data"]["children"]:
            d = c.get("data", {})
            body = (d.get("body") or "").strip()
            if body and d.get("author") != "AutoModerator":
                comments.append({"author": d.get("author"), "score": d.get("score"),
                                 "text": body[:600]})
            if len(comments) >= top_comments:
                break
    except (KeyError, IndexError):
        pass
    return {
        "success": True,
        "title": post.get("title"),
        "subreddit": post.get("subreddit_name_prefixed"),
        "score": post.get("score"),
        "num_comments": post.get("num_comments"),
        "body": (post.get("selftext") or "")[:2000],
        "top_comments": comments,
        # A thread that takes no replies is not one to draft for.
        "locked": bool(post.get("locked")),
        "archived": bool(post.get("archived")),
        "created_utc": post.get("created_utc"),
    }
