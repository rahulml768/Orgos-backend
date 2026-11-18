"""What a finished article gets beyond its words: links to the site's own pages, citations of the
research it used, a check against the pages that rank for its topic, and a table where the
material is tabular. Each part is code around at most one model call, so any writer can use it."""

from app.services.content.enrich import tables
from app.services.content.enrich.linker import Linked, link_article
from app.services.content.enrich.serp_gaps import GapCheck
from app.services.content.enrich.site_pages import SitePage, linkable_pages
from app.services.content.enrich.sources import Source, rival_hosts, sources_from

__all__ = ["GapCheck", "Linked", "SitePage", "Source", "link_article", "linkable_pages", "rival_hosts",
           "sources_from", "tables"]
