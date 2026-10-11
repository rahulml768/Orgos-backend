# Onboarding: answer gaps, upload documents, confirm the brand

Three steps the founder can take on the onboarding screens, all under `/api/v1/onboarding`.
Each one writes into the records the agents already read, so a change affects the next piece of work.

## 1. Answer gaps in place

`GET /learned` now also returns:

- `facts[].origin`: `site` | `founder` | `document` | `profile`, plus `facts[].source` (the header the fact came from).
- `gaps`: the labels the site did not state, such as `"Pricing"`.
- `open_questions`: `[{id, question, kind}]`. Only unanswered questions are listed (before this change, answered ones were listed too). `questions` stays as plain strings, same as before.
- `documents`: the filenames of documents read into the sheet.

How to answer:

- **A gap:** `POST /gaps` with `{"answers": [{"label": "Pricing", "answer": "Rs 999/month"}]}`.
  - The answer is stored exactly as typed under `From the founder (stated directly):`.
  - The site's `NOT STATED` line for that label is dropped.
  - Returns the refreshed `learned` payload.
- **An open question:** use the existing `POST /alex/questions/{id}/answer`.
  - An answer to the "we could not read your site" question (`kind: company_site`) is distilled into the founder section.

## 2. Upload a document

`POST /documents`, multipart field `file`.

- **Accepted:** `.pdf .docx .pptx .txt .md .csv`, up to 10 MB.
- **What happens to it:**
  - Facts are extracted the same way as from the site and written under `From <file> (uploaded document):`.
  - `NOT STATED` lines are dropped for documents.
  - The full text is kept in memory as `company_document`.
  - If the "could not read your site" question is open, it is closed.
  - The file itself is not stored.
- **Response:** `{filename, facts, chars, learned}`.
- **Errors:** `400 DOCUMENT_REJECTED`, with a sentence fit to show the founder (wrong type, scanned PDF, no facts found).
- **Same filename again:** uploading it replaces that document's facts.
- **Remove:** `DELETE /documents/{filename}` takes a document's facts and text back out.

## 3. Brand confirm / edit

`GET /brand` returns:

```json
{
  "status": "working | partial | ready",
  "confirmed": false,
  "strategy": {"category": "", "positioning": "", "primary_message": "", "worldview": "",
               "audience": [], "category_is_not": []},
  "visuals": {"logo_url": "/api/v1/onboarding/brand/logo", "colors": [{"hex", "use", "name"}],
              "typography": [], "imagery_style": "", "terms": []},
  "voice": [{"dimension", "guideline", "say", "never"}],
  "founder_set": ["category", "visuals.colors"]
}
```

`PATCH /brand` has two modes:

- **"Looks right":** send `{"confirm": true}`.
- **Edit:** send any of `strategy` (partial), `colors` (the full list), `voice` (the full list), with or without `confirm`.

Responses:

- Success returns the fresh `GET /brand` payload.
- `409 BRAND_NOT_READY`: the strategy is still being written.
- `400 BRAND_EDIT_REJECTED`: bad input, such as a colour that is not a hex code.

`GET /brand/logo` serves the logo on file (404 until one exists). `visuals.logo_source` says
whether it was read off the site (`site`) or uploaded (`founder`).

`POST /brand/logo` (multipart `file`, PNG/JPG/WebP up to 5 MB) replaces the site's logo with
the founder's own:

- It is converted to PNG and kept in the `brand-assets` storage bucket, so it survives
  deploys. **Run `migrations/125_brand_assets_bucket.sql` once** - without the bucket the
  upload still works but resets on the next deploy (`logo_persisted: false` in the response).
- It is marked founder-set, so the site capture, the designer and decks use it and never
  read the site's logo over it.
- Errors: `400 LOGO_REJECTED` with a sentence fit to show the founder (SVG, too large, not
  an image).

Founder edits stay set:

- A strategy re-run (`BrandStrategist`) re-applies the edited fields.
- The 21-day site re-read (`CreativeDesigner` palette capture) keeps colours the founder set.

## Welcome email

Sent once, by whichever comes second: onboarding completing, or the signup research
finishing. A founder who finishes onboarding while the site is still being read now gets
it when the read ends (before, it was held and never sent). An unreadable site gets a plain
welcome instead of "We read acme.com" over an empty list. The `welcome_email_sent` flag is
claimed before sending, so it cannot go out twice.

## The fact sheet format

`companies.knowledge` is now a series of sections, each starting with a header that says where its lines came from:

```
<anything the founder typed at signup, kept verbatim>

From the founder (stated directly):
- Pricing: Rs 999/month

From https://acme.com (auto-extracted):
- Product: ...

From pricing.pdf (uploaded document):
- Plans: ...
```

How the sections are written:

- A site re-crawl replaces only the site section. Before this change it overwrote the whole column.
- If the sheet goes over 4000 characters, lines are trimmed from the site section first and from the founder section last.
- The onboarding research gap check now asks "is there a site section?" instead of "is the column empty?". A sheet holding only founder answers still gets its site crawl.
