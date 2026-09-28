# Content quality gate: decisions and the incidents behind them

`app/services/content/content_quality.py` keeps short "why" comments. The longer
history lives here, and every guarantee below has a test in
`tests/test_content_quality_guarantees.py` (or the file named).

## What `polish()` guarantees

| Guarantee | Enforced by | Reported as |
|---|---|---|
| Grammar never shortens or reformats the document | chunked requests; corrections applied to the original by offset | `grammar_status`: verified / partial / failed |
| A grammar check that did not run is not "0 issues" | `issues: None` unless every chunk was checked | `grammar_verified` |
| A rewrite keeps every figure, link, email and name | `invariants.diff`, deterministic | `invariant_violations` |
| A rewrite keeps its meaning across the whole piece | sectioned embeddings, every section ≥ 0.82 | `meaning_verified` (None if nothing was rewritten) |
| Missing embeddings never certify a pass | `MeaningCheck("unavailable")` | `meaning_verified: False` |
| A rewrite is never built from a cut input | chunks of ≤ 8,000 chars; more than 8 chunks → `input_too_large` | `error` |
| A proxy score never certifies a pass | `AiScore.verified` | `detector_verified` |
| One instance can serve concurrent requests | scores and rewrites are returned values, not attributes | – |

`passed` needs all of: target met, no section over the 30% ceiling, at least one
humanise round, no error, a verified detector, verified grammar and verified meaning.

## Incidents

- **Heuristic passed for a detector.** The heuristic scored a draft 8/100 that ZeroGPT
  scored 70.5% AI: it grades burstiness, a cliché list and contractions, which is exactly
  what the humanise prompt optimises. Hence `detector_verified` and the rule that a proxy
  never certifies a pass.
- **Rewrite input cut at 8,000 chars.** A 1,500-word article (~11,700 chars) lost ~570
  words mid-sentence on every rewrite, and the word-count gate then padded it back.
  Hence chunked rewriting and `looks_truncated`.
- **Grammar output built from the request text.** The document was cut at 18,000 chars
  and had its single newlines doubled, because corrections were applied to the text sent
  to LanguageTool. Fixed by the request view (`_request_view`) with an index back into
  the original.
- **Offsets read from the wrong string.** Offsets returned for the prepared text were
  sliced out of the original ("usines", "alytic"), so the proper-noun filter silenced
  nothing. Offsets are now mapped once, then every filter reads the original.
- **UTF-16 offsets.** LanguageTool counts UTF-16 units; one emoji shifted every later
  offset by one ("uesday" for "Tuesday"). `_to_codepoint_offsets`.
- **Dialect flagged as misspelling.** en-US flagged "colour"; en-GB flagged
  "organization". Flagged words are re-checked against the other variant's dictionary.
- **Names flagged as misspellings.** "Zavorik", "Sahibzada", "Ajit" were reported with
  "Avoid, Favor" as fixes. Mid-sentence capitals and repeated words are the page's own
  vocabulary.
- **Humaniser silently a no-op.** A hard-coded Groq call raised on every request, the
  exception was swallowed, and the gate still reported a score. `Rewrite.status` now
  carries the failure and `polish` reports it as `error`.
- **Meaning guard read 4,000 chars and failed open.** A rewrite that changed the second
  half of an article was never compared, and embedding errors returned "preserved".
- **Heuristic parsing.** Headings with no full stop merged into the next paragraph and
  faked sentence-length variation; bullets were counted as prose; "e.g." ended a
  sentence; curly apostrophes were not counted as contractions.

## Known limits

- Invariants compare capitalised words, so a rewrite that adds a new mid-sentence name
  (even a harmless one) is refused. That is deliberate: the cheaper mistake.
- The heuristic and its craft thresholds come from a handful of measured drafts. They
  are indicative and are never reported as a percentage.
- Meaning similarity is a threshold on embeddings; it catches drift, not every subtle
  reversal. The predictability pass adds an LLM same-meaning read for that reason.
