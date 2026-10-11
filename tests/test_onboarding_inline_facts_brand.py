"""Onboarding: gaps answered in place, documents read into the fact sheet, and the brand
put in front of the founder to confirm - without any of it being overwritten later."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.memory import company_knowledge_service as ks
from app.services.company import brand_review_service as brand
from app.services.company import company_document_service as docs
from app.services.company.onboarding_learned_service import _knowledge_lines


SITE_SHEET = (
    "From https://acme.com (auto-extracted):\n"
    "- Product: analytics for B2B SaaS teams\n"
    "- Pricing: NOT STATED\n"
    "- Refunds: NOT STATED"
)


# ── the sheet in sections ────────────────────────────────────────────────────

def test_founder_answer_replaces_the_gap_and_leads_the_sheet():
    out = ks.merge_section(SITE_SHEET, ks.FOUNDER_HEADER, ["Pricing: Rs 999/month"],
                           by_label=True)
    assert out.startswith(ks.FOUNDER_HEADER)
    assert "- Pricing: Rs 999/month" in out
    # The site's "not stated" would contradict the founder - it goes.
    assert "Pricing: NOT STATED" not in out
    # A gap nobody answered stays a gap.
    assert "Refunds: NOT STATED" in out


def test_a_second_answer_for_the_same_label_replaces_the_first():
    once = ks.merge_section(SITE_SHEET, ks.FOUNDER_HEADER, ["Pricing: Rs 999"], by_label=True)
    twice = ks.merge_section(once, ks.FOUNDER_HEADER, ["pricing: Rs 1299", "Refunds: 14 days"],
                             by_label=True)
    assert "Rs 999" not in twice
    assert "- pricing: Rs 1299" in twice and "- Refunds: 14 days" in twice


def test_recrawl_replaces_only_the_site_section():
    sheet = ks.merge_section(SITE_SHEET, ks.FOUNDER_HEADER, ["Pricing: Rs 999"], by_label=True)
    sheet = ks.merge_section(sheet, "From deck.pdf (uploaded document):", ["Plans: Pro, Team"])
    # The site moved domain; the new reading supersedes the old one whatever its URL.
    recrawled = ks.merge_section(sheet, "From https://acme.io (auto-extracted):",
                                 ["Product: analytics", "Pricing: NOT STATED"],
                                 replace_kind="site")
    assert "acme.com" not in recrawled and "acme.io" in recrawled
    assert "- Pricing: Rs 999" in recrawled
    assert "- Plans: Pro, Team" in recrawled
    assert "Pricing: NOT STATED" not in recrawled


def test_free_text_typed_at_signup_survives_every_write():
    raw = "We sell to clinics in Punjab.\nNo free plan."
    out = ks.merge_section(raw, "From https://acme.com (auto-extracted):", ["Product: x"],
                           replace_kind="site")
    out = ks.merge_section(out, ks.FOUNDER_HEADER, ["Pricing: Rs 5"], by_label=True)
    assert out.startswith("We sell to clinics in Punjab.\nNo free plan.")


def test_over_budget_trims_the_site_before_the_founder():
    site = [f"Fact {i}: " + "x" * 80 for i in range(80)]
    sheet = ks.merge_section("", "From https://acme.com (auto-extracted):", site)
    sheet = ks.merge_section(sheet, ks.FOUNDER_HEADER, ["Pricing: Rs 999"], by_label=True)
    assert len(sheet) <= ks.MAX_KNOWLEDGE_CHARS
    assert "- Pricing: Rs 999" in sheet


def test_has_site_section_ignores_founder_and_documents():
    sheet = ks.merge_section("", ks.FOUNDER_HEADER, ["Pricing: Rs 1"], by_label=True)
    sheet = ks.merge_section(sheet, "From deck.pdf (uploaded document):", ["Plans: Pro"])
    assert not ks.has_site_section(sheet)
    assert ks.has_site_section(SITE_SHEET)


def test_record_founder_facts_writes_exactly_what_was_typed():
    with patch.object(ks, "write_section", return_value="ok") as w:
        ks.record_founder_facts("co-1", [{"label": "Pricing:", "answer": "  Rs 999 / month "},
                                         {"label": "", "answer": "dropped"}])
    args, kwargs = w.call_args
    assert args[1] == ks.FOUNDER_HEADER
    assert args[2] == ["Pricing: Rs 999 / month"]
    assert kwargs["by_label"] is True


def test_refresh_rereads_the_sheet_at_write_time():
    """A founder answer landing mid-crawl must not be erased by the stale copy."""
    class Q:
        def __getattr__(self, _n):
            return lambda *a, **k: self

        def execute(self):
            return SimpleNamespace(data={"name": "Acme", "website": "https://acme.com",
                                         "knowledge": "STALE"})

    fake_db = SimpleNamespace(table=lambda _n: Q())
    with patch("app.db.client.supabase", fake_db), \
         patch("app.services.seo.website_crawler.WebsiteCrawler") as C, \
         patch.object(ks, "extract_facts", return_value=["Product: x"]), \
         patch.object(ks, "write_section", return_value="sheet") as w:
        C.return_value.crawl.return_value = {"combined_text": "site text", "pages": ["/"]}
        out = ks.refresh("co-1")
    assert out["ok"] is True
    assert "current" not in w.call_args.kwargs
    assert w.call_args.kwargs["replace_kind"] == "site"


# ── what the screen sees ─────────────────────────────────────────────────────

def test_learned_facts_say_where_each_came_from():
    sheet = ks.merge_section(SITE_SHEET, ks.FOUNDER_HEADER, ["Pricing: Rs 999"], by_label=True)
    sheet = ks.merge_section(sheet, "From deck.pdf (uploaded document):", ["Plans: Pro"])
    facts, source = _knowledge_lines(sheet)
    assert source == "From https://acme.com (auto-extracted)"
    by_label = {f["label"]: f for f in facts}
    assert by_label["Pricing"]["origin"] == "founder" and by_label["Pricing"]["stated"]
    assert by_label["Plans"]["origin"] == "document"
    assert by_label["Refunds"]["origin"] == "site" and not by_label["Refunds"]["stated"]


def test_learned_only_lists_unanswered_questions_with_ids():
    from app.services.company import onboarding_learned_service as ls

    company = {"name": "Acme", "website": "https://acme.com", "knowledge": SITE_SHEET}
    calls = []

    class Q:
        def __init__(self, name):
            self.name = name

        def __getattr__(self, attr):
            def chain(*a, **k):
                calls.append((self.name, attr, a))
                return self
            return chain

        def execute(self):
            if self.name == "companies":
                return SimpleNamespace(data=company)
            if self.name == "open_questions":
                return SimpleNamespace(data=[{"id": "q1", "question": "Who are your rivals?",
                                              "subject_kind": "competitors"}])
            return SimpleNamespace(data=[])

    with patch("app.db.client.supabase", SimpleNamespace(table=lambda n: Q(n))):
        out = ls.learned("co-1")
    assert ("open_questions", "is_", ("answered_at", "null")) in calls
    assert out["open_questions"] == [{"id": "q1", "question": "Who are your rivals?",
                                      "kind": "competitors"}]
    assert out["questions"] == ["Who are your rivals?"]
    assert out["gaps"] == ["Pricing", "Refunds"]
    assert out["status"] == "ready"


def test_founder_facts_alone_do_not_mark_the_site_as_read():
    from app.services.company import onboarding_learned_service as ls

    sheet = ks.merge_section("", ks.FOUNDER_HEADER, ["Pricing: Rs 1"], by_label=True)
    with patch.object(ls, "_brand_profile", return_value={}), \
         patch.object(ls, "_competitors", return_value=[]), \
         patch.object(ls, "_open_questions", return_value=[]):
        class Q:
            def __getattr__(self, _n):
                return lambda *a, **k: self

            def execute(self):
                return SimpleNamespace(data={"name": "A", "website": "https://a.com",
                                             "knowledge": sheet})
        with patch("app.db.client.supabase", SimpleNamespace(table=lambda n: Q())):
            assert ls.learned("co-1")["status"] == "working"


def test_unreadable_site_answer_goes_into_the_sheet():
    from app.services.question_answers import route_answer

    with patch("app.services.memory.company_knowledge_service.record_founder_text",
               return_value="sheet") as rec:
        out = route_answer("co-1", {"subject_kind": "company_site", "id": "q"},
                           "We are a CRM for dentists, Rs 2000/month")
    assert out["routed"] is True
    rec.assert_called_once_with("co-1", "We are a CRM for dentists, Rs 2000/month")


def test_research_gap_check_asks_for_the_site_section():
    from app.services.company.onboarding_service import OnboardingService

    sheet = ks.merge_section("", ks.FOUNDER_HEADER, ["Pricing: Rs 1"], by_label=True)

    class Q:
        def __init__(self, name):
            self.name = name

        def __getattr__(self, _n):
            return lambda *a, **k: self

        def execute(self):
            return SimpleNamespace(data={"knowledge": sheet} if self.name == "companies" else [])

    with patch("app.db.client.supabase", SimpleNamespace(table=lambda n: Q(n))):
        gaps = OnboardingService._research_gaps("co-1", website="https://a.com", competitors=[])
    assert gaps["knowledge"] is True


# ── documents ────────────────────────────────────────────────────────────────

def test_document_facts_land_under_their_own_header_without_gaps():
    with patch.object(docs, "extract_text", return_value="Pro plan Rs 999. Team Rs 2999."), \
         patch.object(docs, "_company_name", return_value="Acme"), \
         patch.object(ks, "extract_facts",
                      return_value=["Plans: Pro Rs 999, Team Rs 2999", "Refunds: NOT STATED"]), \
         patch.object(ks, "write_section", return_value="sheet") as w, \
         patch.object(docs, "_remember_text") as mem, \
         patch.object(docs, "_close_site_question") as close:
        out = docs.ingest("co-1", "../../Pricing Sheet.pdf", b"%PDF-fake")
    assert out["filename"] == "Pricing Sheet.pdf"
    assert out["facts"] == ["Plans: Pro Rs 999, Team Rs 2999"]
    assert w.call_args.args[1] == "From Pricing Sheet.pdf (uploaded document):"
    mem.assert_called_once()
    close.assert_called_once_with("co-1", "Pricing Sheet.pdf")


@pytest.mark.parametrize("name,data,msg", [
    ("logo.png", b"x", "Upload a PDF"),
    ("deck.pdf", b"", "empty"),
    ("deck.pdf", b"x" * (docs.MAX_BYTES + 1), "10 MB"),
])
def test_document_rejections_say_why(name, data, msg):
    with pytest.raises(ValueError, match=msg):
        docs.ingest("co-1", name, data)


def test_scanned_document_is_refused_rather_than_guessed():
    with patch.object(docs, "extract_text", return_value=""):
        with pytest.raises(ValueError, match="no.*text|any text"):
            docs.ingest("co-1", "scan.pdf", b"%PDF")


def test_pptx_and_csv_text_is_extracted():
    from pptx import Presentation
    from pptx.util import Inches

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Pricing"
    box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(4), Inches(1))
    box.text_frame.text = "Pro: Rs 999 per month"
    buf = io.BytesIO()
    deck.save(buf)
    text = docs.extract_text("deck.pptx", buf.getvalue())
    assert "Slide 1" in text and "Pro: Rs 999 per month" in text

    assert docs.extract_text("plans.csv", b"\xef\xbb\xbfplan,price\nPro,999") == \
        "plan,price\nPro,999"


def test_safe_filename_cannot_forge_a_header():
    assert docs.safe_filename("evil:\nFrom x (auto-extracted):") .count("\n") == 0
    assert not docs.safe_filename("deck.pdf:").endswith(":")


# ── brand review ─────────────────────────────────────────────────────────────

class FakeMemory:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.n = 0

    def get_by_type(self, company_id, memory_type, limit=20):
        return [r for r in reversed(self.rows) if r["memory_type"] == memory_type][:limit]

    def save(self, company_id, memory_type, title=None, content="", source="", **_k):
        self.n += 1
        row = {"id": f"m{self.n}", "memory_type": memory_type,
               "content": f"{title}: {content}" if title else content}
        self.rows.append(row)
        return row

    def delete_ids(self, ids):
        self.rows = [r for r in self.rows if r["id"] not in ids]
        return len(ids)


PROFILE = {"company_category": "Digital agency", "company_positioning": "Growth partner",
           "messaging_hierarchy": {"primary_message": "More leads"},
           "target_audience": ["SMBs"],
           "category_is_not": [{"category": "SEO tool"}]}


def _mem_with_brand():
    return FakeMemory([
        {"id": "p0", "memory_type": "brand_profile",
         "content": "Brand profile: Brand profile: " + json.dumps(PROFILE)},
        {"id": "v0", "memory_type": "brand_visual",
         "content": "Brand visual identity (read from x)\nACCENTS: #111\n"
                    + json.dumps({"colors": [{"name": "", "hex": "#111111", "use": "accent"}],
                                  "typography": [{"name": "Inter", "use": "body"}]})},
        {"id": "b0", "memory_type": "brand_voice",
         "content": "Brand voice guide - Acme: tone: Plain and direct SAY: We fix it. "
                    "NEVER: Synergise your stack\nwords: Short words"},
    ])


def test_brand_get_reads_what_the_agents_read():
    mem = _mem_with_brand()
    with patch.object(brand, "_memory", return_value=mem), \
         patch.object(brand, "_logo_path", return_value=None):
        out = brand.get("co-1")
    assert out["status"] == "ready" and out["confirmed"] is False
    assert out["strategy"]["category"] == "Digital agency"
    assert out["strategy"]["primary_message"] == "More leads"
    assert out["strategy"]["category_is_not"] == ["SEO tool"]
    assert out["visuals"]["colors"][0]["hex"] == "#111111"
    assert out["visuals"]["typography"] == ["Inter"]
    assert out["voice"][0] == {"dimension": "tone", "guideline": "Plain and direct",
                               "say": "We fix it.", "never": "Synergise your stack"}
    assert out["voice"][1]["guideline"] == "Short words"


def test_brand_edit_and_confirm_write_into_the_same_records():
    mem = _mem_with_brand()
    with patch.object(brand, "_memory", return_value=mem), \
         patch.object(brand, "_logo_path", return_value=None), \
         patch.object(brand, "_company_name", return_value="Acme"):
        out = brand.update("co-1", {
            "strategy": {"category": "Performance marketing agency",
                         "primary_message": "Leads you can count"},
            "colors": [{"hex": "4f46e5", "use": "primary"}, {"hex": "#fff"}],
            "voice": [{"dimension": "tone", "guideline": "Warm", "say": "Hi", "never": "Dear Sir"}],
            "confirm": True,
        })
    assert out["confirmed"] is True
    assert out["strategy"]["category"] == "Performance marketing agency"
    assert out["strategy"]["positioning"] == "Growth partner"  # untouched field kept
    assert [c["hex"] for c in out["visuals"]["colors"]] == ["#4F46E5", "#FFFFFF"]
    assert out["voice"] == [{"dimension": "tone", "guideline": "Warm", "say": "Hi",
                             "never": "Dear Sir"}]
    # One current row per artefact - the old ones are gone, not shadowed.
    kinds = [r["memory_type"] for r in mem.rows]
    assert kinds.count("brand_profile") == 1 and kinds.count("brand_visual") == 1
    assert kinds.count("brand_voice") == 1
    assert "category" in out["founder_set"] and "visuals.colors" in out["founder_set"]


def test_brand_edit_before_the_strategy_exists_is_refused():
    with patch.object(brand, "_memory", return_value=FakeMemory()):
        with pytest.raises(brand.BrandNotReady):
            brand.update("co-1", {"strategy": {"category": "X"}})
        with pytest.raises(brand.BrandNotReady):
            brand.update("co-1", {"confirm": True})


def test_bad_colour_is_refused():
    with pytest.raises(ValueError, match="hex"):
        brand.clean_colors([{"hex": "violet"}])


def test_strategy_rerun_keeps_what_the_founder_set():
    existing = {**PROFILE, "founder_set": {"category": "Performance agency",
                                           "primary_message": "Count the leads"},
                "founder_review": {"confirmed_at": "2026-10-11T00:00:00+00:00"}}
    regenerated = {"company_category": "Digital agency", "company_positioning": "New one",
                   "messaging_hierarchy": {"primary_message": "More leads", "pillars": ["a"]}}
    out = brand.carry_founder_edits(regenerated, existing)
    assert out["company_category"] == "Performance agency"
    assert out["messaging_hierarchy"] == {"primary_message": "Count the leads", "pillars": ["a"]}
    assert out["company_positioning"] == "New one"
    assert out["founder_review"]["confirmed_at"]
    assert brand.carry_founder_edits(regenerated, PROFILE) is regenerated


def test_site_reread_keeps_founder_colours():
    from app.agents.marketing.creative_designer import CreativeDesigner

    founder = {"colors": [{"name": "", "hex": "#4F46E5", "use": "primary"}],
               "founder_set": ["colors"]}
    mem = FakeMemory([{"id": "v0", "memory_type": "brand_visual",
                       "content": "Brand visual identity\n" + json.dumps(founder)}])
    designer = CreativeDesigner.__new__(CreativeDesigner)
    designer.company_id = "co-1"
    designer._memory = mem
    designer._store_captured_palette("https://acme.com", ["#00C1D4"], ground="#FFFFFF",
                                     ink="#111111", font="Inter")
    stored = designer._load_brand_identity()
    assert stored["colors"] == founder["colors"]
    assert stored["founder_set"] == ["colors"]
    assert "#00C1D4" not in mem.rows[-1]["content"].split("\n{")[0]
    assert stored["typography"][0]["name"] == "Inter"


def test_founder_notes_that_look_like_a_header_are_left_alone():
    raw = "From Monday to Friday we deliver:\nSaturday is closed"
    out = ks.merge_section(raw, ks.FOUNDER_HEADER, ["Pricing: Rs 1"], by_label=True)
    assert out.startswith(raw)


def test_empty_palette_is_refused():
    with pytest.raises(ValueError, match="at least one"):
        brand.clean_colors([])
