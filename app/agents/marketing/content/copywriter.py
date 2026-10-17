"""Conversion copy - the words written to make someone act: ads and email sequences."""

from app.agents.marketing.content.base import ScopedContentWriter


class Copywriter(ScopedContentWriter):
    ROLE = "copywriter"
    LABEL = "Copywriter"
    REMIT = ("You own copy written to make someone act: ad copy and email sequences, and case "
             "studies that sell or nurture. Landing pages are Sage's.")
    TOOLS = frozenset({"write_ad_copy", "write_email_sequence", "write_case_study"})
