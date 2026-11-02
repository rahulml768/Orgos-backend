"""Run the audit over a spread of real sites and report only what breaks its own rules.

The answer to "there are ten thousand sites out there". Nobody can read ten thousand
reports, and every bug in the builder so far was found by reading one. This runs the
audit end to end - crawl, build, render both variants - across sites chosen to differ
(SaaS, government, bank, news, marketplace, docs, single-page), and prints a line only
when a report contradicts itself or the run throws. A clean sweep prints "N/N clean".

It found, on its first run: a NameError in the builder, and site-level findings naming
a host that redirects.

    python scripts/audit_sweep.py
"""

import concurrent.futures as cf
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

load_dotenv(pathlib.Path(__file__).resolve().parents[1] / ".env")

from app.services.seo.seo_audit_service import SeoAuditService
from app.services.seo.seo_report_builder import build_seo_audit_bundle
from app.services.seo.seo_report_html import render_seo_monday_html

# Chosen for STRUCTURAL variety, not for being well known - the bugs this catches are in
# how a site is put together. A sitemap index, a sitemap of relative paths, JS-only
# rendering, a multi-domain property, a huge sitemap, a one-page site, a government estate,
# a bank, a marketplace, a docs site.
SITES = ["https://basecamp.com", "https://nucleoanalytics.com", "https://agentra.live",
         "https://monday.com", "https://www.notion.so", "https://monzo.com",
         "https://stripe.com", "https://linear.app", "https://gov.uk",
         "https://www.ycombinator.com", "https://posthog.com", "https://plausible.io",
         "https://tailscale.com", "https://www.bbc.co.uk", "https://vercel.com",
         "https://about.gitlab.com", "https://www.airbnb.co.in", "https://duckduckgo.com",
         "https://news.ycombinator.com", "https://wordpress.org", "https://www.zoho.com",
         "https://asana.com", "https://www.atlassian.com", "https://webflow.com"]

def one(site):
    try:
        f = SeoAuditService().gather(site, max_pages=8)
        b = build_seo_audit_bundle(site, f, None, [])
        # rendering must not blow up either
        for v in ("seo_deep_dive", "seo_executive"):
            render_seo_monday_html({"report_variant": v,
                "preview": b["deep_dive_preview" if v=="seo_deep_dive" else "executive_preview"]})
        return site, len(f.get("pages") or []), b.get("self_check") or []
    except Exception as e:
        return site, -1, [f"CRASHED: {type(e).__name__}: {str(e)[:90]}"]

bad = 0
with cf.ThreadPoolExecutor(max_workers=6) as ex:
    for site, n, v in ex.map(one, SITES):
        bad += bool(v)
        print(f"{'OK ' if not v else '!! '}{site:34} pages={n:3}")
        for x in v: print(f"       - {x}")
print(f"\n{len(SITES)-bad}/{len(SITES)} clean")
