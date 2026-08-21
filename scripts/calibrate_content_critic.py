"""Where PUBLISH_FLOOR should sit - measured, not guessed.

A threshold picked out of the air is the whole problem restated: "8/10" sounds rigorous and
means nothing until you know what a real draft from this product actually scores. The
burstiness thresholds in content_quality were set this way ("measured off real drafts, not
guessed") and that is the bar to match.

Three populations:

  REAL      every post-shaped row in marketing_calendar_items, newest first, paginated -
            what this product has actually produced.
  VACUOUS   copy engineered to pass every EXISTING check: nothing factually false, natural
            contractions, varied sentences, long enough to clear the length floor. If the
            critic cannot separate these from the strong ones it is not measuring anything.
  STRONG    the same register written with a specific, a view and an example.

EVERY SAMPLE CARRIES ITS OWN SOURCES, and that is not a detail - it was a bug.
--------------------------------------------------------------------------------------
The first version of this script scored all three populations against one company-profile
blob. So STRONG copy citing "851 rows over 16 days" was marked down for "no number, name or
date that traces back to our own sources" - the numbers were real, our fixture just never
mentioned them. That pushed the worst STRONG score down to the best VACUOUS score, the
populations overlapped, and the obvious-looking conclusion was "lower the floor".

It would have been the wrong conclusion. The critic was fine; the fixture was starving it.
A calibration harness that cannot tell its own defects from the subject's defects will
happily talk you into moving the threshold to accommodate a bug. Hence a per-sample
`sources` field: strong copy is judged against material that actually supports it, which is
also what happens in production, where `_sources()` pulls the company's real profile and
memory.

READING THE OUTPUT
------------------
Per-dimension credit is printed for every sample. If the populations overlap, that is what
tells you WHICH signal is weak - and the fix is then the signal, never the number. Moving
the floor to sit between two populations the critic cannot actually distinguish just hides
that it cannot distinguish them.

This script never edits PUBLISH_FLOOR. It prints the band and whether the current value is
inside it; a human looks at the distribution and decides.

    python scripts/calibrate_content_critic.py                 # structural only, no LLM
    python scripts/calibrate_content_critic.py --judge         # full, costs LLM calls
    python scripts/calibrate_content_critic.py --judge --limit 12
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: What we can vouch for about the company in general. Every VACUOUS sample is scored
#: against this alone, which is correct: they make no factual claims to support.
BASE = (
    "Zavorik AI builds an AI-native operating system for hybrid human-AI teams. "
    "It runs a company's departments as agents: marketing, hiring, sales. "
    "Founded 2026. Currently free during early access; pricing not yet decided. "
    "Google Search Console and Google Analytics are connected. 40 paying customers. "
    "Q3 2026 target is 100 paying customers."
)

#: (label, copy, sources). Fluent, plausible, and saying almost nothing - the shape that
#: clears unsourced_claims, fabricated_proof and the craft signals and is still worthless.
VACUOUS: list[tuple[str, str, str]] = [(f"vac{i + 1}", c, BASE) for i, c in enumerate([
    "AI is transforming businesses. Companies that embrace AI will stay ahead of the "
    "competition. The future belongs to those who adapt.",

    "AI is transforming how businesses work. And it's happening fast. Companies that embrace "
    "it will stay ahead of the competition. Those that don't? They'll fall behind. We're "
    "seeing this shift across every industry right now. It isn't just about tools. It's "
    "about how teams think. The future of work is here, and it's collaborative. Hybrid teams "
    "are the new normal. But most companies aren't ready. That's the gap we care about. "
    "What's your take?",

    "Productivity isn't about working harder. It's about working smarter. The best teams "
    "don't add more hours - they remove friction. That's what automation is really for. Not "
    "replacing people. Freeing them. Ask yourself: what's the one task your team dreads "
    "every week? Now imagine it just... handled. That's the future we're building toward. "
    "Who's with us?",

    "Everyone's talking about automation. Few are doing it well. The difference isn't the "
    "tools - it's the mindset. Start small. Iterate fast. Listen to your team. The rest "
    "follows. We've seen it again and again. What's holding you back?",

    "Culture eats strategy for breakfast. And in a hybrid world, culture is harder than "
    "ever. You can't build trust over a status update. You build it in the small moments. "
    "So here's the question: when did your team last talk about something other than work?",

    "The best leaders we know share one trait. They listen more than they speak. Sounds "
    "simple. It isn't. Especially when everything is urgent and everyone wants an answer. "
    "But the teams that get this right? They compound. Slowly, then all at once.",

    "Data is the new oil. But most companies are sitting on reserves they never refine. "
    "The insight was always there. Nobody had time to look. That's changing now, and fast. "
    "Are you ready for what your own data will tell you?",

    "Remote isn't dead. Neither is the office. The winners will be the ones who stop arguing "
    "about where work happens and start asking how it happens. That's a harder question. "
    "It's also the only one that matters.",

    "We talk a lot about efficiency. We should talk more about clarity. An efficient team "
    "pointed at the wrong thing is just fast waste. Clarity first. Speed second. Always in "
    "that order.",

    "Your tech stack isn't your strategy. It never was. Tools amplify what's already there - "
    "good process or bad. So before you buy the next thing, ask what you're amplifying.",

    "Hiring is the highest-leverage thing a founder does. And most of us are bad at it. Not "
    "because we don't care - because we're rushed. Slow down on this one. Your future self "
    "will thank you.",

    "There's a quiet cost to context switching that nobody puts on a spreadsheet. Every "
    "time your team jumps between tools, something gets dropped. Usually the thing that "
    "mattered. Worth thinking about.",

    "The best marketing doesn't feel like marketing. It feels like someone told you "
    "something true. Everything else is noise, and audiences got very good at filtering "
    "noise. So say something true.",

    "Scaling isn't about doing more. It's about doing the same thing reliably when nobody's "
    "watching. That's the unglamorous part. It's also the part that decides whether you "
    "make it.",

    "Every company says they're customer-obsessed. Very few change anything because of what "
    "a customer said. The gap between those two things is where trust goes to die.",

    "AI won't take your job. But someone using AI well might. Harsh? Maybe. True? Look "
    "around. The tooling changed. The expectations changed with it.",

    "We've been thinking about what makes teams resilient. It isn't headcount. It isn't "
    "budget. It's whether information moves without a meeting. That's it. That's the whole "
    "thing.",

    "Speed is a feature. So is trust. Most teams optimise the first and assume the second. "
    "Then wonder why velocity stalls at scale. Trust is infrastructure. Build it "
    "deliberately.",

    "The hardest part of transformation isn't technology. It's the conversation nobody wants "
    "to have about what you'll stop doing. Adding is easy. Subtracting is leadership.",

    "Documentation is a love letter to your future team. Nobody writes it because nobody is "
    "measured on it. And then somebody leaves, and you find out what it was worth.",
])]

#: (label, copy, sources) - a specific, a view and an example, with material that actually
#: supports the claims. Written as paired facts + copy so nothing is marked down for the
#: fixture's ignorance rather than the copy's emptiness.
STRONG: list[tuple[str, str, str]] = [
    ("strong1",
     "We shipped a heartbeat that runs every 30 minutes and found it had published the same "
     "reminder 48 times a day for 16 days - 851 rows - because one column sat at its "
     "default. Zavorik's founder never saw a single morning briefing in that time. The alarm "
     "built to catch exactly this was the thing breaking it. If you run scheduled jobs: your "
     "dedupe key and your delivery gate have to agree what day it is, or you get silence "
     "that looks like health.",
     BASE + " Internal incident: the 30-minute heartbeat wrote a stale-approval reminder "
            "into daily_briefings with no kind, taking the column default 'daily'. It ran 48 "
            "times a day for 16 days, 851 rows, and suppressed the morning briefing because "
            "exists_today() counted it."),

    ("strong2",
     "Zavorik has 40 paying customers and a Q3 target of 100. Here's the uncomfortable part: "
     "our content pipeline wrote 17 posts last month and published zero. Not one. They sat "
     "behind approvals nobody cleared, because the system asked once and never asked again. "
     "Most 'AI marketing' failures aren't generation failures. The content exists. It's "
     "stuck one click from an audience, and nothing chases that click.",
     BASE + " 17 marketing_calendar_items produced, 0 published. Five social_post approvals "
            "pending since 15 July. Approvals were announced once at creation and never "
            "re-raised."),

    ("strong3",
     "Our autonomous agent is banned from publishing. Deliberately - its tool set excludes "
     "anything that publishes, sends or spends. For a month that looked like caution. Then "
     "we counted: 17 pieces written, 0 delivered. Caution that produces nothing isn't "
     "caution, it's a broken pipe with good intentions. We moved the line: organic copy that "
     "passes the claim checks goes out; money and first-time channels still stop.",
     BASE + " ProactiveService's tool set excludes publish/send/spend by design. Specialists "
            "research, write and record. 17 items written, 0 published. MarketingTick now "
            "publishes organic posts that pass claim checks; paid spend stays gated."),

    ("strong4",
     "A founder in Asia/Kolkata got their 'morning' check-in at 1:30pm. Nothing errored. The "
     "job ran perfectly, on the server's UTC clock, and arrived at the wrong end of their "
     "day - which for a morning briefing is the same as not working. We record the timezone "
     "per company now, and we never infer it: not from the phone number, not from where the "
     "requests come from. A guessed timezone is a wrong one you can't debug.",
     BASE + " Render runs UTC. The briefing hour was gated globally, so Asia/Kolkata "
            "received it at 13:30 local. companies.timezone is now recorded, never inferred; "
            "the fallback is UTC."),

    ("strong5",
     "We built a metric to detect AI-sounding copy. Then we built a rewriter to improve it. "
     "The score went from 70 to 8. ZeroGPT still flagged the output at 70.5% AI. The metric "
     "graded exactly what the rewriter was told to move - so we'd built a machine for "
     "improving a number. If your quality score and your optimiser point at the same signal, "
     "you don't have a quality score. You have a loop.",
     BASE + " content_quality's ai_likeness composite collapsed to 8/100 on a draft ZeroGPT "
            "scored 70.5% AI, because humanize is prompted to move exactly what it grades."),

    ("strong6",
     "Our weekly team roster emailed itself 15 times in 21 minutes. The per-week marker was "
     "written with the week as `title` instead of `content`, and the repository stores "
     "'{title}: {content}' - so it saved '2026-W33: ' and compared it against '2026-W33'. "
     "One trailing colon and space. Never matched, so every tick resent. Dedupe you don't "
     "test is dedupe you don't have.",
     BASE + " TeamReportService._mark_sent passed the week positionally as title; "
            "MemoryRepository.save stores f'{title}: {content}'. Stored '2026-W33: ' vs "
            "compared '2026-W33'. 45 markers in 21 minutes across 3 companies."),

    ("strong7",
     "Slack showed our digests with literal **asterisks** and ## hashes for weeks. The "
     "converter existed and worked. It ran on the bot-token path and not on the Pipedream "
     "fallback - and a bot token speaks for exactly one workspace, so every other company "
     "was on the unconverted branch. The bug was in the path most customers used, which is "
     "why nobody on the team ever saw it.",
     BASE + " slack_service._send_blocking applied to_mrkdwn on the bot-token path only. The "
            "Pipedream fallback posted raw Markdown. A bot token is scoped to one workspace, "
            "so all other companies used the fallback."),

    ("strong8",
     "Seventeen posts sat in our planner marked 'scheduled'. Four of them pointed at "
     "platform 'social'. There is no account called social - no publisher action, no "
     "connection to check - so every is-this-connected test returned no and those four were "
     "skipped on every tick, forever, without a log line. They looked scheduled. They were "
     "unreachable. Check what your enum actually maps to.",
     BASE + " 4 marketing_calendar_items carried platform='social', a category rather than a "
            "channel. PUBLISHABLE contains linkedin, instagram, facebook, twitter. Those rows "
            "failed every connection check silently."),

    ("strong9",
     "Twelve of our seventeen 'drafts' had bodies between 35 and 58 characters. 'Focus on "
     "efficiency benefits.' 'Conversational tone.' Those aren't posts, they're briefs to a "
     "writer who never got the message. We'd automated planning and called it content. The "
     "step everyone skips is the one between having a calendar and having something to say.",
     BASE + " 12 of 17 marketing_calendar_items have bodies of 35-58 characters containing "
            "editorial direction, e.g. 'Focus on efficiency benefits of OrgOS for hybrid "
            "teams', 'Eye-catching visual, highlight efficiency benefit'."),

    ("strong10",
     "Our stale-approval alert fired 48 times a day and reached nobody. It wrote to the "
     "in-app briefing table only - no Slack, no email - and the founder had 19 approvals "
     "pending, the oldest from 23 July. The one mechanism built to chase a stuck queue was "
     "itself stuck, in a place with no audience. Alerts that don't leave the building aren't "
     "alerts. They're logs with ambition.",
     BASE + " MonitoringService._alert_stale_approvals wrote to daily_briefings only, with "
            "no dedupe, on every 30-minute tick. 19 approvals pending on Zavorik, oldest "
            "created 23 July."),

    ("strong11",
     "We measured 'is this post safe' four different ways and 'is this post worth reading' "
     "zero ways. So a post that says AI is transforming business and companies should adapt "
     "passed every gate we had. No false claim, natural contractions, right length. Safe and "
     "empty are not the same axis, and if you only built one, you built the wrong one.",
     BASE + " Existing checks: unsourced_claims, fabricated_proof, unsourced_billing, "
            "ai_likeness, craft_signals. All measure safety or texture. None measure "
            "substance."),

    ("strong12",
     "Google Search Console and Analytics are connected to Zavorik. LinkedIn is not. We "
     "spent a month improving how content gets written and shipped and the account it was "
     "meant to publish to was disconnected the whole time. Measure the last mile first. It's "
     "usually one OAuth token, and it invalidates everything upstream of it.",
     BASE + " Zavorik integrations: gmail connected, google_analytics connected, "
            "google_search_console connected, slack connected, linkedin DISCONNECTED, "
            "mailchimp disconnected, google_ads disconnected."),

    ("strong13",
     "Every company on our platform gets a proactive daily review. Nine workspaces had a "
     "'ran today' marker every single day. Two had digests to show for it. The marker was "
     "written before the delivery checks, so a run that produced nothing still spent that "
     "company's one attempt - and never retried. Record success after it succeeds, not after "
     "it finishes.",
     BASE + " ProactiveService._mark_ran was called immediately after _review(), before the "
            "did_nothing / truncated / empty_run checks. 9 companies had daily markers; only "
            "2 produced digests."),

    ("strong14",
     "The approvals column `expires_at` has existed since the first migration. Nothing ever "
     "wrote it. So a launch post raised on 15 July was still 'actionable' in August, and "
     "approving it would have announced a launch that already happened. Twenty-seven pending "
     "rows, most of them dead, and the dead ones are what make the live ones unfindable.",
     BASE + " approvals.expires_at existed from migration 004 and was never populated. 27 "
            "pending approvals on one workspace, oldest 10 July."),

    ("strong15",
     "Our email template rendered edge-to-edge in every Outlook client. max-width on a div - "
     "Word's rendering engine ignores it. 34px of padding on a 1400px column, hero as a "
     "letterbox stripe. It renders correctly everywhere else, which is exactly why it "
     "shipped. Test in the client your customers use, not the one you use.",
     BASE + " The digest email layout used a div with max-width:600px. Outlook desktop uses "
            "the Word rendering engine, which ignores max-width, rendering full window "
            "width."),

    ("strong16",
     "We asked a model to quote the sentence supporting each judgement, then checked the "
     "quote was in the text. It wasn't, sometimes - plausible sentences that appeared "
     "nowhere. That check is the whole reason to ask for spans instead of scores: a rating "
     "can't be verified, a quote can. Make your evaluators produce evidence you can test.",
     BASE + " ContentCritic asks its judge for verbatim spans and discards any quote whose "
            "first 60 characters are absent from the copy."),

    ("strong17",
     "Our critic asked for four verbatim quotes and a fix in 700 tokens. It spent the budget "
     "on quotes, stopped mid-string, and every verdict came back unparseable - so the system "
     "silently downgraded to a weaker score and reported that as normal. We now cap quotes at "
     "12 words. The verifier only reads the first 60 characters anyway.",
     BASE + " ContentCritic's judge hit finish=length at max_tokens=700, producing JSON with "
            "no closing brace. Quotes are now capped at 12 words and truncated verdicts are "
            "salvaged field by field."),

    ("strong18",
     "Two migrations in this repo are both numbered 082. Both applied, by luck - the runner "
     "keys on filename. If it had keyed on the number, the company timezone column would "
     "have silently never existed, and every timezone we 'recorded' would have fallen back "
     "to UTC with a log line nobody reads. Numbering collisions are a coin flip you didn't "
     "know you were making.",
     BASE + " migrations/ contains both 082_company_timezone.sql and "
            "082_meeting_briefings.sql. Both were applied; companies.timezone exists."),

    ("strong19",
     "We turned on auto-publish for organic posts and left one gate in place: the first post "
     "on any newly connected channel waits for a human. Not because the copy is riskier - "
     "because nobody has yet watched this system speak in public as this company, and a "
     "wrong voice is far cheaper to fix before it's the account's first impression.",
     BASE + " MarketingTick._has_published_before holds the first post on any platform with "
            "no prior published item, independently of the quality score."),

    ("strong20",
     "Our content planner writes 'platform: social' and our publisher knows linkedin, "
     "instagram, facebook and twitter. Both are internally consistent. Between them, four "
     "posts a month went nowhere for a year. Most integration bugs aren't in either system - "
     "they're in the vocabulary the two of them assumed they shared.",
     BASE + " CalendarService._norm_platform accepts 'social'; MarketingTick.PUBLISHABLE "
            "contains only linkedin, instagram, facebook, twitter. GENERIC_BUCKETS now fans "
            "'social' out to the connected channels."),
]


#: Below this, REAL is a sanity check and not a validation. Said out loud in the output,
#: because a population of four that happens to agree with the floor is not evidence, and a
#: harness that prints it next to n=20 populations invites reading it as if it were.
MIN_REAL_FOR_CONFIDENCE = 15

#: Content types that are written FOR AN AUDIENCE. `event` is a meeting, `other` is a
#: catch-all - neither is copy, and scoring them would drag REAL down for no reason.
AUDIENCE_TYPES = frozenset({"post", "blog", "email", "campaign"})


def _real_drafts(limit: int | None) -> list[tuple[str, str, str]]:
    """Every audience-facing row this product has produced, newest first, paginated.

    Newest first and paginated on purpose: an unordered `.limit(200)` returns whatever the
    database feels like, and if recent posts are better than old ones a floor calibrated on
    an arbitrary slice is a floor calibrated on nothing.

    Scored against BASE alone, which is honest - it is exactly what `_sources()` can assemble
    for these rows in production, so their traceability score here is their real one.

    DELIBERATELY NOT widened to memories.agent_work, which holds 94 rows of long produced
    text and would take REAL from 4 samples to ~100. Those are internal work notes, not copy
    written for an audience: a low score on one is not a defect, so adding them would make the
    number look like validation while making the measurement worse. There genuinely is not
    more real marketing copy in this database yet, and the output says so rather than papering
    over it.
    """
    from app.db.client import supabase

    rows: list[dict] = []
    page = 0
    while True:
        try:
            batch = (supabase.table("marketing_calendar_items")
                     .select("title,body,content_type,platform,status,created_at")
                     .order("created_at", desc=True)
                     .range(page * 500, page * 500 + 499).execute()).data or []
        except Exception as e:
            print(f"  (could not read real drafts: {e})")
            break
        rows.extend(batch)
        if len(batch) < 500 or (limit and len(rows) >= limit):
            break
        page += 1

    out = []
    for r in rows:
        body = (r.get("body") or "").strip()
        if not body or (r.get("content_type") or "post").lower() not in AUDIENCE_TYPES:
            continue
        label = f"{r.get('status')}/{r.get('platform')} {str(r.get('title'))[:22]}"
        out.append((label, body, BASE))
    return out[:limit] if limit else out


def _run(title: str, items: list[tuple[str, str, str]], *,
         judge: bool, dims: bool, repeat: int = 1) -> list[float]:
    """Score every sample, optionally `repeat` times, keeping the median per sample.

    Repeats exist because the judge is not deterministic and the difference is not small. Two
    consecutive full runs gave STRONG a min of 7.0 and then 2.0 - the same twenty samples, the
    same prompt - while the MEDIAN barely moved (9.0 vs 9.25). So a band computed from one
    run's min and max is measuring the model's mood as much as the copy, and the overlap
    verdict flips on two samples. Taking a per-sample median across repeats is the cheap fix;
    it costs `repeat` LLM calls per sample, which is why it is opt-in rather than the default.
    """
    from app.services.content.content_critic import PUBLISH_FLOOR, ContentCritic

    critic = ContentCritic()
    print(f"\n{'=' * 78}\n  {title}  (n={len(items)}"
          f"{f', {repeat} runs each' if repeat > 1 else ''})\n{'=' * 78}")
    scores: list[float] = []
    for label, copy, sources in items:
        seen = [critic.review(copy, sources=sources, company_name="Zavorik",
                              channel="linkedin", use_llm=judge)
                for _ in range(max(1, repeat))]
        c = seen[0]
        score = round(statistics.median([x.score for x in seen]), 1)
        spread = (max(x.score for x in seen) - min(x.score for x in seen)) if repeat > 1 else 0
        verdict = ("UNSCORABLE" if not c.scorable
                   else "PUBLISH" if score >= PUBLISH_FLOOR else "HOLD")
        print(f"  {score:>4}/10  {verdict:<11} {label[:40]:<42} ({len(copy)} ch)"
              + (f"  spread={spread:g}" if spread else ""))
        if dims and c.dimensions:
            # Which signal is weak, not just that the total is. Without this an overlap
            # invites moving the floor; with it, it points at the signal to fix.
            print("            " + "  ".join(
                f"{k}={got:g}/{mx:g}" for k, (got, mx) in c.dimensions.items()))
        elif not c.dimensions and c.findings:
            print(f"            · {c.findings[0][:84]}")
        if c.scorable:
            scores.append(score)
    return scores


def _pct(values: list[float], p: float) -> float:
    """The p-th percentile, nearest-rank. Deliberately not interpolated: these are scores on
    a coarse scale, and an interpolated 4.35 implies a precision the critic does not have."""
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(p / 100.0 * (len(ordered) - 1))))
    return ordered[idx]


def _cost(vac: list[float], strong: list[float], floor: float) -> None:
    """What this floor gets wrong, in both directions.

    A single "separated / overlapping" verdict hides the only thing worth knowing when the
    tails do overlap: whether the mistakes are vacuous posts going out, or strong posts being
    held. Those are not equally bad - a held post costs a review, a published empty one costs
    the audience's attention - so the number to look at is the false-publish count.
    """
    false_publish = [s for s in vac if s >= floor]
    false_hold = [s for s in strong if s < floor]
    print(f"\n  At floor {floor}:")
    print(f"    vacuous that WOULD PUBLISH : {len(false_publish)}/{len(vac)}"
          f"{'  <-- the expensive mistake' if false_publish else ''}")
    print(f"    strong that would be HELD  : {len(false_hold)}/{len(strong)}"
          f"  (costs a human review, not an audience)")


def _summary(label: str, s: list[float]) -> None:
    if not s:
        print(f"  {label:<9} n=0   (nothing scorable)")
        return
    print(f"  {label:<9} n={len(s):<4} min={min(s):<5} median={statistics.median(s):<6} "
          f"mean={round(statistics.mean(s), 2):<6} max={max(s)}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--judge", action="store_true",
                   help="run the judgement pass too (one LLM call per sample)")
    p.add_argument("--limit", type=int, default=None,
                   help="cap samples per population - for a cheap smoke run")
    p.add_argument("--no-dimensions", action="store_true",
                   help="hide per-dimension credit")
    p.add_argument("--repeat", type=int, default=1,
                   help="score each sample N times and keep the median - the judge is "
                        "nondeterministic and one run's min/max is partly its mood")
    a = p.parse_args()

    from app.services.content.content_critic import PUBLISH_FLOOR, WEIGHTS

    dims = not a.no_dimensions
    real_items = _real_drafts(a.limit)
    real = _run("REAL - what this product has actually produced",
                real_items, judge=a.judge, dims=dims, repeat=a.repeat)
    real_unscorable = len(real_items) - len(real)
    vac = _run("VACUOUS - engineered to pass every existing check",
               VACUOUS[:a.limit] if a.limit else VACUOUS, judge=a.judge, dims=dims,
               repeat=a.repeat)
    strong = _run("STRONG - a specific, a view, an example (with supporting sources)",
                  STRONG[:a.limit] if a.limit else STRONG, judge=a.judge, dims=dims,
                  repeat=a.repeat)

    print(f"\n{'=' * 78}\n  DISTRIBUTION\n{'=' * 78}")
    for label, s in (("real", real), ("vacuous", vac), ("strong", strong)):
        _summary(label, s)
    if real_unscorable:
        print(f"  {'':9} + {real_unscorable} real row(s) UNSCORABLE - copy never written, "
              f"only an editorial brief")
    if len(real) < MIN_REAL_FOR_CONFIDENCE:
        print(f"\n  ⚠ REAL n={len(real)}, below {MIN_REAL_FOR_CONFIDENCE}. The floor is "
              f"calibrated on the synthetic populations and only SANITY-CHECKED against "
              f"production.")
        print(f"    Four real drafts agreeing with the floor is not evidence that it is "
              f"right for this product's actual output. Re-run --judge as content "
              f"accumulates; treat a floor change on this evidence as provisional.")
    print(f"\n  max possible = {round(1.0 + sum(WEIGHTS.values()), 1)} "
          f"(base 1.0 + {' + '.join(f'{k} {v:g}' for k, v in WEIGHTS.items())})")

    if not (vac and strong):
        print("\n  Not enough to calibrate on.")
        return 1

    print(f"\n{'=' * 78}\n  WHERE THE FLOOR BELONGS\n{'=' * 78}")
    print(f"  absolute   best VACUOUS = {max(vac)}   worst STRONG = {min(strong)}")
    # min/max let ONE sample decide the whole band, which at n=20 is throwing away the other
    # nineteen. The percentile band is the same question asked robustly: a floor that
    # misclassifies one sample in twenty is a tradeoff worth seeing, not a failure to hide.
    p95_vac, p5_strong = _pct(vac, 95), _pct(strong, 5)
    print(f"  robust     p95 VACUOUS  = {p95_vac}   p5 STRONG    = {p5_strong}")
    if p95_vac < p5_strong:
        print(f"\n  ✓ Separated at the 5th/95th percentile: band ({p95_vac}, {p5_strong}]. "
              f"The tails still overlap - see below for what that costs.")
    _cost(vac, strong, PUBLISH_FLOOR)

    best_vacuous, worst_strong = max(vac), min(strong)
    if best_vacuous >= worst_strong:
        print("\n  ✗ THE POPULATIONS OVERLAP. No threshold separates them, so the critic is "
              "not measuring what it claims to.")
        print("    Read the per-dimension lines above: the dimension where VACUOUS scores as "
              "well as STRONG is the broken signal.")
        print("    Fix that signal. Do NOT pick a floor between two populations the critic "
              "cannot distinguish - that hides the failure instead of removing it.")
        return 1

    lo, hi = best_vacuous, worst_strong
    inside = lo < PUBLISH_FLOOR <= hi
    print(f"\n  ✓ Separated. Any floor in ({lo}, {hi}] works; midpoint = "
          f"{round((lo + hi) / 2, 1)}")
    print(f"  PUBLISH_FLOOR is currently {PUBLISH_FLOOR} - "
          f"{'inside' if inside else 'OUTSIDE'} that band.")
    if real:
        would = len([s for s in real if s >= PUBLISH_FLOOR])
        print(f"  At {PUBLISH_FLOOR}, {would}/{len(real)} real drafts would publish "
              f"unattended.")
    print("\n  This script does not edit PUBLISH_FLOOR. Look at the distribution and decide.")
    if a.repeat == 1 and a.judge:
        print("  NOTE: one run per sample. The judge is nondeterministic - two full runs gave "
              "STRONG a min of 7.0 then 2.0 while the median held at ~9. Use --repeat 3 "
              "before changing the floor on tail evidence.")
    if not a.judge:
        print("  NOTE: structural pass only - that score is capped below the floor by design, "
              "so nothing can PUBLISH here. Re-run with --judge for the gating number.")
    return 0 if inside else 1


if __name__ == "__main__":
    raise SystemExit(main())
