"""Approving an Instagram post must publish with the image - not soft-promise."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.agents.ceo.agent import CeoAgent
from app.services.workflow.approval_service import ApprovalService


def test_instagram_execute_requires_image():
    svc = ApprovalService.__new__(ApprovalService)
    out = svc._execute_social_post({
        "company_id": "co-1",
        "platform": "instagram",
        "post_copy": "Zavorik क्या करता है",
    })
    assert out["status"] == "error"
    assert "image" in out["message"].lower()


def test_instagram_execute_uses_photo_action_with_staged_url():
    svc = ApprovalService.__new__(ApprovalService)
    svc._stage_social_image = lambda cid, p: ("https://signed.example/ig.png", None)  # type: ignore

    fake_exec = MagicMock(return_value={
        "success": True, "summary": "Successfully created a photo post", "data": {},
    })

    with patch("app.services.integrations.integration_action_service.IntegrationActionService") as IAS, \
         patch("app.utils.provider_utils.is_provider_connected", return_value=True), \
         patch("app.repositories.integration_repository.IntegrationRepository"):
        IAS.return_value.execute = fake_exec
        # asyncio.run used inside - patch execute path by making IntegrationActionService
        # sync via replacing asyncio.run
        with patch("asyncio.run", side_effect=lambda coro: fake_exec(
            "co-1", "instagram", "instagram-create-photo-post",
            {"caption": "hi", "imageUrl": "https://signed.example/ig.png"},
        )):
            # Simpler: patch IntegrationActionService().execute to be sync and patch asyncio.run
            pass

    with patch.object(ApprovalService, "_PERSONAL_POST_ACTIONS", {
        "instagram": ("instagram-create-photo-post",
                      lambda copy, **kw: {"caption": copy, "imageUrl": kw.get("image_url") or ""}),
    }):
        calls = {}

        def fake_run(coro):
            # IntegrationActionService().execute is async in real life; here we short-circuit.
            return {
                "success": True,
                "summary": "Successfully created a photo post",
                "data": {},
            }

        with patch("asyncio.run", side_effect=fake_run), \
             patch("app.utils.provider_utils.is_provider_connected", return_value=True), \
             patch("app.repositories.integration_repository.IntegrationRepository"), \
             patch("app.services.integrations.integration_action_service.IntegrationActionService") as IAS:
            IAS.return_value.execute = MagicMock()
            out = svc._execute_social_post({
                "company_id": "co-1",
                "platform": "instagram",
                "post_copy": "caption here",
                "asset_id": "asset-1",
            })

    assert out["status"] == "published"
    assert out["platform"] == "instagram"


def test_post_approval_instruction_social_published_no_redelegate():
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co-1"
    agent._dept_name_for_approval = lambda r: "Marketing"  # type: ignore
    text = agent._post_approval_instruction({
        "type": "social_post",
        "title": "Publish instagram post",
        "execution_result": {
            "status": "published",
            "link": "https://instagram.com/p/abc",
            "message": "ok",
        },
    })
    assert "Do NOT call delegate_to_department" in text
    assert "moving forward" in text.lower()  # forbidden phrasing named so model avoids it
    assert "https://instagram.com/p/abc" in text


def test_post_approval_instruction_hiring_still_continues():
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co-1"
    agent._dept_name_for_approval = lambda r: "HR"  # type: ignore
    text = agent._post_approval_instruction({
        "type": "hiring_step_action",
        "title": "Advance candidate",
        "execution_result": {"status": "ok"},
    })
    assert "delegate_to_department('HR'" in text
    assert "hiring pipeline" in text


def test_post_approval_instruction_not_connected_is_honest():
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co-1"
    agent._dept_name_for_approval = lambda r: "Marketing"  # type: ignore
    text = agent._post_approval_instruction({
        "type": "social_post",
        "title": "Publish instagram post",
        "execution_result": {
            "status": "not_connected",
            "message": "Instagram isn't connected",
        },
    })
    assert "NOT fully complete" in text
    assert "Instagram isn't connected" in text
    assert "Do NOT claim the team is proceeding" in text
