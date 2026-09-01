-- =====================================
-- LAST ACTIVE WORKSPACE - which company this person was last actually working in.
--
-- `user_sessions.active_company_id` answers "which workspace is open in the app". That is
-- the right answer for the app and the wrong one for WhatsApp, where the whole point is
-- that the founder is NOT at a desk. Someone who hasn't opened the app in three days but
-- messages Alex every morning had no resolvable workspace at all - and was told to go open
-- the app, which is the exact friction WhatsApp exists to remove.
--
-- So this is the durable one. It survives sessions, it is written whenever the person
-- demonstrably works in a company (including from WhatsApp), and it is what answers
-- "which company do they mean" when there is no live session to ask.
--
-- ON DELETE SET NULL, not CASCADE: a deleted company must not delete the person.
-- =====================================

alter table users_profile 
    add column if not exists last_active_company_id uuid
        references companies(id) on delete set null;

comment on column users_profile.last_active_company_id is
    'The company this user last worked in, from any surface (app, Slack, WhatsApp). '
    'Durable - unlike user_sessions.active_company_id, which is only what is open now.';

notify pgrst, 'reload schema';
