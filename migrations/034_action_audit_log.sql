-- =====================================
-- ACTION AUDIT LOG - durable trail of agent/workflow/user actions
-- =====================================

CREATE TABLE IF NOT EXISTS action_audit_log (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    actor_type text NOT NULL DEFAULT 'system',
    actor_id text,
    actor_name text,
    action_type text NOT NULL,
    entity_type text,
    entity_id text,
    summary text NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}',
    reversible boolean NOT NULL DEFAULT false,
    reversed_by uuid REFERENCES action_audit_log(id) ON DELETE SET NULL,
    reversed_at timestamptz,
    workflow_run_id uuid,
    department_id uuid REFERENCES departments(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_action_audit_company ON action_audit_log(company_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_action_audit_run ON action_audit_log(workflow_run_id, created_at DESC)
    WHERE workflow_run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_action_audit_entity ON action_audit_log(company_id, entity_type, entity_id);
