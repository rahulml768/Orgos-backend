"""Reminding the other person, the day before.

The founder already gets a brief two hours out - `MeetingPrepService` has done that for a
while. Nobody reminds the person on the other side, and they are the one who agreed to a
time days ago and has not thought about it since. A no-show is almost never a decision;
it is a booking made on Monday for a Thursday nobody looked at again.

BOUNDED BY CONSTRUCTION. Every fact in the message comes from the calendar row - the time,
the length, the joining link. There is no model call in this file at all, which is not an
optimisation: a reminder is the one message where there is nothing to decide, and a
sentence assembled from a diary cannot say something the diary does not.

WHO GETS ONE, AND WHO DOES NOT:

    exactly one external guest   they do. They agreed to a time and may have forgotten it.
    several guests               nobody. A round of identical reminders to a group is a
                                 mailing list, and the founder did not ask to run one.
    only colleagues              nobody. They share the calendar; this would be noise.
    nobody at all                nothing to remind anyone about.

ONCE, AND ONLY IF IT IS STILL ON. Checked immediately before sending, because the gap
between "there is a meeting tomorrow" and the reminder going out is exactly where a
cancellation lands.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: How far ahead to remind. Far enough to be useful - they can still move their day - and
#: close enough that it is about tomorrow rather than about next week.
LEAD_MIN_HOURS = 12
LEAD_MAX_HOURS = 30

#: Reminders per company per sweep.
MAX_PER_SWEEP = 5

MARKER = "meeting_reminded"
MARKER_LOOKBACK = 400


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def reminder_text(name: str | None, when: str, minutes: int, join_url: str | None,
                  zone: str) -> tuple[str, str]:
    """Subject and body, assembled from the diary. No model, nothing to invent."""
    first = (name or "").strip().split(" ")[0] if (name or "").strip() else ""
    greeting = f"Hi {first}," if first and "@" not in first else "Hi,"
    joining = f"\n\nJoining link: {join_url}" if join_url else ""
    return (
        f"Tomorrow: {when}",
        f"{greeting}\n\n"
        f"Just a reminder that we have {minutes} minutes together tomorrow at "
        f"{when} ({zone}).{joining}\n\n"
        f"If something has come up, reply here and we'll move it."
    )


class MeetingReminderService:

    def __init__(self):
        from app.repositories.memory_repository import MemoryRepository

        self._memory = MemoryRepository()

    # ── The sweep ────────────────────────────────────────────────────────────

    def run_for_all_companies(self) -> dict:
        totals = {"reminded": 0, "skipped": 0}
        try:
            from app.repositories.company_repository import CompanyRepository

            companies = CompanyRepository().get_all()
        except Exception as e:
            log.warning(f"reminders: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            try:
                for k, v in self.sweep(cid, company=c).items():
                    totals[k] = totals.get(k, 0) + v
            except Exception as e:
                log.warning(f"reminders failed for {cid}: {e}")
        return totals

    def sweep(self, company_id: str, company: dict | None = None) -> dict:
        counts = {"reminded": 0, "skipped": 0}
        done = self._marked(company_id)
        if done is None:
            # Cannot tell who was already reminded, and two identical reminders is worse
            # than none - the second one is what makes it read as automated.
            return counts

        sender = self._sender(company_id)
        if not sender.get("autosend"):
            # Same scoped permission scheduling uses. A reminder is a scheduling email.
            return counts

        for row in self._upcoming(company_id):
            if counts["reminded"] >= MAX_PER_SWEEP:
                break
            rid = str(row.get("id") or "")
            if not rid or rid in done:
                continue
            guest = self._only_guest(company_id, company, row)
            if not guest:
                counts["skipped"] += 1
                continue
            # Checked here rather than earlier: the gap between listing the diary and
            # sending is exactly where a cancellation lands.
            if not self._still_on(company_id, rid):
                counts["skipped"] += 1
                continue
            if self._send(company_id, sender, row, guest):
                self._mark(company_id, rid)
                counts["reminded"] += 1
            else:
                counts["skipped"] += 1

        if counts["reminded"]:
            log.info(f"reminders[{company_id[:8]}]: {counts}")
        return counts

    def _upcoming(self, company_id: str) -> list:
        try:
            from app.services.scheduling.calendar_service import CalendarService

            rows = CalendarService().list_range(
                company_id,
                (_now() + timedelta(hours=LEAD_MIN_HOURS)).isoformat(),
                (_now() + timedelta(hours=LEAD_MAX_HOURS)).isoformat()) or []
        except Exception as e:
            log.warning(f"reminders: could not read the diary: {e}")
            return []
        return [r for r in rows if (r.get("content_type") or "") == "event"]

    def _only_guest(self, company_id: str, company: dict | None, row: dict) -> str | None:
        """The one person outside the company on this meeting, or None.

        Reuses the audience rules so "outside the company" means the same thing here as it
        does when deciding what may reach Slack - one definition, not two that drift.
        """
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        if (meta.get("kind") or "") == "travel":
            # A flight is not a meeting and has nobody to remind.
            return None
        attendees = [a for a in (meta.get("attendees") or []) if isinstance(a, str) and a]
        if not attendees:
            return None
        try:
            from app.repositories.company_repository import CompanyRepository
            from app.services.social.digest_delivery import owner_email
            from app.services.scheduling.meeting_audience import classify

            company = company or CompanyRepository().get_by_id(company_id) or {}
            verdict = classify(company, attendees,
                               owner_email(company.get("owner_id") or ""))
        except Exception as e:
            log.warning(f"reminders: could not classify {row.get('title')}: {e}")
            return None
        external = verdict.get("external") or []
        # Exactly one. A round of identical reminders to a group is a mailing list.
        return external[0] if len(external) == 1 else None

    def _still_on(self, company_id: str, item_id: str) -> bool:
        try:
            from app.services.scheduling.calendar_service import CalendarService

            return bool(CalendarService().get_item(company_id, item_id))
        except Exception as e:
            log.warning(f"reminders: could not re-check {item_id}: {e}")
            return False

    def _send(self, company_id: str, sender: dict, row: dict, guest: str) -> bool:
        from app.agents.ceo.agent import CeoAgent
        from app.repositories.integration_repository import IntegrationRepository

        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        when = _parse(row.get("scheduled_at"))
        if not when:
            return False
        zone = self._zone(company_id)
        subject, body = reminder_text(
            meta.get("contact_name"), self._local(when, zone),
            int(meta.get("duration_minutes") or 30),
            meta.get("join_url") or row.get("external_hangout_link"), zone)

        agent = CeoAgent.__new__(CeoAgent)
        agent.company_id = company_id
        agent._integrations = IntegrationRepository()
        _result, action = agent._auto_send_result(
            "gmail", "gmail-send-email", f"Remind {guest}",
            {"to": guest, "subject": subject, "body": body},
            account_ref=sender.get("account_ref"),
            why=f"Scheduling emails from {sender.get('address')} are set to send "
                f"without asking in Integrations")
        if action.get("type") != "tool_action_sent":
            log.warning(f"reminders: {guest} not reminded: {action.get('message')}")
            return False
        return True

    # ── Shared bits ──────────────────────────────────────────────────────────

    @staticmethod
    def _sender(company_id: str) -> dict:
        from app.agents.ceo.agent import CeoAgent
        from app.repositories.integration_repository import IntegrationRepository

        try:
            agent = CeoAgent.__new__(CeoAgent)
            agent.company_id = company_id
            agent._integrations = IntegrationRepository()
            return agent._scheduling_sender()
        except Exception as e:
            log.warning(f"reminders: sender could not be resolved: {e}")
            return {"autosend": False}

    @staticmethod
    def _zone(company_id: str) -> str:
        try:
            from app.services.hiring.scheduling import HiringSchedulingService

            return HiringSchedulingService().get(company_id).get("timezone") or "UTC"
        except Exception:
            return "UTC"

    @staticmethod
    def _local(when: datetime, zone: str) -> str:
        from zoneinfo import ZoneInfo

        try:
            tz = ZoneInfo(zone) if zone and zone != "UTC" else timezone.utc
        except Exception:
            tz = timezone.utc
        return f"{when.astimezone(tz):%a %d %b, %I:%M %p}".replace(" 0", " ")

    def _marked(self, company_id: str) -> set | None:
        try:
            rows = self._memory.get_by_type(company_id, MARKER, limit=MARKER_LOOKBACK)
            return {(r.get("content") or "").strip() for r in rows}
        except Exception as e:
            log.warning(f"reminders: marker read failed, staying quiet: {e}")
            return None

    def _mark(self, company_id: str, key: str) -> None:
        try:
            self._memory.save(company_id, MARKER, title=None, content=key,
                              source="meeting_reminder")
        except Exception as e:
            log.debug(f"reminders: marker write skipped: {e}")
