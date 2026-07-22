-- Paid external agents (Phase 3): entitlements + external flag semantics.
--
-- An entitlement is the paid subscription behind a hired third-party agent:
-- what we pay (ALWAYS user-set - copied from the marketplace listing, never
-- invented), its lifecycle (active/paused/cancelled), and the adapter endpoint
-- used to reach the vendor's agent. The agent itself lives as a normal
-- department_employees row whose capabilities include "external" - the registry
-- routes such rows to ExternalAgentAdapter, which:
--   * gives it SCOPED memory only (its department + its own rows - never
--     company-wide recall),
--   * refuses to run when the entitlement isn't active,
--   * and on removal its memory rows are deleted (nothing retained).

CREATE TABLE IF NOT EXISTS agent_entitlements (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    employee_id uuid NOT NULL REFERENCES department_employees(id) ON DELETE CASCADE,
    listing_id uuid REFERENCES marketplace_listings(id) ON DELETE SET NULL,
    candidate_id uuid REFERENCES candidates(id) ON DELETE SET NULL,
    vendor text,
    -- Pricing: passed through from the listing the user created. Never fabricated.
    price_amount numeric,
    price_currency text DEFAULT 'USD',
    price_period text DEFAULT 'month'
        CHECK (price_period IN ('month','year','usage','once')),
    endpoint jsonb NOT NULL DEFAULT '{}'::jsonb,     -- {url, auth_header?, model?, ...} adapter config
    status text NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','paused','cancelled')),
    started_at timestamptz DEFAULT now(),
    paused_at timestamptz,
    cancelled_at timestamptz,
    created_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_entitlements_company ON agent_entitlements(company_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_entitlements_employee ON agent_entitlements(employee_id);
