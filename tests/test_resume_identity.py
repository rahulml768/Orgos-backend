"""Does the attached résumé belong to the person who applied?

The easy half is catching a stranger's CV. The half that decides whether this feature is
usable is everything it must NOT flag: a work address on the document and a personal one
on the form, a maiden name, a scanned PDF that extracted badly, a résumé that simply
never repeats an email. Each of those is a real applicant, and a system that accuses them
gets switched off within a week - so most of this file is about restraint.

`needs_human` is the only field that gates anything, and exactly one combination sets it:
the document names a different person AND carries their contact details.
"""

import pytest

from app.services.hiring.resume_identity import extract_contacts, verify_identity


def _check(name="Ritu Mittal", email="ritu.mittal@gmail.com", text="", **kw):
    return verify_identity(claimed_name=name, claimed_email=email, resume_text=text, **kw)


_HER_CV = """
Ritu Mittal
Senior Marketing Analyst · Chandigarh, India
ritu.mittal@gmail.com · +91 98765 43210

EXPERIENCE
Led SEO and lifecycle campaigns for a 40-person SaaS company.
"""

_SOMEONE_ELSES_CV = """
Arjun Verma
Staff Backend Engineer · Bengaluru
arjun.verma@outlook.com · +91 91234 56789

EXPERIENCE
Nine years building payment infrastructure at scale.
"""


# ── Extraction is structural ─────────────────────────────────────────────────

def test_emails_and_phones_are_pulled_out_of_the_document():
    out = extract_contacts(_HER_CV)
    assert out["emails"] == ["ritu.mittal@gmail.com"]
    assert out["phones"] == ["919876543210"]


def test_a_domain_registered_this_morning_is_still_an_email():
    out = extract_contacts("reach me at r.mittal@some-brand-new-startup.xyz")
    assert out["emails"] == ["r.mittal@some-brand-new-startup.xyz"]


def test_a_year_or_a_salary_is_not_read_as_a_phone_number():
    out = extract_contacts("2019 - 2024, package 1200000")
    assert out["phones"] == []


# ── The clear pass ───────────────────────────────────────────────────────────

def test_her_own_resume_is_confirmed():
    out = _check(text=_HER_CV)
    assert out["status"] == "confirmed"
    assert out["needs_human"] is False
    assert out["email_matches"] is True
    assert out["name_matches"] is True


def test_accented_name_survives_a_pdf_that_dropped_the_accent():
    out = _check(name="José García", email="jose@corp.com",
                 text="Jose Garcia\nProduct Manager\njose@corp.com")
    assert out["status"] == "confirmed"


# ── The catch ────────────────────────────────────────────────────────────────

def test_a_different_persons_resume_is_flagged_for_a_human():
    """The case this exists for: Ritu applies, Arjun's CV is attached, and the screen
    below it is about Arjun's nine years."""
    out = _check(text=_SOMEONE_ELSES_CV)
    assert out["status"] == "mismatch"
    assert out["needs_human"] is True
    assert "arjun.verma@outlook.com" in out["other_emails"]
    assert "may belong to someone else" in out["headline"]


def test_the_flag_says_the_score_underneath_it_is_suspect():
    out = _check(text=_SOMEONE_ELSES_CV)
    assert "read it before trusting the score" in out["detail"]


# ── What it must not flag ────────────────────────────────────────────────────

def test_a_work_address_on_the_cv_is_not_fraud():
    """The most common pattern in real hiring: apply from Gmail, CV shows the work email."""
    cv = _HER_CV.replace("ritu.mittal@gmail.com", "ritu.mittal@currentemployer.com")
    out = _check(text=cv)
    assert out["status"] == "different_contact"
    assert out["needs_human"] is False
    assert out["name_matches"] is True


def test_a_resume_with_no_email_at_all_is_not_an_accusation():
    out = _check(text="Ritu Mittal\nMarketing analyst with six years in B2B SaaS.")
    assert out["needs_human"] is False
    assert out["status"] in ("weak", "different_contact", "unstated")


def test_an_unreadable_scan_is_declared_not_judged():
    out = _check(text="  ")
    assert out["status"] == "unreadable"
    assert out["needs_human"] is False


def test_no_attachment_is_simply_nothing_to_check():
    out = _check(text="", has_resume_file=False)
    assert out["status"] == "no_resume"
    assert out["needs_human"] is False


def test_a_shared_surname_alone_does_not_count_as_the_name_matching():
    """"Mittal" appearing in someone else's CV must not clear the check - only the whole
    name carries identity."""
    cv = _SOMEONE_ELSES_CV.replace("Arjun Verma", "Arjun Mittal")
    out = _check(text=cv)
    assert out["name_matches"] is False
    assert out["needs_human"] is True


def test_a_name_buried_in_the_body_is_weak_rather_than_confirmed():
    """Being named as a referee or a manager in someone else's CV is not the same as it
    being yours."""
    cv = _SOMEONE_ELSES_CV + "\n\nREFERENCES\nRitu Mittal, former manager."
    out = _check(text=cv)
    assert out["status"] == "weak"
    assert out["needs_human"] is False


@pytest.mark.parametrize("stated,claimed", [
    ("RITU.MITTAL@GMAIL.COM", "ritu.mittal@gmail.com"),
    ("ritu.mittal@gmail.com.", "ritu.mittal@gmail.com"),
])
def test_the_same_address_written_differently_still_matches(stated, claimed):
    out = _check(email=claimed, text=f"Ritu Mittal\nAnalyst\n{stated}")
    assert out["status"] == "confirmed"


def test_a_single_initial_is_not_treated_as_a_name_token():
    """"R" would otherwise match nearly any document."""
    out = _check(name="R Mittal", text=_SOMEONE_ELSES_CV)
    # Judged on "Mittal" alone, which is absent - so still flagged, but never cleared by
    # the stray letter.
    assert out["name_matches"] is False
