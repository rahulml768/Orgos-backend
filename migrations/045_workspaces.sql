-- Shared task workspaces: link tasks ↔ chat sessions ↔ approvals

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS chat_session_id uuid REFERENCES chat_sessions(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'manual',
    ADD COLUMN IF NOT EXISTS workspace_status text NOT NULL DEFAULT 'active'
        CHECK (workspace_status IN ('active', 'done', 'archived'));

ALTER TABLE approvals
    ADD COLUMN IF NOT EXISTS task_id uuid REFERENCES tasks(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_tasks_chat_session ON tasks(chat_session_id);
CREATE INDEX IF NOT EXISTS idx_tasks_workspace_status ON tasks(company_id, workspace_status);
CREATE INDEX IF NOT EXISTS idx_approvals_task_id ON approvals(task_id);

-- Backfill: thread_id often holds the chat session id from Alex delegations
UPDATE tasks
SET chat_session_id = thread_id::uuid
WHERE chat_session_id IS NULL
  AND thread_id IS NOT NULL
  AND thread_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
