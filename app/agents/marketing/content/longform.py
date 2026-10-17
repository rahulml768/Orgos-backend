"""Long-form writing - articles, blog posts and series, case studies, and getting them live."""

from app.agents.marketing.content.base import ScopedContentWriter


class LongformWriter(ScopedContentWriter):
    ROLE = "longform_writer"
    LABEL = "Long-form Writer"
    REMIT = ("You own the prose that gets published and read in full: articles, blog posts and "
             "series, case studies, and turning a finished draft into a live post. You write "
             "from the keyword brief when there is one.")
    TOOLS = frozenset({"write_blog_post", "write_blog_series", "write_case_study",
                       "publish_blog_post", "repurpose_content"})
