"""Compatibility surface for the hiring pipeline, which now lives in `app.services.hiring`.

The engine was one 1,400-line class. It is now six modules with one facade over them - see
`app/services/hiring/__init__.py` for what each one answers. This file stays because about
thirty call sites across the agents, the controllers and the tests import from
`app.services.hiring_service`, and a refactor that rewrites every caller to prove a point
about layering is a refactor that gets reverted on the first merge conflict.

**New code should import from `app.services.hiring` and take the one module it needs.**
Reaching for the whole facade pulls in six services' worth of concerns to call one method.

The private helpers re-exported below are here for the same reason - existing tests import
them by name. They are thin aliases over the module that owns each one now.
"""

from app.services.hiring import (  # noqa: F401 - re-exported for existing imports
    CandidateService,
    CareersService,
    DeploymentService,
    HiringService,
    InterviewService,
    ReportingService,
    RequisitionService,
)
from app.services.hiring.careers import (  # noqa: F401
    parse_years as _parse_years,
    public_job_view as _public_job_view,
)
from app.services.hiring.common import (  # noqa: F401
    dept_name as _dept_name,
    dept_names as _dept_names,
    merge_scorecard as _merge,
    now_iso as _now,
    parse_dt as _parse_dt,
    slugify_role as _slugify,
)
from app.services.hiring.deployment import _role_runs_code  # noqa: F401
from app.services.hiring.reporting import stat as _stat  # noqa: F401

__all__ = [
    "HiringService",
    "RequisitionService",
    "CandidateService",
    "InterviewService",
    "DeploymentService",
    "CareersService",
    "ReportingService",
]
