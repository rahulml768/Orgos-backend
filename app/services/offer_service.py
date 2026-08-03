"""
Offer letters.

The rule that shapes this whole file: **a number nobody supplied is never written.** An
offer letter is the one artefact a candidate reads as a promise, and a generated salary
would be the most damaging thing this system could produce. So a blank stays blank, it is
rendered as a visible gap rather than prose that glides over it, and the API returns the
list of what is missing so the interface can refuse to send.

Two further rules follow from that:

  * **Sending is gated on the same human approval as deploying.** The offer reaching the
    candidate is the moment a hire becomes real to them, so it cannot happen before the
    owner has agreed to it.
  * **A renegotiated offer is a new version, never an edit.** The candidate already read
    v1; quietly rewriting it would leave no record of what they were actually promised.
"""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape

from app.repositories.offer_letter_repository import OfferLetterRepository
from app.repositories.candidate_repository import CandidateRepository
from app.repositories.requisition_repository import RequisitionRepository
from app.repositories.company_repository import CompanyRepository
from app.db.client import supabase
from app.core.logger import get_logger

log = get_logger(__name__)

# What a letter needs to be a letter. Anything absent is named to the user, never filled.
_REQUIRED = {
    "start_date": "start date",
    "salary_amount": "salary amount",
    "salary_currency": "salary currency",
    "location": "work location",
}


class OfferService:

    def __init__(self):
        self._offers = OfferLetterRepository()
        self._cands = CandidateRepository()
        self._reqs = RequisitionRepository()
        self._companies = CompanyRepository()

    # ── Drafting ─────────────────────────────────────────────────────────────

    def draft_offer(self, company_id: str, candidate_id: str, terms: dict | None = None,
                    *, created_by: str | None = None) -> dict:
        cand = self._cands.get_by_id(candidate_id)
        if not cand or cand.get("company_id") != company_id:
            return {"error": "candidate not found"}
        req = self._reqs.get_by_id(cand.get("requisition_id")) or {}
        company = self._companies.find_one(id=company_id) or {}

        terms = _clean_terms(terms or {}, fallback_title=req.get("title"))
        missing = [label for key, label in _REQUIRED.items() if not terms.get(key)]

        existing = self._offers.list_for_candidate(candidate_id)
        version = (existing[0].get("version") or 0) + 1 if existing else 1

        body = _render_offer_html(
            candidate_name=cand.get("name") or "the candidate",
            company_name=company.get("name") or "the company",
            terms=terms, missing=missing, version=version,
        )
        row = self._offers.create_offer({
            "company_id": company_id, "candidate_id": candidate_id,
            "requisition_id": cand.get("requisition_id"),
            "version": version, "terms": terms, "body_html": body,
            "missing_fields": missing, "status": "draft",
            "created_by": created_by,
        })
        if not row:
            return {"error": "could not draft the offer letter"}
        return {
            "offer": row,
            "missing_fields": missing,
            # Said plainly rather than left for the reader to notice in the letter.
            "ready_to_send": not missing,
            "note": ("Every term is filled in." if not missing else
                     "Left blank on purpose: " + ", ".join(missing) +
                     ". Nothing here is guessed - fill these in before sending."),
        }

    def list_offers(self, company_id: str, candidate_id: str) -> list:
        cand = self._cands.get_by_id(candidate_id)
        if not cand or cand.get("company_id") != company_id:
            return []
        return self._offers.list_for_candidate(candidate_id)

    def get_offer(self, company_id: str, offer_id: str) -> dict | None:
        row = self._offers.get_by_id(offer_id)
        return row if row and row.get("company_id") == company_id else None

    # ── Sending and the answer ───────────────────────────────────────────────

    def mark_sent(self, company_id: str, offer_id: str) -> dict:
        """Record that the offer went out. Deliberately an explicit action rather than a
        side effect of drafting - this system does not email a candidate on its own."""
        offer = self.get_offer(company_id, offer_id)
        if not offer:
            return {"error": "offer not found"}
        if offer.get("status") != "draft":
            return {"error": f"this offer is already {offer['status']}"}
        if offer.get("missing_fields"):
            return {"error": "fill in " + ", ".join(offer["missing_fields"]) +
                            " before sending - the letter has visible gaps"}

        blocked = self._approval_block(offer)
        if blocked:
            return {"error": blocked}

        row = self._offers.patch(offer_id, {"status": "sent",
                                            "sent_at": datetime.now(timezone.utc).isoformat()})
        return {"sent": True, "offer": row,
                "next": "Marked as sent. The letter itself goes out from your own email - "
                        "nothing was emailed by this system."}

    def record_response(self, company_id: str, offer_id: str, accepted: bool,
                        note: str = "") -> dict:
        offer = self.get_offer(company_id, offer_id)
        if not offer:
            return {"error": "offer not found"}
        if offer.get("status") != "sent":
            return {"error": "only a sent offer can be answered"}

        terms = {**(offer.get("terms") or {})}
        if note:
            terms["response_note"] = note.strip()[:1000]
        row = self._offers.patch(offer_id, {
            "status": "accepted" if accepted else "declined",
            "responded_at": datetime.now(timezone.utc).isoformat(),
            "terms": terms,
        })
        if not accepted:
            self._cands.patch(offer["candidate_id"], {
                "stage": "rejected",
                "reject_reason": f"declined the offer{': ' + note if note else ''}"[:500],
            })
        return {"recorded": True, "offer": row,
                "next": ("Accepted - the hire can be deployed once the approval is in."
                         if accepted else "Declined. The candidate is closed out.")}

    def withdraw(self, company_id: str, offer_id: str, reason: str = "") -> dict:
        offer = self.get_offer(company_id, offer_id)
        if not offer:
            return {"error": "offer not found"}
        if offer.get("status") in ("accepted", "declined"):
            return {"error": f"this offer was already {offer['status']}"}
        terms = {**(offer.get("terms") or {}), "withdrawn_reason": (reason or "").strip()[:500]}
        row = self._offers.patch(offer_id, {"status": "withdrawn", "terms": terms})
        return {"withdrawn": True, "offer": row}

    # ── The gate ─────────────────────────────────────────────────────────────

    def _approval_block(self, offer: dict) -> str | None:
        """The offer reaching the candidate is the moment a hire becomes real to them, so
        it waits on the same human approval that deploying does."""
        req = self._reqs.get_by_id(offer.get("requisition_id")) or {}
        approval_id = req.get("approval_id")
        if not approval_id:
            return ("no hire approval on record for this role - raise the offer through the "
                    "pipeline first so the owner can approve it")
        try:
            res = supabase.table("approvals").select("status").eq(
                "id", approval_id).maybe_single().execute()
            status = ((res.data or {}).get("status") if res else None) or "pending"
        except Exception as e:
            log.warning(f"offer approval lookup failed: {e}")
            status = "pending"
        if status not in ("approved", "completed"):
            return (f"the hire is not approved yet (approval is '{status}') - an offer cannot "
                    "go to a candidate before the owner has agreed to it")
        return None


# ── terms + rendering ────────────────────────────────────────────────────────

def _clean_terms(terms: dict, *, fallback_title: str | None = None) -> dict:
    """Copy through only what was supplied. Absent stays absent - there is no default
    salary, no assumed start date, and no 'standard' equity."""
    def text(key: str, limit: int = 200) -> str | None:
        return (str(terms.get(key) or "").strip()[:limit]) or None

    amount = terms.get("salary_amount")
    try:
        amount = float(amount) if amount not in (None, "") else None
    except (TypeError, ValueError):
        amount = None

    return {k: v for k, v in {
        "title": text("title") or (fallback_title or None),
        "employment_type": text("employment_type", 60),
        "start_date": text("start_date", 40),
        "salary_amount": amount,
        "salary_currency": text("salary_currency", 10),
        "salary_period": text("salary_period", 20) or ("year" if amount is not None else None),
        "equity": text("equity", 120),
        "bonus": text("bonus", 200),
        "location": text("location", 120),
        "reporting_to": text("reporting_to", 120),
        "expires_on": text("expires_on", 40),
        "notes": text("notes", 2000),
    }.items() if v is not None}


def _gap(label: str) -> str:
    """A missing term reads as a gap someone must fill, never as prose that glides over
    it. This is the visual form of the rule that nothing is invented."""
    return (f'<span style="background:#FEF3C7;border:1px dashed #D97706;border-radius:4px;'
            f'padding:1px 7px;color:#92400E;font-weight:600;">to be filled: {escape(label)}</span>')


def _row(label: str, value: str | None, gap_label: str | None = None) -> str:
    shown = escape(value) if value else (_gap(gap_label) if gap_label else "&mdash;")
    return (f'<tr><td style="padding:9px 0;color:#6b7280;font-size:14px;width:190px;">{escape(label)}</td>'
            f'<td style="padding:9px 0;color:#111827;font-size:14px;font-weight:600;">{shown}</td></tr>')


def _render_offer_html(*, candidate_name: str, company_name: str, terms: dict,
                       missing: list, version: int) -> str:
    salary = None
    if terms.get("salary_amount") is not None:
        salary = (f"{terms.get('salary_currency') or ''} "
                  f"{terms['salary_amount']:,.0f}".strip() +
                  f" per {terms.get('salary_period') or 'year'}")

    rows = "".join([
        _row("Role", terms.get("title"), "role title"),
        _row("Employment type", terms.get("employment_type")),
        _row("Start date", terms.get("start_date"), "start date"),
        _row("Compensation", salary,
             "salary amount" if terms.get("salary_amount") is None else
             ("salary currency" if not terms.get("salary_currency") else None)),
        _row("Equity", terms.get("equity")),
        _row("Bonus", terms.get("bonus")),
        _row("Location", terms.get("location"), "work location"),
        _row("Reporting to", terms.get("reporting_to")),
        _row("Offer valid until", terms.get("expires_on")),
    ])

    banner = ""
    if missing:
        banner = (
            '<div style="background:#FEF3C7;border:1px solid #FCD34D;border-radius:8px;'
            'padding:12px 16px;margin:0 0 24px;color:#92400E;font-size:13px;">'
            '<strong>Draft - not ready to send.</strong> These terms were never supplied and '
            'have deliberately been left blank rather than filled in with an assumption: '
            f'{escape(", ".join(missing))}.</div>')

    notes = ""
    if terms.get("notes"):
        notes = (f'<p style="color:#374151;font-size:14px;line-height:1.65;margin:24px 0 0;">'
                 f'{escape(terms["notes"])}</p>')

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/><title>Offer - {escape(candidate_name)}</title></head>
<body style="margin:0;padding:0;background:#f4f4f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
  <div style="max-width:640px;margin:40px auto;background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,.06);">
    <div style="background:#0f0f0f;padding:28px 36px;">
      <h1 style="color:#fff;font-size:19px;margin:0;letter-spacing:-.3px;">{escape(company_name)}</h1>
      <p style="color:rgba(255,255,255,.5);font-size:12px;margin:6px 0 0;">Offer of employment{' &middot; version ' + str(version) if version > 1 else ''}</p>
    </div>
    <div style="padding:36px;">
      {banner}
      <h2 style="font-size:20px;color:#111827;margin:0 0 10px;">Dear {escape(candidate_name)},</h2>
      <p style="color:#374151;font-size:14px;line-height:1.65;margin:0 0 26px;">
        We are delighted to offer you a position at {escape(company_name)}. The terms are set out below.
      </p>
      <table style="width:100%;border-collapse:collapse;border-top:1px solid #f0f0f0;">{rows}</table>
      {notes}
      <p style="color:#6b7280;font-size:13px;line-height:1.6;margin:28px 0 0;">
        This letter sets out the terms agreed to date and is not itself a contract of employment.
      </p>
    </div>
  </div>
</body></html>"""
