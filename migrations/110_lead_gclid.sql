-- Phase 2: Google click id on the lead row for offline conversion upload.
--
-- utm jsonb already can hold gclid; a dedicated column makes "find lead by click"
-- and "upload this won deal back to Google Ads" cheap and unambiguous. First-touch
-- wins at capture - a later form fill must not overwrite a real click id with blank.

alter table leads
    add column if not exists gclid text;

create index if not exists idx_leads_company_gclid
    on leads(company_id, gclid)
    where gclid is not null;

comment on column leads.gclid is
    'Google Ads click id (gclid, or gbraid/wbraid when that is what arrived). '
    'Proves a paid Google click; campaign name still comes from utm.campaign. '
    'Used to upload offline conversions when a deal is won.';

notify pgrst, 'reload schema';
