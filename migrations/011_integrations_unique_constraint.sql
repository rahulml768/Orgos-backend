-- Add unique constraint so upsert(on_conflict="company_id,provider") works
alter table integrations
  add constraint integrations_company_provider_unique unique (company_id, provider);
