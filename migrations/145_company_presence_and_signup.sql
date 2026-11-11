-- Where the company already posts, and two answers from signup. All optional.
--
--   linkedin_url     the company's LinkedIn page, as https://www.linkedin.com/...
--   x_handle         the X account, without the @
--   heard_about      how the founder heard of Agentra
--   marketing_tools  what they use for marketing today ("HubSpot", "Canva", "Nothing yet")
--
-- Alex reads the first, second and fourth into the company profile. Until this has run the
-- app keeps working: these are written in their own update, which is skipped with a warning.

alter table companies add column if not exists linkedin_url text;
alter table companies add column if not exists x_handle text;
alter table companies add column if not exists heard_about text;
alter table companies add column if not exists marketing_tools text[];
