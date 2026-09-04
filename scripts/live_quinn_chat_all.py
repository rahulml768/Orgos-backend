"""Run the 50 Quinn cases through live chat — the same SSE path the UI uses.

Alex routes, specialists run, we record who worked and what came back.
Does not publish. Does not store credentials (ORGOS_TEST_EMAIL / ORGOS_TEST_PASSWORD).

  venv/Scripts/python.exe scripts/live_quinn_chat_all.py
  venv/Scripts/python.exe scripts/live_quinn_chat_all.py --limit 2
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from live_quinn_50 import CASES, Case, _ok  # noqa: E402

BASE = os.environ.get("ORGOS_API", "http://127.0.0.1:8000/api/v1")
OUT = os.path.join(os.path.dirname(__file__), "_quinn_chat_results.json")

# Visual team jobs routinely take >90s. Wall clock per turn.
WALL_S = int(os.environ.get("ORGOS_CHAT_WALL", "210"))


def _api_json(path: str, token: str | None, payload=None, timeout=30):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        BASE + path, data=data, headers=headers,
        method="GET" if payload is None else "POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _read_token_file() -> str:
    for p in (
        os.environ.get("ORGOS_TEST_TOKEN_FILE") or "",
        os.path.join(os.path.dirname(__file__), "_live_token.txt"),
        os.path.join(os.getcwd(), "_live_token.txt"),
    ):
        if p and os.path.isfile(p):
            return open(p, encoding="utf-8").read().strip()
    return ""


def login() -> str:
    token = (os.environ.get("ORGOS_TEST_TOKEN") or "").strip() or _read_token_file()
    if not token:
        email = os.environ.get("ORGOS_TEST_EMAIL") or ""
        password = os.environ.get("ORGOS_TEST_PASSWORD") or ""
        if not email or not password:
            sys.exit(
                "Set ORGOS_TEST_TOKEN, or ORGOS_TEST_EMAIL and ORGOS_TEST_PASSWORD"
            )
        body = _api_json("/auth/login", None, {"email": email, "password": password})
        inner = body.get("data") or body
        token = inner.get("access_token") or ""
        if not token:
            sys.exit(f"login failed: {json.dumps(body)[:400]}")
    me = _api_json("/auth/me", token)
    profile = (me.get("data") or me)
    ws = profile.get("active_workspace") or profile.get("session") or {}
    name = (
        (ws.get("companies") or {}).get("name")
        or ws.get("company_name")
        or "?"
    )
    cid = ws.get("active_company_id") or ws.get("company_id")
    print(f"login ok  company={name}  id={cid}", flush=True)
    return token


def _new_session(token: str) -> str:
    body = _api_json("/chat/sessions", token, {})
    inner = body.get("data") or body
    sid = inner.get("id") or inner.get("session_id")
    if not sid:
        raise RuntimeError(f"no session id: {json.dumps(body)[:300]}")
    return sid


def _role_key(text: str) -> str:
    t = (text or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "social_media_manager": "social_media_manager",
        "social_manager": "social_media_manager",
        "quinn": "social_media_manager",
        "content_writer": "content_writer",
        "blake": "content_writer",
        "creative_designer": "creative_designer",
        "jordan": "creative_designer",
        "demand_gen_specialist": "demand_gen_specialist",
        "sage": "demand_gen_specialist",
        "seo_specialist": "seo_specialist",
        "reese": "seo_specialist",
        "brand_strategist": "brand_strategist",
        "bo": "brand_strategist",
        "research_analyst": "research_analyst",
        "rio": "research_analyst",
        "meta_ads_manager": "meta_ads_manager",
        "mia": "meta_ads_manager",
        "presentation_specialist": "presentation_specialist",
        "talent_acquisition_specialist": "talent_acquisition_specialist",
        "hr_director": "hr_director",
        "harper": "hr_director",
        "marketing_director": "marketing_director",
        "taylor": "marketing_director",
        "marketing": "marketing_director",
        "marketing_team": "marketing_director",
        "marketing_department": "marketing_director",
    }
    return aliases.get(t, t)


def _collect_who(status: list[str], orch: list[dict], actions: list[dict]) -> list[str]:
    who: list[str] = []
    seen: set[str] = set()

    def add(raw: str):
        k = _role_key(raw)
        if not k or k in ("alex", "chief_of_staff") or k in seen:
            return
        seen.add(k)
        who.append(k)

    for s in status:
        m = re.search(r"handing off to (.+)$", s, re.I)
        if m:
            add(m.group(1))
    for ev in orch:
        add(str(ev.get("role") or ""))
        add(str(ev.get("agent") or ""))
    for a in actions:
        add(str(a.get("agent") or ""))
        add(str(a.get("role") or ""))
        dept = str(a.get("department") or "")
        if dept and "marketing" in dept.lower():
            add("marketing_director")
        for d in a.get("delegations") or []:
            add(str(d.get("to") or d.get("name") or d.get("role") or ""))
    return who


def _infer_route(status: list[str], orch: list[dict], actions: list[dict],
                 reply: str, who: list[str]) -> tuple[str, str | None]:
    """Best-effort reconstruction of what Alex actually did this turn."""
    types = [str(a.get("type") or "") for a in actions]
    blob = " ".join(types).lower() + " " + (reply or "").lower()
    if any("hire_terms" in t or t == "ask_hire_track" for t in types) \
            or "human or an ai" in blob or "hire track" in blob:
        return "ask_hire_track", None
    if any("workflow" in t for t in types):
        return "propose_workflow", None
    fmt = ("image" in blob and "video" in blob and ("carousel" in blob or "text" in blob)) \
        or "which format" in blob or "text-only, image" in blob \
        or "image, video, carousel" in blob
    if fmt or any("ask_media" in t or "needs_clarification" in t for t in types):
        # Hire / ads clarifications are not media format.
        if "linkedin" in blob or "instagram" in blob or "format" in blob or "carousel" in blob:
            return "ask_media", None
    if who:
        # First specialist Alex handed to (skip generic marketing_director if others exist)
        specs = [w for w in who if w not in ("marketing_director",)]
        if specs:
            return "delegate", specs[0]
        return "delegate", None
    for s in status:
        if "handing off" in s.lower():
            return "delegate", _role_key(s.split("to")[-1]) if " to " in s.lower() else None
    return "chat", None


def stream_turn(token: str, session_id: str, message: str, wall: int) -> dict:
    payload = json.dumps({
        "message": message,
        "session_id": session_id,
        "documents_enabled": True,
        "auto_mode": True,
        "confirm_agent_creation": False,
    }).encode()
    req = urllib.request.Request(
        BASE + "/chat/message/stream",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    tokens: list[str] = []
    status: list[str] = []
    orch: list[dict] = []
    actions: list[dict] = []
    err = ""
    deadline = time.time() + wall
    buf = ""
    try:
        with urllib.request.urlopen(req, timeout=wall) as r:
            while time.time() < deadline:
                raw = r.readline()
                if not raw:
                    break
                buf += raw.decode("utf-8", errors="replace")
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    line = line.strip("\r")
                    if line.startswith(": "):
                        continue
                    if not line.startswith("data: "):
                        continue
                    data = line[6:].strip()
                    if data == "[DONE]":
                        deadline = 0
                        break
                    try:
                        ev = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    kind = ev.get("type")
                    if kind == "token":
                        tokens.append(str(ev.get("content") or ""))
                    elif kind == "status" and ev.get("message"):
                        status.append(str(ev["message"]))
                    elif kind == "orchestration":
                        orch.append({
                            "event": ev.get("event"),
                            "agent": ev.get("agent"),
                            "role": ev.get("role"),
                            "task": (ev.get("task") or "")[:160],
                        })
                    elif kind == "action" and isinstance(ev.get("action"), dict):
                        a = ev["action"]
                        actions.append({
                            "type": a.get("type"),
                            "agent": a.get("agent"),
                            "department": a.get("department"),
                            "title": a.get("title"),
                            "social_posts": [
                                {
                                    "platform": p.get("platform"),
                                    "copy": (p.get("copy") or "")[:180],
                                }
                                for p in (a.get("social_posts") or [])[:6]
                                if isinstance(p, dict)
                            ],
                            "community_inbox": (
                                {
                                    "safe": len((a.get("community_inbox") or {}).get("safe") or []),
                                    "escalate": len((a.get("community_inbox") or {}).get("escalate") or []),
                                    "ignore": len((a.get("community_inbox") or {}).get("ignore") or []),
                                    "not_connected": (a.get("community_inbox") or {}).get("not_connected") or [],
                                    "sample": [
                                        {
                                            "bucket": "safe",
                                            "comment": ((r.get("comment") or "")[:80]),
                                            "reply": ((r.get("reply") or "")[:80]),
                                        }
                                        for r in ((a.get("community_inbox") or {}).get("safe") or [])[:2]
                                    ] + [
                                        {
                                            "bucket": "escalate",
                                            "comment": ((r.get("comment") or "")[:80]),
                                            "reply": ((r.get("reply") or "")[:80]),
                                        }
                                        for r in ((a.get("community_inbox") or {}).get("escalate") or [])[:2]
                                    ],
                                }
                                if a.get("community_inbox") else None
                            ),
                            "best_times": (
                                {
                                    "timezone": (a.get("best_times") or {}).get("timezone"),
                                    "card_only": (a.get("best_times") or {}).get("card_only"),
                                    "platforms": [
                                        {
                                            "platform": r.get("platform"),
                                            "basis": r.get("basis"),
                                            "plan": r.get("plan") or [],
                                            "slots": r.get("slots") or [],
                                        }
                                        for r in ((a.get("best_times") or {}).get("platforms") or [])[:4]
                                        if isinstance(r, dict)
                                    ],
                                }
                                if a.get("best_times") else None
                            ),
                            "evergreen": (
                                {
                                    "empty": (a.get("evergreen") or {}).get("empty"),
                                    "post_count": (a.get("evergreen") or {}).get("post_count"),
                                    "recycle_after_days": (a.get("evergreen") or {}).get("recycle_after_days"),
                                    "why": ((a.get("evergreen") or {}).get("why") or "")[:240],
                                    "categories": [
                                        {
                                            "name": c.get("name"),
                                            "count": c.get("count"),
                                            "recycle": c.get("recycle"),
                                            "first_post": c.get("first_post"),
                                            "too_soon": c.get("too_soon"),
                                            "sample": ((c.get("posts") or [{}])[0].get("copy") or "")[:80]
                                            if (c.get("posts")) else "",
                                        }
                                        for c in ((a.get("evergreen") or {}).get("categories") or [])[:6]
                                        if isinstance(c, dict)
                                    ],
                                }
                                if a.get("evergreen") else None
                            ),
                            "files": [
                                (f.get("name") or f.get("title") or "")
                                for f in (a.get("files") or [])
                            ][:6],
                            "delegations": [
                                {
                                    "to": d.get("to") or d.get("name"),
                                    "subtask": (d.get("subtask") or "")[:80],
                                }
                                for d in (a.get("delegations") or [])
                            ][:8],
                        })
                    elif kind == "error":
                        err = str(ev.get("message") or "stream error")
                        deadline = 0
                        break
                    elif kind == "done":
                        deadline = 0
                        break
    except Exception as e:
        extra = ""
        if isinstance(e, urllib.error.HTTPError):
            extra = e.read().decode("utf-8", errors="replace")[:240]
        err = f"{type(e).__name__}: {e} {extra}".strip()
    reply = "".join(tokens).strip()
    who = _collect_who(status, orch, actions)
    action, role = _infer_route(status, orch, actions, reply, who)
    return {
        "action": action,
        "role": role,
        "who": who,
        "status": status[:8],
        "orch": orch[:12],
        "actions": actions[:12],
        "reply": reply,
        "error": err,
        "files": [n for a in actions for n in (a.get("files") or []) if n][:8],
    }


def judge(case: Case, got: dict) -> bool:
    if got.get("error") and not (got.get("reply") or got.get("who")):
        return False
    who = list(got.get("who") or [])
    action, role = got.get("action"), got.get("role")
    # Nobody started — only acceptable when Alex was supposed to ask or chat.
    if not who:
        wanted_ask = case.action in ("ask_media", "ask_hire_track", "chat", "ask_owner") \
            or any(a in case.alt_actions for a in ("ask_media", "ask_hire_track", "chat"))
        if not wanted_ask:
            return False
        return _ok(case, action, role) or action == case.action
    if _ok(case, action, role):
        return True
    want = case.role
    if want == "social_media_manager":
        return "social_media_manager" in who
    if want and want in who:
        return True
    if want is None:
        return "social_media_manager" not in who or len(who) > 1
    return False


def _snip(text: str, n: int = 220) -> str:
    t = re.sub(r"\s+", " ", (text or "")).strip()
    return t[:n]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--offset", type=int, default=0)
    args = ap.parse_args()
    cases = CASES[args.offset:]
    if args.limit:
        cases = cases[: args.limit]

    sys.stdout.reconfigure(line_buffering=True)
    token = login()
    hits, rows, misses = 0, [], []
    print(f"\nLIVE CHAT {len(cases)} cases  wall={WALL_S}s  (UI stream path)", flush=True)
    print(f"{'#':>3}  {'ok':<5}  alex-route           who-worked                 want", flush=True)
    print("-" * 110, flush=True)

    for i, case in enumerate(cases, args.offset + 1):
        t0 = time.time()
        try:
            sid = _new_session(token)
            got = stream_turn(token, sid, case.msg, WALL_S)
        except Exception as e:
            got = {
                "action": "error", "role": None, "who": [], "status": [],
                "orch": [], "actions": [], "reply": "", "error": str(e), "files": [],
            }
        elapsed = time.time() - t0
        ok = judge(case, got)
        hits += int(ok)
        mark = "PASS" if ok else "FAIL"
        alex = f"{got.get('action')}/{got.get('role') or '-'}"
        who = ",".join(got.get("who") or []) or "-"
        want = f"{case.action}/{case.role or 'director'}"
        print(f"{i:3}  {mark:<5}  {alex:<20} {who[:26]:<26} {want:<28} {elapsed:5.0f}s",
              flush=True)
        print(f"     Q: {case.msg[:90]}", flush=True)
        if got.get("error"):
            print(f"     ERR {got['error'][:180]}", flush=True)
        print(f"     A: {_snip(got.get('reply') or '(empty)')}", flush=True)
        if got.get("files"):
            print(f"     files: {got['files']}", flush=True)
        posts = [p for a in (got.get("actions") or []) for p in (a.get("social_posts") or [])]
        if posts:
            print(
                "     posts: "
                + str([(p.get("platform"), (p.get("copy") or "")[:50]) for p in posts]),
                flush=True,
            )
        inboxes = [a.get("community_inbox") for a in (got.get("actions") or [])
                   if a.get("community_inbox")]
        if inboxes:
            print(f"     inbox: {inboxes[0]}", flush=True)
        times = [a.get("best_times") for a in (got.get("actions") or []) if a.get("best_times")]
        if times:
            print(f"     times: {times[0]}", flush=True)
        evergreens = [a.get("evergreen") for a in (got.get("actions") or []) if a.get("evergreen")]
        if evergreens:
            print(f"     evergreen: {evergreens[0]}", flush=True)
        row = {
            "n": i, "ok": ok, "msg": case.msg, "want": want,
            "alex": alex, "who": got.get("who"), "elapsed_s": round(elapsed, 1),
            "status": got.get("status"), "files": got.get("files"),
            "action_types": [a.get("type") for a in (got.get("actions") or [])],
            "social_posts": posts,
            "community_inbox": inboxes[0] if inboxes else None,
            "best_times": times[0] if times else None,
            "evergreen": evergreens[0] if evergreens else None,
            "reply": (got.get("reply") or "")[:1200],
            "error": got.get("error") or "",
            "note": case.note,
        }
        rows.append(row)
        if not ok:
            misses.append(row)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump({"hits": hits, "total": i - args.offset, "rows": rows}, f, indent=2)

    print("-" * 110, flush=True)
    print(f"SCORE  {hits}/{len(cases)}  wrote {OUT}", flush=True)
    if misses:
        print("\nFAILURES", flush=True)
        for m in misses:
            print(f"  [{m['n']}] want {m['want']}  alex {m['alex']}  who {m['who']}",
                  flush=True)
    return 0 if hits >= max(1, int(0.7 * len(cases))) else 1


if __name__ == "__main__":
    sys.exit(main())
