# Content quality gate

One flow for every long-form piece - articles, case studies, proposals, paragraphs:
`ContentBaseAgent._quality_gate`, driven by `app/services/content/draft_loop.py`.

## The flow

1. **Write** - one LLM call (a finished draft, for case studies and proposals, is the input).
2. **Check** - code first, then one audit call:
   - brief constraints: length (a floor unless the founder gave a range), one paragraph,
     section count, exact ending (`editorial.constraints`)
   - every requested keyword present
   - repetition: repeated phrases, near-duplicate sentences, repeated openers
     (`editorial.review`; keywords and company names may recur)
   - figures, proof and billing claims found in no source (`unsourced_claims`,
     `fabricated_proof`, `unsourced_billing`)
   - names found in no source (`invariants.unknown_names`) - an invented author,
     agency or programme
   - one sense-check call: every sentence a careful native reader would stumble on
     (`_unclear_sentences`). A Zavorik draft scored 18% on ZeroGPT with ten
     sentences that did not parse; LanguageTool passed them and the audit, asked
     seven things at once, missed them. The detector rewards the unpredictable and a
     broken sentence is the most unpredictable of all, so the same check screens
     every flagged-sentence rewrite before the detector pass keeps it
   - one audit call for client claims, invented specifics, brief breaks, grammar, fluff
     and staging; general trade advice is allowed, and a quote that is not in the copy
     is discarded. Staging is the structural half of blader/humanizer (a contrast that
     only adds weight, a closer that restates, a run-up, a triad the material does not
     have, borrowed significance, lines about the article), written as principles; its
     word lists and before/after examples are left out
   - the same call checks our own copy against our brand voice guide when one is on
     file; a client's article is not held to our guide (`test_audit_staging_voice.py`)
3. **Auto-prompt, only on failure** - a coach call reads the failures and writes the
   instruction the writer should have had: an edit of this draft or a fresh draft. It
   runs, is checked again, at most twice; the best draft seen is kept. An edit that adds a
   fact, drops a keyword or comes back cut off is refused (`editorial.refuse_edit`).
4. **Lesson** - after an auto-prompt round, a one-line general lesson is saved per company
   (`writing_lessons`) and added to the next brief.
5. **Finish** - dashes and rule lines stripped, the founder's headline set as the H1 in
   code, grammar applied (LanguageTool, chunked, offsets mapped back to the original).
   Spelling suggestions are reported in `spelling_flags`, never applied.
6. **Detector pass** (`_detector_pass`, only with `AI_DETECTOR_PROVIDER` set) - last, so
   nothing rewrites prose after it. The copy is scored once; over 30%, only the sentences
   the detector flags are rewritten (DeepSeek, temperature 1.0), guarded like any edit
   (no added fact, no keyword spent), and scored again - at most two rewrites, lowest
   score kept. A clean first score is the only paid scan; the report reads the same
   cached scan. The check rounds above never call the detector.

A clean draft costs three calls (write, sense check, audit). `passed` needs a reviewed audit, no blocking finding,
verified grammar, every keyword, no placeholder and the length. The AI-likeness estimate
is reported beside it and is never part of the pass: a repetitive revision scored 4%.

## Guarantees in code

| Guarantee | Where |
|---|---|
| Grammar never shortens or reformats the text | `ContentQuality.grammar_check` |
| A grammar check that did not run is `failed`, not "0 issues" | same |
| A score says where it came from; the heuristic never certifies | `ContentQuality.score` |
| One `ContentQuality` serves concurrent requests | results are returned, not stored |
| An edit cannot add a figure, link, email or name | `invariants.diff` via `refuse_edit` |
| A reply cut off at the token limit is never used | `prose_model.prose_complete` |
| A dictionary guess never replaces a word | `ContentQuality.grammar_check` |

## History

- A pipeline of eight LLM passes (humanise, fabrication rewrite, keyword rewrite, editor,
  style, paragraph rewrites, meaning check, auditor rewrite) took 5-10 minutes and ~180
  calls an article, and the passes undid each other: the last rewrite raised the AI
  estimate from 28 to 69. It was replaced by the flow above (2-8 calls, ~2.5 minutes).
- The heuristic scored a draft 8/100 that ZeroGPT scored 70.5% AI - hence `verified`.
- LanguageTool offsets: UTF-16 units vs code points (one emoji shifted every later
  offset); dialect spellings ("colour" under en-US) re-checked against the other variant;
  mid-sentence capitals treated as the page's own names.
- DeepSeek V4 thinks inside the budget it answers from (1,087 reasoning tokens for a
  140-token paragraph). An Alamo article asked for 16,000 tokens stopped mid-sentence and
  was accepted whole; its audit spent 12,000 tokens thinking and returned nothing, and
  the coach's JSON was cut, so no fix round ran. Drafts, revisions and the JSON calls
  now run with thinking off, and a `finish_reason="length"` reply is retried once at
  twice the budget and otherwise skipped.
- **No local measure tracks ZeroGPT; do not tune against one.** Four Alamo posts checked
  on zerogpt.com against the local GPT-2 estimate: 62 -> 52.1%, 32 -> 59%, 46 -> 82.4%,
  73 -> 65%. A best-of-three-drafts pick and a paragraph rewrite, both chosen by the local
  estimate, were built, measured and removed: the rewrite also brought errors
  LanguageTool missed ("So does teach brushing"). Two open detectors were tried as
  stand-ins: tmr-ai-text-detector called everything ~98% AI; chatgpt-detector-roberta
  ranked whole posts roughly like ZeroGPT but flagged different sentences (0.1 on one
  ZeroGPT highlighted). Only the real detector (`AI_DETECTOR_PROVIDER=zerogpt` with a key)
  can steer the loop.
- **What the ZeroGPT API measured (2026-09-30, one captured NCA Excavating brief).** The
  prompt moved it little: the old voice 96%, a register rule 88%, the client's own posts
  as a voice sample 70-73%, both together 33% once and 81-94% on reruns. The model and
  its temperature moved it most: gpt-oss on Cerebras 88-90%; DeepSeek at 0.75 66%, at 1.1
  38-82%; at 1.2-1.3 the prose broke down into word salad and leaked tokens, which read as
  3-5% because it was broken - hence the draft at 1.1 (`ARTICLE_LLM_PROVIDERS`, DeepSeek
  first) and a grammar read that redrafts cooler when a draft came apart. Rewriting only
  the 20 flagged sentences of a 38% draft took it to 9% with every fact and keyword
  intact; that is the detector pass. Scoring inside every check round had paid for a scan
  per round and fed whole-copy revisions. ZeroGPT's API read the production article at
  94% where its website read 85.3%; the API is the stricter gauge.
- **Complete, flowing sentences, never fragments (founder's rule, 2026-09-30).** The
  register "one fact per sentence, mostly a single clause" and the flagged-sentence
  rewrite ("a build different from the sentences around it") produced clipped lines -
  "This is the tell.", "Now the red flags.", "Permits are local." - up to four per post.
  The writer is briefed to join related facts with a transition, `_check_copy` sends back
  any prose sentence of four words or fewer (`editorial.fragments`: headings, lists, bold
  lead-ins and "Dr." excepted), and a detector rewrite that clips a sentence is refused.
  Three Alamo posts after the change: no fragments. What it costs on ZeroGPT is not yet
  measured; the detector pass still rewrites what it flags, as full sentences.
- **No phrase lists and no style metrics in the checks.** Published comparisons of human
  and LLM text (Reinhart et al., PNAS 2025; PMC12969083; GPTZero on burstiness) point at
  sentence rhythm, -ing clauses and a known vocabulary. A stock-phrase list, a detector-word
  list, an -ing check and a sentence-rhythm check with a re-split step were built and
  measured on eleven ZeroGPT results, and removed: a post re-split to far more human
  rhythm scored the same (49%), every list missed the next stock line ("That works until
  it doesn't."), and across all eleven no single measure ranked the scores (addressing
  the reader came closest, -0.45).
- **What did move the score was what the sentences do.** The post made of advice to the
  reader scored 27.8%; the same writer's posts describing the company ("At Alamo Family
  Dentistry, patients of all ages are welcome") or defining services ("A crown covers a
  tooth") scored 45.6% and 63.3%, and the "how to choose" topic was the lowest in every
  version. Unhighlighted lines were concrete instructions tied to the business ("Ask
  which insurance plans the office accepts and whether they file claims for you") and
  plain concessions. The writer is briefed to turn descriptions into advice; FAQ answers
  (58% with an FAQ of definitions, 49% without) are written as advice too.
- LanguageTool's first spelling suggestion was applied to every word it did not know:
  "gumline" became "gumlike". The writer is a model; models use trade words, not typos.
