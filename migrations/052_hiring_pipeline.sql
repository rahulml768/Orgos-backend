-- HR hiring pipeline (Phase 2): requisitions, marketplace listings, candidates.
--
-- The HR agents (Harper's team) drive this. A requisition is the job; a listing
-- is the inbound/marketplace pool (a reply to a LinkedIn post, a catalog agent,
-- or a paid third-party agent); a candidate is a listing being run through one
-- requisition's pipeline stage by stage. Deploy turns a hired candidate into a
-- real employee (native agent) or an invitation (human); paid external agents
-- carry pricing set by the user (never fabricated) and deploy via an adapter
-- (Phase 3).

-- ── Requisitions: the job ─────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS requisitions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    hr_department_id uuid REFERENCES departments(id) ON DELETE SET NULL,      -- where HR agents live
    target_department_id uuid REFERENCES departments(id) ON DELETE SET NULL,  -- team the hire joins
    title text NOT NULL,
    role_slug text,                                  -- suggested role for an agent hire
    role_spec jsonb NOT NULL DEFAULT '{}'::jsonb,    -- mission, must-haves, nice-to-haves, success signal
    hire_type text NOT NULL DEFAULT 'either'
        CHECK (hire_type IN ('human', 'agent', 'paid_external_agent', 'either')),
    headcount int NOT NULL DEFAULT 1,
    status text NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft','open','sourcing','screening','interviewing','offer','filled','closed','cancelled')),
    approval_id uuid REFERENCES approvals(id) ON DELETE SET NULL,   -- the human hire gate
    created_by text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_requisitions_company ON requisitions(company_id, status);
CREATE INDEX IF NOT EXISTS idx_requisitions_target_dept ON requisitions(target_department_id);

-- ── Marketplace listings: the candidate pool / inbound board ──────────────────

CREATE TABLE IF NOT EXISTS marketplace_listings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid REFERENCES companies(id) ON DELETE CASCADE,   -- null = shared/global (future)
    kind text NOT NULL CHECK (kind IN ('human','native_agent','external_agent')),
    title text NOT NULL,
    source text,                                     -- 'linkedin' | 'inbound' | 'referral' | 'catalog' | 'manual'
    profile jsonb NOT NULL DEFAULT '{}'::jsonb,      -- skills, links, resume text, capabilities
    -- Pricing for paid external agents. Amount is ALWAYS user-set — never invented.
    vendor text,
    price_amount numeric,
    price_currency text DEFAULT 'USD',
    price_period text DEFAULT 'month'
        CHECK (price_period IN ('month','year','usage','once')),
    endpoint jsonb,                                  -- adapter config to reach an external agent (Phase 3)
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','hired','withdrawn','archived')),
    created_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_listings_company ON marketplace_listings(company_id, status);
CREATE INDEX IF NOT EXISTS idx_listings_kind ON marketplace_listings(kind);

-- ── Candidates: a listing running through one requisition's pipeline ──────────

CREATE TABLE IF NOT EXISTS candidates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    requisition_id uuid NOT NULL REFERENCES requisitions(id) ON DELETE CASCADE,
    listing_id uuid REFERENCES marketplace_listings(id) ON DELETE SET NULL,  -- origin, if from the pool
    kind text NOT NULL CHECK (kind IN ('human','native_agent','external_agent')),
    name text NOT NULL,
    source text,
    profile jsonb NOT NULL DEFAULT '{}'::jsonb,
    stage text NOT NULL DEFAULT 'sourced'
        CHECK (stage IN ('sourced','screened','interviewed','offer','hired','deployed','onboarded','rejected','withdrawn')),
    screen_score numeric,                            -- 0..10
    interview_score numeric,                         -- 0..10
    scorecard jsonb NOT NULL DEFAULT '{}'::jsonb,    -- structured notes per stage
    reject_reason text,
    offer_terms jsonb,                               -- what was offered (comp = user-set, not invented)
    hired_employee_id uuid REFERENCES department_employees(id) ON DELETE SET NULL,  -- native/external agent row
    hired_invitation_id uuid REFERENCES invitations(id) ON DELETE SET NULL,          -- human invite
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_candidates_requisition ON candidates(requisition_id, stage);
CREATE INDEX IF NOT EXISTS idx_candidates_company ON candidates(company_id, stage);
