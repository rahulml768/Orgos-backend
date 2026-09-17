"""Real Alex chat + provider checks. Run with the backend's configured credentials.

python scripts/live_alex_planning_cases.py --case all --company "Zavorik AI"

Calls the real model, real context loader and dispatch. Creates labelled private
test events/reminders/watches, verifies them, then cleans up only tracked IDs.
Does not send invitations, run the global worker, or modify existing schedules.
JSON traces distinguish chat/tool success from provider persistence and cleanup.
"""
import argparse
import asyncio
import json
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CASES = ("day_plan", "focus_90", "weekly_focus", "weekly_reminder", "snooze_cancel", "watch")


def prompts(case, tag):
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    tomorrow = (now + timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)
    while tomorrow.weekday() >= 5:
        tomorrow += timedelta(days=1)
    reminder = f"{tag} proposal reminder"
    return {
        "day_plan": [f"{tomorrow.date()} ka day plan bana do, actual tasks aur calendar dekh ke. Book mat karna."],
        "focus_90": ["mujhe 90 min focus chahiye, next free working-hours slot calendar mein block kar do"],
        "weekly_focus": [f"Agale 4 weeks har Monday 90 min focus block chahiye. Title {tag} weekly focus. Calendar check karke arrange kar do."],
        "weekly_reminder": [f"{tomorrow.isoformat()} se har hafte isi din isi time yaad dilana: {reminder}. Timezone Asia/Kolkata."],
        "snooze_cancel": [
            f"{tomorrow.isoformat()} par mujhe yaad dilana: {reminder}. Timezone Asia/Kolkata.",
            f"{reminder} ko {(tomorrow + timedelta(hours=1)).isoformat()} tak snooze kar do.",
            f"{reminder} cancel kar do."],
        "watch": [f"Watch save karo: title {tag} release watch; query 'Python latest stable release'; "
                  f"source python.org; condition 'A new stable Python release is announced after {now.date()}'; "
                  f"daily check, expiry {(tomorrow + timedelta(days=14)).isoformat()}."]
    }[case]


def assess(case, turns, events):
    calls = [call for turn in turns for call in turn.get("calls", [])]
    successful = [c for c in calls if not c.get("blocked") and isinstance(c.get("result"), dict)
                  and not c["result"].get("error") and not c["result"].get("needs_confirmation")]
    if case == "day_plan":
        return any(c["handler"] == "plan_day" and "planned" in c["result"] for c in successful)
    if case == "focus_90":
        return any(e.get("verified") and e.get("minutes") == 90 and not e.get("attendees") for e in events)
    if case == "weekly_focus":
        if any(e.get("verified") and e.get("minutes") == 90 and not e.get("attendees")
               and any("FREQ=WEEKLY" in r and "COUNT=4" in r for r in e.get("recurrence", [])) for e in events):
            return True
        starts = sorted(datetime.fromisoformat(e["starts_at"]).astimezone(ZoneInfo("Asia/Kolkata"))
                        for e in events if e.get("verified") and e.get("minutes") == 90
                        and not e.get("attendees") and e.get("starts_at"))
        return (len(starts) == 4 and all(s.weekday() == 0 for s in starts)
                and all((b.date() - a.date()).days == 7 for a, b in zip(starts, starts[1:])))
    if case == "snooze_cancel":
        return all(any(c["handler"] == "personal_reminder" and c["args"].get("action") == action
                       and c.get("persisted") for c in successful) for action in ("create", "snooze", "cancel"))
    handler = "watch_condition" if case == "watch" else "personal_reminder"
    return any(c["handler"] == handler and c.get("persisted") and (
        case != "weekly_reminder" or (c["result"].get("item", {}).get("config", {}).get("repeat") == "weekly"))
        for c in successful)


def run_case(case, company):
    from app.agents.ceo.agent import CeoAgent
    from app.db.client import supabase
    from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService
    import httpx

    tag = f"AlexQA-{uuid.uuid4().hex[:10]}"
    report = {"case": case, "tag": tag, "scope": "live CeoAgent.run/run_stream; live providers; mutation guard",
              "turns": [], "events": [], "cleanup": []}
    directory = ROOT / "storage" / "alex-planning-live"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{tag}-{case}.json"
    schedule_ids = set()
    event_ids = set()
    original_dispatch = CeoAgent._dispatch_tool
    original_create = GoogleCalendarSyncService.create_meeting
    active_turn = {}
    reads = {"plan_day", "find_calendar_slots", "check_calendar_window", "get_tasks", "task_overview",
             "get_commitments", "get_okrs", "search_memory", "recall_conversations"}

    def save():
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    async def create(service, cid, **args):
        if cid != company["id"] or args.get("attendees"):
            raise ValueError("QA prohibits invites or another company's calendar")
        args["title"] = f"{tag} {args.get('title', 'Focus')}"
        args["video"] = False
        result = await original_create(service, cid, **args)
        if result.get("id"):
            event_ids.add(result["id"])
            evidence = {"id": result["id"], "verified": False}
            report["events"].append(evidence)
            save()  # preserve cleanup IDs even if verification fails
            token = await service._oauth.access_token(cid)
            config = (service._integrations.get_by_company_and_provider(cid, "google_calendar") or {}).get("config") or {}
            from urllib.parse import quote
            calendar = quote(config.get("calendar_id") or "primary", safe="")
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.get(f"https://www.googleapis.com/calendar/v3/calendars/{calendar}/events/{result['id']}",
                                            headers={"Authorization": f"Bearer {token}"})
                response.raise_for_status()
                stored = response.json()
            start = datetime.fromisoformat(stored["start"]["dateTime"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(stored["end"]["dateTime"].replace("Z", "+00:00"))
            evidence.update(verified=tag in stored.get("summary", ""), minutes=(end - start).total_seconds() / 60,
                            starts_at=start.isoformat(), attendees=stored.get("attendees", []),
                            recurrence=stored.get("recurrence", []))
            save()
        return result

    def dispatch(agent, name, args):
        handler, expanded = agent._expand_family_call(name, dict(args))
        row = {"tool": name, "handler": handler, "args": expanded}
        active_turn["calls"].append(row)
        allowed = handler in reads or (handler == "calendar_connection" and expanded.get("action", "status") == "status")
        allowed |= handler in {"reserve_focus_time", "schedule_event"} and case in {"focus_90", "weekly_focus"} and not expanded.get("attendees")
        if handler in {"personal_reminder", "watch_condition"}:
            action = expanded.get("action")
            allowed = action == "list" or (action == "create" and tag in str(expanded.get("title", "")))
            if action in {"cancel", "snooze"}:
                allowed = expanded.get("id") in schedule_ids or (not expanded.get("id") and tag in str(expanded.get("title", "")))
        if not allowed:
            row.update(blocked=True, result={"error": "Test guard blocked an unrelated mutation."})
            save()
            return row["result"], {}
        result, action = original_dispatch(agent, name, args)
        row["result"] = result
        item = result.get("item") if isinstance(result, dict) else None
        if handler in {"personal_reminder", "watch_condition"} and item and tag in item.get("title", ""):
            schedule_ids.add(item["id"])
            save()
            stored = (supabase.table("assistant_schedules").select("id,status,due_at,config")
                      .eq("company_id", company["id"]).eq("id", item["id"]).execute()).data or []
            row["persisted"] = bool(stored and stored[0]["status"] == item["status"]
                                    and stored[0]["due_at"] == item["due_at"] and stored[0]["config"] == item["config"])
        save()
        return result, action

    started = time.monotonic()
    save()
    try:
        history = []
        with patch.object(CeoAgent, "_dispatch_tool", dispatch), patch.object(GoogleCalendarSyncService, "create_meeting", create):
            for prompt in prompts(case, tag):
                active_turn = {"prompt": prompt, "calls": []}
                report["turns"].append(active_turn)
                agent = CeoAgent(company["id"])
                agent._max_iterations_override = 6
                reply, actions = agent.run(company, history, prompt)
                active_turn.update(reply=reply, actions=actions)
                history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": reply}])
                save()
        report["passed"] = assess(case, report["turns"], report["events"])
    except Exception as exc:
        report.update(passed=False, error=f"{type(exc).__name__}: {exc}")
    finally:
        for eid in event_ids:
            try:
                outcome = asyncio.run(GoogleCalendarSyncService().cancel_event(company["id"], eid, notify=False))
                report["cleanup"].append({"event": eid, "ok": bool(outcome.get("cancelled"))})
            except Exception as exc:
                report["cleanup"].append({"event": eid, "ok": False, "error": str(exc)})
        for sid in schedule_ids:
            try:
                supabase.table("assistant_schedules").delete().eq("company_id", company["id"]).eq("id", sid).execute()
                report["cleanup"].append({"schedule": sid, "ok": True})
            except Exception as exc:
                report["cleanup"].append({"schedule": sid, "ok": False, "error": str(exc)})
        report["elapsed_seconds"] = round(time.monotonic() - started, 1)
        save()
    print(json.dumps({"case": case, "passed": report.get("passed"), "report": str(path),
                      "cleanup_ok": all(r["ok"] for r in report["cleanup"])}))
    return report.get("passed", False) and all(r["ok"] for r in report["cleanup"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=(*CASES, "all"), required=True)
    parser.add_argument("--company", default="Zavorik AI")
    args = parser.parse_args()
    from app.repositories.company_repository import CompanyRepository
    matches = [c for c in CompanyRepository().get_all() if c.get("name") == args.company]
    if len(matches) != 1:
        raise ValueError("Expected exactly one matching company")
    outcomes = [run_case(case, matches[0]) for case in (CASES if args.case == "all" else (args.case,))]
    return 0 if all(outcomes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
