"""A digest is written in labelled parts, and every channel used to flatten them again.

Alex is ASKED for a digest with sections - what he did, what comes next, what needs the
founder, what he assumed - and he writes them. Then the email stripped every asterisk and
sent plain text, and the app fed the whole blob to a markdown renderer. So the only
question a founder opens an unprompted check-in to answer - "is any of this for ME?" -
could only be answered by reading all of it, every morning, forever. That is how a useful
thing becomes one nobody opens.

Reading these headings is reading OUR OWN protocol: the prompt asks for them by name. But
they are matched by SHAPE - a line that is entirely bold - rather than against a list of
titles, because the daily digest, the weekly review and the meeting briefs use different
ones and prompts get reworded. A title list would stop recognising a section the day
someone edited its wording, silently, in the direction of showing the founder less.
"""

import pytest

from app.services.social import digest_format as d

DIGEST = """Morning. Two things moved and one is going to bite.

• *Did*
- Pulled the current MRR from Stripe and updated the Q3 key result.

• *Next*
- Today: unblock the landing page.
- Tomorrow: review the one-pager.

• *Needs you*
- Chase the designer, or approve swapping to a template.
    Without it the demo page cannot start.
- Approve the ad test.

• *Assumed*
- That the investor meeting on the 17th is still going ahead.
"""


def _titles(text):
    return [s["title"] for s in d.parse(text)]


def _by_title(text, title):
    return next(s for s in d.parse(text) if s["title"] == title)


# ── finding the sections ─────────────────────────────────────────────────────

def test_a_digest_comes_back_as_the_parts_it_was_written_in():
    assert _titles(DIGEST) == ["", "Did", "Next", "Needs you", "Assumed"]


def test_the_opening_line_is_kept_rather_than_dropped():
    """Alex usually leads with a sentence of context. Losing it makes the digest start
    mid-thought."""
    intro = d.parse(DIGEST)[0]
    assert intro["title"] == ""
    assert "Two things moved" in intro["lines"][0]


def test_each_section_carries_its_own_tone():
    tones = {s["title"]: s["tone"] for s in d.parse(DIGEST)}
    assert tones["Needs you"] == "action"
    assert tones["Did"] == "done"
    assert tones["Next"] == "plan"
    assert tones["Assumed"] == "caveat"


def test_a_heading_nobody_styled_still_renders():
    """Prompts get edited and new sections get added. An unknown heading is a styling gap;
    dropping its content would be a lost message."""
    section = _by_title("• *Something New*\n- a line", "Something New")
    assert section["tone"] == "note"
    assert section["lines"] == ["- a line"]


def test_the_weekly_reviews_numbered_headings_are_recognised_too():
    """A different digest with entirely different section names, matched on shape alone."""
    weekly = "*1. Company summary*\n- Revenue up.\n\n*3. Risks*\n- Runway is 4 months."
    assert _titles(weekly) == ["1. Company summary", "3. Risks"]
    assert _by_title(weekly, "3. Risks")["tone"] == "risk"


def test_the_signals_shouted_headings_are_recognised():
    """AT RISK and THE RUN-UP are written by Python, not by Alex, so they arrive as
    uppercase lines rather than bold ones."""
    text = "AT RISK - dated work sitting behind something stopped:\n⚠ Demo page"
    section = d.parse(text)[0]
    assert section["title"] == "At Risk" and section["tone"] == "risk"


def test_a_bold_run_inside_a_sentence_is_not_mistaken_for_a_heading():
    """"*Landing page* is blocked because the designer has not replied since 30 July" fits
    the heading shape and is not one. Length and end punctuation are the tell."""
    text = "*Landing page* is blocked because the designer has not replied since 30 July."
    assert _titles(text) == [""]


def test_an_indented_line_stays_attached_to_what_it_explains():
    """The "is waiting on:" under a risk is the reasoning FOR that finding. Promoted to a
    bullet of its own it reads as a separate, unexplained item."""
    items = d.to_blocks(d.parse(DIGEST))
    needs = next(s for s in items if s["title"] == "Needs you")

    assert len(needs["items"]) == 2, "the indented line must not become a third item"
    assert "demo page cannot start" in needs["items"][0]["detail"][0]


def test_blank_lines_do_not_become_empty_bullets():
    blocks = d.to_blocks(d.parse(DIGEST))
    assert all(i["html"].strip() for s in blocks for i in s["items"])


def test_a_digest_with_no_sections_still_parses_to_something():
    """Meeting briefs have their own shape. Returning nothing here would blank the page."""
    assert d.parse("Just a plain note about the meeting.")[0]["lines"]


def test_nothing_in_nothing_out():
    assert d.parse("") == []
    assert d.action_count([]) == 0


# ── the count that decides whether it gets opened ────────────────────────────

def test_what_needs_the_founder_is_counted():
    assert d.action_count(d.parse(DIGEST)) == 2


def test_a_report_only_digest_counts_nothing():
    """Most mornings need nothing, and that has to be visible from outside. If every
    check-in looks equally urgent, none of them do."""
    assert d.action_count(d.parse("• *Did*\n- Updated a goal.\n")) == 0


def test_the_subject_line_answers_do_i_have_to_open_this():
    base = "Northwind - your proactive check-in"
    # The subject now NAMES the first ask instead of counting them - a badge tells the
    # founder there is work, a name tells them what it is. Both facts still have to be
    # there: something specific, and that there is more behind it.
    subject = d.subject_for(base, d.parse(DIGEST))
    assert subject.startswith(base)
    assert "+1 more" in subject
    assert len(subject) > len(base) + 8
    # A digest that HAS its shape and holds nothing for the founder. Written as a real
    # quiet digest rather than as an empty list: an empty list is not a quiet morning, it
    # is a digest whose headings never arrived, and those now say nothing about counts -
    # see test_digest_unstructured.
    quiet = d.parse("• *Did*\n- Updated a goal.\n")
    assert d.subject_for(base, quiet).endswith("nothing needs you")


def test_the_subject_reads_correctly_for_exactly_one():
    one = d.parse("• *Needs you*\n- Approve the ad test.")
    # One ask: named, with no "+n more" tail to imply there is a queue behind it.
    single = d.subject_for("X", one)
    assert single.startswith("X - ")
    assert "more" not in single


def test_risks_count_toward_needing_the_founder():
    """A computed risk is a decision waiting to be made, not a status line."""
    text = "AT RISK - things behind something stopped:\n⚠ Demo page slips"
    assert d.action_count(d.parse(text)) >= 1


# ── the part that goes into someone's inbox ──────────────────────────────────

def test_markup_in_the_digest_cannot_reach_the_inbox_as_markup():
    """This body is model output assembled from third-party text - a customer's reply, a
    competitor's page title. It is exactly the input you never hand a template unescaped."""
    out = d.inline_html('Reply from <script>alert(1)</script> & co')
    assert "<script>" not in out
    assert "&lt;script&gt;" in out and "&amp;" in out


def test_bold_and_italics_survive_the_escaping():
    out = d.inline_html("*Did* the **thing**")
    assert "<em>Did</em>" in out and "<strong>thing</strong>" in out


def test_a_link_becomes_a_link_with_its_url_quoted():
    out = d.inline_html("see [the deck](https://example.com/a?b=1)")
    assert 'href="https://example.com/a?b=1"' in out
    assert ">the deck</a>" in out


def test_bullets_are_told_apart_from_prose():
    blocks = d.to_blocks(d.parse(DIGEST))
    intro = blocks[0]
    needs = next(s for s in blocks if s["title"] == "Needs you")

    assert intro["items"][0]["bullet"] is False
    assert all(i["bullet"] for i in needs["items"])


def test_the_email_renders_end_to_end():
    """The template is where a parse that "looks fine" turns into an exception at 6am in a
    background thread nobody is watching."""
    from jinja2 import Environment, FileSystemLoader

    sections = d.parse(DIGEST)
    env = Environment(loader=FileSystemLoader("app/templates/emails"))
    html = env.get_template("digest.html").render(
        subject="s", eyebrow="Proactive check-in", headline="h",
        sections=d.to_blocks(sections), action_count=d.action_count(sections),
        chat_url="https://app.example.com/chat/1")

    assert "Needs you" in html
    assert "Reply to Alex" in html


def test_the_reply_link_becomes_a_button_not_a_trailing_bullet():
    """The delivery fan-out appends "Continue this: <url>" for Slack and WhatsApp. Left in
    an email it renders as the digest's final, oddly-worded line."""
    from app.core.email import _split_chat_link

    body, url = _split_chat_link("• *Did*\n- A thing.\n\nContinue this: https://x.test/chat/1")
    assert url == "https://x.test/chat/1"
    assert "Continue this" not in body


def test_a_digest_with_no_link_is_left_alone():
    from app.core.email import _split_chat_link
    body = "• *Did*\n- A thing."
    assert _split_chat_link(body) == (body, None)


def test_the_lead_line_under_a_heading_is_not_counted_as_a_thing_to_do():
    """"AT RISK - dated work sitting behind something stopped:" describes the section; it
    is not an item in it. Counted, it put a number on the chip that the body contradicted."""
    section = d.to_blocks(d.parse("AT RISK - things behind something stopped:\n⚠ Demo slips"))[0]
    assert section["items"][0]["lead"] is True
    assert d.action_count(d.parse("AT RISK - things behind something stopped:\n⚠ Demo slips")) == 1


#: The same digests the browser parses, with the answer both sides must give.
#:
#: There are two implementations - this one for the email, `digest.ts` for the app - and
#: they show the SAME founder the same number in two places. Server-rendered HTML would
#: avoid the duplication and cost the app any ability to restyle, collapse or search a
#: digest, so the duplication is deliberate and this is the seam that keeps it honest.
#: `scripts/` has no runner for the TS side; drift shows up here as a changed expectation,
#: which is the prompt to re-check the browser copy.
PARITY = [
    ("• *Did*\n- Updated a goal.\n", ["Did"], 0),
    ("AT RISK - dated work sitting behind something stopped:\n⚠ Demo page slips",
     ["At Risk"], 1),
    ("*1. Company summary*\n- Revenue up.\n\n*3. Risks*\n- Runway is 4 months.",
     ["1. Company summary", "3. Risks"], 1),
    ("*Landing page* is blocked because the designer has not replied since 30 July.",
     [""], 0),
    ("Just a plain note about the meeting.", [""], 0),
]


@pytest.mark.parametrize("text,titles,count", PARITY)
def test_both_parsers_must_agree(text, titles, count):
    sections = d.parse(text)
    assert [s["title"] for s in sections] == titles
    assert d.action_count(sections) == count


@pytest.mark.parametrize("kind,expected", [
    # Renamed: what lands at 8am is a briefing, and calling it a "check-in" made a
    # report of the night sound like a request for the founder attention.
    ("daily", "Morning briefing"),
    ("weekly", "Weekly review"),
    ("meeting_prep", "Before your meeting"),
])
def test_each_kind_of_unprompted_mail_says_what_it_is(kind, expected):
    """Four different things land in the same inbox from the same sender. Without this
    they open identically, and a founder who sees "Zavorik AI" four times a week learns to
    skip all four."""
    from app.services.social.digest_delivery import _EYEBROWS
    assert _EYEBROWS[kind] == expected


# ── every email goes through the folder ──────────────────────────────────────

def test_no_email_is_sent_as_plain_text_any_more():
    """The weekly roster was the last one built as a string in Python, and it was one of
    the ones Alex sends UNPROMPTED - so it landed in the same inbox as the templated
    check-in looking like it came from somewhere else entirely."""
    import inspect

    from app.core import email

    senders = [fn for name, fn in vars(email).items()
               if name.startswith("send_") and inspect.iscoroutinefunction(fn)]
    assert len(senders) >= 8, "sanity: the senders should have been found"

    for fn in senders:
        src = inspect.getsource(fn)
        assert "MessageType.plain" not in src, f"{fn.__name__} still sends plain text"
        # Named directly, or handed to a helper that names it - the candidate mails pass
        # theirs positionally through `_send_candidate_mail`, which is still a template.
        assert ".html" in src, f"{fn.__name__} names no template"


def test_every_template_named_in_code_exists_on_disk():
    """A missing template raises inside a background thread at 6am, where the only symptom
    is an email that silently never arrives."""
    import inspect
    import re
    from pathlib import Path

    from app.core import email

    folder = Path(inspect.getfile(email)).parent.parent / "templates" / "emails"
    named = set(re.findall(r'template_name="([^"]+)"', inspect.getsource(email)))
    assert named, "sanity: template names should have been found"

    for name in named:
        assert (folder / name).exists(), f"{name} is referenced but not on disk"


def test_the_unprompted_emails_share_one_shell():
    """The check-in and the roster arrive from the same sender into the same inbox. Given
    separate designs they would still open together, and looking unrelated is how a
    founder concludes one of them is not really from the same product."""
    from pathlib import Path

    folder = Path(__file__).parent.parent / "app" / "templates" / "emails"
    for name in ("digest.html", "report.html"):
        assert '{% extends "_layout.html" %}' in (folder / name).read_text(encoding="utf-8")


def test_the_report_takes_its_parts_rather_than_a_paragraph():
    """The caller already has the count, the new arrivals and the caveat. Flattening them
    into prose meant the template had to take the same string apart again."""
    import inspect

    from app.core.email import send_report_email

    params = inspect.signature(send_report_email).parameters
    for field in ("highlights", "stat_value", "intro", "note"):
        assert field in params
    assert "body" not in params, "the pre-flattened paragraph should be gone"


def test_the_roster_email_renders_with_real_parts():
    from jinja2 import Environment, FileSystemLoader

    env = Environment(loader=FileSystemLoader("app/templates/emails"))
    html = env.get_template("report.html").render(
        subject="s", eyebrow="Weekly team report", headline="Your team at Zavorik",
        stat_value="12 on the team", stat_label="2 joined this week",
        intro="As of 07 Aug 2026.", highlights=["Dana Roy — Content writer"],
        highlights_title="Joined this week", more_count=3,
        note="Blank cells are fields nobody recorded — not zeros.",
        filename="team-2026-08-07.xlsx", chat_url=None)

    assert "Your team at Zavorik" in html and "Dana Roy" in html
    assert "team-2026-08-07.xlsx" in html, "the attachment should be named in the body"
    assert "3 more" in html, "a truncated list must say it was truncated"
    assert "not zeros" in html
