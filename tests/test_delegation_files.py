"""Files from a fan-out delegation all reach the founder, each carrying only its own identity."""

from app.agents.ceo_agent import _harvest_artifacts


def _manifest(title, names, rid, **extra):
    return {"report_id": rid, "title": title,
            "files": [{"name": n, "format": n.rsplit(".", 1)[-1]} for n in names], **extra}


def _fanned_out_run():
    """One department delegation, three specialists, four deliverables between them."""
    return {
        "agent": "Taylor", "actions": [], "artifacts": [],
        "delegations": [
            {"to": "marketing_analyst", "actions": [], "delegations": [],
             "artifacts": [_manifest("Google Analytics 4 report", ["ga4-report.html"], "r1")]},
            {"to": "research_analyst", "actions": [], "delegations": [],
             "artifacts": [_manifest("Ahrefs Competitor Dossier",
                                     ["ahrefs-competitor-dossier.html", "data.json"], "r2")]},
            {"to": "seo_specialist", "actions": [], "delegations": [],
             "artifacts": [_manifest("SEO Executive Report", ["seo-executive-report.html"], "r3",
                                     report_variant="seo_executive",
                                     seo_preview={"variant": "seo_executive", "overall": 78})]},
        ],
    }


def test_every_specialists_files_survive_two_levels_of_delegation():
    names = [f["name"] for f in _harvest_artifacts(_fanned_out_run())]
    assert names == ["ga4-report.html", "ahrefs-competitor-dossier.html",
                     "data.json", "seo-executive-report.html"]


def test_the_seo_preview_stays_on_the_seo_file_alone():
    """The chat bubbles an action's seo_preview onto files that lack one. With several
    reports in a run that stamped the dossier and the GA4 report as seo_executive too, and
    they were then filtered out as "already shown as a card" - four deliverables produced,
    one surfaced. The per-file value is what the chat now trusts, so it has to be exact."""
    files = _harvest_artifacts(_fanned_out_run())
    tagged = [f["name"] for f in files if f.get("seo_preview") or f.get("report_variant")]
    assert tagged == ["seo-executive-report.html"]


def test_a_single_report_run_still_tags_its_file():
    files = _harvest_artifacts({
        "artifacts": [_manifest("SEO Executive Report", ["seo-executive-report.html"], "r1",
                                report_variant="seo_executive",
                                seo_preview={"variant": "seo_executive", "overall": 78})],
        "delegations": [], "actions": [],
    })
    assert files[0]["seo_preview"]["variant"] == "seo_executive"
