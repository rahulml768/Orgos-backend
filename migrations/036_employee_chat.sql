-- Direct 1:1 chat sessions with department employees (Blake, Kai, etc.)
-- session_kind: 'alex' (default) | 'employee'

ALTER TABLE chat_sessions
    ADD COLUMN IF NOT EXISTS employee_id uuid REFERENCES department_employees(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS department_id uuid REFERENCES departments(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS session_kind text NOT NULL DEFAULT 'alex';

CREATE INDEX IF NOT EXISTS idx_chat_sessions_employee
    ON chat_sessions(company_id, employee_id)
    WHERE employee_id IS NOT NULL;
