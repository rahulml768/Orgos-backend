# Content writer (Blake): decisions and the incidents behind them

`app/agents/marketing/content_writer.py` keeps short "why" comments. The history lives
here. Tests named in brackets pin each behaviour.

## Long-form articles

- **One markdown draft on the prose model, then the shared quality gate.** The article
  used to be one gpt-oss call returning the whole piece as a JSON string under ~40 rules
  ("most sentences under 15 words", "lists of 'Label: one plain sentence'"). Together
  they produced a checklist: every section a heading, a line and five "Action:" bullets.
  An NCA Excavating article came out as 850 words of such bullets and scored 50% AI on
  ZeroGPT. Now: one draft on `PROSE_LLM_PROVIDERS`, checked and - only on failure -
  fixed through an auto-prompted round (docs/content-quality-gate.md).
- **Length.** A founder's number is enforced exactly. Without one, the article is sized
  to the ranking median (1,200–2,200 words for a blog) and only a draft well short of it
  (under 80% of that) is sent back; padding a good draft to an exact count (commit
  c93b020) made it worse.
- **The founder's headline is the H1, set in code.** The writer extended it ("…Tear-Down
  Project? | Demolition and Excavation Services") and once rewrote it outright. When the
  topic appears word for word in the request, `_normalize_draft` puts it back exactly.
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
- **The site is read whole, without its menus.** Alamo Family Dentistry's menus filled
  the first 18 of `read_site`'s 30 paragraphs, so a linked post lost its second half and
  the "client" text was mostly navigation. The writer reads 150 paragraphs per page
  (`read_site(max_blocks=)`) and drops any paragraph found on two pages it read (menu,
  footer). Short site-wide lines (address, phone) and the menu labels (its services) are
  kept once. The homepage is always the client base, even when the founder linked a post.
- **A linked post is read as the client's existing post.** With three post links in one
  message, each article takes the link whose address shares its topic's words, reads it,
  and is told to cover what it misses without reusing its sentences. Text typed straight
  after a link (".../simi-valley/in3 ke bna") made it a 404; the parent path is tried.
- **Service pages are picked by rare words.** Every Alamo address contains
  "simi-valley", so counting shared words picked pages at random. Words are weighted by
  how few links carry them, and blog posts are not service pages.
- **A client's article is searched as written.** The contextual search appends our own
  industry to the query and keeps only our trusted sources; for a client it now runs in
  factual mode, the query exactly as the writer made it.
- **Research can be switched off.** "Use only the information below", "don't browse",
  "sirf ye data use karo" set `research: not allowed` in the brief (inherited on
  revisions), and the tool takes `external_research: false`. Either one keeps the piece
  to the founder's material. The old exact-phrase regex missed most wordings.

## Keywords when the founder names none

Before, a topic-only brief reached the writer with the topic as its "keyword": nothing
was researched and keyword use could not be checked. Now (`keyword_research.py`):

- **Whose keywords.** A keyword is the founder's only when its words follow the word
  "keyword" in what they wrote. Alex guessing one from a topic or a post's address does
  not count: it becomes an autocomplete seed.
- **Signals, all free.** Google autocomplete for the topic phrase the client's site also
  uses, the titles and headings of the pages that rank, the client's site (text, menu
  labels) and the existing post. One model call chooses a primary keyword, up to five
  secondary keywords, the search intent, the angle, what to cover and what the existing
  post misses.
- **Only what was seen.** Code keeps a keyword only when all its words are in one search,
  title, heading or label. The client's own trade and place words may be added ("Emergency
  Dentist" on the menu grounds "emergency dentist in Simi Valley"). A word found neither
  in the topic nor on the client's site needs two lines, which keeps a competitor's name
  from one autocomplete entry out ("aura family dentistry simi valley").
- **No cannibalising.** All three Alamo posts first chose "family dentist in Simi
  Valley", the homepage's own title. A post's primary keyword is never the homepage's
  head term while a specific phrase is on the list. In a series, the primary must carry
  a word only this topic has ("schedule", "services"); two posts had both taken "family
  dental care simi valley".
- **What people type, not headlines.** Seeded with the core phrase alone, the posts
  chose their own headlines as keywords. Seeds now include the topic's lead-in ("how to
  choose the right family dentist" found "how to choose the right dentist for your
  family"), trade questions ("what does a family dentist", "family dentist vs") and the
  topic's distinct words. A keyword over six words must match a real search, and needs
  two uses, not four.
- **Questions are headings.** "what does a family dentist do" forced into a sentence
  came out as "wondered what does a family dentist do". Direct questions are answered
  under a heading worded as the question; "how to ..." stays a keyword.
- **Search wording, sentence wording.** Keywords count with a small word between their
  words and a comma before a state ("family dental care simi valley ca" is found in
  "family dental care in Simi Valley, CA"), so the writer never has to write the typed
  form. The audit no longer re-counts keywords or length; code does.
- The research is added to the brief, reported as `keyword_research`, and noted on the
  article card. Researched keywords need fewer uses than the founder's (the main one twice, each secondary once, against three and two): four exact uses of a researched phrase in a 900-word Zavorik post read as "an article generated around keywords", the founder's words.

## SERP study

URLs come from structured search results, not a regex over formatted text. Pages are
fetched through `site_reader.get_public` (public hosts only, every redirect hop checked,
2 MB cap) with a 3 s connect / 8 s read timeout, five at a time, under a 20 s deadline
for the whole study. Sequential 15 s fetches could hold an article up for over a minute.

## Links, citations, ranking-page gaps and tables

All four live in `app/services/content/enrich/`, one file each, joined to the writer by
`writer_enrich.py`. Each part is code around at most one model call on the editor chain.

- **Links go on after the quality gate.** Its edit check refuses a rewrite that adds or
  drops a link (a changed fact), so links put on during the gate would block every fix.
  `linker.link_article` asks one call for the exact words each link sits on. Code then
  keeps a link only when its address was offered, its words are in the prose as written
  (not a heading, a table or bold), and its paragraph shares words with the page's name.
  A citation also needs three words in common with what its source says.
- **The pages offered** (`site_pages`) are the homepage's own links, then the sitemap's
  pages that share the topic's words. They are read in the background while the draft is
  written and kept for six hours per site. Files, account screens and legal pages are left
  out. A link the writer typed to any other address on the site is reduced to its words,
  since it may 404. The homepage is always kept.
- **Sources** (`sources`) are the structured search results the research read. They never
  include the site the article is on, our own site or a competitor the playbook found,
  because a citation sends the reader there. The sources cited are listed under a heading
  at the end.
- **Ranking-page gaps** (`serp_gaps.GapCheck`) runs inside the gate. The first draft gets
  one call naming at most two subtopics that at least two of the top pages cover and the
  draft does not. Later rounds only re-check those two: a fresh look each round finds new
  ones and the draft never passes.
- **Tables** (`tables`): the brief asks for one table at most, only when the material is
  tabular and never of the company's features. Code sends back a table that is broken
  (no `|---|` line, ragged rows) or more than one.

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
