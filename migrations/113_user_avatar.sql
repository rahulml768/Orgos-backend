-- Founder photo for the sidebar and profile. TEXT so a small JPEG data URL or a hosted
-- URL both fit. Missing this column used to make avatar upload silently fail.
alter table users_profile
    add column if not exists avatar_url text;

comment on column users_profile.avatar_url is
    'Profile photo. A hosted URL or a compact data URL.';

notify pgrst, 'reload schema';
