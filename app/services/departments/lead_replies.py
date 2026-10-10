"""A lead wrote back. Sales owns what happens next.

    their email lands in the founder's mailbox (gmail inbox sync)
        -> recognised by ADDRESS as a lead Sales wrote to - never by a name
        -> linked: a reply_received event, so the lead's thread, stage and last touch say so
        -> the Sales director reads it and decides one move:
             meeting - offer real free times through the scheduler, in their thread
             answer  - a reply written with what Sales knows about them
             nothing - a thanks, an out-of-office
           and where they stand: interested | later | not_interested | opt_out
        -> every message to them waits for the founder's approval

WHY SALES READS THESE, NOT THE GENERIC INBOX LANE. That lane answers what the mailbox
filters admit, and a two-line "send pricing?" from an address nobody has heard of is exactly
what a mailbox filter holds. We asked these people something; their answer is ours to read,
the same way the scheduler reads the answers to the times it offered. Running before that
lane, and marking what it takes, also means the founder is never asked to approve two
replies to one email.

WHOSE REPLY THIS IS. Only a reply that came after something Sales sent that lead. A lead
who wrote before we ever wrote to them - a form lead, a contact the founder already talks
to - is linked to the pipeline but not answered: that conversation is the founder's.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.services.inbox.inbound_reply_service import InboundReplyService

log = get_logger(__name__)

#: How far back a sweep looks. A reply is acted on within a tick or two of arriving; the
#: window only has to outlast an outage, not hold history.
WINDOW_DAYS = 3
MOVES = ("meeting", "answer", "nothing")
STANCES = ("interested", "later", "not_interested", "opt_out")
#: The part of the day someone asked for, as the hours searched in the company's time.
PARTS = {"morning": ("08:00", "12:00"), "afternoon": ("12:00", "17:00"),
         "evening": ("17:00", "21:00")}
_SENT = ("approved", "executed", "sent")


def _when(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def calendar(written: datetime, days: int = 28) -> str:
    """Dates to choose from, each saying which week it is in, counted from the day they
    wrote. A model asked for "next week, Tuesday or Wednesday" computes it wrong - measured,
    a bare list of dates still came back as Thursday and Friday; with the week written on
    each line it is a lookup, not arithmetic. Weeks start on Monday."""
    start = written.date()
    monday = start - timedelta(days=start.weekday())
    names = {0: "this week", 1: "next week", 2: "the week after next"}
    lines = []
    for i in range(days):
        day = start + timedelta(days=i)
        week = (day - monday).days // 7
        label = "the day they wrote" if i == 0 else names.get(week, f"in {week} weeks")
        lines.append(f"{day:%Y-%m-%d %A} - {label}")
    return "\n".join(lines)


def validated_move(raw: dict, now: datetime) -> dict:
    """The director's read of the reply, held to what code can act on. Never raises."""
    raw = raw if isinstance(raw, dict) else {}
    move = str(raw.get("move") or "").strip().lower()
    stance = str(raw.get("stance") or "").strip().lower()
    out = {"move": move if move in MOVES else "answer",
           "stance": stance if stance in STANCES else "interested",
           "summary": " ".join(str(raw.get("summary") or "").split())[:300]}
    today = now.date()
    for key in ("earliest", "latest", "come_back_on"):
        day = _when(raw.get(key))
        # A day in the past or beyond the horizon is not a window anyone can be offered.
        out[key] = (day.date().isoformat()
                    if day and today <= day.date() <= today + timedelta(days=60) else "")
    if out["earliest"] and out["latest"] and out["latest"] < out["earliest"]:
        out["latest"] = ""
    try:
        out["duration_minutes"] = max(15, min(int(raw.get("duration_minutes")), 120))
    except (TypeError, ValueError):
        out["duration_minutes"] = 30
    part = str(raw.get("part_of_day") or "").strip().lower()
    out["part_of_day"] = part if part in PARTS else ""
    if out["stance"] == "opt_out":
        # Asked not to hear from us: nothing is offered and nothing is drafted.
        out["move"] = "nothing"
    return out


def search_windows(move: dict, zone: str | None, now: datetime) -> list[tuple]:
    """Where to look for times, in order: (earliest, latest) pairs for the slot search.

    Days alone are one window. Days and a part of the day - "Tuesday or Wednesday
    afternoon" - are one window per day, because the search takes a single stretch of time
    and an afternoon on two days is two stretches. Measured: given only the two dates, the
    lead who asked for an afternoon was offered ten in the morning.
    """
    hours = PARTS.get(move.get("part_of_day") or "")
    if not hours:
        return [(move.get("earliest") or None, move.get("latest") or None)]
    from datetime import date, time
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(zone) if zone else timezone.utc
    except Exception:
        tz = timezone.utc
    if move.get("earliest"):
        first = date.fromisoformat(move["earliest"])
        last = date.fromisoformat(move["latest"]) if move.get("latest") else first
    else:
        # A part of the day and no day: the coming week, from tomorrow.
        first = now.astimezone(tz).date() + timedelta(days=1)
        last = first + timedelta(days=6)
    days = [first + timedelta(days=i) for i in range(min((last - first).days, 6) + 1)]
    start, end = time.fromisoformat(hours[0]), time.fromisoformat(hours[1])
    return [(datetime.combine(d, start, tz).isoformat(), datetime.combine(d, end, tz).isoformat())
            for d in days]


def spread_across(per_window: list[list[str]], wanted: int) -> list[str]:
    """Up to `wanted` times, taken a day at a time so two days asked for are both offered."""
    out: list[str] = []
    for depth in range(max((len(w) for w in per_window), default=0)):
        for slots in per_window:
            if depth < len(slots) and slots[depth] not in out:
                out.append(slots[depth])
    return sorted(out[:wanted])


def latest_words(row: dict) -> str:
    """Only what they wrote this time, not the thread quoted under it."""
    from app.core.email_text import body_of
    from app.services.scheduling.scheduling_reply_service import SchedulingReplyService

    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    text = body_of(raw) or row.get("preview") or ""
    return SchedulingReplyService._latest_reply_text({"raw": {"TextBody": text}})[:4000]


class SalesReplyWriter(InboundReplyService):
    """The inbox's reply writer - same rules, same approval, same send - knowing the lead.

    Not a second writer. Everything the inbox writer refuses to do (invent a price, agree
    to a date, describe what it never saw) holds for a lead too; what changes is what it
    knows, who is asking, and which department the approval belongs to.
    """

    def __init__(self, lead: dict, sales_note: str, department_id: str | None,
                 director: str | None, hold_for: str | None = None):
        self._lead, self._note = lead, sales_note
        self._department_id, self._director = department_id, director
        self._hold_for = hold_for

    def _write(self, row: dict) -> dict | None:
        written = super()._write(row)
        if written and self._hold_for:
            # What they want needs something only the founder can give. Measured: asked
            # for a call with no working hours on record, the writer answered "let me know
            # which times work" - to someone who had just named two days - and it went out
            # as an approval. Held as a draft, the founder sees what is missing instead.
            written["answers"] = False
            written["unknowns"] = self._hold_for
        return written

    @staticmethod
    def _not_for_drafting(row: dict) -> str | None:
        if row.get("draft_status"):
            return f"already {row['draft_status']}"
        if not (row.get("reply_to") or row.get("original_from")):
            return "no address to reply to"
        return None

    @staticmethod
    def _not_a_direct_email(row: dict) -> str | None:
        return None          # we wrote to this person; they wrote back

    def _as_prompt(self, row: dict) -> str:
        return f"{self._note}\n\n{super()._as_prompt(row)}"

    def _approval_by(self) -> dict:
        return {"created_by": f"{self._director or 'Sales'} (Sales)",
                "department_id": self._department_id,
                "title_prefix": "Sales reply to"}

    def _raise_approval(self, row, subject, body, unknowns):
        from app.services.inbox.inbound_reply_service import recipient
        from app.services.outreach.sales_delivery_service import SalesDeliveryService
        delivery = SalesDeliveryService(row["company_id"])
        if not delivery.enabled:
            return super()._raise_approval(row, subject, body, unknowns)
        if unknowns:
            return {"direct_delivery": True, "execution_result": {"status": "needs_you",
                    "message": unknowns}}
        result = delivery.send({"lead_id": self._lead["id"], "to": recipient(row),
                                "subject": subject, "body": body,
                                "thread_id": self._thread_id(row),
                                "reply_from": row.get("reply_from") or ""}, reply_id=str(row["id"]))
        return {"direct_delivery": True, "execution_result": result}


class LeadReplies:

    def run_for_all_companies(self, *, now: datetime | None = None) -> dict:
        from app.db.client import supabase

        now = now or datetime.now(timezone.utc)
        rows = (supabase.table("leads").select("id,company_id,email,source_detail")
                .not_.is_("email", "null").limit(5000).execute().data or [])
        by_company: dict[str, dict[str, str]] = {}
        for r in rows:
            if "self-test:" in str(r.get("source_detail") or ""):
                continue
            addr = str(r.get("email") or "").strip().lower()
            if "@" in addr:
                by_company.setdefault(str(r["company_id"]), {})[addr] = str(r["id"])
        counts: dict[str, int] = {}
        for company_id, addresses in by_company.items():
            try:
                for key, value in self.run_for_company(company_id, addresses, now=now).items():
                    counts[key] = counts.get(key, 0) + value
            except Exception as e:
                counts["failed"] = counts.get("failed", 0) + 1
                log.warning(f"lead replies failed for {company_id}: {e}")
        return counts

    def run_for_company(self, company_id: str, addresses: dict[str, str], *,
                        now: datetime | None = None) -> dict:
        from app.db.client import supabase

        now = now or datetime.now(timezone.utc)
        since = (now - timedelta(days=WINDOW_DAYS)).isoformat()
        recent = (supabase.table("inbound_emails")
                  .select("id,original_from,reply_to,received_at,attention_by")
                  .eq("company_id", company_id).gte("received_at", since)
                  .order("received_at").limit(300).execute().data or [])
        out: dict[str, int] = {}
        for r in recent:
            addr = str(r.get("reply_to") or r.get("original_from") or "").strip().lower()
            sender = str(r.get("original_from") or "").strip().lower()
            lead_id = addresses.get(addr) or addresses.get(sender)
            if not lead_id or r.get("attention_by") == "sales":
                continue
            row = (supabase.table("inbound_emails").select("*").eq("id", r["id"])
                   .limit(1).execute().data or [None])[0]
            if not row:
                continue
            result = self.handle(company_id, row, lead_id, now)
            out[result] = out.get(result, 0) + 1
        return out

    # ── one reply ────────────────────────────────────────────────────────────

    def handle(self, company_id: str, row: dict, lead_id: str, now: datetime) -> str:
        lead = self._lead(company_id, lead_id)
        if not lead:
            return "no_lead"
        self._link(company_id, row, lead)

        # Someone else already owns this message: the scheduler (an answer to times we
        # offered) or the inbox writer (it drafted before this ran).
        if row.get("attention_by") == "scheduling" or row.get("draft_status"):
            return "linked"
        sent = self._last_sent(company_id, lead_id, before=row.get("received_at"))
        if not sent:
            return "linked"                  # not a reply to us - the founder's conversation

        company, dept, director = self._sales(company_id)
        if not dept:
            return "linked"
        words = latest_words(row)
        move = validated_move(self._decide(company, director, lead, sent, row, words, now), now)
        self._record_stance(company_id, lead, move, now)

        hold_for = None
        if move["move"] == "meeting":
            opened, why_not = self._offer_times(company, lead, row, move)
            if opened:
                self._take(row, f"Sales is offering times for a call (scheduling {opened})",
                           draft_status="skipped")
                return "meeting"
            # They still asked; the draft is kept for the founder with the real reason.
            hold_for = f"which times to offer them - {why_not}"
        if move["move"] in ("answer", "meeting"):
            writer = SalesReplyWriter(lead, self._sales_note(lead, sent, move, director),
                                      str(dept["id"]), (director or {}).get("name"),
                                      hold_for=hold_for)
            self._settle_identity(row)
            fresh = self._reload(row)
            result = writer.draft(fresh)
            if result.get("failed"):
                return "failed"
            if result.get("draft_status") == "needs_you":
                # Written, but what they asked is something only the founder knows. Kept as
                # a draft for them to finish, not raised as an approval to reject.
                self._take(row, f"Sales drafted a reply that needs you for: "
                                f"{result.get('unknowns') or 'what they asked'}")
                return "needs_founder"
            action = "sent" if result.get("draft_status") == "sent" else "drafted"
            self._take(row, f"Sales {action} the reply ({move['summary'][:120]})")
            return "answered"
        self._take(row, f"Sales read it - nothing to reply ({move['stance']}: "
                        f"{move['summary'][:120]})", draft_status="skipped")
        return "noted"

    # ── the pieces ───────────────────────────────────────────────────────────

    @staticmethod
    def _lead(company_id: str, lead_id: str) -> dict | None:
        from app.db.client import supabase
        rows = (supabase.table("leads").select("*").eq("id", lead_id)
                .eq("company_id", company_id).limit(1).execute().data or [])
        return rows[0] if rows else None

    @staticmethod
    def _link(company_id: str, row: dict, lead: dict) -> None:
        """The reply, on the lead: its thread, its stage, its last touch. Once."""
        from app.repositories.sales_event_repository import REPLY_RECEIVED, SalesEventRepository
        from app.services.outreach.sales_event_worker import SalesEventWorker

        recorded = SalesEventRepository().record(
            company_id, provider="inbox", type=REPLY_RECEIVED, lead_id=str(lead["id"]),
            provider_event_id=f"inbound:{row['id']}",
            payload={"from": row.get("original_from"), "subject": row.get("subject"),
                     "body": latest_words(row), "message_id": row.get("message_id"),
                     "thread_id": row.get("thread_id"), "inbound_email_id": str(row["id"]),
                     "received_at": row.get("received_at")})
        if recorded.get("event"):
            SalesEventWorker().run_once(company_id=company_id, limit=10)

    @staticmethod
    def _last_sent(company_id: str, lead_id: str, *, before) -> dict | None:
        """The last thing Sales sent this lead before they wrote - what they are answering."""
        from app.db.client import supabase
        query = (supabase.table("messages").select("subject,body,sent_at,created_at")
                 .eq("company_id", company_id).eq("lead_id", lead_id)
                 .eq("direction", "outbound").not_.is_("sent_at", "null"))
        if before:
            query = query.lte("sent_at", before)
        messages = query.order("sent_at", desc=True).limit(1).execute().data or []
        if messages:
            return {"status": "sent", "payload": {"lead_id": lead_id, **messages[0]},
                    "created_at": messages[0]["sent_at"]}
        rows = (supabase.table("approvals").select("status,payload,reviewed_at,created_at")
                .eq("company_id", company_id).eq("type", "outreach_email")
                .in_("status", list(_SENT)).order("created_at", desc=True)
                .limit(200).execute().data or [])
        cutoff = _when(before)
        for r in rows:
            from app.services.departments.outcomes import outreach_sent
            if not outreach_sent(r):
                continue
            if str((r.get("payload") or {}).get("lead_id") or "") != str(lead_id):
                continue
            at = _when(r.get("reviewed_at") or r.get("created_at"))
            if not cutoff or not at or at <= cutoff:
                return r
        return None

    @staticmethod
    def _sales(company_id: str) -> tuple[dict, dict | None, dict | None]:
        from app.repositories.company_repository import CompanyRepository
        from app.repositories.department_repository import DepartmentRepository
        from app.services.departments.charters import SALES, charter_for
        from app.services.departments.loop import DepartmentLoop

        company = CompanyRepository().get_by_id(company_id) or {"id": company_id}
        dept = next((d for d in DepartmentRepository().get_by_company(company_id) or []
                     if charter_for(d.get("name")) is SALES and not d.get("is_temporary")), None)
        director = DepartmentLoop._director(dept, SALES) if dept else None
        return company, dept, director

    @staticmethod
    def _sales_note(lead: dict, sent: dict, move: dict, director: dict | None) -> str:
        """What Sales knows about this person, for the writer. Facts on record only."""
        p = sent.get("payload") or {}
        lines = [
            "THIS IS A SALES LEAD answering something Sales sent them. Write as the founder, "
            "in the same thread.",
            f"Company: {lead.get('company_name') or lead.get('target_domain') or 'unknown'}"
            f" | stage {lead.get('status')}"
            + (f" | contact {lead.get('name')}" if lead.get("name") else ""),
        ]
        if lead.get("notes"):
            lines.append(f"Pipeline notes: {str(lead['notes'])[:800]}")
        lines.append(f"WHAT WE LAST SENT THEM (subject: {p.get('subject') or '-'}):\n"
                     f"{str(p.get('body') or '')[:1500]}")
        if move.get("move") == "meeting":
            lines.append("They want a call, but no times could be offered automatically - "
                         "do not name a time; put 'which times to offer' in unknowns.")
        lines.append("Anything about price, discount, terms or what the product does that "
                     "is not in the facts or above is unknown - put it in unknowns.")
        return "\n".join(lines)

    def _decide(self, company: dict, director: dict | None, lead: dict, sent: dict,
                row: dict, words: str, now: datetime) -> dict:
        name = (director or {}).get("name") or "the Sales director"
        system = (
            f"You are {name}, running Sales at {company.get('name') or 'the company'}. A lead "
            "your team wrote to has written back. Decide what Sales does next - one move:\n"
            "- meeting: they want to talk, meet, see a demo or get on a call, now or later.\n"
            "- answer: they asked something, or said something that deserves a reply.\n"
            "- nothing: nothing needs a reply - a plain thanks, an automatic out-of-office.\n"
            "And where they stand: interested | later (they said when to come back) | "
            "not_interested | opt_out (they asked not to be contacted again).\n"
            "For a meeting, give the earliest and latest day they would accept - empty when "
            "they named no time - and the part of the day they asked for, when they named "
            "one. For 'later', the day they said. Do not work dates out: "
            "find them in the calendar below, where every line says its weekday and which "
            "week it is in, counted from the day they wrote. Judge only from their words "
            "and what we sent; never assume a time they did not give.\n"
            'Return ONLY JSON: {"move": "meeting|answer|nothing", "stance": '
            '"interested|later|not_interested|opt_out", "earliest": "YYYY-MM-DD", '
            '"latest": "YYYY-MM-DD", "part_of_day": "morning|afternoon|evening|any", '
            '"duration_minutes": 30, "come_back_on": "YYYY-MM-DD", '
            '"summary": "what they said, one line"}'
        )
        user = json.dumps({
            "calendar": calendar(_when(row.get("received_at")) or now),
            "lead": {"company": lead.get("company_name"), "stage": lead.get("status"),
                     "notes": lead.get("notes")},
            "what_we_sent": {"subject": (sent.get("payload") or {}).get("subject"),
                             "body": str((sent.get("payload") or {}).get("body") or "")[:1500]},
            "their_reply": {"subject": row.get("subject"), "words": words},
        }, ensure_ascii=False, default=str)
        try:
            from app.services.outreach.public_contacts import _ask
            return _ask(system, user)
        except Exception as e:
            log.warning(f"lead reply: decision call failed: {e}")
            return {}

    @staticmethod
    def _record_stance(company_id: str, lead: dict, move: dict, now: datetime) -> None:
        """Where they stand, on the lead - so the director's next look starts from it."""
        from app.repositories.lead_repository import LeadRepository

        repo = LeadRepository()
        said = move["summary"] or move["stance"]
        line = f"{now:%Y-%m-%d} they wrote: {said}" + (
            f" (come back on {move['come_back_on']})" if move.get("come_back_on") else "")
        notes = (str(lead.get("notes") or "") + "\n" + line).strip()[-1500:]
        # Also as a field: what came of an email is what Sales learns which kind of company
        # to go after from (departments/learning), and a line of prose cannot be counted.
        qualification = {**(lead.get("qualification") or {}),
                         "reply": {"stance": move["stance"], "at": now.isoformat(),
                                   "summary": str(said)[:300]}}
        repo.update(lead["id"], company_id, {"notes": notes, "qualification": qualification})
        if move["stance"] == "opt_out":
            # The hard stop every send path checks. No reason passed: it would overwrite
            # the notes just written with the first 300 characters of them.
            repo.mark_do_not_contact(lead["id"], company_id)
        if move["stance"] in ("not_interested", "opt_out"):
            repo.advance_stage(lead["id"], company_id, "lost", by="sales",
                               note=said[:120])

    @staticmethod
    def _offer_times(company: dict, lead: dict, row: dict,
                     move: dict) -> tuple[str | None, str]:
        """Open the scheduler's conversation with them, in their thread.

        Returns (its id, "") or (None, why no times could be offered)."""
        from app.repositories.scheduling_request_repository import SchedulingRequestRepository
        from app.services.scheduling.availability_service import AvailabilityService
        from app.services.scheduling.scheduling_reply_service import SchedulingReplyService

        email = str(row.get("reply_to") or row.get("original_from") or "").strip().lower()
        requests = SchedulingRequestRepository()
        if requests.open_for(company["id"], email):
            # One offer at a time: times are already with them and the scheduler owns it.
            return None, "times have already been offered to them and are still open"
        # A meeting, not an interview: the days they named are tried inside the working
        # week first and outside it if nothing fits - an evening or a Saturday they asked
        # for is theirs to have.
        avail = AvailabilityService()
        zone = (avail._prefs.get(company["id"]) or {}).get("timezone")
        found, per_window = {}, []
        for earliest, latest in search_windows(move, zone, datetime.now(timezone.utc)):
            found = avail.open_slots(
                company["id"], duration_minutes=move["duration_minutes"], count=3,
                earliest=earliest, latest=latest, allow_outside_hours=True)
            if found.get("code") == "SCHEDULING_NOT_CONFIGURED":
                break
            per_window.append(found.get("slots") or [])
        slots = spread_across(per_window, 3)
        if not slots and move.get("part_of_day") and found.get("code") != "SCHEDULING_NOT_CONFIGURED":
            # Nothing free in the part of the day they asked for: the days themselves are
            # still worth offering, and the email shows the times so they can say no.
            found = avail.open_slots(
                company["id"], duration_minutes=move["duration_minutes"], count=3,
                earliest=move["earliest"] or None, latest=move["latest"] or None,
                allow_outside_hours=True)
            slots = found.get("slots") or []
        if slots:
            found = {"slots": slots, "timezone": zone}
        if found.get("error") or not found.get("slots"):
            log.info(f"lead reply: no times to offer {email}: {found.get('error')}")
            return None, ("the company has no time zone on file, so a time cannot be "
                          "stated" if found.get("code") == "SCHEDULING_NOT_CONFIGURED"
                          else f"no free time was found ({found.get('error') or 'none'})")
        req = requests.open(
            company["id"], contact_email=email, purpose="a call",
            options=found["slots"], duration_minutes=move["duration_minutes"],
            contact_name=lead.get("name"), timezone_name=found.get("timezone"),
            created_by="sales", account_ref=row.get("forwarded_by") or None,
            reply_from=row.get("original_to") or None,
            window_from=move["earliest"] or None, window_to=move["latest"] or None)
        if not req:
            return None, "the scheduling conversation could not be opened"
        if row.get("thread_id"):
            req = requests.patch(str(req["id"]), {"thread_id": row["thread_id"]}) or req
        # Sent through the scheduler's own gate now, not on the next tick: with autosend
        # off that is an approval the founder sees at once.
        try:
            SchedulingReplyService()._send_offer(req)
        except Exception as e:
            log.warning(f"lead reply: offer for {email} not raised yet: {e}")
        return str(req["id"]), ""

    @staticmethod
    def _settle_identity(row: dict) -> None:
        """Reply from the mailbox they wrote to - the one Sales wrote from."""
        if row.get("reply_account_ref") is not None and row.get("reply_from"):
            return
        from app.db.client import supabase
        supabase.table("inbound_emails").update({
            "reply_from": row.get("original_to") or row.get("to_address") or "",
            "reply_account_ref": row.get("forwarded_by") or "",
            "identity_status": "resolved"}).eq("id", row["id"]).execute()

    @staticmethod
    def _reload(row: dict) -> dict:
        from app.db.client import supabase
        return (supabase.table("inbound_emails").select("*").eq("id", row["id"])
                .limit(1).execute().data or [row])[0]

    @staticmethod
    def _take(row: dict, why: str, *, draft_status: str | None = None) -> None:
        """Out of the generic lanes: Sales has it."""
        from app.db.client import supabase
        fields = {"attention": "hold", "attention_by": "sales", "attention_reason": why[:300],
                  "attention_at": datetime.now(timezone.utc).isoformat()}
        if draft_status:
            fields["draft_status"] = draft_status
            fields["draft_error"] = why[:300]
        try:
            supabase.table("inbound_emails").update(fields).eq("id", row["id"]).execute()
        except Exception as e:
            log.warning(f"lead reply: could not mark {row.get('id')} as Sales': {e}")
