-- Capability Registry (Phase 1) - per-agent, per-capability performance score.
-- Silently accumulates data now; routing will consume it later once multiple
-- same-role agents exist. Score is a 0-10 EMA seeded at a neutral 5.0.

CREATE TABLE IF NOT EXISTS agent_capabilities (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    agent_id uuid NOT NULL REFERENCES department_employees(id) ON DELETE CASCADE,
    department_id uuid REFERENCES departments(id) ON DELETE SET NULL,
    -- normalized capability tag, e.g. 'blog', 'ad_copy', 'seo', 'video_script'
    capability_tag text NOT NULL,
    score numeric(4,2) NOT NULL DEFAULT 5.0,   -- 0..10, higher = better
    sample_count integer NOT NULL DEFAULT 0,    -- how many outcomes fed this score
    last_outcome text,                          -- 'accepted' | 'rejected' | 'completed'
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now(),
    UNIQUE (agent_id, capability_tag)
);

CREATE INDEX IF NOT EXISTS idx_agent_capabilities_company
    ON agent_capabilities(company_id);

-- The hot path for future routing: "best agent for this tag in this company".
CREATE INDEX IF NOT EXISTS idx_agent_capabilities_lookup
    ON agent_capabilities(company_id, capability_tag, score DESC);
