-- Human department authorities, RBAC permissions, two-stage approvals, scoped invitations

-- ── Permissions ─────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS permissions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    description text,
    created_at timestamptz DEFAULT now()
);

CREATE TABLE IF NOT EXISTS role_permissions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    role_id uuid NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id uuid NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
    created_at timestamptz DEFAULT now(),
    UNIQUE(role_id, permission_id)
);

INSERT INTO permissions (slug, name, description) VALUES
    ('team.invite', 'Invite team members', 'Send email invitations'),
    ('settings.company', 'Manage company settings', 'Edit company profile and guardrails'),
    ('integrations.manage', 'Manage integrations', 'Connect and configure integrations'),
    ('departments.view_all', 'View all departments', 'See every department in the workspace'),
    ('departments.view', 'View assigned department', 'See own department only'),
    ('approvals.review_ceo', 'Final CEO approval', 'Approve after department authority'),
    ('approvals.review_department', 'Department approval', 'First-line approval for department work'),
    ('chat.alex', 'Chat with Alex', 'Access Chief of Staff chat'),
    ('chat.employees', 'Chat with AI employees', 'Direct employee chat'),
    ('discussions.view', 'Department discussions', 'Team discussion channels'),
    ('workflows.manage', 'Manage workflows', 'Orchestrator and workflow editor'),
    ('dashboard.view', 'View dashboard', 'Company-wide dashboard')
ON CONFLICT (slug) DO NOTHING;

-- owner: all permissions
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
CROSS JOIN permissions p
WHERE r.name = 'owner'
ON CONFLICT DO NOTHING;

-- admin: all except nothing (full ops)
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
CROSS JOIN permissions p
WHERE r.name = 'admin'
ON CONFLICT DO NOTHING;

-- manager (department authority): scoped access
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
JOIN permissions p ON p.slug IN (
    'departments.view',
    'approvals.review_department',
    'chat.employees',
    'discussions.view',
    'dashboard.view'
)
WHERE r.name = 'manager'
ON CONFLICT DO NOTHING;

-- ── Department human authorities ────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS department_authorities (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users_profile(id) ON DELETE CASCADE,
    authority_type text NOT NULL DEFAULT 'head'
        CHECK (authority_type IN ('head', 'member')),
    is_active boolean NOT NULL DEFAULT true,
    invited_by uuid REFERENCES users_profile(id) ON DELETE SET NULL,
    created_at timestamptz DEFAULT now(),
    UNIQUE(company_id, department_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_dept_authorities_user ON department_authorities(user_id);
CREATE INDEX IF NOT EXISTS idx_dept_authorities_dept ON department_authorities(department_id);
CREATE INDEX IF NOT EXISTS idx_dept_authorities_company ON department_authorities(company_id);

-- ── Invitations: department scope + prefill ───────────────────────────────────

ALTER TABLE invitations
    ADD COLUMN IF NOT EXISTS department_id uuid REFERENCES departments(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS first_name text,
    ADD COLUMN IF NOT EXISTS last_name text,
    ADD COLUMN IF NOT EXISTS authority_type text DEFAULT 'head'
        CHECK (authority_type IN ('head', 'member'));

CREATE INDEX IF NOT EXISTS idx_invitations_department ON invitations(department_id);

-- invited_by may still point at auth.users on older DBs — drop so JWT user ids work
ALTER TABLE invitations DROP CONSTRAINT IF EXISTS invitations_invited_by_fkey;

-- ── Approvals: two-stage routing (dept authority → CEO) ─────────────────────

ALTER TABLE approvals
    ADD COLUMN IF NOT EXISTS approval_stage text NOT NULL DEFAULT 'ceo'
        CHECK (approval_stage IN ('department_authority', 'ceo', 'completed')),
    ADD COLUMN IF NOT EXISTS assigned_to_user_id uuid REFERENCES users_profile(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS reviewed_by_user_id uuid REFERENCES users_profile(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS revision_number int NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS parent_approval_id uuid REFERENCES approvals(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_approvals_assigned ON approvals(assigned_to_user_id);
CREATE INDEX IF NOT EXISTS idx_approvals_stage ON approvals(approval_stage);
