-- Sales pipeline: a lead that carries its own history.
--
-- The leads table was built for inbound forms - someone types their email, we capture it.
-- Outbound is the other direction: we find a company before anyone there knows we exist,
-- and the row has to survive research, qualification, outreach and a reply while staying
-- one row. Everything below exists so that a single lead can be followed from "we found
-- them" to "they replied", which nothing in the system could do.

alter table leads add column if not exists target_domain text;
alter table leads add column if not exists stage_changed_at timestamptz default now();
alter table leads add column if not exists last_touch_at timestamptz;
alter table leads add column if not exists do_not_contact boolean not null default false;
alter table leads add column if not exists pipeline jsonb default '[]';

comment on column leads.target_domain is

    'The company being sold to, normalised: "acme.com". Researched leads deliberately carry
     no personal email - inventing firstname@company.com is fabrication - so email cannot be
     the identity for them. A domain is stable where a name is not: "Acme", "Acme Ltd" and
     "ACME Trailers" are one company and three strings.';

comment on column leads.do_not_contact is
    'Set when someone asks to be left alone. Every send path checks this BEFORE sending,
     independently of what any model concluded about the message that set it - opt-out is a
     legal obligation under CAN-SPAM and GDPR, not a preference to be reasoned about.';

comment on column leads.pipeline is
    'The trail: [{"stage": "contacted", "at": "...", "by": "outreach_specialist"}]. A status
     column says where a lead is; this says how it got there, which is the difference between
     a funnel you can read and one you can audit.';

-- One company, one row - for leads that have no email to be keyed on.
create unique index if not exists idx_leads_company_target
    on leads(company_id, target_domain) where target_domain is not null;

create index if not exists idx_leads_company_stage_changed
    on leads(company_id, stage_changed_at desc);

-- The stages an outbound lead moves through. The existing values ('new', 'converted') stay
-- valid so nothing already captured breaks; 'new' is simply where an inbound lead starts.
--
-- Deliberately NOT a postgres enum: a stage list changes as a sales motion is learned, and
-- an enum turns that into a migration and a deploy. The order that matters - and the rule
-- that a lead cannot skip forward - is enforced in LeadRepository, where it can return a
-- reason instead of raising.
comment on column leads.status is
    'new | researched | qualified | disqualified | contacted | replied | meeting | proposal
     | won | lost | converted';

notify pgrst, 'reload schema';
