"""One half of Reese's job - her machinery held to a named set of her tools (see ../scoped.py)."""

from __future__ import annotations

from app.agents.marketing.scoped import ScopedTools
from app.agents.marketing.seo_specialist import SeoSpecialist

_OTHERS = ("What belongs to the rest of the SEO team - technical SEO, keyword and content SEO, "
           "GEO - or to Reese (rankings reports, links and local presence), is theirs.")


class ScopedSeoSpecialist(ScopedTools, SeoSpecialist):
    NOT_YOURS = _OTHERS
