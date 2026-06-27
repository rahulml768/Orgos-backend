-- Extra company profile fields for onboarding + settings
alter table companies add column if not exists company_size text;
alter table companies add column if not exists knowledge text;
