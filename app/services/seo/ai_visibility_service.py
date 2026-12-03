"""Does each AI answer engine name this company when a buyer asks it a question?

Gia's other GEO tools read our own pages and say whether they are BUILT to be cited. That
answers the wrong question for a founder, who wants to know whether ChatGPT recommends
them or a competitor. This asks the engines directly - the same question, the way a buyer
types it, no system prompt - and records, per answer: were we named, where in the list,
which competitors were named, and which pages the engine cited.

One engine per provider key. An engine whose key is not set is reported as not connected
and skipped, never guessed at: "ChatGPT: 0%" from an engine we never asked would be the
most damaging number this tool could print.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlparse

import app.core.config  # noqa: F401 - loads .env; the engine keys are read from os.environ
from app.core.http_client import get_client
from app.core.logger import get_logger

log = get_logger(__name__)

_TIMEOUT = 90

# Models are overridable because the point is to ask what buyers are actually using,
# and that moves faster than this file.
_OPENAI_MODEL = os.getenv("GEO_OPENAI_MODEL", "gpt-5-mini")
_CLAUDE_MODEL = os.getenv("GEO_CLAUDE_MODEL", "claude-opus-5-5")
_PERPLEXITY_MODEL = os.getenv("GEO_PERPLEXITY_MODEL", "sonar")
_GROK_MODEL = os.getenv("GEO_GROK_MODEL", "grok-4.3")
_DEEPSEEK_MODEL = os.getenv("GEO_DEEPSEEK_MODEL", "deepseek-chat")


def _gemini_model() -> str:
    from app.core.gemini_client import GEMINI_MODEL
    return os.getenv("GEO_GEMINI_MODEL", GEMINI_MODEL)


def _post(url: str, **kw):
    """POST with patience for rate limits. Grounded search calls are throttled hard (Gemini
    answered one question and refused three at once), so a 429 or 503 waits and retries
    instead of turning into a missing answer. A used-up quota or credit balance is not a
    rate limit - no amount of waiting fixes it - so that returns at once."""
    for wait in (2, 6, 15, None):
        r = get_client().post(url, timeout=_TIMEOUT, **kw)
        if r.status_code not in (429, 503) or wait is None:
            return r
        if re.search(r"quota|credits|spending limit|billing", r.text[:600], re.I):
            return r
        try:
            wait = max(wait, min(int(r.headers.get("retry-after") or 0), 30))
        except ValueError:
            pass
        time.sleep(wait)
    return r


def _answer(text: str, cited: list[str], web: bool) -> dict:
    return {"text": (text or "").strip(), "cited": [u for u in dict.fromkeys(cited) if u], "web": web}


# ── One function per engine: question in, {text, cited urls, web} out ────────────────

def _ask_chatgpt(q: str) -> dict:
    r = _post(
        "https://api.openai.com/v1/responses",
        headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
        json={"model": _OPENAI_MODEL, "input": q, "tools": [{"type": "web_search"}]})
    r.raise_for_status()
    text, cited = [], []
    for item in r.json().get("output") or []:
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if part.get("type") == "output_text":
                text.append(part.get("text") or "")
                cited += [a.get("url") for a in part.get("annotations") or []
                          if a.get("type") == "url_citation"]
    return _answer("\n".join(text), cited, True)


def _ask_claude(q: str) -> dict:
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=_TIMEOUT)
    messages = [{"role": "user", "content": q}]
    text, cited = [], []
    # A search-heavy turn can pause; resuming once is enough for a single question.
    for _ in range(2):
        resp = client.beta.messages.create(
            model=_CLAUDE_MODEL, max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 3}],
            messages=messages)
        if resp.stop_reason == "refusal":
            raise RuntimeError("Claude declined the question")
        for block in resp.content:
            if block.type == "text":
                text.append(block.text)
                cited += [getattr(c, "url", None) for c in (block.citations or [])]
            elif block.type == "web_search_tool_result" and isinstance(block.content, list):
                cited += [getattr(res, "url", None) for res in block.content]
        if resp.stop_reason != "pause_turn":
            break
        messages = messages + [{"role": "assistant", "content": resp.content}]
    return _answer("".join(text), cited, True)


def _ask_perplexity(q: str) -> dict:
    r = _post(
        "https://api.perplexity.ai/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['PERPLEXITY_API_KEY']}"},
        json={"model": _PERPLEXITY_MODEL, "messages": [{"role": "user", "content": q}]})
    r.raise_for_status()
    d = r.json()
    cited = list(d.get("citations") or []) + [s.get("url") for s in d.get("search_results") or []]
    return _answer(d["choices"][0]["message"]["content"], cited, True)


def _ask_gemini(q: str) -> dict:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{_gemini_model()}:generateContent"
    headers = {"x-goog-api-key": os.environ["GEMINI_API_KEY"]}
    body = {"contents": [{"parts": [{"text": q}]}]}
    r = _post(url, headers=headers, json={**body, "tools": [{"google_search": {}}]})
    web = r.status_code < 400
    if not web:
        # Search grounding has its own quota, and runs out while plain answers still work.
        # What Gemini says from memory is still worth recording, marked as such.
        log.info(f"gemini search grounding unavailable ({r.status_code}); asking without search")
        r = _post(url, headers=headers, json=body)
    r.raise_for_status()
    cand = (r.json().get("candidates") or [{}])[0]
    text = "".join(p.get("text") or "" for p in (cand.get("content") or {}).get("parts") or [])
    # Grounding URIs are Google redirect links; the chunk title carries the real domain.
    chunks = (cand.get("groundingMetadata") or {}).get("groundingChunks") or []
    cited = [("https://" + w["title"]) if "." in (w.get("title") or "") else w.get("uri")
             for w in (c.get("web") or {} for c in chunks)]
    return _answer(text, cited, web)


def _ask_grok(q: str) -> dict:
    key = os.environ["XAI_API_KEY"]
    r = _post(
        "https://api.x.ai/v1/responses", headers={"Authorization": f"Bearer {key}"},
        json={"model": _GROK_MODEL, "input": q, "tools": [{"type": "web_search"}]})
    if r.status_code < 400:
        text, cited = [], []
        for item in r.json().get("output") or []:
            if item.get("type") != "message":
                continue
            for part in item.get("content") or []:
                if part.get("type") == "output_text":
                    text.append(part.get("text") or "")
                    cited += [a.get("url") for a in part.get("annotations") or []]
        return _answer("\n".join(text), cited, True)
    # Search unavailable on this account or model: still worth knowing what Grok says
    # from what it already knows, and the row says plainly that no search ran.
    log.info(f"grok web search unavailable ({r.status_code}); asking without search")
    r = _post(
        "https://api.x.ai/v1/chat/completions", headers={"Authorization": f"Bearer {key}"},
        json={"model": _GROK_MODEL, "messages": [{"role": "user", "content": q}]})
    r.raise_for_status()
    return _answer(r.json()["choices"][0]["message"]["content"], [], False)


def _ask_deepseek(q: str) -> dict:
    r = _post(
        "https://api.deepseek.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['DEEPSEEK_API_KEY']}"},
        json={"model": _DEEPSEEK_MODEL, "messages": [{"role": "user", "content": q}]})
    r.raise_for_status()
    return _answer(r.json()["choices"][0]["message"]["content"], [], False)


# name, env key, asker. DeepSeek has no search: it shows what a model remembers about
# the company from training, which is its own useful signal.
ENGINES = [
    ("ChatGPT", "OPENAI_API_KEY", _ask_chatgpt),
    ("Claude", "ANTHROPIC_API_KEY", _ask_claude),
    ("Perplexity", "PERPLEXITY_API_KEY", _ask_perplexity),
    ("Gemini", "GEMINI_API_KEY", _ask_gemini),
    ("Grok", "XAI_API_KEY", _ask_grok),
    ("DeepSeek", "DEEPSEEK_API_KEY", _ask_deepseek),
]


def connected_engines() -> tuple[list[str], list[str]]:
    on = [n for n, k, _ in ENGINES if os.getenv(k)]
    return on, [n for n, k, _ in ENGINES if not os.getenv(k)]


# ── Reading an answer ───────────────────────────────────────────────────────────

def _host(url: str) -> str:
    h = (urlparse(url if "://" in url else "https://" + url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def _pattern(names: list[str]) -> re.Pattern | None:
    names = [n.strip() for n in names if n and len(n.strip()) >= 3]
    if not names:
        return None
    return re.compile(r"(?<![\w-])(" + "|".join(re.escape(n) for n in names) + r")(?![\w-])", re.I)


def read_answer(ans: dict, brands: dict[str, list[str]], our: str) -> dict:
    """Which brands an answer names, in the order it names them, and which pages it cites.
    `brands` maps a display name to the strings that count as naming it."""
    text = ans["text"]
    first = {}
    for brand, names in brands.items():
        p = _pattern(names)
        m = p.search(text) if p else None
        if m:
            first[brand] = m.start()
    order = sorted(first, key=first.get)
    hosts = [_host(u) for u in ans["cited"]]
    return {
        "mentioned": our in first,
        "position": order.index(our) + 1 if our in first else None,
        "named": order,
        "cited_hosts": list(dict.fromkeys(h for h in hosts if h)),
    }


# ── The scan ───────────────────────────────────────────────────────────────────

def scan(questions: list[str], our_name: str, our_domain: str,
         competitors: list[str], *, workers: int = 8) -> dict:
    on, off = connected_engines()
    our_label = _host(our_domain).split(".")[0] if our_domain else ""
    brands = {our_name: [our_name, our_label, _host(our_domain)]}
    for c in competitors:
        c = c.strip()
        if c:
            brands[c] = [c, _host(c)] if "." in c else [c]

    jobs = [(q, name, fn) for q in questions for name, key, fn in ENGINES if name in on]
    # Two calls in flight per engine at most: enough to finish a 15-question scan in a few
    # minutes, few enough that one provider's rate limit is not hit by our own burst.
    gates = {name: threading.Semaphore(2) for name in on}

    def run(job):
        q, name, fn = job
        try:
            with gates[name]:
                ans = fn(q)
            return {"question": q, "engine": name, "web": ans["web"],
                    **read_answer(ans, brands, our_name),
                    "excerpt": ans["text"][:400],
                    "_text": ans["text"][:3000]}           # for reading out every brand named; never stored or shown
        except Exception as e:
            log.warning(f"ai visibility: {name} failed on {q[:50]!r}: {str(e)[:160]}")
            return {"question": q, "engine": name, "error": str(e)[:160]}

    with ThreadPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(run, jobs))
    ok = [r for r in rows if "error" not in r]
    our_host = _host(our_domain) if our_domain else ""

    engines = {}
    for name in on:
        got = [r for r in ok if r["engine"] == name]
        if not got:
            engines[name] = {"answered": 0, "failed": sum(1 for r in rows if r["engine"] == name)}
            continue
        hits = [r for r in got if r["mentioned"]]
        engines[name] = {
            "answered": len(got),
            "failed": sum(1 for r in rows if r["engine"] == name and "error" in r),
            "web_search": any(r["web"] for r in got),
            "mention_rate": round(100 * len(hits) / len(got)),
            "avg_position": (round(sum(r["position"] for r in hits) / len(hits), 1) if hits else None),
            "our_site_cited": sum(1 for r in got if our_host and our_host in r["cited_hosts"]),
        }

    # Share of voice: of all the times any tracked brand was named, how often it was each.
    counts = {b: sum(1 for r in ok if b in r["named"]) for b in brands}
    total = sum(counts.values()) or 1
    share = {b: round(100 * n / total) for b, n in sorted(counts.items(), key=lambda kv: -kv[1])}

    # Gaps: questions where engines answered with a competitor and without us, worst first.
    gaps = []
    for q in questions:
        got = [r for r in ok if r["question"] == q]
        if not got or any(r["mentioned"] for r in got):
            continue
        rivals = {}
        for r in got:
            for b in r["named"]:
                if b != our_name:
                    rivals[b] = rivals.get(b, 0) + 1
        if rivals:
            gaps.append({"question": q, "engines": len(got),
                         "competitors_named": sorted(rivals, key=lambda b: -rivals[b])})
    gaps.sort(key=lambda g: -len(g["competitors_named"]))

    hosts = {}
    for r in ok:
        for h in r["cited_hosts"]:
            hosts[h] = hosts.get(h, 0) + 1
    return {
        "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "questions": len(questions), "engines_connected": on, "engines_not_connected": off,
        "engines": engines, "share_of_voice": share, "gaps": gaps,
        "top_cited_sites": sorted(hosts.items(), key=lambda kv: -kv[1])[:10],
        "answers": rows,
    }


def snapshot(result: dict) -> str:
    """The part of a scan worth comparing next week, as stored JSON."""
    return json.dumps({
        "ran_at": result["ran_at"], "questions": result["questions"],
        "mention_rate": {e: v.get("mention_rate") for e, v in result["engines"].items()
                         if v.get("answered")},
        "share_of_voice": result["share_of_voice"],
    })


# ── AI crawler access ───────────────────────────────────────────────────────────

# Grouped by what being blocked costs: answer-time fetches and search indexes decide
# whether you can be cited at all; training crawlers only decide what models learn later.
AI_CRAWLERS = [
    ("OAI-SearchBot", "ChatGPT search"), ("ChatGPT-User", "ChatGPT browsing"),
    ("GPTBot", "OpenAI training"),
    ("Claude-SearchBot", "Claude search"), ("Claude-User", "Claude browsing"),
    ("ClaudeBot", "Anthropic training"),
    ("PerplexityBot", "Perplexity search"), ("Perplexity-User", "Perplexity browsing"),
    ("Google-Extended", "Gemini training"), ("Applebot-Extended", "Apple AI training"),
    ("CCBot", "Common Crawl"),
]


def _robots_groups(txt: str) -> list[tuple[list[str], list[tuple[str, str]]]]:
    groups, agents, rules, last_was_agent = [], [], [], False
    for raw in txt.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        k, v = (s.strip() for s in line.split(":", 1))
        k = k.lower()
        if k == "user-agent":
            if not last_was_agent and agents:
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(v.lower())
            last_was_agent = True
        elif k in ("allow", "disallow"):
            rules.append((k, v))
            last_was_agent = False
    if agents:
        groups.append((agents, rules))
    return groups


def root_blocked(robots: str, agent: str) -> bool:
    """Is the homepage off-limits to this agent? Its own group wins over `*`, as crawlers
    apply it; within a group the longest matching rule wins, Allow on a tie."""
    groups = _robots_groups(robots)
    mine = [r for a, r in groups if agent.lower() in a]
    rules = [x for r in mine for x in r] or [x for a, r in groups if "*" in a for x in r]
    best = None
    for kind, path in rules:
        if path and "/".startswith(path.rstrip("*$")):
            if best is None or len(path) > len(best[1]) or (len(path) == len(best[1]) and kind == "allow"):
                best = (kind, path)
    return bool(best and best[0] == "disallow")


def crawler_check(site: str) -> dict:
    base = site if site.startswith("http") else "https://" + site
    base = f"{urlparse(base).scheme}://{urlparse(base).netloc}"
    c = get_client()
    headers = {"User-Agent": "Mozilla/5.0 (compatible; Zavorik-SEO/1.0)"}
    try:
        rr = c.get(base + "/robots.txt", headers=headers, timeout=15, follow_redirects=True)
        robots = rr.text if rr.status_code == 200 else ""
    except Exception:
        robots = ""
    try:
        lr = c.get(base + "/llms.txt", headers=headers, timeout=15, follow_redirects=True)
        llms = lr.status_code == 200 and "<html" not in lr.text[:500].lower() and len(lr.text.strip()) > 20
    except Exception:
        llms = False
    # Most AI crawlers do not run JavaScript, so a page whose text only exists after
    # hydration is a blank page to them.
    try:
        hr = c.get(base, headers=headers, timeout=15, follow_redirects=True)
        body = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", hr.text)
        words = len(re.sub(r"<[^>]+>", " ", body).split())
    except Exception:
        words = None
    return {
        "site": base, "robots_found": bool(robots), "llms_txt": llms,
        "homepage_words_without_js": words,
        "crawlers": [{"agent": a, "purpose": p, "blocked": root_blocked(robots, a) if robots else False}
                     for a, p in AI_CRAWLERS],
    }
