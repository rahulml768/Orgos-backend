-- Dynamic Team Formation - ephemeral agents and departments.
-- Rows created for a task carry is_temporary=true + a session_id so they can be
-- bulk-promoted (kept permanently) or bulk-discarded after the task completes.

ALTER TABLE departments
    ADD COLUMN IF NOT EXISTS is_temporary boolean DEFAULT false,
    ADD COLUMN IF NOT EXISTS ephemeral_session_id text;

ALTER TABLE department_employees
    ADD COLUMN IF NOT EXISTS is_temporary boolean DEFAULT false,
    ADD COLUMN IF NOT EXISTS ephemeral_session_id text;

-- Fast cleanup / promotion queries.
CREATE INDEX IF NOT EXISTS idx_departments_ephemeral
    ON departments(ephemeral_session_id) WHERE is_temporary = true;

CREATE INDEX IF NOT EXISTS idx_employees_ephemeral
    ON department_employees(ephemeral_session_id) WHERE is_temporary = true;
