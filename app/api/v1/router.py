from fastapi import APIRouter
from app.api.v1.auth_controller import router as auth_router
from app.api.v1.company_controller import router as company_router
from app.api.v1.marketing_foundation_controller import router as marketing_foundation_router
from app.api.v1.onboarding_controller import router as onboarding_router
from app.api.v1.integration_controller import router as integration_router
from app.api.v1.dashboard_controller import router as dashboard_router
from app.api.v1.chat_controller import router as chat_router
from app.api.v1.task_controller import router as task_router
from app.api.v1.approval_controller import router as approval_router
from app.api.v1.department_controller import router as department_router
from app.api.v1.briefing_controller import router as briefing_router
from app.api.v1.knowledge_controller import router as knowledge_router
from app.api.v1.workflow_controller import router as workflow_router
from app.api.v1.asset_controller import router as asset_router
from app.api.v1.deliverable_controller import router as deliverable_router
from app.api.v1.document_controller import router as document_router
from app.api.v1.audit_controller import router as audit_router
from app.api.v1.team_controller import router as team_router
from app.api.v1.employee_controller import router as employee_router
from app.api.v1.calendar_controller import router as calendar_router
from app.api.v1.discussion_controller import router as discussion_router
from app.api.v1.invitation_controller import router as invitation_router
from app.api.v1.messaging_controller import router as messaging_router
from app.api.v1.meta_data_deletion_controller import router as meta_router
from app.api.v1.inbound_email_controller import router as inbound_email_router
from app.api.v1.forecast_controller import router as forecast_router
from app.api.v1.metrics_controller import router as metrics_router
from app.api.v1.workspace_controller import router as workspace_router
from app.api.v1.file_controller import router as file_router
from app.api.v1.hiring_controller import router as hiring_router
from app.api.v1.marketplace_controller import router as marketplace_router
from app.api.v1.proactive_controller import router as proactive_router
from app.api.v1.alex_controller import router as alex_router
from app.api.v1.playbook_controller import router as playbook_router
from app.api.v1.lead_controller import router as lead_router
from app.api.v1.site_preview_controller import router as site_preview_router
from app.api.v1.sales_webhook_controller import router as sales_webhook_router
from app.api.v1.google_lead_form_controller import router as google_lead_form_router
from app.api.v1.blog_controller import router as blog_router, lp_router as landing_page_router
from app.api.v1.mcp_controller import router as mcp_router
from app.api.v1.routine_controller import router as routine_router
from app.api.v1.ai_visibility_controller import router as ai_visibility_router

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(marketing_foundation_router)

api_router.include_router(auth_router)
api_router.include_router(onboarding_router)
api_router.include_router(company_router)
api_router.include_router(integration_router)
api_router.include_router(dashboard_router)
api_router.include_router(chat_router)
api_router.include_router(task_router)
api_router.include_router(approval_router)
api_router.include_router(department_router)
api_router.include_router(briefing_router)
api_router.include_router(knowledge_router)
api_router.include_router(workflow_router)
api_router.include_router(asset_router)
api_router.include_router(deliverable_router)
api_router.include_router(document_router)
api_router.include_router(audit_router)
api_router.include_router(team_router)
api_router.include_router(employee_router)
api_router.include_router(calendar_router)
api_router.include_router(discussion_router)
api_router.include_router(invitation_router)
api_router.include_router(messaging_router)
# Meta's data-deletion callback. Unauthenticated by necessity - Meta's servers call
# it, not a signed-in user - and secured by the signed_request HMAC instead.
api_router.include_router(meta_router)
# A forwarded customer email. Unauthenticated for the same reason as Meta's callback -
# Postmark's servers call it - and secured by credentials in the webhook URL instead.
api_router.include_router(inbound_email_router)
api_router.include_router(proactive_router)
api_router.include_router(alex_router)
api_router.include_router(playbook_router)
api_router.include_router(forecast_router)
api_router.include_router(metrics_router)
api_router.include_router(workspace_router)
api_router.include_router(file_router)
api_router.include_router(hiring_router)
api_router.include_router(marketplace_router)
api_router.include_router(lead_router)
api_router.include_router(site_preview_router)
api_router.include_router(sales_webhook_router)
api_router.include_router(google_lead_form_router)
api_router.include_router(blog_router)
api_router.include_router(landing_page_router)
api_router.include_router(mcp_router)
api_router.include_router(routine_router)
api_router.include_router(ai_visibility_router)
