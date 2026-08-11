"""Research handoff must reach Blake, Quinn, Jordan — not only the writer."""

from app.agents.marketing.director import wire_research_and_copy_depends


def test_writer_depends_on_research_when_both_planned():
    out = wire_research_and_copy_depends([
        {"role": "research_analyst", "task": "dossier", "depends_on": None},
        {"role": "content_writer", "task": "write post", "depends_on": None},
        {"role": "social_media_manager", "task": "adapt", "depends_on": None},
    ])
    by = {s["role"]: s for s in out}
    assert by["research_analyst"]["depends_on"] in (None, "")
    assert by["content_writer"]["depends_on"] == "research_analyst"
    assert by["social_media_manager"]["depends_on"] == "content_writer"


def test_quinn_alone_with_research_depends_on_research():
    """Research + schedule — no Blake — Quinn still waits on Morgan."""
    out = wire_research_and_copy_depends([
        {"role": "research_analyst", "task": "brief", "depends_on": None},
        {"role": "social_media_manager", "task": "post from findings", "depends_on": None},
    ])
    by = {s["role"]: s for s in out}
    assert by["social_media_manager"]["depends_on"] == "research_analyst"


def test_jordan_and_blake_both_depend_on_research():
    out = wire_research_and_copy_depends([
        {"role": "research_analyst", "task": "r", "depends_on": None},
        {"role": "content_writer", "task": "copy", "depends_on": None},
        {"role": "creative_designer", "task": "visuals", "depends_on": None},
        {"role": "social_media_manager", "task": "queue", "depends_on": None},
    ])
    by = {s["role"]: s for s in out}
    assert by["content_writer"]["depends_on"] == "research_analyst"
    assert by["creative_designer"]["depends_on"] == "research_analyst"
    assert by["social_media_manager"]["depends_on"] == "content_writer"


def test_existing_depends_are_not_overwritten():
    out = wire_research_and_copy_depends([
        {"role": "research_analyst", "task": "r", "depends_on": None},
        {"role": "content_writer", "task": "w", "depends_on": "brand_strategist"},
    ])
    assert out[1]["depends_on"] == "brand_strategist"


def test_no_research_means_no_writer_dependency():
    out = wire_research_and_copy_depends([
        {"role": "content_writer", "task": "w", "depends_on": None},
        {"role": "social_media_manager", "task": "q", "depends_on": None},
    ])
    assert out[0]["depends_on"] in (None, "")
    assert out[1]["depends_on"] == "content_writer"
