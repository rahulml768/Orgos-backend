# Content rewriter review

## Current responsibilities

| Module | Responsibility |
| --- | --- |
| `agents/marketing/content_writer.py` | Format routing, evidence, outlines, drafts and deliverables |
| `agents/marketing/content_base.py` | Shared research, editorial passes and delivery orchestration |
| `services/content/content_quality.py` | Grammar, bounded rewrites, meaning checks and quality reporting |
| `services/content/invariants.py` | Deterministic checks for changed figures, links, emails and some names |
| `services/content/prose_model.py` | Prose provider selection and fallback |
| `services/content/ai_detector.py` | Detector adapters, section scoring and ZeroGPT's flagged sentences |
| `services/content/keyword_research.py` | Keywords from real searches when the founder names none |

`humanizer.py` and the local GPT-2 `predictability.py` estimate were removed: on
zerogpt.com checks the local estimate did not track ZeroGPT (see content-quality-gate.md).

`ai_notice_service.py` handles hiring notices; it is not part of the rewrite pipeline.

## Fixes in this review

- Grammar-check each rewrite candidate before checking facts, meaning and its score.
  The selected candidate carries its own grammar status.
- Treat missing, incomplete, mismatched and non-finite embedding responses as
  unavailable instead of crashing or silently comparing unequal dimensions.
- Invalidate grammar and meaning verification when downstream edits change the
  checked draft. A new detector score alone cannot restore those checks.
- Count missing keywords and placeholders on delivered text. Missing requirements,
  unresolved claims and insufficient word count prevent an overall pass.

## Remaining work for premium output

1. Consolidate final validation into one stage after all editorial transformations.
   Currently later edits correctly produce `needs_recheck`; this review does not
   automatically run another full external validation cycle for those edits.
2. Extract the editorial and predictability passes from the large shared agent into
   a dedicated service, retaining existing agent methods as compatibility wrappers.
   This should be a separate refactor because multiple content agents use them.
3. Evaluate usefulness, factual support, voice and readability on representative
   briefs. Detector and perplexity scores alone do not establish editorial quality.
4. Strengthen fact preservation beyond token sets: number-to-unit associations,
   negation, attributed claims and sentence-initial names need better coverage.
5. Preserve the best document across optional predictability rounds and require
   editorial acceptance before choosing a candidate just because it is less
   predictable. More unusual wording is not necessarily better writing.

## Validation boundary

178 focused tests passed across rewriting, content quality, writer routing,
reporting, paragraphs, word counts, detector sections, social humanisation and
fabrication checks. These are offline tests; live model output quality, paid
provider availability and any external detector score were not benchmarked.
Static checks found no unused imports/locals, redefinitions or undefined names
in the inspected writer and rewrite modules. This is not proof that every public
method in the wider repository has a runtime caller.
