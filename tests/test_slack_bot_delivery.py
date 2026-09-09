"""The code-level Slack bot: valid once is not valid forever, and shared is explicit."""

from __future__ import annotations


def test_transient_auth_failure_is_retried(monkeypatch):
    from app.messaging.adapters import slack

    replies = iter([{}, {"ok": True, "team_id": "T-ORGOS"}])
    monkeypatch.setattr(slack, "SLACK_BOT_TOKEN", "configured")
    monkeypatch.setattr(slack.SlackAdapter, "_call",
                        lambda *a, **k: next(replies))
    monkeypatch.setattr(slack, "_bot_team_id", None)

    assert slack.bot_team_id() == ""
    assert slack.bot_team_id() == "T-ORGOS"
    assert slack.bot_team_id() == "T-ORGOS"  # successful answer is cached


def test_exactly_linked_company_can_use_bot(monkeypatch):
    from app.services.social import slack_service
    from app.messaging.adapters import slack as adapter
    from app.messaging import links
    from app.core import config

    monkeypatch.setattr(adapter, "bot_team_id", lambda: "T-ORGOS")
    monkeypatch.setattr(links, "resolve_company_id", lambda *_a: "company-linked")
    monkeypatch.setattr(config, "SLACK_BOT_OUTBOUND_COMPANY_IDS", frozenset())
    assert slack_service.bot_can_post_for_company("company-linked") is True
    assert slack_service.bot_can_post_for_company("company-other") is False


def test_shared_bot_company_must_be_explicitly_allowlisted(monkeypatch):
    from app.services.social import slack_service
    from app.messaging.adapters import slack as adapter
    from app.messaging import links
    from app.core import config

    monkeypatch.setattr(adapter, "bot_team_id", lambda: "T-ORGOS")
    monkeypatch.setattr(links, "resolve_company_id", lambda *_a: "company-linked")
    monkeypatch.setattr(
        config, "SLACK_BOT_OUTBOUND_COMPANY_IDS", frozenset({"company-agentra"}))

    assert slack_service.bot_can_post_for_company("company-agentra") is True
    assert slack_service.bot_can_post_for_company("company-stranger") is False
    assert slack_service.bot_owns_company_workspace("company-agentra") is False


def test_outbound_only_company_cannot_receive_interactive_approval_card(monkeypatch):
    from app.services.social import slack_service

    monkeypatch.setattr(slack_service, "bot_owns_company_workspace", lambda *_a: False)
    assert slack_service.post_approval_card(
        "company-agentra", approval_id="approval-1", title="Publish launch post"
    ) is False


def test_outbound_only_company_does_not_open_a_misrouted_slack_thread(monkeypatch):
    from app.services.social import digest_delivery, slack_service
    from app.messaging.adapters import slack as adapter

    threaded, ordinary = [], []
    monkeypatch.setattr(slack_service, "bot_owns_company_workspace", lambda *_a: False)
    monkeypatch.setattr(slack_service, "bot_can_post_for_company", lambda *_a: True)
    monkeypatch.setattr(adapter, "post_message_full",
                        lambda *a, **k: threaded.append((a, k)) or {"ok": True})
    monkeypatch.setattr(adapter, "post_message",
                        lambda *a, **k: ordinary.append((a, k)) or True)
    monkeypatch.setattr(digest_delivery, "open_chat_thread", lambda *a, **k: None)

    result = digest_delivery.deliver(
        "company-agentra", {}, "Daily update",
        header="Agentra\n", subject="Agentra daily", want_thread=True,
    )

    assert threaded == []
    assert len(ordinary) == 1
    assert result["slack"] is True
    assert "slack" not in result["refs"]
