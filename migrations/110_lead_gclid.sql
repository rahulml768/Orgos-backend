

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
