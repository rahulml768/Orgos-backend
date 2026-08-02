-- The person at the company, and whether their address is real.
--
-- Research produces companies; outreach needs a named human with a working address. The
-- bridge exists (Apollo finds people by role, Hunter verifies addresses) and was wired only
-- into marketing, so an outbound lead list stopped at the company and could never turn into
-- a conversation.
--
-- `email_verified` is a column rather than a note because sending to dead addresses is what
-- gets a sending domain blacklisted, and "we think this address is right" has to be
-- distinguishable from "a verifier said it is" by something a query can filter on.

alter table leads add column if not exists contact_title text;
alter table leads add column if not exists email_verified boolean;
alter table leads add column if not exists email_source text;

comment on column leads.email_verified is
    'true  - a verifier confirmed it is deliverable
     false - a verifier said it is not
     null  - nobody checked. NOT the same as false, and a send path that treats them the
             same either burns the domain or refuses perfectly good addresses.';

comment on column leads.email_source is
    'Where the address came from: apollo | hunter | form | manual | import. An address we
     guessed has no business looking like one somebody gave us.';

create index if not exists idx_leads_company_contactable
    on leads(company_id, email_verified) where email is not null;

notify pgrst, 'reload schema';
