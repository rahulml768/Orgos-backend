"""The morning asks three things of the founder, most important first, and says how many more
are waiting - in the body and in the subject alike. Pure: no database, no model."""

from app.services.company.briefing_service import BriefingService
from app.services.social.digest_format import action_count, parse, subject_for

FIVE = """*Today*
- 11:00 call with a design partner

*Needs you*
- Approve this week's LinkedIn posts
- Answer the pricing question from a lead
    They asked twice.
- Connect Search Console so rankings can be read
- Pick a date for the webinar
- Confirm the new logo

*What the teams did*
- 12 follow-ups sent

I'd approve the posts first."""


def test_five_asks_become_the_first_three_and_a_count():
    out = BriefingService._top_needs(FIVE)
    assert "*Needs you* - the top three; 2 more in Agentra" in out
    assert "Connect Search Console" in out and "Pick a date for the webinar" not in out
    assert "    They asked twice." in out                         # stays with its item
    assert "*What the teams did*\n- 12 follow-ups sent" in out
    assert out.rstrip().endswith("I'd approve the posts first.")


def test_the_subject_counts_what_the_body_shows():
    sections = parse(BriefingService._top_needs(FIVE))
    assert action_count(sections) == 3
    # The first ask and the two others shown - not the five that were written.
    assert subject_for("Our Co - morning briefing", sections).endswith("+2 more")


def test_three_or_fewer_are_left_exactly_as_written():
    short = "*Needs you*\n- Approve the posts\n- Answer the lead\n\n*Next*\n- Drafting the blog"
    assert BriefingService._top_needs(short) == short


def test_no_needs_section_no_change():
    text = "*What the teams did*\n- 12 follow-ups sent"
    assert BriefingService._top_needs(text) == text


def test_one_more_reads_as_one_more():
    four = "*Needs you*\n- a\n- b\n- c\n- d"
    assert "the top three; 1 more in Agentra" in BriefingService._top_needs(four)


def test_the_briefing_prompt_asks_for_the_most_important_three():
    assert "at most three" in BriefingService._BRIEFING_SYSTEM
