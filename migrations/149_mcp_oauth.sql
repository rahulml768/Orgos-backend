-- Agentra as an MCP server: the OAuth state behind "Add custom connector" in Claude/ChatGPT.
-- Written by app/mcp/oauth_store.py. Run once in the Supabase SQL editor, then set
-- MCP_SERVER_ENABLED=1 on the backend.
--
-- No secret is stored in the clear. Authorization codes, access tokens and refresh tokens
-- are kept as their SHA-256, so a read of these tables hands nobody a working credential.

-- Clients that registered themselves (RFC 7591 dynamic registration - Claude and ChatGPT
-- each register once per connector).
create table if not exists mcp_oauth_clients (
  client_id    text primary key,
  client_info  jsonb not null,
  created_at   timestamptz not null default now()
);

-- An /authorize request waiting for the person to sign in and say yes on our consent page.
-- The id is the only thing in the consent URL; it is random and lives ten minutes.
create table if not exists mcp_oauth_requests (
  id          text primary key,
  client_id   text not null references mcp_oauth_clients(client_id) on delete cascade,
  params      jsonb not null,
  expires_at  timestamptz not null,
  created_at  timestamptz not null default now()
);


-- A code handed back to the client after consent. Single use: exchanging it deletes it.
create table if not exists mcp_oauth_codes (
  code_hash                        text primary key,
  client_id                        text not null references mcp_oauth_clients(client_id) on delete cascade,
  user_id                          uuid not null references users_profile(id) on delete cascade,
  company_id                       uuid not null references companies(id) on delete cascade,
  scopes                           text[] not null,
  code_challenge                   text not null,
  redirect_uri                     text not null,
  redirect_uri_provided_explicitly boolean not null,
  resource                         text,
  expires_at                       timestamptz not null,
  created_at                       timestamptz not null default now()
);


-- Access and refresh tokens. A family is everything issued from one consent: refreshing
-- rotates both, and a refresh token presented a second time revokes the whole family,
-- because only a stolen copy is ever used twice.
create table if not exists mcp_oauth_tokens (
  token_hash  text primary key,
  kind        text not null check (kind in ('access', 'refresh')),
  family_id   uuid not null,
  client_id   text not null references mcp_oauth_clients(client_id) on delete cascade,
  user_id     uuid not null references users_profile(id) on delete cascade,
  company_id  uuid not null references companies(id) on delete cascade,
  scopes      text[] not null,
  resource    text,
  expires_at  timestamptz,
  revoked_at  timestamptz,
  created_at  timestamptz not null default now()
);

create index if not exists mcp_oauth_tokens_family on mcp_oauth_tokens (family_id);
create index if not exists mcp_oauth_tokens_user on mcp_oauth_tokens (user_id, company_id);
create index if not exists mcp_oauth_requests_expiry on mcp_oauth_requests (expires_at);
create index if not exists mcp_oauth_codes_expiry on mcp_oauth_codes (expires_at);

-- Only the backend (service role) reads or writes these.
alter table mcp_oauth_clients  enable row level security;
alter table mcp_oauth_requests enable row level security;
alter table mcp_oauth_codes    enable row level security;
alter table mcp_oauth_tokens   enable row level security;
