# Content writer (Blake): decisions and the incidents behind them

`app/agents/marketing/content_writer.py` keeps short "why" comments. The history lives
here. Tests named in brackets pin each behaviour.

## Long-form articles

- **Draft on the prose model, as markdown, from a plan.** The article used to be one
  gpt-oss call returning the whole piece as a JSON string under ~40 rules ("most
  sentences under 15 words", "lists of 'Label: one plain sentence'", "paragraphs of two
  or three sentences"). Together they produced a checklist: every section a heading, a
  line and five "Action:" bullets, every sentence the same length. An NCA Excavating
  article came out as 850 words of such bullets and scored 50% AI on ZeroGPT. Now:
  outline (grounded in research) → markdown draft on `PROSE_LLM_PROVIDERS`.
- **Length.** A founder's number is enforced exactly. Without one, the article is sized
  to the ranking median (1,200–2,200 words for a blog) and only a draft well short of it
  is topped up; padding a good draft to an exact count (commit c93b020) made it worse.
- **The outline budget.** A reasoning model spends part of `max_tokens` before it answers;
  at 8,000 the plan was cut off mid-JSON, so the budget is 16,000.
- **The founder's headline is the H1.** Told to put the keyword in the H1, the writer
  shipped "…Tear-Down Project? | Demolition and Excavation Services". A rewrite pass once
  dropped the "# " and left the headline as body text; `_finish_article` restores it.
- **The article reaches the chat verbatim.** Handed to Alex to "show verbatim", it was
  retyped by his model with licence to fix it; the FAQ, author bio and call to action
  disappeared. The article now travels on the tool action and is streamed as-is
  (`test_article_passthrough.py`).

## Grounding

- **The client's own site is the only source about the client.** Without it, a closing
  pitch credited NCA Excavating with permits, abatement and soil testing, none of which
  they offer. The About page (who runs the company) and the two pages closest to the
  request are read; an author bio was invented by name before the About page was.
- **Subpage links are same-origin by parsed host.** `host not in href` accepted
  `https://evil.com/?source=client.com` and rejected relative links like `/about-us`.
  Links are resolved with `urljoin` and compared on hostname; `read_site` refuses
  private addresses.
- **"We" speaks only for what the client's site says.** An FAQ that never named the
  company said "we map out the critical root zones"; the claims check now also reads
  sections that speak as "we".
- **Research can be switched off.** "Use only the information below", "don't browse",
  "sirf ye data use karo" set `research: not allowed` in the brief (inherited on
  revisions), and the tool takes `external_research: false`. Either one keeps the piece
  to the founder's material. The old exact-phrase regex missed most wordings.

## SERP study

URLs come from structured search results, not a regex over formatted text. Pages are
fetched through `site_reader.get_public` (public hosts only, every redirect hop checked,
2 MB cap) with a 3 s connect / 8 s read timeout, five at a time, under a 20 s deadline
for the whole study. Sequential 15 s fetches could hold an article up for over a minute.

## Routing

A one-paragraph request that reaches another format's writer without naming that
format ("isko short kar" about an article, sent to the email tool) goes to the
paragraph editor. A request that names the format ("write this email as one paragraph")
stays with that writer (`test_content_writer_review.py`).

## Case studies

A placeholder is a missing fact: "[PLACEHOLDER - Trailer Manufacturer Name]" once
passed a presence check and three thousand words of invented company history followed.
The case study is returned whenever it was written; a quality gate that did not run is
reported as `quality_gate_not_run`, never as a missing deliverable.

## Social posts

Posts are grown one at a time (sent as a batch, the writer grew the wrong one), then
humanised, then checked for links, language and platform limits, in that order: every
stage that writes prose reintroduces the tells. The same limits apply as on Quinn's
path; a tweet once went out at 301 characters with markdown in it.

## Publishing

Saving the draft and requesting approval are two writes. When the approval cannot be
created, the result is `partial_success` with `draft_saved: true`, the `post_id` and
slug, and `approval_created: false`; calling `publish_blog_post` again with that
`post_id` asks for approval without saving a duplicate.

## Measurements

Quality reports travel on the tool action and `_result` reads only the current run's
actions, so a report from one turn cannot attach to another's result.
