"""HiringService - one entry point composed from the six modules that do the work.

This class used to BE the work: about 1,400 lines covering requisitions, the talent pool,
the careers page, screening, offers, deployment and reporting. It functioned, but every
new feature had to be added to the same file, every test had to construct the same object,
and nothing could be read without scrolling past four unrelated concerns.

It is now a facade, and that is a deliberate choice over a rename-and-break:

  * **Callers do not move.** Agents, controllers and tests already say
    `HiringService().pipeline(...)`. Breaking thirty call sites to prove a point about
    architecture is how a refactor gets reverted.
  * **The repositories are owned here, once.** Each sub-service takes them as arguments,
    so there is exactly one place that decides what a repository is - and a test can
    replace one without patching module globals.
  * **Sub-services are built per access, from the CURRENT repositories.** That is why
    they are properties rather than fields set in `__init__`. A test that does
    `HiringService.__new__(HiringService)` and assigns `_cands` gets a service that
    honours it, and nothing needs to know the construction order.

New work should import the specific module - `CandidateService`, `ReportingService` - and
take only what it needs. This facade exists for the callers that predate the split and for
flows that genuinely cross several modules at once.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.repositories.requisition_repository import RequisitionRepository
from app.repositories.candidate_repository import CandidateRepository
from app.repositories.listing_repository import ListingRepository
from app.repositories.agent_repository import AgentRepository
from app.repositories.memory_repository import MemoryRepository
from app.services.hiring.careers import CareersService
from app.services.hiring.candidates import CandidateService
from app.services.hiring.deployment import DeploymentService
from app.services.hiring.interviews import InterviewService
from app.services.hiring.process import HiringProcessService
from app.services.hiring.reporting import ReportingService
from app.services.hiring.requisitions import RequisitionService

log = get_logger(__name__)


class HiringService:
    """The HR department's end-to-end pipeline, assembled from its six modules.

    Requisition (job) → Listings/Candidates (pool) → screen → interview → offer
    (human approval gate) → deploy → onboard.

    Deploy forks by hire kind:
      - native_agent   → creates a real department_employees row in the target team
      - human          → prepared, but the actual invite is a gated owner action
      - external_agent → adapter + paid entitlement, priced by whatever the user set

    Comp / budget / price are NEVER fabricated. If an offer needs a number and none
    was provided, it is left blank and flagged for the human.
    """

    def __init__(self):
        # The one place these are constructed. Everything below borrows them.
        self._reqs = RequisitionRepository()
        self._cands = CandidateRepository()
        self._listings = ListingRepository()
        self._agents = AgentRepository()
        self._memory = MemoryRepository()

    # ── Composition ───────────────────────────────────────────────────────────

    def _repos(self) -> dict:
        """This instance's repositories, for handing to a sub-service.

        Read with `getattr` because a test may build the facade with `__new__` and set
        only the two repositories its subject touches. A missing one arrives as None and
        the sub-service constructs its own - which is the point of the fallback, and
        keeps a narrow test from having to know the full dependency list.
        """
        return {name: getattr(self, f"_{name}", None)
                for name in ("reqs", "cands", "listings", "agents", "memory")}

    @property
    def requisitions(self) -> RequisitionService:
        return RequisitionService(**self._repos())

    @property
    def candidates(self) -> CandidateService:
        return CandidateService(**self._repos())

    @property
    def interviews(self) -> InterviewService:
        return InterviewService(**self._repos())

    @property
    def deployment(self) -> DeploymentService:
        return DeploymentService(**self._repos())

    @property
    def careers(self) -> CareersService:
        return CareersService(**self._repos())

    @property
    def process(self) -> HiringProcessService:
        return HiringProcessService(**self._repos())

    @property
    def reporting(self) -> ReportingService:
        return ReportingService(**self._repos())

    # ── Requisitions ──────────────────────────────────────────────────────────

    def open_requisition(self, *a, **k):
        return self.requisitions.open_requisition(*a, **k)

    def confirm_track(self, *a, **k):
        return self.requisitions.confirm_track(*a, **k)

    def get_requisition(self, *a, **k):
        return self.requisitions.get_requisition(*a, **k)

    def list_requisitions(self, *a, **k):
        return self.requisitions.list_requisitions(*a, **k)

    def find_duplicate_human_hire(self, *a, **k):
        return self.requisitions.find_duplicate_human_hire(*a, **k)

    def bump_headcount(self, *a, **k):
        return self.requisitions.bump_headcount(*a, **k)

    def merge_duplicate_human_hire(self, *a, **k):
        return self.requisitions.merge_duplicate_human_hire(*a, **k)

    def record_owner_terms(self, *a, **k):
        return self.requisitions.record_owner_terms(*a, **k)

    # Static/class helpers callers use without an instance (agents call
    # `HiringService.missing_human_terms(req)` directly).
    role_match_key = RequisitionService.role_match_key
    owner_terms = RequisitionService.owner_terms
    missing_human_terms = RequisitionService.missing_human_terms
    _norm_place = RequisitionService._norm_place
    _norm_seniority = RequisitionService._norm_seniority

    # ── Hiring process (the company's own steps, on our spine) ────────────────

    process_for = HiringProcessService.process_for
    process_steps = HiringProcessService.steps_of
    missing_hiring_process = HiringProcessService.missing_process
    step_progress = HiringProcessService.progress
    skipped_required_steps = HiringProcessService.skipped_required_steps

    def list_hiring_processes(self, *a, **k):
        return self.process.list_processes(*a, **k)

    def default_hiring_process(self, *a, **k):
        return self.process.default_process(*a, **k)

    def save_hiring_process(self, *a, **k):
        return self.process.save_process(*a, **k)

    def attach_hiring_process(self, *a, **k):
        return self.process.attach_to_requisition(*a, **k)

    def complete_process_step(self, *a, **k):
        return self.process.complete_step(*a, **k)

    def lift_process_hold(self, *a, **k):
        return self.process.lift_hold(*a, **k)

    # ── Pool and candidates ───────────────────────────────────────────────────

    def post_listing(self, *a, **k):
        return self.candidates.post_listing(*a, **k)

    def list_pool(self, *a, **k):
        return self.candidates.list_pool(*a, **k)

    def find_or_create_talent(self, *a, **k):
        return self.candidates.find_or_create_talent(*a, **k)

    def talent_history(self, *a, **k):
        return self.candidates.talent_history(*a, **k)

    def search_talent(self, *a, **k):
        return self.candidates.search_talent(*a, **k)

    def add_candidate(self, *a, **k):
        return self.candidates.add_candidate(*a, **k)

    def add_candidate_from_listing(self, *a, **k):
        return self.candidates.add_candidate_from_listing(*a, **k)

    def list_candidates(self, *a, **k):
        return self.candidates.list_candidates(*a, **k)

    def import_candidates(self, *a, **k):
        return self.candidates.import_candidates(*a, **k)

    def list_marketplace_agents(self, *a, **k):
        return self.candidates.list_marketplace_agents(*a, **k)

    def add_marketplace_candidate(self, *a, **k):
        return self.candidates.add_marketplace_candidate(*a, **k)

    def screen_candidate(self, *a, **k):
        return self.candidates.screen_candidate(*a, **k)

    def record_outreach(self, *a, **k):
        return self.candidates.record_outreach(*a, **k)

    def _attach_resume(self, *a, **k):
        return self.candidates.attach_resume(*a, **k)

    def _refuse(self, *a, **k):
        return self.candidates._refuse(*a, **k)

    def _tell_candidate(self, *a, **k):
        return self.candidates._tell_candidate(*a, **k)

    # ── Interviews and offers ─────────────────────────────────────────────────

    def interview_candidate(self, *a, **k):
        return self.interviews.interview_candidate(*a, **k)

    def schedule_interview(self, *a, **k):
        return self.interviews.schedule_interview(*a, **k)

    def live_test_external_candidate(self, *a, **k):
        return self.interviews.live_test_external_candidate(*a, **k)

    def make_offer(self, *a, **k):
        return self.interviews.make_offer(*a, **k)

    def mark_hired(self, *a, **k):
        return self.interviews.mark_hired(*a, **k)

    # ── Deployment ────────────────────────────────────────────────────────────

    def deploy_hire(self, *a, **k):
        return self.deployment.deploy_hire(*a, **k)

    def set_external_agent_status(self, *a, **k):
        return self.deployment.set_external_agent_status(*a, **k)

    def remove_external_agent(self, *a, **k):
        return self.deployment.remove_external_agent(*a, **k)

    def onboard_hire(self, *a, **k):
        return self.deployment.onboard_hire(*a, **k)

    # ── Careers page ──────────────────────────────────────────────────────────

    def publish_requisition(self, *a, **k):
        return self.careers.publish_requisition(*a, **k)

    def unpublish_requisition(self, *a, **k):
        return self.careers.unpublish_requisition(*a, **k)

    def public_jobs(self, *a, **k):
        return self.careers.public_jobs(*a, **k)

    def public_job(self, *a, **k):
        return self.careers.public_job(*a, **k)

    def apply_to_job(self, *a, **k):
        return self.careers.apply_to_job(*a, **k)

    def _unique_slug(self, *a, **k):
        return self.careers._unique_slug(*a, **k)

    # ── Reporting ─────────────────────────────────────────────────────────────

    def company_report(self, *a, **k):
        return self.reporting.company_report(*a, **k)

    def pipeline(self, *a, **k):
        return self.reporting.pipeline(*a, **k)

    def candidate_score(self, *a, **k):
        return self.reporting.candidate_score(*a, **k)

    def board_stats(self, *a, **k):
        return self.reporting.board_stats(*a, **k)
