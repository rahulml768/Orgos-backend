-- =====================================
-- INITIATIVES - the thing the company is in the middle of.
--
-- The morning review compares the company against TODAY: what is dated soon, what moved
-- outside, what was produced lately. All real, and all missing the one thing a chief of
-- staff actually holds in their head - that we are three weeks into launching something,
-- research is done, the deck is not, and the demo is on Friday.
--
-- Without that, "what needs attention today?" is answered from a standing start every
-- morning. It is also why the review can only REACT: predicting a problem needs something
-- to predict against, and a list of today's facts is not it. An initiative is the
-- reference point that turns "the deck doesn't exist" into "the deck doesn't exist and the
-- demo is in six days".
-- =====================================

create table if not exists initiatives (
    id          uuid primary key default gen_random_uuid(),
    company_id  uuid not null references companies(id) on delete cascade,

    name        text not null,              -- "Launch Zavorik"
    -- What finished actually looks like. Without it, "done" is whoever's opinion is
    -- loudest that week, and an initiative can drift forever without ever failing.
    outcome     text,
    target_date date,
    status      text not null default 'active',   -- active | done | dropped

    created_at  timestamptz not null default now(),
    updated_at  timestamptz not null default now()
);

create index if not exists idx_initiatives_company
    on initiatives(company_id, status);


create table if not exists initiative_steps (
    id            uuid primary key default gen_random_uuid(),
    initiative_id uuid not null references initiatives(id) on delete cascade,
    company_id    uuid not null references companies(id) on delete cascade,

    title         text not null,            -- "Investor deck"
    status        text not null default 'pending',  -- pending | in_progress | done | blocked
    owner         text,
    -- Why it is stuck, in the words of whoever said so. A blocked step with no reason is
    -- indistinguishable from a forgotten one, and they need opposite responses.
    blocked_reason text,

    position      integer not null default 0,
    updated_at    timestamptz not null default now()
);

create index if not exists idx_initiative_steps
    on initiative_steps(initiative_id, position);


-- =====================================
-- SUGGESTIONS - what Alex proposed, and what became of it.
--
-- Memory records what was DISCUSSED. Nothing recorded what Alex himself put forward or how
-- the founder answered, so a suggestion turned down on Monday came back on Tuesday, and
-- again on Wednesday, word for word. Storing the conversation is not learning; learning
-- needs the outcome attached to the thing that caused it.
--
-- `skeleton` is the proposal with its moving parts stripped - the same normalisation the
-- playbooks use - so "you already said no to this" is a claim about the IDEA rather than
-- about the sentence, and rephrasing the same suggestion does not sneak it past.
--
-- `ignored` is deliberately a distinct outcome from `rejected`. Silence is not refusal:
-- a founder who never answered may have missed it, and treating that as a no would teach
-- Alex to stop raising things nobody happened to read.
-- =====================================

create table if not exists suggestions (
    id           uuid primary key default gen_random_uuid(),
    company_id   uuid not null references companies(id) on delete cascade,

    source       text not null default 'proactive',   -- proactive | weekly | chat
    suggestion   text not null,
    skeleton     text not null,

    outcome      text not null default 'pending',     -- pending | accepted | rejected | ignored
    -- The founder's own words when they declined. "Not now, we're pre-revenue" is worth
    -- far more than a rejected flag, because it says what would change the answer.
    outcome_note text,

    suggested_at timestamptz not null default now(),
    resolved_at  timestamptz
);

create index if not exists idx_suggestions_open
    on suggestions(company_id, outcome, suggested_at desc);

notify pgrst, 'reload schema';
