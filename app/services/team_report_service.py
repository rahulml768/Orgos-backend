"""The weekly team sheet: everyone who works here, in one spreadsheet, once a week.

A founder asking "who is on the team and what are we paying" currently has to open three
screens and hold the fourth in their head. This is that question answered without being
asked, on a Monday, as a file they can forward to an accountant.

The one rule that decides everything about this file: **a column is filled from what was
recorded, or left empty.** Salary is the obvious case - most workspace members were
invited, never hired through the pipeline, and no pay was ever entered for them. A
spreadsheet that guesses there is one, or quietly drops the column when it is thin, is a
document somebody forwards to an accountant. So the cell is blank, and blank means nobody
told us, not zero.

Three kinds of row, because this company has three kinds of worker and they know different
things about themselves:

    hired through the pipeline   role, team, location, experience, pay, start date
    invited to the workspace     email, workspace role, joined - and little else
    AI agents                    role, team, active since; a price where one is paid

New this week is highlighted rather than filtered into its own tab. Somebody scanning for
"what changed" and somebody scanning for "who do we have" are the same person on different
days, and splitting the file makes them open two.
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

#: Highlight colour for anyone who arrived inside the window. Amber rather than green:
#: this is "look here", not "good".
_NEW_FILL = "FFF4E4"
_HEADER_FILL = "1F2A37"

COLUMNS = ["Name", "Kind", "Role", "Team", "Location", "Experience", "Compensation",
           "Start date", "Email", "Status"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class TeamReportService:
    """Builds the team roster and sends it as a spreadsheet."""

    # ── Gathering ────────────────────────────────────────────────────────────

    def rows(self, company_id: str, *, since: datetime | None = None) -> list[dict]:
        """One row per worker, newest arrivals first within each kind."""
        since = since or (_now() - timedelta(days=7))
        rows = self._hired(company_id) + self._members(company_id) + self._agents(company_id)
        for row in rows:
            started = _parse(row.get("_started"))
            row["is_new"] = bool(started and started >= since)
        rows.sort(key=lambda r: (not r["is_new"], r.get("Kind"), r.get("Name") or ""))
        return rows

    def _hired(self, company_id: str) -> list[dict]:
        """People hired through the pipeline - the only rows that know everything.

        Read from the candidate record because that is where the answers were actually
        given: location and experience came off their application, pay came off the offer
        the owner approved. Nothing here is derived from a job title.
        """
        try:
            cands = (supabase.table("candidates")
                     .select("name,kind,stage,profile,offer_terms,requisition_id,updated_at")
                     .eq("company_id", company_id)
                     .in_("stage", ["hired", "deployed", "onboarded"])
                     .limit(1000).execute().data) or []
        except Exception as e:
            log.warning(f"team report: hired lookup failed: {e}")
            return []

        titles = self._requisition_titles({c.get("requisition_id") for c in cands})
        out = []
        for cand in cands:
            profile = cand.get("profile") if isinstance(cand.get("profile"), dict) else {}
            terms = cand.get("offer_terms") if isinstance(cand.get("offer_terms"), dict) else {}
            title, team = titles.get(cand.get("requisition_id"), ("", ""))
            years = profile.get("experience_years")
            out.append({
                "Name": cand.get("name"),
                "Kind": "Person (hired)",
                "Role": title,
                "Team": team,
                "Location": profile.get("location") or "",
                "Experience": f"{years} yrs" if years is not None else "",
                # Blank when the offer carried no number. It often did not - comp is never
                # fabricated anywhere in this product, and it is not going to start here.
                "Compensation": terms.get("comp") or terms.get("comp_band")
                or terms.get("salary") or "",
                "Start date": str(terms.get("start_date") or cand.get("updated_at") or "")[:10],
                "Email": profile.get("email") or "",
                "Status": cand.get("stage"),
                "_started": cand.get("updated_at"),
            })
        return out

    @staticmethod
    def _requisition_titles(ids) -> dict:
        wanted = [i for i in ids if i]
        if not wanted:
            return {}
        try:
            reqs = (supabase.table("requisitions")
                    .select("id,title,target_department_id")
                    .in_("id", wanted).execute().data) or []
        except Exception as e:
            log.info(f"team report: requisition titles unavailable: {e}")
            return {}
        from app.services.hiring.common import dept_names

        teams = dept_names([r.get("target_department_id") for r in reqs])
        return {r["id"]: (r.get("title") or "", teams.get(r.get("target_department_id")) or "")
                for r in reqs}

    def _members(self, company_id: str) -> list[dict]:
        """Everyone with a seat in the workspace.

        These rows are thin on purpose. An invited teammate never filled in a location or
        a salary, so those cells stay empty rather than being filled from somewhere they
        do not belong.
        """
        try:
            members = (supabase.table("company_members")
                       .select("user_id,created_at,roles(name)")
                       .eq("company_id", company_id).limit(500).execute().data) or []
        except Exception as e:
            log.warning(f"team report: member lookup failed: {e}")
            return []
        out = []
        for m in members:
            role = m.get("roles") or {}
            out.append({
                "Name": "",
                "Kind": "Person (workspace)",
                "Role": role.get("name") if isinstance(role, dict) else "",
                "Team": "", "Location": "", "Experience": "", "Compensation": "",
                "Start date": str(m.get("created_at") or "")[:10],
                "Email": "",
                "Status": "active",
                "_started": m.get("created_at"),
                "_user_id": m.get("user_id"),
            })
        return self._name_members(out)

    @staticmethod
    def _name_members(rows: list[dict]) -> list[dict]:
        """Put a name and an address on each seat, in one lookup rather than one each.

        Through `UserRepository` rather than a query of its own. Written by hand this
        reached for a `users` table that does not exist here, then for `maybe_single`,
        which raises rather than returning nothing - two failures that both surfaced as a
        roster full of "(member)" instead of as an error anybody would chase.
        """
        ids = [r.get("_user_id") for r in rows if r.get("_user_id")]
        if not ids:
            return rows
        try:
            from app.repositories.user_repository import UserRepository

            repo = UserRepository()
            names = repo.get_display_names(ids)
            emails = {u["id"]: u.get("email") for u in
                      (repo._db.table("users_profile").select("id,email")
                       .in_("id", ids).execute().data or [])}
        except Exception as e:
            log.info(f"team report: user lookup unavailable: {e}")
            return rows
        for row in rows:
            uid = row.get("_user_id")
            row["Name"] = names.get(uid) or emails.get(uid) or "(member)"
            row["Email"] = emails.get(uid) or ""
        return rows

    def _agents(self, company_id: str) -> list[dict]:
        """The AI half of the team, with a price where one is actually being paid."""
        try:
            depts = (supabase.table("departments").select("id,name")
                     .eq("company_id", company_id).execute().data) or []
            dept_ids = [d["id"] for d in depts]
            if not dept_ids:
                return []
            agents = (supabase.table("department_employees")
                      .select("id,name,role,department_id,is_active,created_at")
                      .in_("department_id", dept_ids).limit(500).execute().data) or []
        except Exception as e:
            log.warning(f"team report: agent lookup failed: {e}")
            return []
        team_by_id = {d["id"]: d.get("name") for d in depts}
        prices = self._agent_prices(company_id)
        return [{
            "Name": a.get("name"),
            "Kind": "AI agent",
            "Role": (a.get("role") or "").replace("_", " "),
            "Team": team_by_id.get(a.get("department_id")) or "",
            "Location": "", "Experience": "",
            "Compensation": prices.get(a.get("id"), ""),
            "Start date": str(a.get("created_at") or "")[:10],
            "Email": "",
            "Status": "active" if a.get("is_active", True) else "paused",
            "_started": a.get("created_at"),
        } for a in agents]

    @staticmethod
    def _agent_prices(company_id: str) -> dict:
        """What a paid external agent costs, keyed by the employee it was hired as.

        An entitlement points at `employee_id`, not at a role - two agents can share a
        role and cost different amounts, and the role is not what anybody is billed for.
        """
        try:
            rows = (supabase.table("agent_entitlements")
                    .select("employee_id,price_amount,price_currency,price_period,status")
                    .eq("company_id", company_id).execute().data) or []
        except Exception as e:
            log.info(f"team report: entitlement prices unavailable: {e}")
            return {}
        out = {}
        for row in rows:
            if row.get("status") == "cancelled" or row.get("price_amount") is None:
                continue
            out[row.get("employee_id")] = (f"{row.get('price_currency') or ''} "
                                           f"{row.get('price_amount')}/"
                                           f"{row.get('price_period') or 'month'}").strip()
        return out

    # ── The file ─────────────────────────────────────────────────────────────

    def workbook(self, rows: list[dict], *, company_name: str = "") -> bytes:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter

        wb = Workbook()
        ws = wb.active
        ws.title = "Team"

        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill("solid", fgColor=_HEADER_FILL)
        new_fill = PatternFill("solid", fgColor=_NEW_FILL)

        ws.append(COLUMNS)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(vertical="center")

        for row in rows:
            ws.append([row.get(c) or "" for c in COLUMNS])
            if row.get("is_new"):
                for cell in ws[ws.max_row]:
                    cell.fill = new_fill

        widths = [26, 18, 24, 18, 20, 12, 20, 13, 28, 12]
        for i, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = width
        # The header stays put on a roster long enough to need scrolling, and the columns
        # filter - the two things that decide whether a sheet gets used or exported again.
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{ws.max_row}"

        buffer = io.BytesIO()
        wb.save(buffer)
        return buffer.getvalue()

    # ── Sending ──────────────────────────────────────────────────────────────

    async def send_weekly(self, company_id: str, *, company: dict | None = None,
                          to: str | None = None, days: int = 7) -> dict:
        """Build this week's sheet and email it. Returns what happened, honestly."""
        company = company or self._company(company_id)
        recipient = to or self._owner_email(company)
        if not recipient:
            return {"sent": False, "reason": "no owner email on this workspace"}

        since = _now() - timedelta(days=days)
        rows = self.rows(company_id, since=since)
        if not rows:
            # Not an error, and not worth an email either.
            return {"sent": False, "reason": "no team members to report"}

        new = [r for r in rows if r.get("is_new")]
        name = (company or {}).get("name") or "your company"
        stamp = _now().strftime("%d %b %Y")

        from app.core.email import send_report_email

        # Handed over in parts rather than as one paragraph. The structure is already here
        # - a headcount, who is new, the caveat about blank cells - and flattening it into
        # prose meant the template had to either take it apart again or render a wall.
        ok = await send_report_email(
            recipient,
            f"{name}: team roster, week of {stamp}",
            eyebrow="Weekly team report",
            headline=f"Your team at {name}",
            stat_value=f"{len(rows)} on the team",
            stat_label=(f"{len(new)} joined this week" if new
                        else f"no new arrivals in {days} days"),
            intro=f"As of {stamp}. The attached sheet has the full roster, with new "
                  f"arrivals highlighted.",
            highlights=[f"{r.get('Name')} — {r.get('Role') or r.get('Kind')}"
                        for r in new[:8]],
            highlights_title="Joined this week",
            more_count=max(0, len(new) - 8),
            # The one thing a reader can get wrong on their own, so it is said every time
            # rather than left for someone to work out from an empty cell.
            note="Blank cells are fields nobody recorded — not zeros.",
            filename=f"team-{_now().strftime('%Y-%m-%d')}.xlsx",
            content=self.workbook(rows, company_name=name),
            company_id=company_id,
        )
        return {"sent": ok, "to": recipient, "rows": len(rows), "new": len(new)}

    @staticmethod
    def _company(company_id: str) -> dict:
        try:
            row = (supabase.table("companies").select("id,name,owner_id")
                   .eq("id", company_id).maybe_single().execute())
            return (row.data if row else None) or {}
        except Exception as e:
            log.warning(f"team report: company lookup failed: {e}")
            return {}

    @staticmethod
    def _owner_email(company: dict) -> str:
        """The founder's address, through the same helper every other digest uses."""
        from app.services.social.digest_delivery import owner_email

        return owner_email((company or {}).get("owner_id") or "")

    async def run_for_all_companies(self) -> dict:
        """The weekly pass. One company failing must not stop the rest."""
        try:
            companies = (supabase.table("companies").select("id,name,owner_id")
                         .limit(500).execute().data) or []
        except Exception as e:
            log.warning(f"team report sweep: company list failed: {e}")
            return {"companies": 0, "sent": 0}
        sent, skipped = 0, 0
        for company in companies:
            try:
                if self._already_sent_this_week(company["id"]):
                    skipped += 1
                    continue
                result = await self.send_weekly(company["id"], company=company)
                if result.get("sent"):
                    self._mark_sent(company["id"])
                    sent += 1
            except Exception as e:
                log.warning(f"team report failed for {company.get('id')}: {e}")
        return {"companies": len(companies), "sent": sent, "already_sent": skipped}

    def run_weekly_all(self) -> dict:
        """The heartbeat's entry point - synchronous, because that is what it calls.

        The scheduler runs every half hour; the per-week marker is what makes this weekly.
        Gating on a weekday instead would mean a server that was down on Monday skipped the
        roster entirely, and the week nobody got it is the week somebody joined.
        """
        import asyncio

        try:
            return asyncio.run(self.run_for_all_companies())
        except RuntimeError:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, self.run_for_all_companies()).result()

    @staticmethod
    def _this_week() -> str:
        iso = _now().isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"

    def _already_sent_this_week(self, company_id: str) -> bool:
        try:
            from app.repositories.memory_repository import MemoryRepository

            rows = MemoryRepository().get_by_type(company_id, "team_report_run", limit=1)
            return bool(rows) and (rows[0].get("content") or "").strip() == self._this_week()
        except Exception as e:
            # A marker we cannot read must not become a roster sent every thirty minutes.
            log.warning(f"team report marker unreadable for {company_id}: {e}")
            return True

    def _mark_sent(self, company_id: str) -> None:
        try:
            from app.repositories.memory_repository import MemoryRepository

            # `content=`, by keyword. The third positional parameter of save() is `title`,
            # and save() stores `f"{title}: {content}"` when a title is given - so passing
            # the week positionally wrote "2026-W33: " into content, with a trailing colon
            # and space. _already_sent_this_week compares content against "2026-W33", which
            # never matched, so the roster was emailed on every 30-minute tick forever. The
            # marker was written correctly-looking and did nothing.
            MemoryRepository().save(company_id, "team_report_run",
                                    content=self._this_week(), source="team_report")
        except Exception as e:
            log.warning(f"team report marker not written for {company_id}: {e}")
