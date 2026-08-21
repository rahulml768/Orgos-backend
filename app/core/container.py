from app.services.company.auth_service import AuthService
from app.services.company.company_service import CompanyService
from app.services.company.onboarding_service import OnboardingService
from app.services.integrations.integration_service import IntegrationService
from app.services.integrations.integration_action_service import IntegrationActionService
from app.services.analytics.dashboard_service import DashboardService
from app.services.chat_service import ChatService
from app.services.workflow.task_service import TaskService
from app.services.workflow.approval_service import ApprovalService
from app.services.company.department_service import DepartmentService
from app.services.company.briefing_service import BriefingService
from app.services.workflow.workflow_service import WorkflowService
from app.services.content.document_service import DocumentService
from app.services.company.audit_service import AuditService
from app.services.employee_chat_service import EmployeeChatService
from app.services.scheduling.calendar_service import CalendarService
from app.services.discussion_service import DiscussionService
from app.services.outreach.invitation_service import InvitationService
from app.services.company.rbac_service import RbacService
from app.services.company.workspace_service import WorkspaceService


class Container:
    auth: AuthService = AuthService()
    onboarding: OnboardingService = OnboardingService()
    company: CompanyService = CompanyService()
    integration: IntegrationService = IntegrationService()
    integration_action: IntegrationActionService = IntegrationActionService()
    dashboard: DashboardService = DashboardService()
    chat: ChatService = ChatService()
    task: TaskService = TaskService()
    approval: ApprovalService = ApprovalService()
    department: DepartmentService = DepartmentService()
    briefing: BriefingService = BriefingService()
    workflow: WorkflowService = WorkflowService()
    document: DocumentService = DocumentService()
    audit: AuditService = AuditService()
    employee_chat: EmployeeChatService = EmployeeChatService()
    calendar: CalendarService = CalendarService()
    discussion: DiscussionService = DiscussionService()
    invitation: InvitationService = InvitationService()
    rbac: RbacService = RbacService()
    workspace: WorkspaceService = WorkspaceService()


container = Container()
