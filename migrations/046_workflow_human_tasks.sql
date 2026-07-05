-- Link tasks to a paused workflow run/step, for the "human_task" workflow step kind
-- (a real teammate is assigned a manual step; the run resumes when they mark it done).

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS workflow_run_id uuid REFERENCES workflow_runs(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS workflow_step_id text;

CREATE INDEX IF NOT EXISTS idx_tasks_workflow_run ON tasks(workflow_run_id);
