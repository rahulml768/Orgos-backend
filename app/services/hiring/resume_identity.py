"""Does this résumé belong to the person who submitted it?

Two ordinary things produce the same broken record, and neither one is caught anywhere
else in the pipeline:

  * Someone attaches the wrong file. A shared laptop, a folder of friends' CVs, a
    mis-click on the file picker - and the screen that follows reads a stranger's career
    and writes a score against the applicant's name. Nobody ever finds out, because
    every downstream step trusts the row.
  * Someone attaches a better CV than their own on purpose.

Both are answered the same way: the form asked for a name and an email, a résumé almost
always repeats them, and the two can be compared. What this file will NOT do is decide.
A personal address on the form and a work address in the document is the single most
common pattern in real hiring, and any rule that treated it as fraud would be wrong far
more often than right. So this produces a flag with its evidence attached, and a person
reads it.

Everything here is structural - the shape of an email address, of a phone number, of a
name repeated in a document. There is no list of providers, no name dictionary, and
nothing that works better for one country's names than another's.
"""

from __future__ import annotations

import re
import unicodedata

#: Structural, not a provider list: local-part @ label . tld. Works for a domain
#: registered this morning.
_EMAIL = re.compile(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}", re.I)

#: Long runs of digits with the separators people actually type. Deliberately loose -
#: this only ever supports a mismatch that the email already suggested.
_PHONE = re.compile(r"(?:\+\d{1,3}[\s.\-]?)?(?:\(?\d{2,4}\)?[\s.\-]?){2,5}\d{2,4}")

#: A name particle carries no identity on its own - matching "de" or "bin" against a
#: document proves nothing. Closed class of naming grammar, not a list of names.
_PARTICLES = frozenset({
    "de", "da", "di", "du", "del", "della", "van", "von", "der", "den", "bin", "binti",
    "ibn", "al", "el", "la", "le", "dos", "das", "san", "st", "mc", "mac", "jr", "sr",
})

#: Below this, a "name" token is an initial and would match half the alphabet.
_MIN_NAME_TOKEN = 3

#: What counts as the top of a document. A name in the first few lines is whose CV it
#: is; the same name further down may be a referee, a manager or a client - which is a
#: real way to appear in a stranger's résumé. Measured in lines, because that is how
#: résumés are laid out, and capped in characters so one giant paragraph cannot swallow
#: the whole document.
_HEADER_LINES = 6
_HEADER_CHARS = 400


def _header_of(text: str) -> str:
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    return "\n".join(lines[:_HEADER_LINES])[:_HEADER_CHARS]


def _fold(text: str) -> str:
    """Casefold and strip accents, so "José" in the form matches "Jose" in a PDF whose
    extractor dropped the diacritic."""
    stripped = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(c for c in stripped if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", stripped.casefold()).strip()


def _name_tokens(name: str) -> list[str]:
    tokens = [t for t in re.split(r"[^a-z0-9]+", _fold(name)) if t]
    return [t for t in tokens if len(t) >= _MIN_NAME_TOKEN and t not in _PARTICLES]


def extract_contacts(text: str) -> dict:
    """Every email and phone the document states, deduplicated, in order of appearance."""
    body = text or ""
    emails, seen = [], set()
    for raw in _EMAIL.findall(body):
        value = raw.casefold().strip(".")
        if value not in seen:
            seen.add(value)
            emails.append(value)
    phones, seen_p = [], set()
    for raw in _PHONE.findall(body):
        digits = re.sub(r"\D", "", raw)
        # Shorter than this and it is a date, a postcode or a salary, not a phone number.
        if len(digits) < 8 or digits in seen_p:
            continue
        seen_p.add(digits)
        phones.append(digits)
    return {"emails": emails[:10], "phones": phones[:10]}


def _same_email(a: str, b: str) -> bool:
    return (a or "").casefold().strip() == (b or "").casefold().strip()


def verify_identity(*, claimed_name: str, claimed_email: str, resume_text: str | None,
                    has_resume_file: bool = True) -> dict:
    """Compare the form against the document. Returns a flag, never a decision.

    `needs_human` is the only field that should ever gate anything, and it is set only
    for the one combination that has no innocent reading: the document names a different
    person AND states contact details that are not the applicant's.
    """
    if not has_resume_file:
        return _result("no_resume", needs_human=False,
                       headline="No résumé attached",
                       detail="Nothing to check the application against.")

    text = (resume_text or "").strip()
    if len(text) < 40:
        return _result("unreadable", needs_human=False,
                       headline="Résumé could not be read",
                       detail=("The file produced no usable text - a scanned or image PDF. "
                               "Identity could not be checked either way."))

    contacts = extract_contacts(text)
    emails = contacts["emails"]
    email_match = any(_same_email(e, claimed_email) for e in emails)
    other_emails = [e for e in emails if not _same_email(e, claimed_email)]

    tokens = _name_tokens(claimed_name)
    folded = _fold(text)
    header = _fold(_header_of(text))
    found = [t for t in tokens
             if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", folded)]
    in_header = [t for t in found
                 if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", header)]
    # A single matching token out of two is a shared surname as easily as it is the
    # person - only a full name carries identity.
    name_match = bool(tokens) and len(found) == len(tokens)

    if email_match:
        return _result(
            "confirmed", needs_human=False,
            email_matches=True, name_matches=name_match, other_emails=other_emails,
            headline="Résumé matches the application",
            detail=(f"The document states {claimed_email}"
                    + (", and the applicant's name appears in it." if name_match else ".")))

    if name_match and in_header:
        return _result(
            "different_contact", needs_human=False,
            email_matches=False, name_matches=True, other_emails=other_emails,
            headline="Same person, different address on the CV",
            detail=("The applicant's name is at the top of the résumé, but the address on "
                    "it is "
                    + (", ".join(other_emails[:2]) if other_emails else "not given")
                    + f" rather than {claimed_email}. Applying from a personal address "
                      "with a work address on the CV is normal - worth a glance, not a flag."))

    if name_match:
        return _result(
            "weak", needs_human=False,
            email_matches=False, name_matches=True, other_emails=other_emails,
            headline="Name appears, but not at the top",
            detail=("The applicant's name is somewhere in the document but not in its "
                    "header, and the email on the form is not in it either. Often just a "
                    "badly extracted PDF - read the first page before relying on the screen."))

    if not emails and not tokens:
        return _result("unstated", needs_human=False,
                       headline="Nothing to compare",
                       detail="The résumé states no contact details this could be checked against.")

    if not emails:
        return _result(
            "weak", needs_human=False,
            email_matches=False, name_matches=False, other_emails=[],
            headline="Applicant's name is not in the résumé",
            detail=(f"“{claimed_name}” does not appear anywhere in the document, and the "
                    "document gives no email of its own. Could be an extraction problem, "
                    "could be the wrong file."))

    # The document names someone else AND gives their contact details. This is the one
    # case where the innocent explanations run out, and the screen below it - a score
    # written against this applicant's name from another person's career - is worthless
    # until somebody looks.
    return _result(
        "mismatch", needs_human=True,
        email_matches=False, name_matches=False, other_emails=other_emails,
        headline="This résumé may belong to someone else",
        detail=(f"“{claimed_name}” does not appear in the document, and the address on it "
                f"is {', '.join(other_emails[:2])} rather than {claimed_email}. Any screen "
                "score below was produced from this file, so read it before trusting the "
                "score - or ask them to re-apply with their own résumé."))


def _result(status: str, *, needs_human: bool, headline: str, detail: str,
            email_matches: bool | None = None, name_matches: bool | None = None,
            other_emails: list[str] | None = None) -> dict:
    return {
        "status": status,
        "needs_human": needs_human,
        "headline": headline,
        "detail": detail,
        "email_matches": email_matches,
        "name_matches": name_matches,
        "other_emails": (other_emails or [])[:3],
    }
