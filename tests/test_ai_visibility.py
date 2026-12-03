"""AI visibility tracking: the same questions every week, one scan per company per week, a trend."""
from datetime import date, datetime, timezone

import pytest

from app.services.ai_visibility import planner_context, questions, report, scoring, settings
from app.services.ai_visibility.service import VisibilityError, VisibilityService
from app.services.ai_visibility.tracker import VisibilityTracker, week_start

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)      # a Thursday
WEEK = date(2026, 11, 30)
QS = ["best ai marketing team tool", "how do I automate weekly reporting", "alternatives to rival one"]


def _answer(q, engine, mentioned=False, cited=()):
    return {"question": q, "engine": engine, "web": True, "mentioned": mentioned, "position": 1 if mentioned else None,
            "named": ["Our Co"] if mentioned else ["Rival One"], "cited_hosts": list(cited), "excerpt": "..."}


def _result(answers):
    return {"engines": {"Gemini": {"answered": 3}, "Grok": {"answered": 3}}, "share_of_voice": {"Our Co": 40, "Rival One": 60},
            "gaps": [{"question": QS[2], "engines": 2, "competitors_named": ["Rival One"]}], "top_cited_sites": [("rival.example", 4)],
            "answers": answers, "engines_not_connected": ["ChatGPT"]}


# ── scoring ──────────────────────────────────────────────────────────────────

def test_named_or_cited_both_count_as_visible():
    s = scoring.summarize(_result([_answer(QS[0], "Gemini", mentioned=True),
                                   _answer(QS[1], "Gemini", cited=["ourco.example"]),
                                   _answer(QS[2], "Gemini"), _answer(QS[0], "Grok")]), "https://www.ourco.example")
    assert s["score"] == 50.0
    assert s["engines"]["Gemini"]["visible_rate"] == 67 and s["engines"]["Grok"]["visible_rate"] == 0
    assert s["answers"][1]["our_site_cited"] is True


def test_errors_are_not_answers():
    s = scoring.summarize(_result([{"question": QS[0], "engine": "Grok", "error": "rate limited"}]), "ourco.example")
    assert s["score"] is None


def test_week_over_week_names_what_was_won_and_lost():
    prev = {"questions": QS, "score": 25.0, "engines": {"Gemini": {"visible_rate": 33}},
            "answers": [{"question": QS[0], "engine": "Gemini", "mentioned": True},
                        {"question": QS[1], "engine": "Gemini", "mentioned": False}], "share_of_voice": {"Our Co": 30}}
    cur = {"questions": list(reversed(QS)), "score": 50.0, "engines": {"Gemini": {"visible_rate": 67}},
           "answers": [{"question": QS[0], "engine": "Gemini", "mentioned": False},
                       {"question": QS[1], "engine": "Gemini", "our_site_cited": True}], "share_of_voice": {"Our Co": 40}}
    c = scoring.compare(cur, prev)
    assert c["comparable"] and c["score_change"] == 25.0 and c["engines"] == {"Gemini": 34}
    assert c["won"] == [{"question": QS[1], "engine": "Gemini"}] and c["lost"] == [{"question": QS[0], "engine": "Gemini"}]
    assert c["share_change"] == {"Our Co": 10}


def test_a_first_scan_or_new_questions_is_a_baseline_not_a_trend():
    assert scoring.compare({"questions": QS}, None)["comparable"] is False
    assert scoring.compare({"questions": QS}, {"questions": QS[:2]})["reason"] == "the questions changed"


# ── the tracker ──────────────────────────────────────────────────────────────

class Repo:
    def __init__(self, trackings, scans=None):
        self.trackings = {t["company_id"]: t for t in trackings}
        self.scans = scans or {}
        self.done, self.failed, self.claims, self.retakes = {}, {}, [], []

    def enabled_trackings(self): return [t for t in self.trackings.values() if t.get("enabled", True)]
    def tracking(self, cid): return self.trackings.get(cid)
    def scans_for_week(self, ids, week): return {i: self.scans[i] for i in ids if i in self.scans}

    def claim(self, cid, week, worker, qs):
        if cid in self.scans:
            return None                                   # another worker inserted it first
        self.scans[cid] = {"id": f"s-{cid}", "company_id": cid, "status": "running", "attempts": 1, "week_start": str(week)}
        self.claims.append(cid)
        return self.scans[cid]

    def retake(self, scan, worker, **kw):
        self.retakes.append((scan["id"], kw))
        return {**scan, "status": "running", "attempts": scan["attempts"] + 1} if scan["status"] != "done" else None

    def finish(self, sid, fields):
        self.done[sid] = fields
        self.scans[sid[2:]]['status'] = 'done'                 # as the real row would be
    def fail(self, sid, err): self.failed[sid] = err

    def history(self, cid, limit, with_answers=False):
        prev = {"id": "old", "questions": QS, "score": 20.0, "answers": [], "engines": {}, "share_of_voice": {}}
        mine = [{"id": f"s-{cid}", **self.done[f"s-{cid}"]}] if f"s-{cid}" in self.done else []
        return (mine + [prev])[:limit]


def _tracker(repo, told, scanner=None, engines=("Gemini",)):
    return VisibilityTracker(repo=repo, scanner=scanner or (lambda *a: _result([_answer(QS[0], "Gemini", mentioned=True)])),
                             clock=lambda: NOW, deliver=lambda company, cur, prev: told.append((company["id"], cur, prev)),
                             load_company=lambda cid: {"id": cid, "name": "Our Co", "website": "ourco.example"},
                             engines=lambda: list(engines), advise=lambda company, summary, raw=None: {"actions": []}, name="w1")


def test_the_week_starts_on_monday():
    assert week_start(NOW) == WEEK


def test_each_due_company_is_scanned_once_this_week_and_reported():
    repo, told = Repo([{"company_id": "c1", "questions": QS, "competitors": []},
                       {"company_id": "c2", "questions": QS, "competitors": []}]), []
    out = _tracker(repo, told).run_due()
    assert out == {"claimed": 2, "done": 2, "failed": 0} and repo.claims == ["c1", "c2"]
    assert told[0][1]["score"] == 100.0 and told[0][2]["id"] == "old"       # compared with last week
    assert _tracker(repo, told).run_due() == {"claimed": 0}                  # the week is taken


def test_a_tick_scans_at_most_per_tick_companies(monkeypatch):
    monkeypatch.setattr(settings, "PER_TICK", 1)
    repo = Repo([{"company_id": f"c{i}", "questions": QS} for i in range(3)])
    assert _tracker(repo, []).run_due()["claimed"] == 1


def test_a_stuck_or_failed_scan_is_taken_over_with_its_limits():
    repo = Repo([{"company_id": "c1", "questions": QS}], scans={"c1": {"id": "s-c1", "status": "failed", "attempts": 1}})
    _tracker(repo, []).run_due()
    sid, kw = repo.retakes[0]
    assert sid == "s-c1" and kw["max_attempts"] == settings.MAX_ATTEMPTS and kw["retry_before"] < NOW


def test_a_scan_with_no_answers_is_recorded_as_failed():
    repo = Repo([{"company_id": "c1", "questions": QS}])
    out = _tracker(repo, [], scanner=lambda *a: _result([{"question": QS[0], "engine": "Gemini", "error": "x"}])).run_due()
    assert out["failed"] == 1 and "no engine answered" in repo.failed["s-c1"]


def test_nothing_is_spent_without_an_engine():
    assert _tracker(Repo([{"company_id": "c1", "questions": QS}]), [], engines=()).run_due() == {"skipped": "no AI engine connected"}


# ── the report and the planner ───────────────────────────────────────────────

def test_the_report_says_the_trend_and_what_moved():
    cur = {**scoring.summarize(_result([_answer(QS[0], "Gemini", mentioned=True), _answer(QS[1], "Gemini")]), "ourco.example"),
           "questions": QS, "week_start": "2026-11-30", "engines_not_connected": ["ChatGPT"]}
    prev = {"questions": QS, "score": 20.0, "answers": [{"question": QS[0], "engine": "Gemini", "mentioned": False}]}
    body = report.compose({"name": "Our Co"}, cur, prev)
    assert "**50%**" in body and "20% last week (+30)" in body
    assert "Won this week:\n- Gemini: " + QS[0] in body and "Not asked (no key connected): ChatGPT" in body
    assert "this is the baseline" in report.compose({}, cur, None)


def test_the_planner_hears_the_gaps_and_nothing_before_a_scan():
    class R:
        def __init__(self, rows): self.rows = rows
        def history(self, cid, limit): return self.rows[:limit]
    assert planner_context.for_planner("c1", repo=R([])) == ""
    text = planner_context.for_planner("c1", repo=R([
        {"week_start": "2026-11-30", "score": 30, "questions": QS, "gaps": [{"question": QS[2], "competitors_named": ["Rival One"]}]},
        {"score": 20, "questions": QS}]))
    assert "30% of answers" in text and "(last week 20%)" in text and QS[2] in text and "Rival One" in text


# ── questions and the service ────────────────────────────────────────────────

def test_questions_never_name_the_company_and_do_not_repeat():
    ask = lambda s, u: {"questions": ["Is Our Co good?", "best tool for x", "Best tool for  X", "how to y"]}
    assert questions.buyer_questions({"name": "Our Co", "description": "ai teams"}, [], 10, ask=ask) == ["best tool for x", "how to y"]


def _service(repo, engines=(["Gemini"], ["ChatGPT"]), written=QS):
    started = []
    svc = VisibilityService(repo=repo, engines=lambda: engines, load_company=lambda cid: {"name": "Our Co"},
                            write_questions=lambda company, comps, n: list(written), start_scan=started.append)
    return svc, started


class SvcRepo(Repo):
    def __init__(self, tracking=None):
        super().__init__([tracking] if tracking else [])
        self.saved, self.updated = [], []
    def save_tracking(self, cid, enabled=True, **kw): self.saved.append(kw); self.trackings[cid] = {"company_id": cid, "enabled": enabled, **kw}
    def update_tracking(self, cid, fields): self.updated.append(fields); self.trackings[cid].update(fields)
    def history(self, cid, limit, with_answers=False): return []
    def latest_any(self, cid): return None


def test_starting_writes_the_questions_once_and_runs_the_baseline(monkeypatch):
    monkeypatch.setattr(questions, "competitors_on_file", lambda cid, n: ["Rival One"])
    repo = SvcRepo()
    svc, started = _service(repo)
    out = svc.start("c1")
    assert repo.saved[0]["questions"] == QS and repo.saved[0]["competitors"] == ["Rival One"] and started == ["c1"]
    assert out["tracking"]["enabled"] and out["engines"]["not_connected"] == ["ChatGPT"]
    svc.start("c1")
    assert len(repo.saved) == 1 and repo.updated[-1] == {"enabled": True}      # restarting keeps the same questions


def test_starting_needs_an_engine_and_something_to_ask(monkeypatch):
    monkeypatch.setattr(questions, "competitors_on_file", lambda cid, n: [])
    with pytest.raises(VisibilityError, match="No AI engine"):
        _service(SvcRepo(), engines=([], ["ChatGPT"]))[0].start("c1")
    with pytest.raises(VisibilityError, match="what the company sells"):
        _service(SvcRepo(), written=[])[0].start("c1")


def test_edited_questions_may_not_name_the_company_or_fall_below_three():
    repo = SvcRepo({"company_id": "c1", "questions": QS, "competitors": []})
    svc, _ = _service(repo)
    with pytest.raises(VisibilityError):
        svc.update("c1", questions=["Is Our Co any good?", "q2", "q3"])
    svc.update("c1", questions=QS + ["  new   question "], enabled=False)
    assert repo.trackings["c1"]["questions"][-1] == "new question" and repo.trackings["c1"]["enabled"] is False


def test_the_report_names_engines_that_failed_and_skips_unnamed_brands():
    cur = {"score": 0.0, "questions": QS, "week_start": "2026-11-30", "engines": {"Gemini": {"answered": 3, "visible_rate": 0},
           "Grok": {"answered": 0, "failed": 3, "visible_rate": None}}, "share_of_voice": {"Rival One": 100, "Our Co": 0, "Rival Two": 0}}
    body = report.compose({"name": "Our Co"}, cur, None)
    assert "Could not ask (every request failed): Grok" in body
    assert "Share of voice: Rival One 100% · Our Co 0%" in body and "Rival Two" not in body


# ── advice: rivals, site access, what to write ───────────────────────────────

from app.services.ai_visibility import advice


def test_advice_ranks_rivals_reads_site_access_and_writes_actions():
    result = _result([_answer(QS[0], "Gemini"), _answer(QS[1], "Gemini", mentioned=True),
                      {**_answer(QS[2], "Gemini"), "named": ["Rival One", "Rival Two"], "cited_hosts": ["review.example", "ourco.example"]}])
    result["share_of_voice"] = {"Rival One": 60, "Our Co": 20, "Rival Two": 20}     # the tracked brands
    summary = scoring.summarize(result, "ourco.example")
    crawl = lambda site: {"crawlers": [{"agent": "PerplexityBot", "blocked": True}, {"agent": "GPTBot", "blocked": True}],
                          "llms_txt": False, "homepage_words_without_js": 40}
    seen = {}
    def ask(system, user):
        seen["user"] = user
        return {"actions": [{"question": QS[0], "do": "Publish a page answering it.", "kind": "page"}, {"do": ""}]}
    out = advice.advise({"name": "Our Co", "website": "ourco.example"}, summary, ask=ask, crawlers=crawl, topic="AI teams")
    assert [r["name"] for r in out["competitors"]][:2] == ["Rival One", "Rival Two"] and out["competitors"][0]["rate"] == 67
    assert out["site_access"] == {"blocked": ["PerplexityBot"], "llms_txt": False, "thin_without_js": True, "words_without_js": 40}
    assert out["cited_sites"] == ["rival.example"] and out["actions"] == [{"question": QS[0], "do": "Publish a page answering it.", "kind": "page"}]
    assert QS[1] not in seen["user"]                       # a question we were named on needs no page


def test_fixes_put_site_access_first():
    steps = report.fixes({"site_access": {"blocked": ["PerplexityBot"], "thin_without_js": True, "words_without_js": 40, "llms_txt": False},
                          "actions": [{"do": "Publish a comparison page."}], "cited_sites": ["review.example"]})
    assert steps[0].startswith("Unblock PerplexityBot") and "40 words" in steps[1] and "llms.txt" in steps[2]
    assert steps[3] == "Publish a comparison page." and "review.example" in steps[4]


def test_the_report_puts_you_next_to_your_top_two_rivals():
    cur = {"score": 10.0, "questions": QS, "week_start": "2026-11-30", "engines": {}, "brand_rates": {"Our Co": 10},
           "insights": {"competitors": [{"name": "Rival One", "rate": 40}, {"name": "Rival Two", "rate": 20}, {"name": "Rival Three", "rate": 5}],
                        "actions": [{"do": "Publish a comparison page."}]}}
    body = report.compose({"name": "Our Co"}, cur, None)
    assert "Who the engines name: Rival One 40% · Rival Two 20% · You 10%" in body and "Rival Three" not in body
    assert "**What to do to be named:**\n1. Publish a comparison page." in body


def test_the_brands_the_engines_really_name_are_read_out_of_the_answers():
    raw = [{"question": QS[0], "engine": "Gemini", "_text": "Try Tool A or Tool B."},
           {"question": QS[1], "engine": "Gemini", "_text": "Tool A is popular, and so is Our Co."},
           {"question": QS[2], "engine": "Grok", "error": "403"}]
    ask = lambda s, u: {"answers": [{"n": 1, "brands": ["Tool A", "Tool B", "tool a"]},
                                    {"n": 2, "brands": ["Tool A", "Our Co"]}, {"n": 9, "brands": ["Tool C"]}]}
    assert advice._named_brands(raw, "Our Co", ask) == [{"name": "Tool A", "rate": 100}, {"name": "Tool B", "rate": 50}]


def test_the_report_leads_with_the_real_winners_and_says_when_listed_rivals_are_absent():
    cur = {"score": 0.0, "questions": QS, "week_start": "2026-11-30", "engines": {}, "brand_rates": {"Our Co": 0},
           "insights": {"named_brands": [{"name": "Tool A", "rate": 60}, {"name": "Tool B", "rate": 30}],
                        "competitors": [{"name": "Rival One", "rate": 0}, {"name": "Rival Two", "rate": 0}]}}
    body = report.compose({"name": "Our Co"}, cur, None)
    assert "Who the engines name: Tool A 60% · Tool B 30% · You 0%" in body
    assert "None of your listed competitors (Rival One, Rival Two) was named" in body


def test_starting_claims_the_scan_before_answering_so_the_page_sees_it_running():
    repo = Repo([{"company_id": "c1", "questions": QS}])
    tracker = _tracker(repo, [])
    tracking, scan = tracker.claim_now("c1")
    assert scan["status"] == "running" and repo.claims == ["c1"]        # claimed, not yet scanned
    assert tracker.scan(tracking, scan) == "done"
    assert tracker.claim_now("c1")[1] is None and repo.claims == ["c1"]  # a finished week is never claimed again
