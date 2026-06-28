-- Marketing content calendar (Buffer / Notion style slots)
-- Blake → draft copy | Quinn → schedule / publish

CREATE TABLE IF NOT EXISTS marketing_calendar_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    department_id uuid REFERENCES departments(id) ON DELETE SET NULL,
    title text NOT NULL,
    content_type text NOT NULL DEFAULT 'post',
    platform text,
    status text NOT NULL DEFAULT 'draft',
    scheduled_at timestamptz,
    published_at timestamptz,
    body text,
    author_name text,
    author_role text,
    workflow_run_id uuid,
    task_id uuid,
    approval_id uuid,
    metadata jsonb DEFAULT '{}',
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_mcal_company_scheduled
    ON marketing_calendar_items(company_id, scheduled_at);

CREATE INDEX IF NOT EXISTS idx_mcal_company_status
    ON marketing_calendar_items(company_id, status);
