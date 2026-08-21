"""What a stuck step is holding up, and what that puts at risk.

The review could already see that a step was blocked. What it could not see is what stood
BEHIND that step - and a blocked step is only ever interesting because of what it is
holding up. "The landing page is blocked" is an observation any status board gives you.
"The investor meeting on the 14th is at risk because the landing page it needs has been
blocked for eight days" is the thing a founder is actually missing, and it is the whole
difference between reporting a company and running one.

Everything here is deliberately arithmetic. A model asked "is the investor meeting at
risk?" returns a confident answer either way and there is no way to tell which kind you
got; a graph walk returns the chain it walked, and the chain can be checked. So the
judgement left to the model is the part that genuinely needs judgement - what to DO about
a risk - and never whether the risk exists.

Pure functions over plain rows, with no repository and no database: the graph is the part
most worth testing, and it should be testable without standing anything up.
"""

from __future__ import annotations

from datetime import date

#: A step untouched this long counts as stalled even when nobody marked it blocked.
#: Steps go quiet far more often than they get flagged - the founder who stopped working on
#: something rarely stops to record that they did - so waiting for a `blocked` marker would
#: miss most of what actually stalls.
STALL_DAYS = 7

#: How far down a chain a delay is still reported as the cause. Beyond this, everything in
#: a company depends on everything else and the finding degrades into "the work is
#: connected", which tells a founder nothing they can act on.
MAX_CHAIN = 6


def _index(steps: list[dict]) -> dict[str, dict]:
    return {s["id"]: s for s in steps if s.get("id")}


def dependents(steps: list[dict]) -> dict[str, list[str]]:
    """Reverse the edges: for each step, what is waiting on it.

    Stored the other way round because a step knows its own prerequisites, but the
    question being asked always runs forwards - this is stuck, so what stops?
    """
    out: dict[str, list[str]] = {}
    for s in steps:
        for parent in (s.get("depends_on") or []):
            out.setdefault(str(parent), []).append(s["id"])
    return out


def downstream(steps: list[dict], step_id: str, max_depth: int = MAX_CHAIN) -> list[dict]:
    """Every step that cannot proceed until `step_id` does, nearest first.

    Breadth-first so the chain that comes back is the SHORTEST route to each affected
    step, which is the one worth showing - a founder reading "this blocks that" wants the
    tightest true statement, not the scenic one.

    Cycle-safe by construction. Two steps can end up listed as waiting on each other,
    usually from an honest mistake while wiring them up, and a depth-first walk would hang
    the entire morning review over a data-entry slip.
    """
    by_id = _index(steps)
    fwd = dependents(steps)

    seen = {step_id}
    frontier = [step_id]
    found: list[dict] = []

    for _ in range(max_depth):
        nxt: list[str] = []
        for current in frontier:
            for child in fwd.get(current, []):
                if child in seen:
                    continue
                seen.add(child)
                nxt.append(child)
                if child in by_id:
                    found.append(by_id[child])
        if not nxt:
            break
        frontier = nxt
    return found


def chain_to(steps: list[dict], start_id: str, target_id: str,
             max_depth: int = MAX_CHAIN) -> list[dict]:
    """The shortest path of steps from `start_id` through to `target_id`.

    Returned so a finding can SHOW its reasoning - "landing page → demo page → investor
    meeting" is checkable by a founder in a way that "the investor meeting is at risk" is
    not. A conclusion a reader cannot audit is asking to be taken on faith, which is
    exactly what this whole module exists to avoid.
    """
    by_id = _index(steps)
    fwd = dependents(steps)

    seen = {start_id}
    queue: list[list[str]] = [[start_id]]
    while queue:
        path = queue.pop(0)
        if len(path) > max_depth:
            break
        for child in fwd.get(path[-1], []):
            if child in seen:
                continue
            seen.add(child)
            extended = path + [child]
            if child == target_id:
                return [by_id[i] for i in extended[1:] if i in by_id]
            queue.append(extended)
    return []


def is_stalled(step: dict, today: date, days_since) -> bool:
    """Stuck, or quietly stopped - both hold up whatever is behind them.

    A `blocked` marker and eleven days of silence have the same downstream consequence,
    and only one of them is ever actually recorded. Treating just the flagged ones as real
    would mean the delays nobody noticed are exactly the ones the review also misses.
    """
    if step.get("status") == "done":
        return False
    if step.get("status") == "blocked":
        return True
    idle = days_since(step.get("updated_at"), today)
    return idle is not None and idle >= STALL_DAYS


def at_risk(steps: list[dict], today: date, days_since) -> list[dict]:
    """Dated work that a stalled step is standing in front of.

    A finding needs BOTH halves. A stalled step with nothing behind it is a stuck step and
    nothing more; a dated step with a clear run-up is simply scheduled. It is only where
    the two meet - something with a date, waiting on something that has stopped - that
    there is anything to warn about, and this is the point of the whole graph: that
    intersection is invisible in any per-item view of the same rows.

    Sorted by how soon the threatened thing lands. The nearest date is the one where doing
    something today still changes the outcome.
    """
    findings: list[dict] = []
    for step in steps:
        if not is_stalled(step, today, days_since):
            continue
        idle = days_since(step.get("updated_at"), today)

        for blocked in downstream(steps, step["id"]):
            # A step with no date of its own still lands on its initiative's finish line
            # (`effective_due`). Without that fallback an initiative whose steps carry no
            # individual dates would have nothing for a stall to threaten, and the graph
            # would fall silent on exactly the efforts nobody has scheduled in detail.
            due = _as_date(blocked.get("effective_due") or blocked.get("due_date"))
            if not due or blocked.get("status") == "done":
                continue
            findings.append({
                "cause": step,
                "cause_idle_days": idle,
                "at_risk": blocked,
                "due": due,
                "days_to_due": (due - today).days,
                "via": chain_to(steps, step["id"], blocked["id"]),
            })

    # One cause can threaten several dated things, so a raw list would read as the same
    # delay restated five times. Collapse to one finding per cause - but carry TWO dates,
    # because they answer different questions and a founder needs both.
    #
    # The nearest is what slips first and is where acting today still changes something.
    # The furthest is usually the thing they actually care about: nobody loses sleep over
    # a demo page, they lose sleep over the investor meeting behind it. Reporting only the
    # nearest buries the consequence; only the furthest hides the deadline that breaks
    # first.
    best: dict[str, dict] = {}
    for f in findings:
        key = f["cause"]["id"]
        current = best.get(key)
        if current is None or f["days_to_due"] < current["days_to_due"]:
            f["furthest"] = current["furthest"] if current else f
            best[key] = f
        elif f["days_to_due"] > current["furthest"]["days_to_due"]:
            current["furthest"] = f

    for f in best.values():
        # Same item on both ends means there is only one dated thing behind this cause -
        # saying it twice would read as two separate consequences.
        if f["furthest"]["at_risk"]["id"] == f["at_risk"]["id"]:
            f["furthest"] = None
    return sorted(best.values(), key=lambda f: f["days_to_due"])


# ── the rolling horizon ──────────────────────────────────────────────────────

#: Where a dated thing falls, and how far out each bucket reaches. Ordered, and read in
#: order - the first bucket a date fits is the one it belongs to.
LADDER: list[tuple[str, int]] = [
    ("OVERDUE", -1),
    ("TODAY", 0),
    ("TOMORROW", 1),
    ("THIS WEEK", 7),
    ("NEXT WEEK", 14),
]


def ladder(items: list[dict], today: date) -> list[tuple[str, list[dict]]]:
    """Dated items grouped into today / tomorrow / this week / beyond.

    The review's plan was a flat list sorted by date, which reads as one undifferentiated
    run of deadlines and makes "what do I do today" a question the reader has to work out
    for themselves. The grouping is arithmetic and belongs in Python: a model asked to
    sort its own output into time buckets will produce buckets that look right and put
    things in the wrong ones, and the error is invisible because the labels are confident.

    Anything past the last rung falls in LATER, which is kept rather than dropped - a
    milestone a month out is not actionable today and is precisely what the near-term
    items should be read against.
    """
    buckets: dict[str, list[dict]] = {name: [] for name, _ in LADDER}
    buckets["LATER"] = []

    for item in items:
        due = _as_date(item.get("due"))
        if not due:
            continue
        days = (due - today).days
        for name, edge in LADDER:
            if (days < 0 and name == "OVERDUE") or (0 <= days <= edge):
                buckets[name].append(item)
                break
        else:
            buckets["LATER"].append(item)

    for rows in buckets.values():
        rows.sort(key=lambda r: (_as_date(r.get("due")) or today, r.get("label") or ""))

    ordered = [name for name, _ in LADDER] + ["LATER"]
    return [(name, buckets[name]) for name in ordered if buckets[name]]


def _as_date(value) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except Exception:
        return None
