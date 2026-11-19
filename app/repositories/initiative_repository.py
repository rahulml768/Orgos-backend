from datetime import date, datetime, timezone

from app.db.base_repository import BaseRepository
from app.core.logger import get_logger

log = get_logger(__name__)

#: How many active initiatives Alex will hold at once. A founder tracking eight things is
#: tracking nothing, and every extra one dilutes the review it feeds.
MAX_ACTIVE = 5

#: What a step can be. The runner counts a step finished only when it is "done".
STEP_STATUSES = frozenset({"pending", "in_progress", "done", "blocked"})
#: The other words a model uses for them - a task's vocabulary, not a step's.
_STEP_SAYS = {"completed": "done", "complete": "done", "finished": "done", "todo": "pending",
              "not_started": "pending", "in progress": "in_progress", "started": "in_progress"}


def step_status(status: str | None) -> str:
    """A step's status as the runner reads it, or "" for one it cannot be. Saved as "completed" - the
    word for a task - a finished step was not done to anything that waited on it, and those never ran."""
    s = " ".join(str(status or "").strip().lower().split())
    s = _STEP_SAYS.get(s, s)
    return s if s in STEP_STATUSES else ""


class InitiativeRepository(BaseRepository):
    """What the company is in the middle of, and how far along it is."""

    def __init__(self):
        super().__init__("initiatives")

    # ── writing ──────────────────────────────────────────────────────────────

    def create(self, company_id: str, *, name: str, outcome: str | None = None,
               target_date: str | None = None, steps: list[str] | None = None) -> dict | None:
        try:
            res = self._db.table(self._table).insert({
                "company_id": company_id,
                "name": name.strip()[:160],
                "outcome": (outcome or "").strip()[:1000] or None,
                "target_date": target_date or None,
            }).execute()
        except Exception as e:
            log.warning(f"initiative create failed: {e}")
            return None

        row = res.data[0] if res.data else None
        if row and steps:
            self.add_steps(row["id"], company_id, steps)
        return row

    def add_steps(self, initiative_id: str, company_id: str, steps: list) -> int:
        """Add steps, then wire up whatever they were said to wait on.

        Two passes because a dependency is expressed by TITLE and stored as an id, and the
        ids do not exist until the insert returns. Callers name steps rather than ids for
        the obvious reason: at the moment someone describes an effort, nothing in it has an
        id yet, and requiring one would mean no dependency could ever be declared up front
        - which is the only moment anybody actually knows the shape of the work.
        """
        rows = []
        for i, raw in enumerate(steps or []):
            step = {"title": raw} if isinstance(raw, str) else dict(raw or {})
            title = str(step.get("title") or "").strip()[:300]
            if not title:
                continue
            rows.append({
                "initiative_id": initiative_id,
                "company_id": company_id,
                "title": title,
                "position": i,
                "due_date": _iso_date(step.get("due_date")),
                # Who does it: a team's name, or the founder. A step owned by a team is
                # one the runner can hand to that team on its day (initiative_runner);
                # one with no owner is a line in a list that waits to be asked about.
                "owner": str(step.get("owner") or "").strip()[:80] or None,
            })
            # A step recorded by the work that is about to run it starts in progress, so
            # the runner does not pick it up a second time in between.
            if step.get("status") in ("pending", "in_progress"):
                rows[-1]["status"] = step["status"]
            if str(step.get("brief") or "").strip():
                rows[-1]["brief"] = str(step["brief"]).strip()[:8000]
        if not rows:
            return 0

        try:
            try:
                created = (self._db.table("initiative_steps")
                           .insert(rows).execute()).data or []
            except Exception as e:
                # Migration 124 not run yet: keep the steps, lose only their brief.
                if "brief" not in str(e) or not any("brief" in r for r in rows):
                    raise
                log.warning("initiative_steps.brief missing - run migration 124")
                rows = [{k: v for k, v in r.items() if k != "brief"} for r in rows]
                created = (self._db.table("initiative_steps")
                           .insert(rows).execute()).data or []
        except Exception as e:
            log.warning(f"initiative steps not saved: {e}")
            return 0

        by_title = {str(r.get("title") or "").strip().lower(): r["id"] for r in created}
        for raw, created_row in zip(
                [s for s in (steps or []) if _has_title(s)], created):
            after = _after_list(raw)
            if not after:
                continue
            ids = [by_title[a.strip().lower()] for a in after
                   if a.strip().lower() in by_title]
            # Self-references come from a model repeating the step's own name, and would
            # make the step permanently wait on itself - never satisfiable, and it would
            # show up in every review from then on as a chain that cannot be cleared.
            ids = [i for i in ids if i != created_row["id"]]
            if ids:
                self.set_dependencies(created_row["id"], company_id, ids)
        return len(rows)

    def set_dependencies(self, step_id: str, company_id: str, depends_on: list[str]) -> dict | None:
        try:
            res = (self._db.table("initiative_steps")
                   .update({"depends_on": depends_on})
                   .eq("id", step_id).eq("company_id", company_id).execute())
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"initiative dependencies not saved: {e}")
            return None

    def set_step_due(self, step_id: str, company_id: str, due_date: str | None) -> dict | None:
        try:
            res = (self._db.table("initiative_steps")
                   .update({"due_date": _iso_date(due_date)})
                   .eq("id", step_id).eq("company_id", company_id).execute())
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"initiative step due date not saved: {e}")
            return None

    def set_step_status(self, step_id: str, company_id: str, status: str,
                        blocked_reason: str | None = None, *,
                        claimed_at: str | None = None,
                        completed_at: str | None = None) -> dict | None:
        status = step_status(status)
        if not status:
            log.warning(f"initiative step {step_id}: not a step status, left as it was")
            return None
        patch = {
            "status": status,
            "updated_at": completed_at or datetime.now(timezone.utc).isoformat(),
            # Cleared on any move away from blocked, so a step that got unstuck does not
            # keep advertising the reason it used to be stuck.
            "blocked_reason": (blocked_reason or "").strip()[:500] or None
                              if status == "blocked" else None,
        }
        try:
            query = (self._db.table("initiative_steps").update(patch)
                     .eq("id", step_id).eq("company_id", company_id))
            if claimed_at:
                # A worker reclaimed after a crash owns a new timestamp. The old worker
                # must not overwrite its result if it eventually returns.
                query = query.eq("status", "in_progress").eq("updated_at", claimed_at)
            res = query.execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"initiative step update failed: {e}")
            return None

    def claim_step(self, step_id: str, company_id: str, *,
                   stale_before: str | None = None) -> dict | None:
        """Take a step to work on it, or learn that someone else already has.

        The claim is the update itself: it only matches a step that is still pending, so
        of two callers - the heartbeat and the run started the moment a plan is made -
        exactly one gets a row back. Reading the status and then writing it would let both
        through, and the same landing page would be built twice.

        `stale_before` also takes a step left in_progress since before that moment: a
        run that died with the server would otherwise hold its step for ever.
        """
        now = datetime.now(timezone.utc).isoformat()
        try:
            res = (self._db.table("initiative_steps")
                   .update({"status": "in_progress", "updated_at": now, "blocked_reason": None})
                   .eq("id", step_id).eq("company_id", company_id)
                   .eq("status", "pending").execute())
            if res.data:
                return res.data[0]
            if stale_before:
                res = (self._db.table("initiative_steps")
                       .update({"status": "in_progress", "updated_at": now})
                       .eq("id", step_id).eq("company_id", company_id)
                       .eq("status", "in_progress").lt("updated_at", stale_before).execute())
                return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"initiative step claim failed: {e}")
        return None

    def get_step(self, step_id: str, company_id: str) -> dict | None:
        rows = (self._db.table("initiative_steps").select("*")
                .eq("id", step_id).eq("company_id", company_id).limit(1).execute()).data or []
        return rows[0] if rows else None

    def set_status(self, initiative_id: str, company_id: str, status: str) -> dict | None:
        try:
            res = (self._db.table(self._table).update({
                "status": status,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }).eq("id", initiative_id).eq("company_id", company_id).execute())
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"initiative status update failed: {e}")
            return None

    # ── reading ──────────────────────────────────────────────────────────────

    def active(self, company_id: str, limit: int = MAX_ACTIVE) -> list:
        try:
            return (self._db.table(self._table).select("*")
                    .eq("company_id", company_id).eq("status", "active")
                    # Dated ones first: an initiative with a deadline is the one that can
                    # actually be late.
                    .order("target_date", desc=False)
                    .limit(limit).execute()).data or []
        except Exception as e:
            log.warning(f"initiatives unreadable: {e}")
            return []

    def steps_for(self, initiative_ids: list[str]) -> dict[str, list]:
        if not initiative_ids:
            return {}
        try:
            rows = (self._db.table("initiative_steps").select("*")
                    .in_("initiative_id", initiative_ids)
                    .order("position", desc=False).execute()).data or []
        except Exception as e:
            log.warning(f"initiative steps unreadable: {e}")
            return {}

        out: dict[str, list] = {}
        for row in rows:
            out.setdefault(row["initiative_id"], []).append(row)
        return out

    def with_steps(self, company_id: str, limit: int = MAX_ACTIVE) -> list[dict]:
        """Active initiatives, each carrying its steps and a plain progress count."""
        rows = self.active(company_id, limit)
        by_id = self.steps_for([r["id"] for r in rows])

        for row in rows:
            steps = by_id.get(row["id"], [])
            row["steps"] = steps
            row["done_count"] = sum(1 for s in steps if s.get("status") == "done")
            row["step_count"] = len(steps)
            row["blocked"] = [s for s in steps if s.get("status") == "blocked"]
            row["days_left"] = _days_until(row.get("target_date"))
        return rows

    def all_active_steps(self, company_id: str) -> list[dict]:
        """Every step of every live initiative, as one flat set.

        Flat and cross-initiative on purpose. Dependencies routinely point at steps filed
        under a different initiative - the chain a founder actually cares about (site →
        landing page → demo → investor meeting) rarely respects the boundaries the work
        was organised into - so resolving the graph one initiative at a time would break
        every edge that crosses one, which are the interesting ones.
        """
        rows = self.active(company_id, limit=MAX_ACTIVE * 2)
        if not rows:
            return []
        name_by_id = {r["id"]: r.get("name") for r in rows}
        target_by_id = {r["id"]: r.get("target_date") for r in rows}

        out: list[dict] = []
        for steps in self.steps_for(list(name_by_id)).values():
            for s in steps:
                s["initiative_name"] = name_by_id.get(s.get("initiative_id"))
                # A step with no date of its own inherits the finish line it belongs to,
                # so a chain still lands on something dated. Without this, an initiative
                # whose steps carry no dates has nothing for a stall to put at risk, and
                # the whole graph would go quiet exactly where it matters most.
                s["effective_due"] = s.get("due_date") or target_by_id.get(
                    s.get("initiative_id"))
                out.append(s)
        return out

    def find_by_name(self, company_id: str, name: str) -> dict | None:
        target = (name or "").strip().lower()
        if not target:
            return None
        for row in self.active(company_id, limit=MAX_ACTIVE * 2):
            if (row.get("name") or "").strip().lower() == target:
                return row
        return None


def _has_title(step) -> bool:
    if isinstance(step, str):
        return bool(step.strip())
    return bool(str((step or {}).get("title") or "").strip())


def _after_list(step) -> list[str]:
    """The titles a step was said to come after, however the caller phrased it.

    `after` and `depends_on` both appear in the wild - the first is how someone describes
    a sequence, the second is what the column is called - and rejecting one of them buys
    nothing except a dependency silently not being wired.
    """
    if isinstance(step, str):
        return []
    raw = (step or {}).get("after") or (step or {}).get("depends_on") or []
    if isinstance(raw, str):
        raw = [raw]
    return [str(x) for x in raw if str(x).strip()]


def _iso_date(value) -> str | None:
    """A YYYY-MM-DD date, or nothing. Anything unparseable is dropped rather than stored,
    because this column is arithmetic input and a bad value there reads as a real date."""
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _days_until(target: str | None) -> int | None:
    """Days from today to the target, negative once it has passed.

    Returned rather than a boolean because "the demo is in six days" and "the demo was
    four days ago" call for opposite responses, and a single `is_overdue` flag would
    flatten both into the same nudge.
    """
    if not target:
        return None
    try:
        return (date.fromisoformat(str(target)[:10]) - date.today()).days
    except Exception:
        return None
