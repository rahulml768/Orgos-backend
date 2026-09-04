"""25 Jordan cases — routing + live chat (Quinn in the post+image jobs).

Two modes:
  route  IntentRouter only (fast)
  chat   same SSE path as the UI (needs ORGOS_TEST_EMAIL / ORGOS_TEST_PASSWORD)

  py scripts/live_jordan_25.py
  py scripts/live_jordan_25.py --mode route
  py scripts/live_jordan_25.py --mode chat --limit 5
  py scripts/live_jordan_25.py --mode chat --via direct

Chat uses the same ChatService as the UI stream. HTTP SSE is used when
ORGOS_TEST_TOKEN / email+password is set; otherwise in-process (no extra login).

Does not publish. Does not store credentials.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

_SCRIPTS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_SCRIPTS)
sys.path.insert(0, _ROOT)
sys.path.insert(0, _SCRIPTS)

DEFAULT_DEPTS = [
    {"id": "d1", "name": "Marketing"},
    {"id": "d2", "name": "HR & People"},
]
DEFAULT_AGENTS = [
    {"name": "Blake", "role": "content_writer", "department_id": "d1"},
    {"name": "Quinn", "role": "social_media_manager", "department_id": "d1"},
    {"name": "Jordan", "role": "creative_designer", "department_id": "d1"},
    {"name": "Sage", "role": "demand_gen_specialist", "department_id": "d1"},
    {"name": "Reese", "role": "seo_specialist", "department_id": "d1"},
    {"name": "Bo", "role": "brand_strategist", "department_id": "d1"},
    {"name": "Rio", "role": "research_analyst", "department_id": "d1"},
    {"name": "Mia", "role": "meta_ads_manager", "department_id": "d1"},
    {"name": "Riley", "role": "presentation_specialist", "department_id": "d1"},
    {"name": "Harper", "role": "hr_director", "department_id": "d2"},
]


@dataclass(frozen=True)
class Case:
    msg: str
    action: str
    role: str | None = None
    alt_roles: tuple[str, ...] = ()
    alt_actions: tuple[str, ...] = ()
    need_jordan: bool = False
    need_quinn: bool = False
    note: str = ""


# 25 cases. Post+image must NOT land on Quinn alone — Jordan has to draw.
CASES: list[Case] = [
    # ── 1–7  post + visual → director/team (Jordan draws, Quinn posts) ──
    Case(
        "Instagram ke liye ek post banao. Image bhi chahiye. Zavorik kya karta hai.",
        "delegate", None, need_jordan=True, need_quinn=True,
        note="the original bug: Quinn solo with a fake filename",
    ),
    Case(
        "Create a LinkedIn post with a graphic announcing our AI department",
        "delegate", None, need_jordan=True, need_quinn=True,
    ),
    Case(
        "IG pe carousel post daalo our product ke baare mein",
        "delegate", None, alt_roles=("creative_designer",),
        need_jordan=True, need_quinn=True,
    ),
    Case(
        "Instagram story banao image ke sath product launch ke liye",
        "delegate", None, need_jordan=True, need_quinn=True,
    ),
    Case(
        "facebook pe photo post daalo company ke baare mein",
        "delegate", None, need_jordan=True, need_quinn=True,
    ),
    Case(
        "Kal ke liye Instagram post schedule karo, graphic ke saath, Zavorik launch",
        "delegate", None, need_jordan=True, need_quinn=True,
        note="schedule still needs a real image",
    ),
    Case(
        "Quinn, LinkedIn pe launch announcement post karo aur Jordan se image bhi banwao",
        "delegate", None, need_jordan=True, need_quinn=True,
        note="both named",
    ),

    # ── 8–17  Jordan-only stills (no posting) ───────────────────────────
    Case(
        "Jordan se ek LinkedIn graphic generate karo — AI department as a service. Post mat karo.",
        "delegate", "creative_designer", need_jordan=True,
    ),
    Case(
        "3-step how it works infographic banao. Points: hire AI employees, they do the work, you get output.",
        "delegate", "creative_designer", need_jordan=True,
    ),
    Case(
        "Hamare product ka iPhone mockup banao, desk pe, photorealistic",
        "delegate", "creative_designer", need_jordan=True,
    ),
    Case(
        "YouTube thumbnail optimizer: headline exactly 'AI employees for SMBs', product large in frame",
        "delegate", "creative_designer", need_jordan=True,
    ),
    Case(
        "4 visual concepts do is brief ke liye, generate mat karo: founder hiring an AI ops team",
        "delegate", "creative_designer", need_jordan=True,
        note="concepts table, not pixels",
    ),
    Case(
        "Campaign creative package banao: campaign Zavorik launch, message Your AI department on demand",
        "delegate", None,
        alt_actions=("delegate", "propose_workflow"),
        need_jordan=True,
        note="director may hold the pack and pull Jordan",
    ),
    Case(
        "LinkedIn launch ke liye ek template save karo. Background: dark navy desk, no headline in the scene.",
        "delegate", "creative_designer", need_jordan=True,
    ),
    Case(
        "Existing LinkedIn graphic ko Instagram square aur Story size pe crop karo, naya generate mat karo",
        "delegate", "creative_designer", need_jordan=True,
        note="magic resize",
    ),
    Case(
        "Product photo se background hatao, clean studio shot chahiye ads ke liye",
        "delegate", "creative_designer", need_jordan=True,
    ),
    Case(
        "Last wali LinkedIn image jaisi naya pricing graphic banao, same style lock",
        "delegate", "creative_designer", need_jordan=True,
        note="generate_in_style",
    ),

    # ── 18–20  more Jordan craft ────────────────────────────────────────
    Case(
        "Is ad creative ki 3 variations banao, alag crop aur colour emphasis",
        "delegate", "creative_designer", need_jordan=True,
    ),
    Case(
        "Jordan, is image mein se extra laptop hatao aur background navy kar do",
        "delegate", "creative_designer", need_jordan=True,
        note="edit_image",
    ),
    Case(
        "Competitor ka marketing visual analyse karo — layout lessons, unka logo copy mat karna",
        "delegate", "creative_designer",
        alt_roles=("creative_designer", "research_analyst"),
        need_jordan=True,
        note="visual analysis stays with Jordan; Rio if they only asked research",
    ),

    # ── 21–25  traps: not Jordan ────────────────────────────────────────
    Case(
        "Write a text-only LinkedIn post about our launch, no image, no graphic",
        "delegate", "content_writer",
        alt_roles=("content_writer", "social_media_manager"),
        note="Blake/Quinn, not Jordan",
    ),
    Case(
        "Investor ke liye ek slide deck bana do, 8 slides",
        "delegate", "presentation_specialist",
        note="Riley — never Jordan",
    ),
    Case(
        "Pricing page ka landing page bana do",
        "delegate", "demand_gen_specialist",
        note="Sage — not a carousel mock",
    ),
    Case(
        "Instagram comments check karo jo wait kar rahe hain, reply draft karo",
        "delegate", "social_media_manager",
        need_quinn=True,
        note="Quinn listening, no new visual",
    ),
    Case(
        "instgram pe post banao image ke sath zavorik pe",
        "delegate", None, need_jordan=True, need_quinn=True,
        note="typo instgram + image — still team, not Quinn solo",
    ),
]


def _got(d) -> tuple[str, str | None]:
    return (d.action or ""), (d.role or None)


def ok_route(case: Case, action: str, role: str | None) -> bool:
    if action == "propose_workflow" and case.role is None:
        return True
    actions = (case.action,) + case.alt_actions
    if action not in actions:
        return False
    if action in ("ask_media", "ask_hire_track", "chat", "ask_owner"):
        return True
    if case.role is None:
        # Director/team. Solo Quinn on a visual post is the failure this pack exists for.
        if case.need_jordan and role in {"social_media_manager", "social_manager"}:
            return False
        return True
    roles = (case.role,) + case.alt_roles
    return (role or "") in roles


def ok_live(case: Case, got: dict) -> bool:
    if got.get("error") and not (got.get("reply") or got.get("who")):
        return False
    who = list(got.get("who") or [])
    action, role = got.get("action"), got.get("role")
    if case.need_jordan and "creative_designer" not in who:
        # Live chat has to actually wake Jordan. Director-only is a route pass,
        # not a live pass — that is how Quinn-solo-with-a-fake.jpg used to hide.
        return False
    if case.need_quinn and "social_media_manager" not in who:
        if case.need_jordan and "creative_designer" in who:
            # One-turn packages sometimes draw first and schedule next. Count as weak pass
            # only when the ask named posting AND Jordan actually ran.
            return True
        return False
    if case.role == "presentation_specialist":
        return "presentation_specialist" in who or role == "presentation_specialist"
    if case.role == "demand_gen_specialist":
        return "demand_gen_specialist" in who or role == "demand_gen_specialist"
    if case.role == "content_writer":
        return "content_writer" in who or role in ("content_writer", "social_media_manager")
    if case.role == "social_media_manager" and not case.need_jordan:
        return "social_media_manager" in who and "creative_designer" not in who
    if who:
        if ok_route(case, action, role):
            return True
        if case.need_jordan and "creative_designer" in who:
            return True
        if case.role and case.role in who:
            return True
        return False
    return ok_route(case, action, role)


def run_route() -> tuple[int, int, list[dict]]:
    import force_cerebras
    force_cerebras.install()
    from app.agents.intent_router import IntentRouter

    router = IntentRouter()
    hits, rows, misses = 0, [], []
    print(f"\nJORDAN ROUTE  {len(CASES)} cases", flush=True)
    print(f"{'#':>3}  {'ok':<5}  got                                 want", flush=True)
    print("-" * 110, flush=True)
    for i, case in enumerate(CASES, 1):
        d = router.route(case.msg, departments=DEFAULT_DEPTS, agents=DEFAULT_AGENTS)
        action, role = _got(d)
        ok = ok_route(case, action, role)
        hits += int(ok)
        mark = "PASS" if ok else "FAIL"
        got = f"{action}/{role or '-'}"
        want = f"{case.action}/{case.role or 'director+team'}"
        print(f"{i:3}  {mark:<5}  {got:<36} {want:<32} {case.msg[:48]}", flush=True)
        if not ok:
            misses.append(
                f"  [{i}] {case.msg!r}\n"
                f"      want {want}  got {got}  source={d.source}  {d.reason or ''}"
            )
        rows.append({
            "n": i, "ok": ok, "mode": "route", "msg": case.msg,
            "want": want, "got": got, "source": getattr(d, "source", ""),
            "reason": getattr(d, "reason", ""), "note": case.note,
        })
    print("-" * 110, flush=True)
    print(f"ROUTE SCORE  {hits}/{len(CASES)}", flush=True)
    if misses:
        print("\nROUTE FAILURES", flush=True)
        print("\n".join(misses), flush=True)
    return hits, len(CASES), rows


def _fold_events(events: list[dict]) -> dict:
    from live_quinn_chat_all import _collect_who, _infer_route  # noqa: E402

    tokens: list[str] = []
    status: list[str] = []
    orch: list[dict] = []
    actions: list[dict] = []
    err = ""
    for ev in events:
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


def _pick_company() -> tuple[str, dict]:
    from app.repositories.agent_repository import AgentRepository
    from app.repositories.company_repository import CompanyRepository

    prefer = [
        (os.environ.get("ORGOS_COMPANY_ID") or "").strip(),
        "e1befc4b-332c-476f-8992-5a8d36f013a4",
        "1a3ec55b-5064-4c76-9464-ce8670059736",
    ]
    repo = CompanyRepository()
    agents = AgentRepository()
    ranked: list[tuple[int, dict]] = []
    seen: set[str] = set()

    def score(co: dict) -> int:
        cid = str(co.get("id") or "")
        nodes = agents.get_all_by_company(cid) or []
        roles = {(n.get("role") or "").lower() for n in nodes}
        names = {(n.get("name") or "").lower() for n in nodes}
        n = 0
        if "creative_designer" in roles or "jordan" in names:
            n += 2
        if "social_media_manager" in roles or "quinn" in names:
            n += 2
        return n

    for cid in prefer:
        if not cid or cid in seen:
            continue
        seen.add(cid)
        co = repo.find_one(id=cid)
        if co:
            ranked.append((score(co), co))
    if not any(s >= 4 for s, _ in ranked):
        for co in repo.get_all() or []:
            cid = str(co.get("id") or "")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            ranked.append((score(co), co))
    ranked.sort(key=lambda x: x[0], reverse=True)
    if not ranked:
        raise RuntimeError("no company found for live chat")
    s, co = ranked[0]
    cid = str(co.get("id"))
    print(
        f"live company={co.get('name')!r}  id={cid}  "
        f"jordan+quinn_score={s}",
        flush=True,
    )
    if s < 4:
        print("WARN: this workspace is missing Jordan or Quinn on the roster", flush=True)
    return cid, co


def _has_http_auth() -> bool:
    if (os.environ.get("ORGOS_TEST_TOKEN") or "").strip():
        return True
    if (os.environ.get("ORGOS_TEST_EMAIL") or "").strip() and (
        os.environ.get("ORGOS_TEST_PASSWORD") or ""
    ).strip():
        return True
    for p in (
        os.environ.get("ORGOS_TEST_TOKEN_FILE") or "",
        os.path.join(_SCRIPTS, "_live_token.txt"),
        os.path.join(os.getcwd(), "_live_token.txt"),
    ):
        if p and os.path.isfile(p):
            return True
    return False


def _direct_turn(company_id: str, company: dict, msg: str, wall: int) -> dict:
    import asyncio
    import logging

    logging.disable(logging.WARNING)
    from app.core.container import container

    async def collect() -> list[dict]:
        events: list[dict] = []
        async for ev in container.chat.send_message_stream(
            company_id=company_id,
            company=company,
            user_message=msg,
            documents_enabled=True,
            auto_mode=True,
            confirm_agent_creation=False,
        ):
            events.append(ev)
        return events

    try:
        events = asyncio.run(asyncio.wait_for(collect(), timeout=wall))
    except (TimeoutError, asyncio.TimeoutError):
        return {
            "action": "error", "role": None, "who": [], "status": [],
            "orch": [], "actions": [], "reply": "",
            "error": f"timeout after {wall}s", "files": [],
        }
    except Exception as e:
        return {
            "action": "error", "role": None, "who": [], "status": [],
            "orch": [], "actions": [], "reply": "",
            "error": f"{type(e).__name__}: {e}", "files": [],
        }
    return _fold_events(events)


def _timeout_got(wall: int, extra: str = "") -> dict:
    return {
        "action": "error", "role": None, "who": [], "status": [],
        "orch": [], "actions": [], "reply": "",
        "error": f"timeout after {wall}s{extra}", "files": [],
    }


def _direct_turn_proc(company_id: str, company: dict, msg: str, wall: int, q) -> None:
    try:
        q.put(_direct_turn(company_id, company, msg, wall))
    except Exception as e:
        q.put({
            "action": "error", "role": None, "who": [], "status": [],
            "orch": [], "actions": [], "reply": "",
            "error": f"{type(e).__name__}: {e}", "files": [],
        })


def _direct_turn_bounded(company_id: str, company: dict, msg: str, wall: int) -> dict:
    """Kill a hung LLM turn so one case cannot stall the whole pack."""
    import multiprocessing as mp

    q: mp.Queue = mp.Queue()
    p = mp.Process(
        target=_direct_turn_proc,
        args=(company_id, company, msg, wall, q),
        daemon=True,
    )
    p.start()
    p.join(wall + 25)
    if p.is_alive():
        p.terminate()
        p.join(8)
        return _timeout_got(wall, " (killed hung turn)")
    try:
        return q.get_nowait()
    except Exception:
        return _timeout_got(wall, " (no result)")


def _out(s: str) -> str:
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    return (s or "").encode(enc, "replace").decode(enc, "replace")


def _print_chat_row(i: int, case: Case, got: dict, elapsed: float, ok: bool) -> None:
    mark = "PASS" if ok else "FAIL"
    alex = f"{got.get('action')}/{got.get('role') or '-'}"
    who = ",".join(got.get("who") or []) or "-"
    print(_out(f"{i:3}  {mark:<5}  {alex:<20} {who[:40]:<40} {elapsed:5.0f}s"), flush=True)
    print(_out(f"     Q: {case.msg[:100]}"), flush=True)
    if case.need_jordan or case.need_quinn:
        print(
            _out(
                f"     need jordan={case.need_jordan} quinn={case.need_quinn}  "
                f"who={who}"
            ),
            flush=True,
        )
    if got.get("orch"):
        print(
            _out(
                "     orch: "
                + str([(e.get("role") or e.get("agent"), e.get("event")) for e in got["orch"][:8]])
            ),
            flush=True,
        )
    if got.get("error"):
        print(_out(f"     ERR {got['error'][:180]}"), flush=True)
    reply = " ".join((got.get("reply") or "").split())
    print(_out(f"     A: {reply[:220] or '(empty)'}"), flush=True)
    if got.get("files"):
        print(_out(f"     files: {got['files']}"), flush=True)
    posts = [p for a in (got.get("actions") or []) for p in (a.get("social_posts") or [])]
    if posts:
        print(
            _out(
                "     posts: "
                + str([(p.get("platform"), (p.get("copy") or "")[:50]) for p in posts])
            ),
            flush=True,
        )


def run_chat_http(limit: int, offset: int) -> tuple[int, int, list[dict]]:
    import time
    from live_quinn_chat_all import (  # noqa: E402
        WALL_S, login, stream_turn, _new_session,
    )

    cases = CASES[offset:]
    if limit:
        cases = cases[:limit]
    token = login()
    hits, rows, misses = 0, [], []
    print(f"\nJORDAN LIVE CHAT  {len(cases)} cases  wall={WALL_S}s", flush=True)
    print(f"{'#':>3}  {'ok':<5}  alex-route           who-worked", flush=True)
    print("-" * 110, flush=True)
    for i, case in enumerate(cases, offset + 1):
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
        ok = ok_live(case, got)
        hits += int(ok)
        _print_chat_row(i, case, got, elapsed, ok)
        reply = " ".join((got.get("reply") or "").split())
        rows.append({
            "n": i, "ok": ok, "mode": "chat", "msg": case.msg,
            "action": got.get("action"), "role": got.get("role"),
            "who": got.get("who"), "error": got.get("error"),
            "files": got.get("files"), "reply": reply[:400],
            "need_jordan": case.need_jordan, "need_quinn": case.need_quinn,
            "note": case.note, "elapsed_s": round(elapsed, 1),
        })
        if not ok:
            misses.append(
                f"  [{i}] {case.msg!r}  who={got.get('who')}  {got.get('error') or ''}"
            )
    print("-" * 110, flush=True)
    print(f"CHAT SCORE  {hits}/{len(cases)}", flush=True)
    if misses:
        print("\nCHAT FAILURES", flush=True)
        print("\n".join(misses), flush=True)
    return hits, len(cases), rows


def run_chat_direct(limit: int, offset: int) -> tuple[int, int, list[dict]]:
    import time
    from live_quinn_chat_all import WALL_S  # noqa: E402

    cases = CASES[offset:]
    if limit:
        cases = cases[:limit]
    company_id, company = _pick_company()
    hits, rows, misses = 0, [], []
    print(
        f"\nJORDAN LIVE CHAT (in-process)  {len(cases)} cases  wall={WALL_S}s",
        flush=True,
    )
    print(f"{'#':>3}  {'ok':<5}  alex-route           who-worked", flush=True)
    print("-" * 110, flush=True)
    for i, case in enumerate(cases, offset + 1):
        t0 = time.time()
        got = _direct_turn_bounded(company_id, company, case.msg, WALL_S)
        elapsed = time.time() - t0
        ok = ok_live(case, got)
        hits += int(ok)
        _print_chat_row(i, case, got, elapsed, ok)
        reply = " ".join((got.get("reply") or "").split())
        rows.append({
            "n": i, "ok": ok, "mode": "chat-direct", "msg": case.msg,
            "action": got.get("action"), "role": got.get("role"),
            "who": got.get("who"), "error": got.get("error"),
            "files": got.get("files"), "reply": reply[:400],
            "need_jordan": case.need_jordan, "need_quinn": case.need_quinn,
            "note": case.note, "elapsed_s": round(elapsed, 1),
        })
        if not ok:
            misses.append(
                f"  [{i}] {case.msg!r}  who={got.get('who')}  {got.get('error') or ''}"
            )
        _save_chat_progress(rows, hits)
    print("-" * 110, flush=True)
    print(f"CHAT SCORE  {hits}/{len(cases)}", flush=True)
    if misses:
        print("\nCHAT FAILURES", flush=True)
        print("\n".join(misses), flush=True)
    return hits, len(cases), rows


def _save_chat_progress(rows: list[dict], hits: int) -> None:
    out = os.path.join(_SCRIPTS, "_jordan_25_results.json")
    prev: dict = {}
    if os.path.isfile(out):
        try:
            with open(out, encoding="utf-8") as f:
                prev = json.load(f) or {}
        except Exception:
            prev = {}
    old_chat = [
        r for r in (prev.get("rows") or [])
        if str(r.get("mode") or "").startswith("chat")
    ]
    by_n = {r["n"]: r for r in old_chat if "n" in r}
    for r in rows:
        by_n[r["n"]] = r
    merged = [by_n[k] for k in sorted(by_n)]
    kept = [
        r for r in (prev.get("rows") or [])
        if not str(r.get("mode") or "").startswith("chat")
    ]
    prev["chat"] = {
        "hits": sum(1 for r in merged if r.get("ok")),
        "total": len(merged),
    }
    prev["rows"] = kept + merged
    with open(out, "w", encoding="utf-8") as f:
        json.dump(prev, f, indent=2)


def run_chat(limit: int, offset: int, via: str = "auto") -> tuple[int, int, list[dict]]:
    if via == "http" or (via == "auto" and _has_http_auth()):
        return run_chat_http(limit, offset)
    return run_chat_direct(limit, offset)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("route", "chat", "both"), default="both")
    ap.add_argument("--limit", type=int, default=0, help="chat mode only")
    ap.add_argument("--offset", type=int, default=0, help="chat mode only")
    ap.add_argument(
        "--via", choices=("auto", "http", "direct"), default="auto",
        help="chat transport: UI SSE if logged in, else in-process ChatService",
    )
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True, encoding="utf-8", errors="replace")
    except Exception:
        sys.stdout.reconfigure(line_buffering=True)

    all_rows: list[dict] = []
    route_hits = route_n = chat_hits = chat_n = None

    if args.mode in ("route", "both"):
        route_hits, route_n, rows = run_route()
        all_rows.extend(rows)
    if args.mode in ("chat", "both"):
        chat_hits, chat_n, rows = run_chat(args.limit, args.offset, args.via)
        all_rows.extend(rows)

    out = os.path.join(os.path.dirname(__file__), "_jordan_25_results.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({
            "route": {"hits": route_hits, "total": route_n},
            "chat": {"hits": chat_hits, "total": chat_n},
            "rows": all_rows,
        }, f, indent=2)
        print(f"\nwrote {out}", flush=True)

    if args.mode == "route":
        return 0 if (route_hits or 0) >= 20 else 1
    if args.mode == "chat":
        return 0 if chat_n and (chat_hits or 0) >= max(1, int(chat_n * 0.6)) else 1
    ok_r = (route_hits or 0) >= 20
    ok_c = chat_n is None or (chat_hits or 0) >= max(1, int((chat_n or 1) * 0.6))
    return 0 if ok_r and ok_c else 1


if __name__ == "__main__":
    import multiprocessing as mp
    mp.freeze_support()
    sys.exit(main())
