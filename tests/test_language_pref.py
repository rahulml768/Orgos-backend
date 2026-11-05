"""Language preference + company lock — dynamic, register-faithful."""

from __future__ import annotations

from app.agents.language_pref import (
    company_lock_image_rules,
    deliverable_language_block,
    is_hinglish_latin,
    wants_devanagari_hindi,
    wants_hinglish_captions,
    wants_hindi_captions,
)
from app.agents.ceo.agent import script_reminder
from app.agents.marketing.creative_designer import CreativeDesigner


def test_hinglish_does_not_force_devanagari():
    """Founder said: Hinglish bolo to Hinglish aaye, Hindi mat bana dena."""
    msg = "instagram post banao agentra ke liye"
    assert wants_hinglish_captions(msg)
    assert not wants_devanagari_hindi(msg)
    assert not wants_hindi_captions(msg)


def test_explicit_hindi_asks_devanagari():
    assert wants_devanagari_hindi("hindi mein caption likho")
    assert wants_devanagari_hindi("एक पोस्ट बनाओ")
    assert not wants_hinglish_captions("hindi mein caption likho")


def test_explicit_hinglish_ask():
    assert wants_hinglish_captions("hinglish mein post likho")
    assert not wants_devanagari_hindi("hinglish mein post likho")


def test_hinglish_chat_publishes_english():
    """'linkedin pe daal de yaar' is chat, not an instruction to publish in Hinglish."""
    from app.agents.language_pref import publish_register, publish_language_instruction

    msg = "linkedin pe daal de yaar, image ke saath, abhi krde"
    assert is_hinglish_latin(msg)
    assert publish_register(msg) == "en"
    block = deliverable_language_block(msg, "create LinkedIn post")
    assert "PUBLISHED SOCIAL POSTS ARE ENGLISH" in block
    assert "English" in publish_language_instruction(msg)


def test_language_block_does_not_count_as_asking_for_hinglish_posts():
    """The preamble names Hinglish; that must not flip publish language."""
    from app.agents.language_pref import publish_language_instruction, publish_register

    msg = "linkedin pe daal de yaar, image ke saath, abhi krde"
    wrapped = deliverable_language_block(msg, "create LinkedIn post") + "create LinkedIn post"
    assert publish_register(msg) == "en"
    assert publish_register(wrapped) == "en"
    assert "English" in publish_language_instruction(wrapped)


def test_is_hinglish_latin():
    assert is_hinglish_latin("bhai ye payment nahi hona chahiye")
    assert not is_hinglish_latin("Please draft the Instagram post")
    assert not is_hinglish_latin("कृपया पोस्ट बनाओ")


def test_deliverable_block_hinglish_not_devanagari():
    block = deliverable_language_block(
        "instagram post banao", "create IG post")
    assert block.startswith("LANGUAGE")
    assert "Hinglish" in block
    assert "देवनागरी" in block  # forbidden upgrade named
    assert "Devanagari)." not in block.replace("देवनागरी", "")
    # Must not instruct Devanagari body for Hinglish founders
    assert "native Hindi (Devanagari)" not in block
    # Captions are English even though the chat is Hinglish
    assert "PUBLISHED SOCIAL POSTS ARE ENGLISH" in block


def test_strip_language_block_exposes_the_real_job():
    """Planner/picker truncate at 600; the block alone is ~650 and hid the task."""
    from app.agents.language_pref import strip_language_block

    block = deliverable_language_block("instagram post banao", "create IG post")
    wrapped = block + "audit the Google Ads account and check conversion tracking"
    assert strip_language_block(wrapped).startswith("audit the Google Ads")
    assert "LANGUAGE" not in strip_language_block(wrapped)
    # No block → unchanged
    assert strip_language_block("plain task") == "plain task"


def test_deliverable_block_hindi_asks_devanagari():
    block = deliverable_language_block("hindi mein instagram post", "IG")
    assert "Devanagari" in block or "native Hindi" in block


def test_company_lock_is_profile_dynamic_not_static_payments_ban():
    """Fintech tomorrow must be allowed payments; AI-ops must not invent them."""
    rules = company_lock_image_rules(
        "Agentra", "OUR COMPANY - Agentra · AI Department-as-a-Service")
    assert "Agentra" in rules
    assert "profile" in rules.lower()
    assert "PRODUCT FIDELITY" in rules
    # Must NOT be a forever-ban on payments as a category
    assert "never put 'payments'" not in rules.lower()

    fintech = company_lock_image_rules(
        "PayCo", "OUR COMPANY - PayCo · UPI payments and wallets for SMBs")
    assert "PayCo" in fintech
    assert "If the profile IS payments/fintech, payments" in fintech


def test_script_reminder_hinglish_forbids_english_corporate():
    msg = script_reminder("bhai ye bekaar content hai payment nahi hona chahiye")
    assert msg is not None
    assert "Hinglish" in msg["content"]
    assert "Your report is ready" in msg["content"]


def test_product_grounded_prompt_uses_profile_lock():
    d = CreativeDesigner.__new__(CreativeDesigner)
    d._company_profile_line = lambda: (  # type: ignore[method-assign]
        "OUR COMPANY - Agentra · AI Department-as-a-Service"
    )
    d._brand_prompt_suffix = lambda: ""  # type: ignore[method-assign]
    d._company_name = lambda: "Agentra"  # type: ignore[method-assign]
    prompt = d._product_grounded_prompt("Instagram post")
    assert "Brand lock" in prompt or "advertise ONLY" in prompt
    assert "PRODUCT FIDELITY" in prompt
    assert "Agentra" in prompt


def test_english_message_gets_a_reminder_that_names_no_other_language():
    msg = script_reminder("Start on the first-week plan for nucleoanalytics.com and put the post in my approvals")
    assert msg is not None
    text = msg["content"].lower()
    assert "english" in text
    assert "hindi" not in text and "devanagari" not in text and "hinglish" not in text


def test_a_short_unclear_latin_message_still_gets_the_generic_reminder():
    msg = script_reminder("ok go")
    assert msg is not None and "same language" in msg["content"]


def test_english_is_recognised_and_named_to_the_model():
    from app.agents.language_pref import is_english
    plan = ("Start on the first-week plan from the preview of nucleoanalytics.com. Check with me "
            "before anything is published, and nothing goes out until I have connected its accounts.")
    assert is_english(plan)
    assert "founder wrote in english" in script_reminder(plan)["content"].lower()
    assert not is_english("ok go") and not is_english("kya haal hai bhai, ye plan for you hai")
    assert "\x08" not in __import__("app.agents.language_pref", fromlist=["x"])._ENGLISH_WORDS_RE.pattern
