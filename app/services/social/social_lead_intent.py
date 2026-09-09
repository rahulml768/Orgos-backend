"""What a comment tells us about a person, before any of it touches the database.

Pure functions only - given an interaction row, say whether it shows buying interest,
whether the person left a way to reach them, and what a lead built from it would look
like. No DB, no network, no agent, so the judgement can be unit-tested as arithmetic.
`social_lead_service` does the loading and writing and calls in here for every decision.
The split follows `ads_funnel_attribution` / `ads_funnel_service`, for the same reason:
the interesting part is a rule about people, and a rule you cannot run without a database
is a rule nobody checks.

THE ONE IDEA WORTH KEEPING STRAIGHT. Interest and reachability are different questions and
only the second one makes a lead. Someone commenting "how much is this?" is interested and
unreachable; a lead row for them is a name sales cannot act on, and forty of those a week
turn the pipeline into a list of strangers and quietly wreck every ratio computed from it
(cost per lead, cost per meeting). So interest alone stays a SIGNAL, kept on the
interaction where it already lives, and a LEAD is created only once a contact detail has
actually arrived - the same standard a web form meets by definition.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# The tag the sweep's classifier already writes. Named once here so this module and the
# service agree, and so it is greppable from the classifier prompt that produces it.
BUYING_INTEREST_TAG = "buying_interest"

# Contact is matched on SHAPE, not on a vocabulary of words. An address is an address in
# any language and any phrasing, so there is nothing here to keep up to date - which is
# the whole reason not to write a list of lead-ish phrases instead.
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b")
# Deliberately conservative: 8-15 digits with common separators, and a lower bound that
# keeps prices, years and follower counts out. A missed phone number costs one manual
# read; a wrong one sends sales to a stranger.
_PHONE_RE = re.compile(r"(?<![\w.])(\+?\d[\d\s().-]{7,16}\d)(?![\w.])")
_DIGITS_RE = re.compile(r"\d")


@dataclass(frozen=True)
class Contact:
    """A way to reach somebody, found in what they typed."""

    email: str = ""
    phone: str = ""

    @property
    def found(self) -> bool:
        return bool(self.email or self.phone)


@dataclass(frozen=True)
class SocialLeadRead:
    """The whole verdict on one interaction, ready for the service to act on."""

    interested: bool
    contact: Contact
    social_ref: str
    #: True only when both halves hold: they want something AND we can answer them.
    becomes_lead: bool
    #: Why, in one line, for the log and for the founder-facing note.
    reason: str
    lead_fields: dict = field(default_factory=dict)


def social_ref(platform: str, author: str) -> str:
    """A stable identity for one person on one platform, or "" when we cannot tell.

    Returning "" rather than a placeholder matters: an empty ref means "no identity", and
    the caller must not de-duplicate on it. A synthesised one - the platform alone, say -
    would collide every anonymous commenter into a single lead.
    """
    p, a = (platform or "").strip().lower(), (author or "").strip()
    return f"{p}:{a}" if p and a else ""


def contact_in_text(*texts: str) -> Contact:
    """Pull an email or phone out of free text. First non-empty wins, email preferred."""
    email = phone = ""
    for raw in texts:
        body = (raw or "").strip()
        if not body:
            continue
        if not email:
            m = _EMAIL_RE.search(body)
            if m:
                email = m.group(0).strip().lower()
        if not phone:
            m = _PHONE_RE.search(body)
            if m:
                candidate = m.group(1).strip()
                # Separators are allowed inside, but the digits are what make it a number.
                if 8 <= len(_DIGITS_RE.findall(candidate)) <= 15:
                    phone = candidate
    return Contact(email=email, phone=phone)


def shows_buying_interest(interaction: dict) -> bool:
    """Read the classifier's own verdict rather than judging the words again.

    The sweep already put an LLM over this comment with the company's facts in front of
    it and tagged the result. Re-deciding here from the text would be a second, worse
    opinion formed with less context - and the two would disagree in public, since the
    reply the founder sees came from the first one.
    """
    tags = interaction.get("tags") or []
    return any(str(t).strip().lower() == BUYING_INTEREST_TAG for t in tags)


def lead_fields_from(interaction: dict, contact: Contact) -> dict:
    """The lead row this interaction would produce.

    The utm is not decoration. `ads_funnel_attribution` builds the whole
    lead→meeting→deal→revenue report off source/medium/campaign, so filling these three
    in the shape it already reads means the social funnel is arithmetic that exists rather
    than a second reporting stack. medium is `organic_social` precisely because it is not
    paid - the funnel's own Google check keys off paid mediums and must not match these.
    """
    platform = (interaction.get("platform") or "").strip().lower()
    post_id = (interaction.get("post_id") or "").strip()
    kind = (interaction.get("kind") or "comment").strip().lower()
    where = f"{platform} {kind}" if platform else kind
    return {
        "email": contact.email or None,
        "phone": contact.phone or None,
        "name": (interaction.get("author") or "").strip() or None,
        "message": (interaction.get("text") or "").strip()[:2000] or None,
        "source": "social",
        "source_detail": f"{where} on post {post_id}" if post_id else where,
        "social_ref": social_ref(platform, interaction.get("author") or ""),
        "utm": {
            "source": platform or "social",
            "medium": "organic_social",
            # The post is the closest thing social has to a campaign: it is the specific
            # thing that caused this conversation, and it is what a founder asks about
            # ("which post brought them in").
            "campaign": post_id or "",
        },
    }


def should_ask_for_contact(interaction: dict) -> bool:
    """Is this someone worth sending one DM to, asking how to reach them?

    Three conditions, and all three are about not guessing. They must be tagged
    `buying_interest` by the sweep, so the judgement is the one already made with the
    company's facts in front of it. They must not have left contact details already, or
    the DM is noise. And the platform must have given us an author id to send to -
    without that there is nobody to write to, whatever we decide.

    Whether we have ALREADY asked this person is deliberately not decided here: that is
    state, it lives in the database, and the service checks it. A person asked twice by an
    automation reads it as being chased by a bot, which is the one outcome that costs more
    than the lead is worth.
    """
    if not shows_buying_interest(interaction):
        return False
    if contact_in_text(interaction.get("text") or "").found:
        return False
    return bool((interaction.get("author") or "").strip())


def contact_request_message(interaction: dict, company_name: str = "") -> str:
    """The DM that goes out. Short, and it says why we are in their inbox.

    Assembled here rather than generated, and that is a choice: this is sent automatically
    to a stranger who did not ask to be messaged, so it must be predictable, cheap enough
    to run on every comment, and identical every time - a message that varies per person
    is one nobody can review before it starts going out. It quotes them so it does not
    read as a broadcast, and asks exactly one question.
    """
    asked = " ".join((interaction.get("text") or "").split())[:120]
    who = (company_name or "").strip()
    platform = (interaction.get("platform") or "social").title()
    quoted = f' You said: "{asked}".' if asked else ""
    sign = f"\n\n- {who}" if who else ""
    return (
        f"Hi - thanks for asking about us on {platform}.{quoted}"
        "\n\nHappy to get you a proper answer. What is the best email to send it to?"
        f"{sign}"
    )


def read_interaction(interaction: dict, *, invited: bool = False) -> SocialLeadRead:
    """The single entry point: everything the service needs to decide, in one object.

    `invited` means we already sent this person a DM asking how to reach them. It matters
    because of what happens next: they reply "sure, ritu@example.com", and that reply is
    classified on its own words, which are an address and not a buying question - so it
    carries no interest tag, and a rule that reads only the tag would throw away the exact
    message the whole exchange was for. The interest was established when we decided to
    ask; the reply supplies the missing half. Requiring it to prove itself twice is how
    the loop stays permanently open.
    """
    platform = (interaction.get("platform") or "").strip().lower()
    author = (interaction.get("author") or "").strip()
    ref = social_ref(platform, author)
    interested = shows_buying_interest(interaction)
    # Their comment and any reply they sent us are both places a detail can appear.
    contact = contact_in_text(interaction.get("text") or "")
    wanted = interested or invited

    if not wanted:
        reason = "no buying interest tagged by the sweep"
    elif not contact.found:
        reason = "interested, but left no way to reach them - kept as a signal"
    elif invited and not interested:
        reason = "replied to our question with a way to reach them"
    else:
        reason = f"interested and reachable ({'email' if contact.email else 'phone'})"

    becomes = bool(wanted and contact.found)
    return SocialLeadRead(
        interested=wanted,
        contact=contact,
        social_ref=ref,
        becomes_lead=becomes,
        reason=reason,
        lead_fields=lead_fields_from(interaction, contact) if becomes else {},
    )


def contact_sheet_rows(leads: list[dict] | None) -> list[list]:
    """Rows for the founder-facing contacts spreadsheet. Skip unreachable names."""
    rows: list[list] = []
    for lead in leads or []:
        if not isinstance(lead, dict):
            continue
        email = str(lead.get("email") or "").strip()
        phone = str(lead.get("phone") or "").strip()
        if not (email or phone):
            continue
        rows.append([
            str(lead.get("name") or "").strip(),
            email,
            phone,
            str(lead.get("source_detail") or lead.get("social_ref")
                or lead.get("source") or "").strip(),
            str(lead.get("message") or "").strip()[:240],
        ])
    return rows
