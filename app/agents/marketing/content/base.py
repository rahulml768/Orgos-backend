"""One slice of Blake's job - his machinery held to a named set of his tools (see ../scoped.py)."""

from __future__ import annotations

from app.agents.marketing.content_writer import ContentWriter
from app.agents.marketing.scoped import ScopedTools

_OTHERS = ("What belongs to the other kind of writing, or to Blake (short social copy and the "
           "content calendar), is theirs.")


class ScopedContentWriter(ScopedTools, ContentWriter):
    NOT_YOURS = _OTHERS
