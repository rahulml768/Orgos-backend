-- Department discussion channels (Slack-style team threads)

CREATE TABLE IF NOT EXISTS discussion_channels (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    department_id uuid REFERENCES departments(id) ON DELETE SET NULL,
    slug text NOT NULL,
    name text NOT NULL,
    created_at timestamptz DEFAULT now(),
    UNIQUE (company_id, slug)
);

CREATE TABLE IF NOT EXISTS discussion_messages (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    channel_id uuid NOT NULL REFERENCES discussion_channels(id) ON DELETE CASCADE,
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    sender_type text NOT NULL DEFAULT 'user',
    sender_name text NOT NULL,
    employee_id uuid REFERENCES department_employees(id) ON DELETE SET NULL,
    content text NOT NULL,
    created_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_discussion_channels_company
    ON discussion_channels(company_id);

CREATE INDEX IF NOT EXISTS idx_discussion_messages_channel
    ON discussion_messages(channel_id, created_at);
