-- Company-wide guardrails: workflow runtime, spend caps, failure budget, monitoring toggles.
-- Per-campaign guardrails remain on campaigns.guardrails (Campaign Guardian).

ALTER TABLE companies
    ADD COLUMN IF NOT EXISTS guardrails jsonb NOT NULL DEFAULT '{}'::jsonb;

COMMENT ON COLUMN companies.guardrails IS
    'Org-wide limits: max_workflow_runtime_minutes, max_workflow_step_failures, '
    'max_paid_spend_inr, max_daily_paid_spend_inr, max_daily_agent_failures, '
    'monitoring_enabled, alert_stale_approval_hours';
