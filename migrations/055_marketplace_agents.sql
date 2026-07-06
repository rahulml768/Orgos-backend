-- Marketplace registry (Model A — "Bring Your Own Endpoint"): the GLOBAL catalog
-- of third-party agents that outside vendors publish so ANY company can hire them.
--
-- This is deliberately different from marketplace_listings:
--   marketplace_listings  → per-company pool (company_id set) — a candidate inside
--                           one company's hiring pipeline.
--   marketplace_agents    → global registry (no company_id) — a published product a
--                           vendor offers to everyone. Hiring "imports" a verified
--                           registry agent into a company's pool as an external_agent
--                           listing, and the existing deploy→entitlement→adapter flow
--                           takes over unchanged.
--
-- A vendor hosts the agent on THEIR OWN infra; we only ever call its endpoint. The
-- endpoint must satisfy the SAME contract the ExternalAgentAdapter uses at runtime:
--   POST {task, context, memory, agent}  →  JSON {output|result|text}
-- Registration runs a verification handshake against that contract; only 'verified'
-- agents show in the catalog, so a listing can never point at a dead endpoint.

CREATE TABLE IF NOT EXISTS marketplace_agents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text UNIQUE,                                  -- stable public identifier
    vendor text NOT NULL,                              -- publisher / company name
    name text NOT NULL,                                -- the agent's product name
    description text,
    capabilities jsonb NOT NULL DEFAULT '[]'::jsonb,   -- tags / skills the agent claims
    endpoint jsonb NOT NULL DEFAULT '{}'::jsonb,       -- {url, auth_header?, timeout_s?}
    -- Pricing is ALWAYS publisher-set — never invented by us.
    price_amount numeric,
    price_currency text DEFAULT 'USD',
    price_period text DEFAULT 'month'
        CHECK (price_period IN ('month','year','usage','once')),
    contact_email text,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','verified','rejected','suspended')),
    verified_at timestamptz,
    last_check jsonb,                                  -- {ok, at, detail, sample_output}
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_marketplace_agents_status ON marketplace_agents(status);
CREATE INDEX IF NOT EXISTS idx_marketplace_agents_vendor ON marketplace_agents(vendor);
