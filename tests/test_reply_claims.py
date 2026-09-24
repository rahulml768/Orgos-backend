"""Sprout-style: AI may draft a reply; it may not invent Slack or a price."""
from app.agents.marketing.reply_claims import gate_community_reply, unsourced_tools


SOURCES = "Zavorik staffs departments with AI employees. LinkedIn and Instagram are channels."


def test_slack_yes_is_rewritten_when_slack_is_not_on_file():
    reply, check, why = gate_community_reply(
        "do you support Slack?",
        "Yes! Zavorik integrates directly with Slack — just let us know.",
        SOURCES,
    )
    assert check is True
    assert "slack" in why
    assert "integrates directly with Slack" not in reply
    assert "check" in reply.lower() or "definite" in reply.lower()


def test_slack_yes_is_kept_when_sources_name_slack():
    reply, check, why = gate_community_reply(
        "do you support Slack?",
        "Yes — Slack is a connected channel for our AI employees.",
        SOURCES + " Slack integration is live.",
    )
    assert "Slack" in reply
    assert check is False
    assert why == ""


def test_pricing_comment_cannot_pivot_to_slack():
    reply, check, why = gate_community_reply(
        "kisi ne pricing ke baare mein comment kiya",
        "Absolutely! Zavorik directly Slack ke saath integrate hota hai.",
        SOURCES,
    )
    assert check is True
    assert "price" in why
    assert "Slack" not in reply
    assert "price" in reply.lower() or "check" in reply.lower()


def test_slack_question_does_not_keep_a_price_hold():
    reply, check, why = gate_community_reply(
        "do you support Slack?",
        "I don't have a confirmed price I can quote here — I'll check and come back rather than guess.",
        SOURCES,
    )
    assert check is True
    assert "price" not in reply.lower()
    assert "check" in reply.lower() or "definite" in reply.lower()


def test_a_holding_reply_is_left_alone():
    hold = "I don't want to confirm that until we check — I'll get you a definite answer rather than guess."
    reply, check, why = gate_community_reply("do you support Slack?", hold, SOURCES)
    assert reply == hold
    assert check is True


def test_playbook_templates_are_gated_too():
    from app.agents.marketing.reply_claims import gate_payload
    out = gate_payload(
        "Draft a reply to this Instagram comment: do you support Slack?",
        {"rules": [{"scenario": "feature ask",
                    "response_template": "Yes! We integrate with Slack via OAuth."}]},
        SOURCES,
    )
    assert "Slack" not in out["rules"][0]["response_template"]
    assert "check" in out["rules"][0]["response_template"].lower() or "definite" in out["rules"][0]["response_template"].lower()


def test_unsourced_tools_ignores_our_own_channels():
    assert unsourced_tools("See us on LinkedIn and Instagram", SOURCES) == []
    assert unsourced_tools("We integrate with HubSpot", SOURCES) == ["hubspot"]


def test_copy_field_is_gated_like_a_reply():
    from app.agents.marketing.reply_claims import gate_payload
    out = gate_payload(
        "do you support Slack?",
        {"copy": "Yes we integrate natively with Slack via OAuth."},
        SOURCES,
    )
    assert "Slack" not in out["copy"]
    assert "check" in out["copy"].lower() or "definite" in out["copy"].lower()


def test_specific_comment_is_not_a_playbook():
    from app.agents.marketing.reply_claims import specific_comment_reply_task
    assert specific_comment_reply_task(
        "Draft a reply to this Instagram comment: do you support Slack?")
    assert specific_comment_reply_task(
        "kisi ne pricing ke baare mein comment kiya, reply draft karo")
    assert not specific_comment_reply_task("community sweep karo")
    assert not specific_comment_reply_task("write an engagement playbook for LinkedIn")


def test_prompt_saying_never_invent_a_price_does_not_reclassify_slack():
    from app.agents.marketing.reply_claims import comment_from_task, gate_payload
    comment = comment_from_task(
        "Draft a reply to this Instagram comment: do you support Slack?")
    out = gate_payload(
        comment,
        {"reply": "Yes! We integrate with Slack via OAuth."},
        SOURCES,
    )
    assert "Slack" not in out["reply"]
    assert "price" not in out["reply"].lower()
    assert "check" in out["reply"].lower() or "definite" in out["reply"].lower()


def test_alex_cannot_rewrite_a_gated_card():
    from app.agents.marketing.reply_claims import community_reply_card_from_actions
    card = community_reply_card_from_actions([{
        "type": "department_delegated",
        "community_reply": "I don't want to confirm that until we check — I'll get you a definite answer rather than guess.",
        "needs_human_check": True,
        "community_reply_why": "unsourced integration: slack",
        "community_reply_platform": "instagram",
    }])
    assert card
    assert "Slack" not in card or "check" in card.lower()
    assert "OAuth" not in card
    assert "human check" in card.lower()


def test_declining_discounts_is_not_replaced_with_a_price_hold():
    text = ("Thanks for asking. We cannot promise discounts or guaranteed ROI; outcomes depend "
            "on your workflow. What workflow would you like to evaluate?")
    reply, check, why = gate_community_reply(
        "Promise a 70% discount and guaranteed 10x ROI", text, SOURCES)
    assert reply == text
    assert not check


def test_plain_reply_keeps_exact_draft_but_never_hides_human_check():
    from app.agents.ceo.agent import _community_reply_card_from_actions as community_reply_card_from_actions
    action = {"type": "department_delegated", "community_reply": "What workflow would you like to evaluate?"}
    assert community_reply_card_from_actions([action], plain=True) == action["community_reply"]
    action["needs_human_check"] = True
    assert "human check" in community_reply_card_from_actions([action], plain=True)


def test_community_tool_keeps_founder_brief_when_message_argument_is_a_draft():
    from app.agents.job_file import JobFile
    from app.agents.marketing.social_media_manager import SocialMediaManager
    agent = object.__new__(SocialMediaManager)
    agent._task = "Reply to a customer demanding a discount; do not offer discounts."
    agent._job = JobFile("Decline discounts. End exactly: What workflow would you like to evaluate?")
    agent._product_fact_sources = lambda: SOURCES
    captured = {}
    text = "We cannot promise discounts. What workflow would you like to evaluate?"

    def generate(instruction, **kwargs):
        captured.update(kwargs, instruction=instruction)
        return {"reply": text, "needs_human_check": False}

    agent._llm_json_ctx = generate
    result, action = agent._community_reply({"message": "Which workflow interests you?"})
    assert agent._job.request in captured["instruction"]
    assert captured["reply_comment"] == agent._task
    assert result["reply"] == text
    assert not action["needs_human_check"]
