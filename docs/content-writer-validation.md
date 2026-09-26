Content writer quality validation — 2026-09-26

Blake now applies the same editorial instructions inside the nested model calls that
actually write copy. The instructions favour useful explanation, supplied facts and
natural sentence flow, without forced fragments, slang, anecdotes or opinions.
Short article introductions retain the paragraph editor when a follow-up is mistakenly
routed to the social-post tool.

Finished content carries a separate AI measurement status through the specialist,
department and Alex handoffs. The goal is 25%, with a 30% maximum. Scores above that
maximum are labelled as needing revision, not as passing. These are detector estimates,
not percentages of human authorship. Explicit copy-only requests keep the note out of
the copy. Social posts and ad variants are returned in full rather than sampled.

The final delivered text is measured after editing. A score for an earlier draft is
not reused after expansion or style changes. Failed detector calls cannot beat a
measured draft using an internal heuristic. Missing, invalid or out-of-range detector
payloads cannot become a false 0% score. Copy exceeding the detector input cap is
unmeasured rather than certified from a truncated sample.

Environment limitation: AI_DETECTOR_PROVIDER is unset and AI_DETECTOR_API_KEY is absent.
Live output must therefore say “not measured”; the requested 25–30% result cannot be
verified in this environment. Existing long-form rewrite attempts are bounded, and an
unmet target remains visible rather than being presented as a guarantee.

Offline validation: 133 tests passed across quality reporting, detector failure cases,
final-edit rescoring, paragraph revisions, grounding, delegation, word counts, exports
and shared job context. The 30 tests covering blog prompt/export and grounding behaviour
were rerun after the final article-prompt cleanup and passed. Python compilation and
`git diff --check` passed.

Live harness: `scripts/live_content_writer_quality.py`, using real ChatService,
Cerebras model calls and persisted Alex conversations. Publishing, sending and company
memory ingestion are blocked; draft artifacts and labelled QA sessions are persisted.
The harness compares the actual writer text with Alex's displayed reply and checks
AI-status meaning, persistence and required facts. It does not require an exact wording
match for an unavailable-detector note.

An exploratory run revealed an implied “no surprises” promise and a short introduction
being routed to social writing. The review instruction and paragraph routing were
tightened. Its first automated failure was an overly literal disclosure wording check;
the status itself was truthful. The run was stopped during its second turn after these
findings. An intermediate run passed handoff checks but manual review found a run-on
sentence, so the paragraph editor gained a bounded sentence-edit pass and the live
harness gained a sentence-length check.

Final live result: both turns passed, with the actual writer copy preserved in Alex's
reply and persisted chat. The introduction was 119 words; the revision was 60 words.
Their longest sentences were 32 and 21 words. Both replies correctly disclosed that
the independent AI score was not measured. No outbound tool was attempted. All
transmitted model requests used Cerebras; six attempts to use another provider were
blocked by the harness. The run validated text drafts and status disclosure, not a
measured ≤30% detector result or every content format's writing quality.

- Chat session: `6506bd82-6f82-420d-875c-07d75666205f`
- Full trace: `storage/alex-context-cases-20260926-111414.json`
- Readable log: `storage/content-writer-quality-verified.log`
- Harness runtime: about 148 seconds for the initial turn and 85 seconds for revision.

The live run reported a department-fetch warning and used the application's cached
team snapshot. Both turns still reached Blake successfully.
