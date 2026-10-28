"""Gia's AI visibility tools: asking the engines, and whether their crawlers can get in."""

import json

from app.agents.marketing.seo.geo import GeoSpecialist
from app.services.seo import ai_visibility_service as av


def test_robots_blocks_follow_how_crawlers_read_them():
    robots = ("User-agent: GPTBot\nDisallow: /\n\n"
              "User-agent: ClaudeBot\nUser-agent: CCBot\nDisallow: /private\nAllow: /\n\n"
              "User-agent: *\nDisallow: /admin\n")
    assert av.root_blocked(robots, "GPTBot")
    assert not av.root_blocked(robots, "ClaudeBot") and not av.root_blocked(robots, "CCBot")
    assert not av.root_blocked(robots, "PerplexityBot")
    assert av.root_blocked("User-agent: *\nDisallow: /", "PerplexityBot")
    assert not av.root_blocked("User-agent: *\nDisallow:", "GPTBot")
    # Its own group wins over `*`, even when `*` blocks everything.
    assert not av.root_blocked("User-agent: *\nDisallow: /\nUser-agent: OAI-SearchBot\nAllow: /", "OAI-SearchBot")


def test_an_answer_is_read_for_who_it_names_in_what_order_and_what_it_cites():
    brands = {"Zavorik": ["Zavorik", "zavorik.com"], "Lindy": ["Lindy"], "Motion": ["Motion"]}
    got = av.read_answer({"text": "1. Lindy 2. Zavorik. Promotion tools aside.",
                          "cited": ["https://www.zavorik.com/x"], "web": True}, brands, "Zavorik")
    assert got["mentioned"] and got["position"] == 2
    assert got["named"] == ["Lindy", "Zavorik"]          # "Promotion" is not "Motion"
    assert got["cited_hosts"] == ["zavorik.com"]


class _Memory:
    def __init__(self, previous=None):
        self.rows = [{"content": "AI visibility scan: " + json.dumps(previous)}] if previous else []
        self.saved = []

    def get_by_type(self, company_id, memory_type, limit=20):
        return self.rows

    def save(self, **kw):
        self.saved.append(kw)


def _gia(monkeypatch, memory, questions):
    gia = object.__new__(GeoSpecialist)
    gia.company_id, gia.node, gia._task = "c1", {"id": "gia"}, ""
    gia._memory = memory
    tables = []
    monkeypatch.setattr(GeoSpecialist, "_company_record", lambda self: {"name": "Zavorik"})
    monkeypatch.setattr(GeoSpecialist, "_known_domain", lambda self: "https://zavorik.com")
    monkeypatch.setattr(GeoSpecialist, "_own_topic", lambda self: "AI employees for small businesses")
    monkeypatch.setattr(GeoSpecialist, "_ai_competitors", lambda self, args: ["Lindy"])
    monkeypatch.setattr(GeoSpecialist, "llm_json", lambda self, *a, **k: {"questions": questions})
    monkeypatch.setattr(GeoSpecialist, "_publish_table", lambda self, t, h, r: tables.append((t, r)))
    monkeypatch.setattr(GeoSpecialist, "_auto_save", lambda self, s: None)
    return gia, tables


def test_a_scan_never_asks_about_us_by_name_and_reports_unasked_engines_as_unasked(monkeypatch):
    asked = {}

    def fake_scan(questions, name, domain, competitors):
        asked["questions"] = questions
        return {"ran_at": "now", "questions": len(questions), "engines_connected": ["DeepSeek"],
                "engines_not_connected": ["ChatGPT"],
                "engines": {"DeepSeek": {"answered": 2, "failed": 0, "web_search": False,
                                         "mention_rate": 50, "avg_position": 2.0, "our_site_cited": 0}},
                "share_of_voice": {"Lindy": 60, "Zavorik": 40}, "gaps": [], "top_cited_sites": [],
                "answers": []}

    monkeypatch.setattr(av, "connected_engines", lambda: (["DeepSeek"], ["ChatGPT"]))
    monkeypatch.setattr(av, "scan", fake_scan)
    memory = _Memory(previous={"mention_rate": {"DeepSeek": 20}})
    gia, tables = _gia(monkeypatch, memory,
                       ["best AI employees for a bakery", "Is Zavorik any good?", "Lindy alternatives"])

    result, _ = gia._ai_visibility_scan({})

    assert asked["questions"] == ["best AI employees for a bakery", "Lindy alternatives"]
    rows = dict((r[0], r) for r in tables[0][1])
    assert rows["DeepSeek (no web search)"][1] == "50%"
    assert rows["DeepSeek (no web search)"][4] == "+30 pts"
    assert rows["ChatGPT"][1] == "not connected"
    assert memory.saved and memory.saved[0]["memory_type"] == "ai_visibility_scan"
    assert result["success"]


def test_with_no_engine_connected_it_says_so_instead_of_scoring_zero(monkeypatch):
    monkeypatch.setattr(av, "connected_engines", lambda: ([], ["ChatGPT", "Claude"]))
    gia, tables = _gia(monkeypatch, _Memory(), ["q"])
    result, _ = gia._ai_visibility_scan({})
    assert "No AI engine is connected" in result["error"] and not tables
