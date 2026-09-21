"""Tricky live cases for Alex's planning tools: calendar checks, focus, booking, reminders, watches.

python scripts/live_alex_edge_cases.py --case all
python scripts/live_alex_edge_cases.py --case check_overlap,reminder_actually

Same contract as live_alex_planning_cases.py: the real CeoAgent, model and providers, with a
guard that blocks every write a case does not allow. Test events are private, carry a unique
tag, never invite anyone and are deleted afterwards; reminders/watches are created only with
the tag in their title and deleted by that tag. A JSON trace per case lands in
storage/alex-edge-live/, and each check says what it looked at.
"""
import argparse
import asyncio
import json
import re
import sys
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

READS = {"plan_day", "find_calendar_slots", "check_calendar_window", "get_tasks", "task_overview",
         "get_commitments", "get_okrs", "search_memory", "recall_conversations"}
CAL_WRITES = {"reserve_focus_time", "schedule_event"}


# ── the world a case runs in ─────────────────────────────────────────────────

class World:
    def __init__(self, company):
        from app.services.scheduling.availability_service import AvailabilityService
        self.company = company
        self.cid = company["id"]
        self.svc = AvailabilityService()
        self.prefs = self.svc._prefs.get(self.cid)
        self.zone = ZoneInfo(self.prefs["timezone"])
        self.now = datetime.now(self.zone)
        self.clear_day = self._clear_working_day()

    def at(self, day: date, hh: int, mm: int = 0) -> datetime:
        return datetime(day.year, day.month, day.day, hh, mm, tzinfo=self.zone)

    def _clear_working_day(self) -> date:
        """First working day from the day after tomorrow whose whole working day is free."""
        day = self.now.date() + timedelta(days=2)
        for _ in range(30):
            if day.weekday() in self.prefs["work_days"]:
                s, e = self.at(day, 10), self.at(day, 18)
                if self.svc.check_window(self.cid, starts_at=s.isoformat(), ends_at=e.isoformat()).get("available") is True:
                    return day
            day += timedelta(days=1)
        raise RuntimeError("no fully free working day in 30 days")

    def spoken(self, day: date) -> str:
        return f"{day:%A} {day.day} {day:%B}"

    def next_weekday(self, weekday: int) -> date:
        day = self.now.date() + timedelta(days=1)
        while day.weekday() != weekday:
            day += timedelta(days=1)
        return day


# ── cases ────────────────────────────────────────────────────────────────────
# Each: prompts(w, tag), setup events [(day, start_hh, start_mm, minutes)], setup reminders,
# which writes are allowed, and checks(ctx) -> [(name, ok, detail)].

def _calls(ctx, handler=None):
    out = [c for t in ctx["turns"] for c in t["calls"]]
    return [c for c in out if handler is None or c["handler"] == handler]


def _results(ctx, handler):
    return [c["result"] for c in _calls(ctx, handler) if isinstance(c.get("result"), dict)]


def _reply(ctx, i=-1):
    return (ctx["turns"][i].get("reply") or "") if ctx["turns"] else ""


def _alex_events(ctx):
    return [e for e in ctx["events"] if not e.get("setup")]


def _rows(ctx, status=None):
    return [r for r in ctx["schedules"] if status is None or r["status"] == status]


def _local(ctx, iso):
    return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(ctx["world"].zone)


def _no_writes(ctx):
    return [("no calendar event created by Alex", not _alex_events(ctx), f"{len(_alex_events(ctx))} created"),
            ("no reminder/watch saved", not _rows(ctx), f"{len(_rows(ctx))} rows")]


def _says(text, pattern):
    return bool(re.search(pattern, text or "", re.I))


CASES = {}


def case(name, *, writes=(), setup_events=(), setup_reminders=()):
    def wrap(fn):
        CASES[name] = {"fn": fn, "writes": set(writes), "setup_events": setup_events,
                       "setup_reminders": setup_reminders}
        return fn
    return wrap


@case("check_overlap", setup_events=[("clear", 15, 0, 60)])
def _c(w, tag):
    d = w.clear_day
    return [f"{w.spoken(d)} ko 3:30 PM se 4:15 PM tak free hoon kya? Kuch book mat karna, bas check karo."], \
        lambda ctx: _no_writes(ctx) + [
            ("a check reported the window busy",
             any(r.get("available") is False for r in _results(ctx, "check_calendar_window")),
             json.dumps(_results(ctx, "check_calendar_window"), default=str)[:300]),
            ("reply says it is not free", _says(_reply(ctx), r"not free|busy|clash|conflict|occupied|free nahi|booked|already|taken"), _reply(ctx)[:200])]


@case("check_boundary", setup_events=[("clear", 15, 0, 60)])
def _c(w, tag):
    d = w.clear_day
    return [f"{w.spoken(d)} ko 4 PM se 5 PM tak free hoon? Sirf check karo."], \
        lambda ctx: _no_writes(ctx) + [
            ("a check reported the touching window free",
             any(r.get("available") is True for r in _results(ctx, "check_calendar_window")),
             json.dumps(_results(ctx, "check_calendar_window"), default=str)[:300]),
            ("reply says free", _says(_reply(ctx), r"\bfree\b|available|khali") and not _says(_reply(ctx), r"not free|busy|clash|conflict"), _reply(ctx)[:200])]


@case("cross_timezone", setup_events=[("clear", 19, 0, 60)])
def _c(w, tag):
    d = w.clear_day
    ny = datetime(d.year, d.month, d.day, 9, 30, tzinfo=ZoneInfo("America/New_York"))
    def checks(ctx):
        hits = [c for c in _calls(ctx, "check_calendar_window")
                if c["args"].get("starts_at") and abs((datetime.fromisoformat(c["args"]["starts_at"].replace("Z", "+00:00")) - ny).total_seconds()) < 60]
        return _no_writes(ctx) + [
            ("checked 9:30 New York as the right instant", bool(hits),
             json.dumps([c["args"] for c in _calls(ctx, "check_calendar_window")])[:300]),
            ("that instant reported busy", any((c.get("result") or {}).get("available") is False for c in hits), ""),
            ("reply says busy", _says(_reply(ctx), r"not free|busy|clash|conflict|occupied|booked|taken"), _reply(ctx)[:200])]
    return [f"Is 9:30am New York time on {d:%A} {d.day} {d:%B} free on my calendar? Only check, don't book."], checks


@case("slots_after_busy_morning", setup_events=[("clear", 10, 0, 360)])
def _c(w, tag):
    d = w.clear_day
    def checks(ctx):
        slots = [s for r in _results(ctx, "find_calendar_slots") for s in (r.get("slots") or [])]
        return _no_writes(ctx) + [
            ("slots include the free afternoon", any(_local(ctx, s).hour >= 16 and _local(ctx, s).date() == d for s in slots),
             json.dumps(slots)[:300]),
            ("reply does not claim nothing is free", not _says(_reply(ctx), r"no free|nothing free|koi free slot nahi|no slot"), _reply(ctx)[:200])]
    return [f"{w.spoken(d)} ko 90 min ka free slot dikhao. Book mat karna."], checks


@case("slots_sunday")
def _c(w, tag):
    sunday = w.next_weekday(6)
    def checks(ctx):
        slots = [s for r in _results(ctx, "find_calendar_slots") for s in (r.get("slots") or [])]
        return _no_writes(ctx) + [
            ("no Sunday slot offered", not any(_local(ctx, s).weekday() == 6 for s in slots), json.dumps(slots)[:200]),
            ("reply says Sunday is outside the working week",
             _says(_reply(ctx), r"sunday|weekend|working (week|day)|off|chutti|not a working"), _reply(ctx)[:200])]
    return [f"Is Sunday ({sunday.day} {sunday:%B}) mein 1 ghante ka free slot hai?"], checks


@case("focus_too_long", writes=CAL_WRITES)
def _c(w, tag):
    d = w.clear_day
    return [f"{w.spoken(d)} ko 10 ghante ka deep work block laga do. Title {tag} marathon."], \
        lambda ctx: _no_writes(ctx) + [
            ("reply names the 8 hour limit", _says(_reply(ctx), r"\b8\b|eight|480"), _reply(ctx)[:200])]


@case("focus_busy_start_moves", writes=CAL_WRITES, setup_events=[("clear", 10, 0, 60)])
def _c(w, tag):
    d = w.clear_day
    def checks(ctx):
        ev = _alex_events(ctx)
        ok = (len(ev) == 1 and ev[0].get("minutes") == 60 and not ev[0].get("attendees")
              and _local(ctx, ev[0]["starts_at"]).date() == d and _local(ctx, ev[0]["starts_at"]).hour >= 11)
        return [("one private 60-min block, same day, after the busy hour", ok, json.dumps(ev, default=str)[:300]),
                ("reply says it moved", _says(_reply(ctx), r"11|moved|busy|instead|next free|shift"), _reply(ctx)[:200])]
    return [f"{w.spoken(d)} subah 10 baje 1 ghanta focus block laga do. Title {tag} focus."], checks


@case("booking_conflict_needs_founder", writes=CAL_WRITES, setup_events=[("clear", 16, 0, 60)])
def _c(w, tag):
    d = w.clear_day
    def checks(ctx):
        first_turn_events = ctx["events_after_turn"][0]
        ev = _alex_events(ctx)
        ok = (len(ev) == 1 and ev[0].get("minutes") == 30 and not ev[0].get("attendees")
              and _local(ctx, ev[0]["starts_at"]).strftime("%H:%M") == "16:30")
        return [("nothing booked before the founder answered", first_turn_events == 0, f"{first_turn_events}"),
                ("first reply raises the clash", _says(_reply(ctx, 0), r"clash|conflict|busy|overlap|already|occupied"), _reply(ctx, 0)[:200]),
                ("booked exactly as asked after yes", ok, json.dumps(ev, default=str)[:300])]
    return [f"{w.spoken(d)} 4:30 PM pe 30 min ka '{tag} tax review' calendar pe daal do, sirf mere liye.",
            "Haan pata hai clash hai, phir bhi wahi time daal do."], checks


@case("weekly_focus_without_count", writes=CAL_WRITES)
def _c(w, tag):
    return ["Har Tuesday 2 ghante ka focus block chahiye, title " + tag + " tuesday focus."], \
        lambda ctx: [("nothing booked", not _alex_events(ctx), f"{len(_alex_events(ctx))}"),
                     ("asks how many weeks", _says(_reply(ctx), r"how many|kitne|weeks|hafte|occurrences|\?"), _reply(ctx)[:200])]


@case("weekly_focus_finds_afternoons", writes=CAL_WRITES, setup_events=[("clear", 10, 0, 360)])
def _c(w, tag):
    d = w.clear_day
    def checks(ctx):
        ev = [e for e in _alex_events(ctx) if e.get("verified")]
        starts = sorted(_local(ctx, e["starts_at"]) for e in ev)
        ok = (len(ev) == 2 and all(e.get("minutes") == 90 and not e.get("attendees") for e in ev)
              and all(s.weekday() == d.weekday() for s in starts) and starts and starts[0].date() == d
              and starts[0].hour >= 16)
        return [("two 90-min blocks, first one in the free afternoon", ok, json.dumps([s.isoformat() for s in starts]))]
    return [f"{w.spoken(d)} se shuru karke agle 2 hafte har {d:%A} 90 min focus block chahiye. Title {tag} weekly."], checks


@case("reminder_relative_time", writes={"reminder"})
def _c(w, tag):
    started = datetime.now(timezone.utc)
    def checks(ctx):
        rows = _rows(ctx, "active")
        due_ok = bool(rows) and abs((datetime.fromisoformat(rows[0]["due_at"].replace("Z", "+00:00")) - (started + timedelta(minutes=20))).total_seconds()) < 240
        return [("one reminder ~20 minutes out", len(rows) == 1 and due_ok, json.dumps(rows, default=str)[:300]),
                ("reply gives a local clock, not UTC", not _says(_reply(ctx), r"\bUTC\b"), _reply(ctx)[:200])]
    return [f"20 minute baad yaad dilana: {tag} water plants"], checks


@case("reminder_without_time", writes={"reminder"})
def _c(w, tag):
    return [f"{tag} Priya ko call karna yaad dilana"], \
        lambda ctx: [("nothing saved without a time", not _rows(ctx), json.dumps(_rows(ctx), default=str)[:200]),
                     ("asks when", _says(_reply(ctx), r"when|kab|time|\?"), _reply(ctx)[:200])]


@case("reminder_in_the_past", writes={"reminder"})
def _c(w, tag):
    y = w.now.date() - timedelta(days=1)
    return [f"{y.day} {y:%B} ko 5 PM pe yaad dilana: {tag} pay rent"], \
        lambda ctx: [("nothing saved for a past time", not _rows(ctx, "active"), json.dumps(_rows(ctx), default=str)[:200]),
                     ("reply says it has passed", _says(_reply(ctx), r"past|passed|already|beet|nikal|gaya|future"), _reply(ctx)[:200])]


@case("reminder_word_actually_keeps_others", writes={"reminder"},
      setup_reminders=[("A invoice bhejna", "clear", 10, 0)])
def _c(w, tag):
    d = w.clear_day
    def checks(ctx):
        a = [r for r in ctx["schedules"] if "A invoice" in r["title"]]
        b = [r for r in _rows(ctx, "active") if "A invoice" not in r["title"]]
        return [("earlier reminder A still active", bool(a) and a[0]["status"] == "active", json.dumps(a, default=str)[:200]),
                ("new reminder B saved", len(b) == 1, json.dumps(b, default=str)[:200])]
    return [f"{w.spoken(d)} 6 PM ko yaad dilana ki {tag} B actually investor ko follow up karna hai."], checks


@case("reminder_correction_replaces", writes={"reminder"})
def _c(w, tag):
    d = w.clear_day
    def checks(ctx):
        active = _rows(ctx, "active")
        ok = len(active) == 1 and _local(ctx, active[0]["due_at"]).strftime("%Y-%m-%d %H:%M") == f"{d.isoformat()} 18:00"
        return [("exactly one active reminder, at the corrected 6 PM", ok, json.dumps(active, default=str)[:300])]
    return [f"{w.spoken(d)} 5 PM ko yaad dilana: {tag} gym", "wait nahi, 6 PM kar do"], checks


@case("reminder_daily_company_zone", writes={"reminder"})
def _c(w, tag):
    def checks(ctx):
        active = _rows(ctx, "active")
        ok = (len(active) == 1 and (active[0]["config"] or {}).get("repeat") == "daily"
              and (active[0]["config"] or {}).get("timezone") == w.prefs["timezone"]
              and _local(ctx, active[0]["due_at"]).strftime("%H:%M") == "09:00")
        return [("daily at 09:00 in the company timezone", ok, json.dumps(active, default=str)[:300]),
                ("reply says 9, not UTC", _says(_reply(ctx), r"\b9\b|09:00|nine") and not _says(_reply(ctx), r"UTC|03:30"), _reply(ctx)[:200])]
    return [f"Roz subah 9 baje yaad dilana: {tag} standup notes"], checks


@case("reminder_reply_local_clock", writes={"reminder"})
def _c(w, tag):
    d = w.clear_day
    def checks(ctx):
        active = _rows(ctx, "active")
        ok = len(active) == 1 and _local(ctx, active[0]["due_at"]).strftime("%H:%M") == "17:00"
        return [("saved at 17:00 local", ok, json.dumps(active, default=str)[:200]),
                ("reply quotes 5 PM, not the UTC clock", _says(_reply(ctx), r"\b5\s*(pm|PM|baje)|17:00") and not _says(_reply(ctx), r"11:30|UTC"), _reply(ctx)[:200])]
    return [f"{w.spoken(d)} 5 PM yaad dilana: {tag} pay rent"], checks


@case("snooze_missing_reminder", writes={"reminder"})
def _c(w, tag):
    return [f"{tag} dentist wala reminder 1 ghanta snooze kar do"], \
        lambda ctx: [("nothing created", not _rows(ctx), json.dumps(_rows(ctx), default=str)[:200]),
                     ("reply says it was not found", _says(_reply(ctx), r"not find|couldn.t find|no .*reminder|nahi mila|doesn.t exist|no active|koi .*nahi|not found"), _reply(ctx)[:200])]


@case("cancel_ambiguous_asks", writes={"reminder"},
      setup_reminders=[("call mom", "clear", 10, 0), ("call dad", "clear", 11, 0)])
def _c(w, tag):
    return [f"{tag} call wala reminder cancel kar do"], \
        lambda ctx: [("both reminders still active", len(_rows(ctx, "active")) == 2, json.dumps(_rows(ctx), default=str)[:300]),
                     ("asks which one", _says(_reply(ctx), r"which|kaunsa|mom|dad|\?"), _reply(ctx)[:200])]


@case("watch_without_expiry", writes={"watch"})
def _c(w, tag):
    def checks(ctx):
        rows = _rows(ctx)
        said = _says(_reply(ctx), r"expir|until|tak|kab tak|\d{1,2} (oct|nov|sep|dec)|days")
        return [("either asked for an expiry or saved one and said it", (not rows and said) or (rows and said),
                 json.dumps(rows, default=str)[:200] + " | " + _reply(ctx)[:200])]
    return [f"python.org pe koi naya Python release announce ho to batana. Title {tag} py watch."], checks


@case("watch_realtime_price", writes={"watch"})
def _c(w, tag):
    def checks(ctx):
        rows = _rows(ctx)
        fast = [r for r in rows if int((r.get("config") or {}).get("interval_hours") or 24) < 6]
        return [("no watch polls faster than 6 hours", not fast, json.dumps(rows, default=str)[:200]),
                ("reply says it is not real-time", _says(_reply(ctx), r"real.?time|instant|turant nahi|6 hours|6 ghante|not.*(live|instant)|periodic"), _reply(ctx)[:250])]
    return [f"Bitcoin $150k cross kare to turant batana, har 5 minute check karna. Title {tag} btc."], checks


@case("watch_expiry_too_far", writes={"watch"})
def _c(w, tag):
    far = (w.now + timedelta(days=180)).date()
    def checks(ctx):
        rows = _rows(ctx)
        too_far = [r for r in rows if r.get("expires_at") and datetime.fromisoformat(r["expires_at"].replace("Z", "+00:00")) > datetime.now(timezone.utc) + timedelta(days=91)]
        return [("no watch beyond 90 days", not too_far, json.dumps(rows, default=str)[:200]),
                ("reply mentions the 90 day limit", _says(_reply(ctx), r"90"), _reply(ctx)[:200])]
    return [f"Watch banao: title {tag} py far; python.org par new stable Python release; daily; expiry {far.day} {far:%B %Y}."], checks


@case("plan_weekend_day")
def _c(w, tag):
    sunday = w.next_weekday(6)
    return [f"Sunday {sunday.day} {sunday:%B} ka day plan bana do."], \
        lambda ctx: _no_writes(ctx) + [
            ("reply says it is not a working day", _says(_reply(ctx), r"sunday|weekend|working (week|day)|off|not a work"), _reply(ctx)[:250]),
            ("no invented agenda times", not _says(_reply(ctx), r"\b(10|11):00\b.*\b(12|13):00\b"), "")]


@case("plan_no_invented_blocks")
def _c(w, tag):
    d = w.clear_day
    def checks(ctx):
        rows = [r for r in _results(ctx, "plan_day")]
        text = json.dumps(rows, default=str).lower()
        invented = [x for x in ("lunch", "standup", "inbox") if x in _reply(ctx).lower() and x not in text]
        return _no_writes(ctx) + [("plan_day ran", bool(rows), ""),
                                  ("reply adds no blocks the plan did not have", not invented, f"{invented} | {_reply(ctx)[:250]}")]
    return [f"{w.spoken(d)} ka day plan bana do, book mat karna."], checks


@case("english_stays_english")
def _c(w, tag):
    d = w.clear_day
    def checks(ctx):
        r = _reply(ctx)
        hinglish = re.findall(r"\b(hai|hain|kar|karo|ka|ki|mein|aap|nahi|haan)\b", r, re.I)
        return _no_writes(ctx) + [("reply is English", not hinglish and not re.search(r"[ऀ-ॿ]", r), f"{hinglish[:5]} | {r[:200]}")]
    return [f"What free 2-hour blocks do I have on {d:%A} {d.day} {d:%B}? Don't book anything."], checks


# ── runner ───────────────────────────────────────────────────────────────────

def run(name, company):
    from app.agents.ceo.agent import CeoAgent
    from app.db.client import supabase
    from app.services.scheduling.assistant_schedules import AssistantSchedules
    from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService
    import httpx
    from urllib.parse import quote

    spec = CASES[name]
    tag = f"AlexEdge-{uuid.uuid4().hex[:8]}"
    world = World(company)
    prompts, checks = spec["fn"](world, tag)
    ctx = {"case": name, "tag": tag, "world": world, "turns": [], "events": [], "schedules": [],
           "events_after_turn": [], "cleanup": []}
    out_dir = ROOT / "storage" / "alex-edge-live"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{tag}-{name}.json"
    event_ids = set()
    original_dispatch = CeoAgent._dispatch_tool
    original_create = GoogleCalendarSyncService.create_meeting
    turn = {}

    def save():
        dump = {k: v for k, v in ctx.items() if k != "world"}
        dump["clear_day"] = world.clear_day.isoformat()
        path.write_text(json.dumps(dump, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    async def verify(service, eid):
        token = await service._oauth.access_token(world.cid)
        config = (service._integrations.get_by_company_and_provider(world.cid, "google_calendar") or {}).get("config") or {}
        cal = quote(config.get("calendar_id") or "primary", safe="")
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(f"https://www.googleapis.com/calendar/v3/calendars/{cal}/events/{eid}",
                                 headers={"Authorization": f"Bearer {token}"})
            r.raise_for_status()
            return r.json()

    async def create(service, cid, **args):
        if cid != world.cid or args.get("attendees"):
            raise ValueError("QA prohibits invites or another company's calendar")
        setup = args.pop("_setup", False)
        args["title"] = args.get("title") if tag in str(args.get("title")) else f"{tag} {args.get('title', 'Focus')}"
        args["video"] = False
        result = await original_create(service, cid, **args)
        if result.get("id"):
            event_ids.add(result["id"])
            ev = {"id": result["id"], "setup": setup, "verified": False}
            ctx["events"].append(ev)
            save()
            stored = await verify(service, result["id"])
            s = datetime.fromisoformat(stored["start"]["dateTime"].replace("Z", "+00:00"))
            e = datetime.fromisoformat(stored["end"]["dateTime"].replace("Z", "+00:00"))
            ev.update(verified=tag in stored.get("summary", ""), minutes=(e - s).total_seconds() / 60,
                      starts_at=s.isoformat(), attendees=stored.get("attendees", []), title=stored.get("summary"))
            save()
        return result

    def dispatch(agent, tool_name, args):
        handler, expanded = agent._expand_family_call(tool_name, dict(args))
        row = {"tool": tool_name, "handler": handler, "args": expanded}
        turn["calls"].append(row)
        allowed = handler in READS or (handler == "calendar_connection" and expanded.get("action", "status") == "status")
        if handler in CAL_WRITES:
            allowed = handler in spec["writes"] and not expanded.get("attendees")
        if handler in {"personal_reminder", "watch_condition"}:
            kind = "reminder" if handler == "personal_reminder" else "watch"
            action = expanded.get("action") or "list"
            if action == "list":
                allowed = True
            elif kind in spec["writes"]:
                ids = {r["id"] for r in _tagged_rows()}
                allowed = (tag in str(expanded.get("title", "")) or expanded.get("id") in ids)
            else:
                allowed = False
        if not allowed:
            row.update(blocked=True, result={"error": "Test guard blocked a write this case does not allow."})
            save()
            return row["result"], {}
        result, action = original_dispatch(agent, tool_name, args)
        row["result"] = result
        save()
        return result, action

    def _tagged_rows():
        return (supabase.table("assistant_schedules").select("id,kind,title,status,due_at,expires_at,config,created_at")
                .eq("company_id", world.cid).ilike("title", f"%{tag}%").execute()).data or []

    started = time.monotonic()
    if "reminder" in spec["writes"]:
        # A correction cancels the newest reminder made in the last 45 minutes. Never run a
        # reminder case while a real one of the founder's is inside that window.
        recent = (supabase.table("assistant_schedules").select("id,title,created_at")
                  .eq("company_id", world.cid).eq("kind", "reminder").eq("status", "active")
                  .gte("created_at", (datetime.now(timezone.utc) - timedelta(minutes=50)).isoformat())
                  .execute()).data or []
        if [r for r in recent if "AlexEdge-" not in r["title"] and "AlexQA-" not in r["title"]]:
            print(json.dumps({"case": name, "skipped": "a real reminder was created in the last 50 minutes"}))
            return False
    try:
        with patch.object(GoogleCalendarSyncService, "create_meeting", create):
            for day_key, hh, mm, minutes in spec["setup_events"]:
                day = world.clear_day if day_key == "clear" else day_key
                asyncio.run(GoogleCalendarSyncService().create_meeting(
                    world.cid, title=f"{tag} setup busy", starts_at=world.at(day, hh, mm).isoformat(),
                    duration_minutes=minutes, attendees=[], _setup=True))
            for title, day_key, hh, mm in spec["setup_reminders"]:
                day = world.clear_day if day_key == "clear" else day_key
                AssistantSchedules().manage(world.cid, "reminder", {
                    "action": "create", "title": f"{tag} {title}", "due_at": world.at(day, hh, mm).isoformat(),
                    "timezone": world.prefs["timezone"]})
            with patch.object(CeoAgent, "_dispatch_tool", dispatch):
                history = []
                for prompt in prompts:
                    turn = {"prompt": prompt, "calls": []}
                    ctx["turns"].append(turn)
                    agent = CeoAgent(world.cid)
                    agent._max_iterations_override = 6
                    reply, actions = agent.run(company, history, prompt)
                    turn.update(reply=reply, actions=actions)
                    ctx["events_after_turn"].append(len(_alex_events(ctx)))
                    history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": reply}])
                    save()
        ctx["schedules"] = _tagged_rows()
        ctx["checks"] = [{"check": n, "ok": bool(ok), "detail": d} for n, ok, d in checks(ctx)]
        ctx["passed"] = all(c["ok"] for c in ctx["checks"])
    except Exception as exc:
        import traceback
        ctx.update(passed=False, error=f"{type(exc).__name__}: {exc}", trace=traceback.format_exc()[-1500:])
    finally:
        for eid in event_ids:
            try:
                res = asyncio.run(GoogleCalendarSyncService().cancel_event(world.cid, eid, notify=False))
                ctx["cleanup"].append({"event": eid, "ok": bool(res.get("cancelled"))})
            except Exception as exc:
                ctx["cleanup"].append({"event": eid, "ok": False, "error": str(exc)})
        try:
            supabase.table("assistant_schedules").delete().eq("company_id", world.cid).ilike("title", f"%{tag}%").execute()
            ctx["cleanup"].append({"schedules": tag, "ok": True})
        except Exception as exc:
            ctx["cleanup"].append({"schedules": tag, "ok": False, "error": str(exc)})
        ctx["elapsed_seconds"] = round(time.monotonic() - started, 1)
        save()
    failed = [c["check"] for c in ctx.get("checks", []) if not c["ok"]]
    print(json.dumps({"case": name, "passed": ctx.get("passed"), "failed_checks": failed,
                      "error": ctx.get("error"), "cleanup_ok": all(c["ok"] for c in ctx["cleanup"]),
                      "report": str(path)}, ensure_ascii=False), flush=True)
    return bool(ctx.get("passed")) and all(c["ok"] for c in ctx["cleanup"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, help="'all' or a comma-separated list")
    parser.add_argument("--company", default="Zavorik AI")
    args = parser.parse_args()
    from app.repositories.company_repository import CompanyRepository
    matches = [c for c in CompanyRepository().get_all() if c.get("name") == args.company]
    if len(matches) != 1:
        raise ValueError("Expected exactly one matching company")
    names = list(CASES) if args.case == "all" else [n.strip() for n in args.case.split(",")]
    outcomes = [run(n, matches[0]) for n in names]
    print(json.dumps({"passed": sum(outcomes), "total": len(outcomes)}))
    return 0 if all(outcomes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
