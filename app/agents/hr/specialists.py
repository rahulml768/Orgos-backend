"""Backward-compatible exports for HR pipeline specialists.

Implementation lives in focused modules:

  base_hr_specialist.py  - shared reads, HiringService DI, grounded-records brief
  talent_sourcer.py
  screening.py
  interview.py
  people_ops.py
  onboarding.py
  prompts.py / tooling.py
"""

from app.agents.hr.base_hr_specialist import HRSpecialist
from app.agents.hr.interview import InterviewSpecialist
from app.agents.hr.onboarding import OnboardingSpecialist
from app.agents.hr.people_ops import PeopleOpsSpecialist
from app.agents.hr.screening import ScreeningSpecialist
from app.agents.hr.talent_sourcer import TalentSourcer

__all__ = [
    "HRSpecialist",
    "TalentSourcer",
    "ScreeningSpecialist",
    "InterviewSpecialist",
    "PeopleOpsSpecialist",
    "OnboardingSpecialist",
]
