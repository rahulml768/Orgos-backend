-- Private storage for the founder's own brand files (the uploaded logo, for now).
--
-- The logo every renderer composites is a file on the server's disk, and the host starts
-- each deploy on a fresh disk. A logo read off the company's site can simply be read again;
-- one the founder uploaded cannot, so it is kept here and restored to disk when it has gone
-- (see app/services/company/brand_logo_service.py). Without this bucket an upload still
-- works, but only until the next deploy.
--
-- Private: only the backend reads it, with the service key.
insert into storage.buckets (id, name, public)
values ('brand-assets', 'brand-assets', false)
on conflict (id) do nothing;
