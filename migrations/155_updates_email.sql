-- Where a workspace's updates are mailed: briefings, plan and routine reports, alerts.
-- Empty means the owner's login email, as before; set, it replaces that address for delivery only.
alter table companies add column if not exists updates_email text
    check (updates_email is null
           or (char_length(updates_email) <= 254 and updates_email ~* '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'));

notify pgrst, 'reload schema';
