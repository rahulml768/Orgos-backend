"""
End-to-end check for proactivity: can Alex notice a deadline nobody asked him about?

The feature only looks like magic from outside. Inside it is a four-link chain, and if
any link is broken the founder just sees silence - which is indistinguishable from "the
feature isn't built". This walks the chain one link at a time and tells you exactly where
it stops.

    CAPTURE   a date mentioned in conversation is extracted and resolved to a real day
    STORE     it lands in temporal memory stamped with the day it HAPPENS
    NOTICE    the horizon scan picks it up and hands it to the model as a signal
    ACT       the unsupervised pass reads that signal and produces something useful

Stages 1-3 are read-mostly and cost nothing but one small extraction call. Stage 4 runs
the real pass: it calls the LLM repeatedly, may create tasks or write a document, and
EMAILS the company owner. It is opt-in for that reason.

    # walk the chain, no unsupervised run
    python scripts/check_proactive.py --company-id <uuid>

    # ...then actually run the pass (LLM calls + email to the owner)
    python scripts/check_proactive.py --company-id <uuid> --run

    # remove what this script seeded
    python scripts/check_proactive.py --company-id <uuid> --cleanup

By default it seeds an event 6 days out, because that is the distance where proactivity
is worth something: close enough to matter, far enough to still act on. Override with
--days and --event to rehearse your own situation.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SOURCE = "proactive_selftest"

PASS, FAIL, WARN = "  PASS  ", "  FAIL  ", "  WARN  "


def _hdr(n: int, title: str) -> None:
    print(f"\n{'─' * 72}\n  {n}. {title}\n{'─' * 72}")


def stage_capture(company_id: str, event: str, when: date) -> bool:
    """A date said in passing has to survive the turn. This is the link that was dead:
    the extractor existed but nothing ever called it."""
    _hdr(1, "CAPTURE - is a spoken date extracted and resolved?")
    from app.services.memory.memory_ingest_service import MemoryIngestService

    said = (f"Quick heads up - {event} is on {when.strftime('%B %d, %Y')}. "
            f"I still need to get everything ready before then, it's going to be tight.")
    print(f"  simulating the founder saying:\n    \"{said}\"\n")

    counts = MemoryIngestService().ingest(company_id, said, source=SOURCE)
    if not counts:
        print(FAIL + "extraction returned nothing.")
        print("        → the LLM call failed. Check GROQ/Cerebras keys and daily quota.")
        return False
    print(f"  extracted: {counts}")
    if not counts.get("observations"):
        print(FAIL + "no observation recorded - the date was not treated as an event.")
        print("        → check the 'date' field instructions in memory_ingest_service._SYS")
        return False
    print(PASS + "the turn produced a dated observation.")
    return True


def stage_store(company_id: str, when: date) -> bool:
    """Stored against the day it happens, not the day it was mentioned - that is the
    whole trick that makes it findable later as 'coming up'."""
    _hdr(2, "STORE - is it filed under the day it HAPPENS?")
    from app.repositories.temporal_repository import TemporalRepository

    rows = TemporalRepository().upcoming(company_id, days=60)
    if not rows:
        print(FAIL + "nothing upcoming in temporal memory.")
        print("        → the observation was written with today's date instead of the")
        print("          event's, so it reads as history, not as something ahead.")
        return False
    for r in rows:
        print(f"    {str(r.get('observed_at'))[:10]}  {r.get('subject')} - {(r.get('detail') or '')[:70]}")
    hit = any(str(r.get("observed_at", ""))[:10] == when.isoformat() for r in rows)
    print((PASS if hit else WARN) + ("stamped with the right day."
                                     if hit else f"nothing on {when} exactly - the model may have read the date differently."))
    return True


def stage_notice(company_id: str) -> bool:
    """The signal has to reach the model unasked. If it only arrives when the model
    thinks to go looking, it will mostly not arrive."""
    _hdr(3, "NOTICE - does the horizon scan hand it over unprompted?")
    from app.services.company.proactive_service import ProactiveService

    signals = ProactiveService()._signals(company_id)
    print(signals.strip()[:1800])
    if "LANDING SOON" not in signals:
        print("\n" + FAIL + "no horizon block - the pass would start with no idea this is coming.")
        return False
    print("\n" + PASS + "the model receives this before it thinks about anything.")
    return True


def stage_act(company_id: str) -> bool:
    _hdr(4, "ACT - the unsupervised pass (LLM calls, may email the owner)")
    from app.services.company.proactive_service import ProactiveService

    before = _deliverable_ids(company_id)
    result = ProactiveService().run_for_company(company_id, force=True)

    if result.get("skipped"):
        print(FAIL + f"skipped: {result.get('reason')}")
        return False
    if result.get("did_nothing"):
        print(WARN + "ran, and judged there was nothing worth reporting.")
        print("        Not a bug by itself - but with a deadline days away it usually")
        print("        means the horizon block never reached the model (see stage 3).")
        return False

    print("  ── digest ─────────────────────────────────────────────────────────")
    for line in (result.get("digest") or "").splitlines():
        print("  " + line)
    print("  ───────────────────────────────────────────────────────────────────")

    new = _deliverable_ids(company_id) - before
    print(f"\n  documents written this run: {len(new) or 'none'}")
    for rid in new:
        print(f"    {rid}  →  Documents page, and /api/v1/deliverables/{rid}/content.md")
    print(PASS + "the pass acted on its own.")
    return True


def _deliverable_ids(company_id: str) -> set:
    try:
        from app.services.analytics.research_deliverable_service import ResearchDeliverableService
        return {d["report_id"] for d in ResearchDeliverableService().list_recent(company_id, limit=50)}
    except Exception:
        return set()


def preflight(company_id: str) -> bool:
    _hdr(0, "PREFLIGHT - can this company run a pass at all?")
    from app.repositories.company_repository import CompanyRepository

    company = CompanyRepository().find_one(id=company_id)
    if not company:
        print(FAIL + f"no company {company_id}")
        return False
    print(f"  company: {company.get('name')}")

    try:
        from app.services.company.guardrail_service import GuardrailService
        if not GuardrailService().get_guardrails(company_id).get("monitoring_enabled", True):
            print(FAIL + "monitoring is switched off - the daily pass will skip this company.")
            return False
    except Exception:
        pass

    from app.core.email import _smtp_configured
    if company.get("owner_id") and _smtp_configured():
        print(PASS + "owner set and SMTP configured - a digest would reach the inbox.")
    else:
        print(WARN + "no owner or no SMTP - the pass still runs, but the email is dropped")
        print("        silently. That alone explains never seeing a proactive mail.")
    return True


def cleanup(company_id: str) -> None:
    _hdr(9, "CLEANUP")
    from app.repositories.temporal_repository import TemporalRepository
    repo = TemporalRepository()
    try:
        res = (repo._db.table("temporal_observations").delete()
               .eq("company_id", company_id).eq("source", SOURCE).execute())
        print(f"  removed {len(res.data or [])} seeded observation(s).")
    except Exception as e:
        print(f"  could not remove seeded rows: {e}")
    print("  Note: knowledge-graph entities from the same extraction are left alone -")
    print("  they're harmless, and deleting them risks taking real ones with them.")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--company-id", required=True)
    p.add_argument("--days", type=int, default=6, help="how far out the seeded event is")
    p.add_argument("--event", default="our investor demo day",
                   help="what the founder mentions in passing")
    p.add_argument("--run", action="store_true",
                   help="also run the real unsupervised pass (LLM calls + email)")
    p.add_argument("--cleanup", action="store_true", help="remove seeded rows and exit")
    a = p.parse_args()

    if a.cleanup:
        cleanup(a.company_id)
        return 0

    when = date.today() + timedelta(days=a.days)
    if not preflight(a.company_id):
        return 1
    if not stage_capture(a.company_id, a.event, when):
        return 1
    if not stage_store(a.company_id, when):
        return 1
    if not stage_notice(a.company_id):
        return 1

    if not a.run:
        print("\n  Chain is intact up to the point of acting.")
        print("  Re-run with --run to let the pass act (LLM calls, and it emails the owner).")
        return 0
    return 0 if stage_act(a.company_id) else 1


if __name__ == "__main__":
    raise SystemExit(main())
