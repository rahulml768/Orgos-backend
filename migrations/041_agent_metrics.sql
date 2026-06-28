-- Agent Metrics & Token Budget
-- Tracks per-agent LLM call counts, token usage, and cost per calendar day.
-- company_token_budgets lets each company set monthly spend/token limits.

-- Daily rollup per (agent, date, model).  INSERT…ON CONFLICT increments counters.
CREATE TABLE IF NOT EXISTS agent_metrics (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid        NOT NULL REFERENCES companies(id)           ON DELETE CASCADE,
    agent_id        uuid        REFERENCES department_employees(id)         ON DELETE SET NULL,
    department_id   uuid        REFERENCES departments(id)                  ON DELETE SET NULL,
    date            date        NOT NULL DEFAULT CURRENT_DATE,
    model           text        NOT NULL DEFAULT 'llama-3.3-70b-versatile',
    llm_calls       integer     NOT NULL DEFAULT 0,
    prompt_tokens   integer     NOT NULL DEFAULT 0,
    completion_tokens integer   NOT NULL DEFAULT 0,
    total_tokens    integer     NOT NULL DEFAULT 0,
    cost_usd        numeric(10,6) NOT NULL DEFAULT 0,
    tasks_started   integer     NOT NULL DEFAULT 0,
    tasks_completed integer     NOT NULL DEFAULT 0,
    tasks_rejected  integer     NOT NULL DEFAULT 0,
    UNIQUE (agent_id, date, model)
);

-- Fast company-level roll-ups (dashboard, budget check).
CREATE INDEX IF NOT EXISTS idx_agent_metrics_company_date
    ON agent_metrics(company_id, date DESC);

CREATE INDEX IF NOT EXISTS idx_agent_metrics_agent_date
    ON agent_metrics(agent_id, date DESC);

-- Per-company monthly budget config.
CREATE TABLE IF NOT EXISTS company_token_budgets (
    id                      uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id              uuid        NOT NULL REFERENCES companies(id) ON DELETE CASCADE UNIQUE,
    monthly_token_limit     bigint,                  -- NULL = unlimited
    monthly_cost_limit_usd  numeric(10,2),           -- NULL = unlimited
    alert_threshold_pct     integer     NOT NULL DEFAULT 80,
    created_at              timestamptz DEFAULT now(),
    updated_at              timestamptz DEFAULT now()
);
