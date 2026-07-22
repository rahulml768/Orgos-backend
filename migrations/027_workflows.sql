-- =====================================
-- WORKFLOWS - dynamic templates + runnable instances (checkpoint-friendly state)
-- Templates live in DB (not hardcoded in executor). Runs store step outputs for resume.
-- =====================================

CREATE TABLE IF NOT EXISTS workflow_templates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    department_template_id uuid NOT NULL REFERENCES department_templates(id) ON DELETE CASCADE,
    slug text NOT NULL,
    name text NOT NULL,
    description text,
    definition jsonb NOT NULL,
    version int NOT NULL DEFAULT 1,
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now(),
    UNIQUE (department_template_id, slug)
);

CREATE INDEX IF NOT EXISTS idx_workflow_templates_dept_tpl
    ON workflow_templates(department_template_id);

CREATE TABLE IF NOT EXISTS workflow_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
    template_id uuid REFERENCES workflow_templates(id) ON DELETE SET NULL,
    template_slug text NOT NULL,
    template_version int NOT NULL DEFAULT 1,
    status text NOT NULL DEFAULT 'pending',
    current_step_index int NOT NULL DEFAULT 0,
    inputs jsonb NOT NULL DEFAULT '{}',
    state jsonb NOT NULL DEFAULT '{}',
    error text,
    started_by text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_workflow_runs_company ON workflow_runs(company_id);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_department ON workflow_runs(department_id);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_status ON workflow_runs(status);
