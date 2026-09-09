"""The comment-to-lead rule, tested without a database.

This is the reason the judgement lives in a module with no I/O in it: the interesting
part is a decision about a person, and the decision that matters most here is the one to
do NOTHING - to leave an interested stranger as a signal rather than opening a lead
nobody can act on. That is hard to notice in a running system, because a pipeline full of
uncontactable names looks like success until someone tries to sell to one.
"""

from app.services.social.social_lead_intent import (
    contact_in_text,
    contact_request_message,
    lead_fields_from,
    read_interaction,
    should_ask_for_contact,
    shows_buying_interest,
    social_ref,
)


def interaction(**kw) -> dict:
    base = {"platform": "linkedin", "kind": "comment", "post_id": "post-1",
            "author": "urn:li:person:42", "text": "", "tags": []}
    base.update(kw)
    return base


# ── the line between a signal and a lead ─────────────────────────────────────

def test_interest_without_contact_is_a_signal_not_a_lead():
    r = read_interaction(interaction(text="how much does this cost?",
                                     tags=["buying_interest"]))
    assert r.interested is True
    assert r.becomes_lead is False
    assert r.lead_fields == {}


def test_interest_with_an_email_becomes_a_lead():
    r = read_interaction(interaction(text="interested - reach me at Ritu.M@Example.COM",
                                     tags=["buying_interest"]))
    assert r.becomes_lead is True
    # Normalised on the way in, so the email de-duplication key cannot miss by case.
    assert r.lead_fields["email"] == "ritu.m@example.com"


def test_contact_without_interest_is_still_not_a_lead():
    """A supplier leaving their address under a post is not someone who wants to buy."""
    r = read_interaction(interaction(text="we do printing, sales@vendor.com",
                                     tags=["praise"]))
    assert r.interested is False
    assert r.becomes_lead is False


# ── reading the sweep's verdict rather than forming a second one ─────────────

def test_interest_is_read_from_the_tag_the_classifier_wrote():
    assert shows_buying_interest({"tags": ["question", "BUYING_INTEREST"]}) is True
    assert shows_buying_interest({"tags": ["praise"]}) is False
    assert shows_buying_interest({}) is False


def test_wanting_to_buy_in_the_words_does_not_override_an_untagged_comment():
    """The sweep judged this with the company's facts in front of it; we do not re-judge."""
    r = read_interaction(interaction(text="I want to buy this now, email me a@b.com",
                                     tags=[]))
    assert r.becomes_lead is False


# ── contact detection is about shape, not vocabulary ─────────────────────────

def test_a_price_is_not_a_phone_number():
    assert contact_in_text("is it 4999 per month?").found is False


def test_a_year_is_not_a_phone_number():
    assert contact_in_text("since 2019 we have used it").found is False


def test_a_real_phone_is_found_through_its_separators():
    c = contact_in_text("call +91 98765-43210 please")
    assert c.phone and "98765" in c.phone


def test_email_wins_over_phone_when_both_are_present():
    c = contact_in_text("me@example.com or 9876543210")
    assert c.email == "me@example.com"
    assert c.phone


# ── identity ─────────────────────────────────────────────────────────────────

def test_social_ref_is_platform_and_author():
    assert social_ref("LinkedIn", "urn:li:person:42") == "linkedin:urn:li:person:42"


def test_no_author_means_no_identity_rather_than_a_shared_one():
    """An empty ref must stay empty: a placeholder would collapse every anonymous
    commenter into one lead, which is worse than having no key at all."""
    assert social_ref("linkedin", "") == ""
    assert social_ref("", "someone") == ""


def test_a_lead_with_no_author_still_captures_on_its_email():
    r = read_interaction(interaction(author="", text="mail me a@b.com",
                                     tags=["buying_interest"]))
    assert r.becomes_lead is True
    assert r.social_ref == ""
    assert r.lead_fields["social_ref"] == ""


# ── the utm the funnel already knows how to read ─────────────────────────────

def test_utm_is_shaped_for_the_existing_funnel_and_marked_organic():
    fields = lead_fields_from(
        interaction(platform="instagram", post_id="p-9"),
        contact_in_text("a@b.com"))
    assert fields["utm"]["source"] == "instagram"
    # Not paid: the funnel's Google check keys off paid mediums and must not match this.
    assert fields["utm"]["medium"] == "organic_social"
    assert fields["utm"]["campaign"] == "p-9"
    assert fields["source"] == "social"
    assert "p-9" in fields["source_detail"]


# ── who gets an unattended DM, and who does not ──────────────────────────────

def test_the_unreachable_interested_person_is_who_we_ask():
    assert should_ask_for_contact(
        interaction(text="how much does this cost?", tags=["buying_interest"])) is True


def test_we_do_not_ask_someone_who_already_gave_an_email():
    """The DM would be noise, and it would read as not having been listened to."""
    assert should_ask_for_contact(
        interaction(text="keen - a@b.com", tags=["buying_interest"])) is False


def test_we_do_not_ask_someone_who_was_not_tagged_interested():
    """This is the one that decides whether a stranger hears from us at all, so it
    rests on the sweep's judgement rather than on a second reading of the words."""
    assert should_ask_for_contact(interaction(text="nice post", tags=["praise"])) is False


def test_we_do_not_ask_when_the_platform_gave_us_no_author():
    assert should_ask_for_contact(
        interaction(author="", text="how much?", tags=["buying_interest"])) is False


def test_the_dm_quotes_them_and_asks_one_thing():
    msg = contact_request_message(
        interaction(text="how much does this cost?"), company_name="Zavorik AI")
    assert "how much does this cost?" in msg      # not a broadcast
    assert msg.count("?") == 2                    # their question, and ours
    assert "Zavorik AI" in msg


def test_the_dm_survives_a_comment_with_no_text():
    msg = contact_request_message(interaction(text=""), company_name="Zavorik AI")
    assert "best email" in msg


# ── the reply that closes the loop ───────────────────────────────────────────

def test_a_reply_to_our_question_becomes_a_lead_without_an_interest_tag():
    """The message we asked for is an address, not a buying question, so it comes back
    from the classifier untagged. Requiring the tag here would throw away the one reply
    the whole exchange existed to get."""
    r = read_interaction(
        interaction(kind="dm", text="sure - ritu@example.com", tags=[]),
        invited=True)
    assert r.becomes_lead is True
    assert r.lead_fields["email"] == "ritu@example.com"


def test_being_invited_does_not_make_an_empty_reply_a_lead():
    r = read_interaction(interaction(kind="dm", text="who is this?", tags=[]),
                         invited=True)
    assert r.becomes_lead is False


def test_an_uninvited_stranger_still_needs_the_tag():
    """Otherwise any inbound DM containing an address opens a lead - including spam."""
    r = read_interaction(interaction(kind="dm", text="promo@spam.biz", tags=[]),
                         invited=False)
    assert r.becomes_lead is False


# ── identity comes from an id, never a name ──────────────────────────────────

def test_author_is_read_from_the_platforms_own_id():
    from app.services.social.social_comments_service import _author_of

    assert _author_of({"from": {"id": "17841400000", "username": "ritu"}}) == "17841400000"
    assert _author_of({"actor": "urn:li:person:AbC"}) == "urn:li:person:AbC"
    assert _author_of({"author_id": "998877"}) == "998877"


def test_a_display_name_is_not_accepted_as_an_identity():
    """Names repeat and change. An empty author means "cannot tell these apart", which
    every caller handles; a name would silently merge two strangers who share one."""
    from app.services.social.social_comments_service import _author_of

    assert _author_of({"from": {"name": "Ritu Mittal"}}) == ""
    assert _author_of({"id": "c1", "text": "hi"}) == ""


# ── step 5: the message has to survive into the database ─────────────────────

def test_every_comment_reaches_the_classifier_rather_than_the_last_ones_being_cut():
    """Fifty are fetched and about thirty-nine fit one prompt. Truncating dropped the
    rest silently: no verdict means no row, no row means it is fetched and cut again
    next pass, forever - and the one carrying an email is as likely to be in the cut."""
    import json as _json

    from app.services.social.social_comments_service import (
        _CLASSIFY_PAYLOAD_CHARS as CAP, _batched,
    )

    items = [{"id": f"id{i:06d}", "text": "x" * 68, "author": f"a{i:06d}"}
             for i in range(50)]
    batches = _batched(items, CAP)
    assert sum(len(b) for b in batches) == 50                       # nothing dropped
    assert [c["id"] for b in batches for c in b] == [c["id"] for c in items]
    assert all(len(_json.dumps(b)) <= CAP for b in batches if len(b) > 1)


def test_one_oversized_comment_is_still_sent_rather_than_skipped():
    from app.services.social.social_comments_service import (
        _CLASSIFY_PAYLOAD_CHARS as CAP, _batched,
    )

    assert len(_batched([{"id": "x", "text": "y" * 9000}], CAP)) == 1


def test_contact_sheet_skips_unreachable_names():
    from app.services.social.social_lead_intent import contact_sheet_rows

    rows = contact_sheet_rows([
        {"name": "handle_1", "email": "rahul@x.com", "phone": "",
         "source_detail": "instagram dm", "message": "price? rahul@x.com"},
        {"name": "urn:li:person:9", "email": "", "phone": "",
         "source_detail": "linkedin comment", "message": "how much?"},
        {"name": "", "email": "", "phone": "+91 9876543210",
         "source_detail": "facebook dm", "message": "call me"},
    ])
    assert len(rows) == 2
    assert rows[0][1] == "rahul@x.com"
    assert rows[1][2] == "+91 9876543210"
