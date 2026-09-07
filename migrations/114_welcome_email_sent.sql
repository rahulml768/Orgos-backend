-- The welcome email is sent from complete_onboarding, and complete_onboarding runs more
-- than once by design: it is the net under the signup thread, re-running the whole
-- research step if a deploy or a restart landed while that thread was working. Without a
-- flag the founder gets the same welcome every time it fires, which teaches them
-- something true about the product on day one.
--
-- On the company rather than the user because that is what onboarding completes. A
-- founder with two workspaces is welcomed to each of them, which is right.
alter table companies
    add column if not exists welcome_email_sent boolean not null default false;

comment on column companies.welcome_email_sent is
    'Whether the onboarding welcome email has gone out for this workspace. Set once, by '
    'OnboardingService._send_welcome_once, after the site read has something in it.';

notify pgrst, 'reload schema';
