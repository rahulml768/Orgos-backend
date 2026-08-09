-- =====================================
-- SOCIAL INTERACTIONS - every comment and DM we saw, what we made of it, what we did.
--
-- Three things need this and none of them can work without it being written down.
--
-- REPORTING. Comments were being classified and then thrown away, so a founder could see
-- that replies went out and never that "40 comments this week, 12 buying interest, 5
-- complaints". The judgement was already being made; only the record was missing.
--
-- BRAND VOICE. The replies a founder approved are the only honest sample of how this
-- company talks. Learning from them beats any description of a tone of voice, and the
-- sample only exists if the replies are kept.
--
-- NOT ANSWERING THE SAME COMMENT TWICE. The sweep runs daily over recent posts, so it
-- sees yesterday's comments again. Without a record of what was answered, every run
-- replies to everything again - under a real customer's comment, in public.
--
-- `external_id` is the platform's own id for the comment or message, which is what makes
-- the unique index below able to say "seen this". Kept per company: two workspaces
-- watching the same public post are two separate conversations.
-- =====================================

create table if not exists social_interactions (
    id              uuid primary key default gen_random_uuid(),
    company_id      uuid not null references companies(id) on delete cascade,
    platform        text not null,                    -- instagram | facebook | linkedin
    kind            text not null default 'comment',  -- comment | dm
    external_id     text not null,                    -- the platform's comment/message id
    post_id         text,
    author          text,
    text            text,
    -- What we decided. `tags` is what a report groups by; `sentiment` is the one-word
    -- summary a founder scans.
    sentiment       text,
    tags            text[] default '{}',
    -- What we DID: replied | waiting | dm_sent | flagged_spam | ignored.
    action          text not null default 'waiting',
    reply           text,
    -- Only true once a human approved or wrote it. This is the flag brand-voice learning
    -- reads, so an auto-reply cannot teach the system to sound like itself.
    human_approved  boolean not null default false,
    created_at      timestamptz not null default now()
);

-- One row per platform interaction per company. This is what stops a daily sweep
-- answering the same comment every morning; on conflict the sweep skips it.
create unique index if not exists social_interactions_unique
    on social_interactions (company_id, platform, external_id);

create index if not exists social_interactions_company_time
    on social_interactions (company_id, created_at desc);

comment on table social_interactions is
    'Comments and DMs seen on our own social posts, with the classification and the action '
    'taken. Also the sample brand-voice learning reads from - see human_approved.';


-- =====================================
-- COMMENT TRIGGERS - "comment SALE and I''ll DM you the link".
--
-- The keyword here is NOT us inferring intent from words; it is the founder''s own campaign
-- trigger, published in their own caption, that their audience is told to type. That is a
-- different thing entirely from guessing what someone meant, and it is the one place in
-- this product where matching a literal word is the correct behaviour.
-- =====================================

create table if not exists social_comment_triggers (
    id           uuid primary key default gen_random_uuid(),
    company_id   uuid not null references companies(id) on delete cascade,
    keyword      text not null,
    dm_message   text not null,
    platforms    text[] default '{instagram,facebook}',
    -- Scope it to one post, or leave null to watch every post.
    post_id      text,
    active       boolean not null default true,
    sent_count   integer not null default 0,
    created_at   timestamptz not null default now()
);

create index if not exists social_comment_triggers_company
    on social_comment_triggers (company_id) where active;

comment on table social_comment_triggers is
    'Founder-defined comment keywords that send an automatic DM. The keyword is published '
    'in their own caption - it is a campaign trigger, not intent inference.';

notify pgrst, 'reload schema';
