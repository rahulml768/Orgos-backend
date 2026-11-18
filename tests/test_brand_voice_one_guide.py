"""One brand voice guide per company: read by its type, replaced when written, the founder's edits and
pick kept through every rewrite, its names spelled as the company spells them, and carried once in a
writer's prompt. Pure and mocked: no database, no model."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.company import brand_dictionary, brand_voice


class FakeMemory:
    """get_by_type / save / delete_ids only - no similarity search, as when embeddings are down."""

    def __init__(self, rows=None):
        self.rows, self.n = list(rows or []), 0

    def get_by_type(self, company_id, memory_type, limit=20):
        return [r for r in reversed(self.rows) if r["memory_type"] == memory_type][:limit]

    def save(self, company_id, memory_type, title=None, content="", source="", **_k):
        self.n += 1
        row = {"id": f"m{self.n}", "memory_type": memory_type, "created_by": source,
               "content": f"{title}: {content}" if title else content}
        self.rows.append(row)
        return row

    def delete_ids(self, ids):
        self.rows = [r for r in self.rows if r["id"] not in ids]
        return len(ids)

    def kinds(self, kind):
        return [r for r in self.rows if r["memory_type"] == kind]


def rule(dimension, guideline, say="", never=""):
    return {"dimension": dimension, "guideline": guideline, "say": say, "never": never}


SITE = [rule("tone", "Plain and direct", "We keep client work in one place."),
        rule("vocabulary", "Name the work, not the tool"),
        rule("channel_notes", "Posts lead with one idea")]


# ── one guide, read by its type ─────────────────────────────────────────────────

def test_a_new_guide_replaces_the_last_and_is_read_without_search():
    mem = FakeMemory()
    brand_voice.write(mem, "co", SITE, name="Our Co")
    brand_voice.write(mem, "co", [rule("tone", "Warm and short")], name="Our Co")
    assert len(mem.kinds("brand_voice")) == 1
    assert brand_voice.text(mem, "co") == "tone: Warm and short"
    assert brand_voice.rules(mem, "co") == [rule("tone", "Warm and short")]


def test_the_guide_travels_whole_and_is_cut_only_between_rules():
    mem = FakeMemory()
    many = [rule(f"rule {i}", "x" * 290, "y" * 290) for i in range(12)]
    brand_voice.write(mem, "co", many, name="Our Co")
    out = brand_voice.text(mem, "co")
    assert len(out) <= brand_voice.GUIDE_CHARS
    assert all(line.startswith("rule ") and line.endswith("y" * 290) for line in out.splitlines())


def test_the_prompt_says_the_say_lines_are_not_facts_and_knows_when_it_carries_the_guide():
    mem = FakeMemory()
    assert brand_voice.for_prompt(mem, "co") == ""
    brand_voice.write(mem, "co", SITE, name="Our Co")
    block = brand_voice.for_prompt(mem, "co")
    assert "not facts to state" in block and "tone: Plain and direct" in block
    assert brand_voice.in_prompt(f"CONTEXT:\n{block}") and not brand_voice.in_prompt("CONTEXT: nothing")
    assert brand_voice.is_voice_row({"memory_type": "brand_voice"})
    assert brand_voice.is_voice_row({"content": "Brand voice guide - Our Co: tone: x"})
    assert not brand_voice.is_voice_row({"memory_type": "agent_learning", "content": "Our pricing"})


# ── what the founder set stays set ──────────────────────────────────────────────

def test_a_founder_edit_survives_the_guide_being_written_again_from_the_site():
    mem = FakeMemory()
    brand_voice.write(mem, "co", SITE, name="Our Co")
    edited = [rule("tone", "Calm, short sentences", "We keep it simple."), SITE[1]]   # channel_notes removed
    assert brand_voice.record_edit(mem, "co", edited, name="Our Co")
    assert brand_voice.rules(mem, "co") == edited
    edits = brand_voice.founder(mem, "co")
    assert list(edits["rules"]) == ["tone"] and edits["removed"] == ["channel_notes"]

    rewritten = [rule("tone", "Energetic"), rule("vocabulary", "Use verbs"),
                 rule("channel_notes", "Hook first"), rule("personality", "A coach")]
    brand_voice.write(mem, "co", rewritten, name="Our Co")
    assert brand_voice.rules(mem, "co") == [edited[0], rule("vocabulary", "Use verbs"), rule("personality", "A coach")]


def test_a_guide_the_founder_saved_before_edits_were_kept_apart_is_still_theirs():
    mem = FakeMemory([{"id": "old", "memory_type": "brand_voice", "created_by": "founder",
                       "content": "Brand voice guide - Our Co: tone: Our own calm tone SAY: We help."}])
    brand_voice.write(mem, "co", [rule("tone", "Loud"), rule("personality", "A coach")], name="Our Co")
    assert brand_voice.rules(mem, "co") == [rule("tone", "Our own calm tone", "We help."),
                                            rule("personality", "A coach")]


def test_the_founders_pick_leads_the_guide_through_a_rewrite_and_goes_when_its_rule_is_deleted():
    mem = FakeMemory()
    brand_voice.write(mem, "co", SITE, name="Our Co")
    pick = {"label": "Plain and warm", "line": "We keep your client work in one calm place."}
    assert brand_voice.record_pick(mem, "co", pick, name="Our Co")
    first = brand_voice.rules(mem, "co")[0]
    assert first["dimension"] == "sounds like" and first["say"] == pick["line"]
    assert "never repeat its words" in first["guideline"]

    brand_voice.write(mem, "co", [rule("tone", "Bold"), rule("sounds like", "model's own")], name="Our Co")
    assert [r["dimension"] for r in brand_voice.rules(mem, "co")] == ["sounds like", "tone"]
    assert brand_voice.rules(mem, "co")[0]["say"] == pick["line"]

    brand_voice.record_edit(mem, "co", [rule("tone", "Bold")], name="Our Co")
    assert brand_voice.founder(mem, "co")["pick"] is None


# ── Brand review ────────────────────────────────────────────────────────────────

@pytest.fixture
def review():
    from app.services.company import brand_review_service as brand
    mem = FakeMemory()
    brand_voice.write(mem, "co", SITE, name="Our Co")
    brand_voice.save_samples(mem, "co", [{"label": "Plain", "line": "We keep client work in one place."},
                                         {"label": "Bold", "line": "Client work, finally in one place."}])
    kicked = []
    with patch.object(brand, "_memory", return_value=mem), \
            patch.object(brand, "_logo_path", return_value=None), \
            patch.object(brand, "_company_name", return_value="Our Co"), \
            patch("app.services.company.onboarding_service.OnboardingService._kickoff_brand_voice",
                  lambda cid, force=False: kicked.append((cid, force))):
        yield brand, mem, kicked


def test_the_founder_picks_one_of_the_three_lines_and_the_guide_is_rewritten_around_it(review):
    brand, mem, kicked = review
    with pytest.raises(ValueError, match="three lines"):
        brand.update("co", {"voice_pick": {"label": "Mine", "line": "Something never offered."}})
    out = brand.update("co", {"voice_pick": {"label": "x", "line": "Client work, finally in one place."}})
    assert out["voice_pick"] == {"label": "Bold", "line": "Client work, finally in one place."}
    assert out["voice"][0]["dimension"] == "sounds like" and len(out["voice_samples"]) == 2
    assert kicked == [("co", True)]
    out = brand.update("co", {"voice_pick": None})
    assert out["voice_pick"] is None and out["voice"][0]["dimension"] == "tone" and len(kicked) == 1


# ── the dictionary ──────────────────────────────────────────────────────────────

RECORD = ("Our Co (https://ourco.example) makes the Orbit Board for agencies. Visit ourco.example/orbit. "
          "The Orbit Board keeps tasks and projects in one view. Create tasks fast.")


def test_names_are_kept_as_the_company_spells_them_and_ordinary_words_stay_out():
    mem = FakeMemory()
    data = brand_dictionary.seed(mem, "co", name="Our Co",
                                 proposed=["orbit board", "Tasks", "Galaxy Suite"], record_text=RECORD)
    assert data["canonical_terms"] == ["Our Co", "Orbit Board"]
    assert data["lowercase_ok"] == []
    # A name the company also writes as a word keeps its lower-case use.
    harbor = brand_dictionary.seed(FakeMemory(), "co", name="Harbor", proposed=[],
                                   record_text="Harbor is a safe harbor for files.")
    assert harbor["lowercase_ok"] == ["Harbor"]
    # Seeding again leaves one record, and adds nothing twice.
    brand_dictionary.seed(mem, "co", name="Our Co", proposed=["Orbit Board"], record_text=RECORD)
    assert len(mem.kinds("brand_dictionary")) == 1


def test_our_copy_gets_our_names_right_outside_links_capitals_and_ordinary_words():
    dictionary = {"canonical_terms": ["Our Co", "Orbit Board", "Harbor"], "lowercase_ok": ["Harbor"],
                  "avoid_terms": [{"term": "synergy", "use_instead": "working together"}]}
    text = ("Try the orbit board from our co today. See [the Orbit board](https://ourco.example/orbit-board) "
            "or ourco.example. OUR CO SAYS HI. A safe harbor, and HARBOR, and harBor.")
    out, fixed = brand_dictionary.respell(text, dictionary)
    assert out.startswith("Try the Orbit Board from Our Co today. See [the Orbit Board](https://ourco.example/orbit-board)")
    assert "or ourco.example." in out and "OUR CO SAYS HI" in out
    assert "A safe harbor, and HARBOR, and Harbor." in out
    assert "orbit board -> Orbit Board" in fixed
    assert brand_dictionary.avoided("Real synergy, see https://x.example/synergy", dictionary) == [
        'Our brand never says "synergy" - use "working together" instead.']
    assert brand_dictionary.avoided("Visit https://x.example/synergy", dictionary) == []


def test_the_quality_gate_spells_our_names_in_our_copy_and_not_in_a_clients():
    from app.agents.marketing.quality_gate import QualityGateMixin
    mem = FakeMemory([{"id": "d", "memory_type": "brand_dictionary",
                       "content": "Brand dictionary: " + json.dumps({"canonical_terms": ["Our Co"]})}])

    class Gate(QualityGateMixin):
        def __init__(self, client):
            self.company_id, self._memory, self._client = "co", mem, client

        def _task_targets_foreign_site(self):
            return self._client

    assert Gate(False)._brand_spelling("Ask our co.") == "Ask Our Co."
    assert Gate(True)._brand_spelling("Ask our co.") == "Ask our co."


# ── how the guide is written ────────────────────────────────────────────────────

def skylar(mem, replies, prompts, offers=()):
    from app.agents.marketing.brand_voice_specialist import BrandVoiceSpecialist
    s = BrandVoiceSpecialist.__new__(BrandVoiceSpecialist)
    s.company_id, s._memory, s.node = "co", mem, {"name": "Skylar", "role": "brand_voice_specialist"}
    s._agents = SimpleNamespace(get_company=lambda cid: {"name": "Our Co", "description": "Client work in one place.",
                                                         "knowledge": RECORD})
    s._company_name = lambda: "Our Co"
    s._publish_table = lambda *a, **k: None
    replies = iter(replies)

    def model(instruction, *a, **k):
        if instruction is BrandVoiceSpecialist._OFFERS:   # the read quotes what is there, and invents one
            return {"phrases": [p for p in offers if p in (a[0] if a else "")] + ["a phrase that is nowhere"]}
        prompts.append(instruction)
        return next(replies)

    s._llm_json_ctx = model
    return s


def test_the_guide_is_how_we_sound_its_examples_hold_no_unsourced_figure_and_it_seeds_the_names():
    mem, prompts = FakeMemory(), []
    guide = {"guidelines": [
        {"dimension": "tone", "guideline": "Calm", "do_example": "Get 40% off when you order today.",
         "dont_example": "Hey!!"},
        {"dimension": "vocabulary", "guideline": "Plain words", "do_example": "The Orbit Board keeps tasks in one view."},
        {"dimension": "objection_handling", "guideline": "Answer delivery worries with our promise"}],
        "names": ["Orbit Board", "Tasks"]}
    s = skylar(mem, [guide, guide], prompts)
    result, _ = s._define_voice_guide({})
    assert result["success"] and result["guidelines_count"] == 2      # the strategy's dimension is not the guide's
    assert "do not restate any of it" in prompts[0] and "delivery, shipping or returns promises" in prompts[0]
    assert "Never write a rule that requires a particular sentence" in prompts[0]
    assert "personality, tone, vocabulary, rules, channel_notes" in prompts[0]
    assert brand_voice.rules(mem, "co")[0]["say"] == ""          # the 40% offer is not in our facts
    assert "Orbit Board keeps tasks" in brand_voice.rules(mem, "co")[1]["say"]
    assert brand_dictionary.load(mem, "co")["canonical_terms"] == ["Our Co", "Orbit Board"]

    brand_voice.save_samples(mem, "co", [{"label": "Plain", "line": "x y z a b c"}] * 2)
    brand_voice.record_pick(mem, "co", {"label": "Plain", "line": "We keep client work in one place."}, name="Our Co")
    s._define_voice_guide({})
    assert 'SOUNDS LIKE US (Plain): "We keep client work in one place."' in prompts[1]
    assert len(mem.kinds("brand_voice")) == 1 and brand_voice.rules(mem, "co")[0]["dimension"] == "sounds like"


def test_a_draft_holding_offers_is_written_again_with_them_named_before_code_cuts_anything():
    mem, prompts = FakeMemory(), []
    with_offer = {"guidelines": [
        {"dimension": "vocabulary", "guideline": "Use plain words: fast, free Sunday delivery.", "do_example": ""},
        {"dimension": "tone", "guideline": "Direct."}]}
    clean = {"guidelines": [
        {"dimension": "vocabulary", "guideline": "Use plain, physical words; avoid jargon.", "do_example": ""},
        {"dimension": "tone", "guideline": "Direct."}]}
    s = skylar(mem, [with_offer, clean], prompts, offers=["free Sunday delivery"])
    s._define_voice_guide({})
    assert 'YOUR LAST DRAFT HELD THESE, WHICH A VOICE GUIDE MUST NOT: "free Sunday delivery"' in prompts[1]
    assert brand_voice.rules(mem, "co")[0]["guideline"] == "Use plain, physical words; avoid jargon."


def test_offers_and_product_specifications_are_taken_out_of_the_guide():
    s = skylar(FakeMemory(), [], [], offers=["free Sunday delivery", "instant order updates", "ShellTex-9"])
    out = s._strip_offers([
        {"dimension": "vocabulary", "guideline": "Use plain words: fast, reliable, free Sunday delivery, "
                                                 "and instant order updates. Avoid jargon.",
         "do_example": "Order now for free Sunday delivery."},
        {"dimension": "tone", "guideline": "Direct.", "do_example": "We build shoes for runners."},
        {"dimension": "rules", "guideline": "Lead with ShellTex-9 waterproofing.", "do_example": ""}])
    assert out == [
        {"dimension": "vocabulary", "guideline": "Use plain words: fast, reliable. Avoid jargon.", "do_example": ""},
        {"dimension": "tone", "guideline": "Direct.", "do_example": "We build shoes for runners."}]


def test_sample_lines_keep_to_the_facts_and_need_two_that_differ():
    mem, prompts = FakeMemory(), []
    s = skylar(mem, [{"samples": [
        {"label": "Plain and warm", "line": "We keep your client work, chat and approvals in one calm place."},
        {"label": "Bold", "line": "Rated #1 by 5,000 agencies, the only tool you will ever need for clients."},
        {"label": "Plain again", "line": "We keep your client work, chat and approvals in one calm place."},
        {"label": "Expert", "line": "One workspace for client tasks, messages and approvals, built for agencies."}]},
        {"samples": [{"label": "Only", "line": "We keep your client work in one calm place for you."}]}], prompts)
    assert [x["label"] for x in s.voice_samples()] == ["Plain and warm", "Expert"]
    assert s.voice_samples() == []


# ── once in a prompt ────────────────────────────────────────────────────────────

def test_with_the_guide_in_the_prompt_a_draft_voice_document_adds_only_what_the_guide_does_not_say():
    from app.services.departments.marketing_foundation import render_documents
    body = ("# Brand Voice\n## Voice in one line\nVOICE_LINE\n## Sample posts\nSAMPLES\n"
            "## Words we use / words we avoid\nWORDS\n## Claims we never make\nCLAIMS\n## Rules for writers\nRULES")
    draft = [{"document_key": "brand_voice", "status": "draft", "version": 3, "content": body}]
    trimmed = render_documents(draft, for_article=True, voice_in_prompt=True)
    assert "WORDS" in trimmed and "CLAIMS" in trimmed and "RULES" in trimmed
    assert "VOICE_LINE" not in trimmed and "SAMPLES" not in trimmed
    assert "VOICE_LINE" in render_documents(draft, for_article=True)                    # no guide in that prompt
    reviewed = [dict(draft[0], status="reviewed")]
    assert "VOICE_LINE" in render_documents(reviewed, for_article=True, voice_in_prompt=True)
    bare = [dict(draft[0], content="# Brand Voice\n## Tone\nplain")]
    assert render_documents(bare, voice_in_prompt=True) == ""


def test_the_playbook_does_not_copy_the_voice_records_kept_for_code():
    from app.services.departments.marketing_foundation import build_documents
    docs = build_documents({}, {}, [
        {"id": "f", "memory_type": "brand_voice_founder", "content": 'Brand voice - set by the founder: {"rules": {}}'},
        {"id": "s", "memory_type": "brand_voice_samples", "content": 'Brand voice samples: {"samples": []}'},
        {"id": "v", "memory_type": "brand_voice", "content": "Brand voice guide - Our Co: tone: Calm"}])
    voice = next(d for d in docs if d["document_key"] == "brand_voice")
    assert "tone: Calm" in voice["content"] and "set by the founder" not in voice["content"]
    assert "voice samples" not in voice["content"]


def test_a_writers_context_carries_the_guide_once():
    from app.agents.marketing.content_writer import ContentWriter
    mem = FakeMemory()
    brand_voice.write(mem, "co", SITE, name="Our Co")
    recalled = [{"memory_type": "brand_voice", "content": "Brand voice guide - Our Co: tone: OLD COPY"},
                {"memory_type": "agent_learning", "content": "Readers liked the checklist post."}]
    mem.search = lambda *a, **k: recalled
    mem.get_department_memory = mem.get_agent_memory = lambda *a, **k: []
    w = ContentWriter.__new__(ContentWriter)
    w.company_id, w._memory, w._task = "co", mem, "Write a post"
    w.node = {"name": "Blake", "role": "content_writer", "department_id": None}
    asked = {}
    w._marketing_foundation_block = lambda **k: asked.update(k) or ""
    for name in ("_company_profile_line", "_product_understanding_block", "_sender_identity",
                 "_research_handoff_from_task", "_brand_profile_block"):
        setattr(w, name, lambda *a, **k: "")
    w._task_targets_foreign_site = lambda: False
    out = w._grounded_context("Write a post", recall_query="post brand voice")
    assert out.count("tone: Plain and direct") == 1 and "OLD COPY" not in out
    assert "Readers liked the checklist post." in out and asked["voice_in_prompt"] is True
