-- Human-task enhancements: estimated time, AI-assist tracking, reminder throttle.

ALTER TABLE tasks
    ADD COLUMN IF NOT EXISTS estimated_minutes int,
    ADD COLUMN IF NOT EXISTS used_ai_assistance boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS last_reminded_at timestamptz;
