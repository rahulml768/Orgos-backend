# Alex to content writer: live results, 2026-09-28

## Verdict

Routing, exact article delivery and persisted follow-up work. The writer is **not yet
validated for premium, fully grounded copy or the requested low AI score**.

Two real two-turn ChatService runs used Zavorik's configured providers, database
sessions, writer, editorial pipeline and local GPT-2 scoring. No model outputs were
mocked. Outward-facing tools were guarded. Gemini returned depleted-credit errors;
Groq returned rate limits. The configured fallback flow completed both runs.

## Reproduction

Run `venv/Scripts/python.exe -u scripts/live_writer_e2e.py COMPANY_ID`.
The harness creates a labelled QA conversation and draft artifacts. It blocks agent
send/publish tools, disables Slack notification delivery and automatic QA learning.
Its checks cover routing, copy hashes, exact delivery, supplied terms, ending, length,
section count, stale correction messages and persisted replies. Factual/editorial
acceptance still requires inspecting the actual prose; those checks are not an
authorship or factual-accuracy certificate.

Brief: 500-word article for fictional Cedar Bench, three sections, supplied facts only,
exact ending. Follow-up: 60–80 words in one paragraph with the same facts and ending.

## Evidence

| Run | Article | Follow-up | Local estimates |
| --- | --- | --- | --- |
| Initial | 434.27 seconds; reported 694 words, excessive sections, AI notes inside article, false action correction | 22.53 seconds; Alex changed paragraph layout and lost company name | 30%, 79% |
| Retest | 294.65 seconds; reported 516 words, three sections, exact ending, verbatim delivery, no false correction | 29.70 seconds; 68 words, exact ending, supplied terms retained, verbatim delivery | 39%, 52% |

These percentages are local predictability estimates, **not independent detector
measurements**. Neither retest output met the 25% target or 30% maximum.
The different runtimes do not isolate a cache speedup: model outputs and provider
latency also changed.

Raw reports (ignored local storage):

- `storage/writer-e2e-20260928-105652.json`
- `storage/writer-e2e-20260928-110611.json`

The retest article's strict supplied-term check failed: it paraphrased "loose joints"
and "cracked rails". More materially, manual review found unsupported assertions
about testing every joint by hand, crack mechanics and whether repairs hold.
The paragraph kept the supplied terms but inferred that the photo enables an estimate
listing parts and labour. Neither inference was supplied by the brief.

## Changes and verification

- Respect explicit section/length instructions over default six-to-nine-section plans.
- Use supplied evidence alone when external research is disabled and pass that evidence
  through to the final editorial pipeline.
- Carry paragraph revisions on article actions so Alex returns the exact writer text.
- Recognise nested article artifacts as evidence of completed drafting, even when the
  director's flat tool list is empty; operational claims still use the existing guard.
- Cache deterministic sentence perplexity in a bounded 2,048-entry cache. A real repeated
  sentence check returned the identical result without another inference; a regression
  test confirms inference reuse.

195 focused offline regression tests passed after these fixes.
An automatic learning row from the first fictional QA run was removed by its exact ID;
subsequent runs disable that write. QA chats and draft artifacts remain inspectable.

## Remaining blockers

1. The final factual reviewer must check all assertions against the supplied evidence,
   including generic technical claims, and run after every rewrite. Currently some
   reviewers focus on named company statements and later passes can introduce claims.
2. Content quality must be judged on usefulness and grounded reasoning, not selected
   solely for a lower predictability score. More rewriting did not establish that goal.
3. End-to-end latency remains several minutes for this short article; review provider
   availability and consolidate repeated editorial passes before calling it responsive.

The live test request is complete; these remaining issues are not represented as fixed.
