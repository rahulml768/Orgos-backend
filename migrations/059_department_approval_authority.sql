-- =====================================
-- DELEGATED APPROVAL AUTHORITY — how far a department head can decide alone.
--
-- Until now a department authority's approval always escalated to the CEO, so a
-- human head reduced the CEO's thinking but not their clicking: every decision
-- still landed on one desk. This lets each department carry its own limit, so the
-- CEO only sees what genuinely needs them — money and high-risk actions.
--
-- Shape: {"max_risk": "low|medium|high", "max_amount": <number>}
--   max_risk   — highest risk level the head may finalise (default medium)
--   max_amount — spend the head may finalise; 0 means any spend goes to the CEO
-- Empty {} keeps the safe defaults below.
-- =====================================



alter table departments
    add column if not exists approval_authority jsonb not null default '{}'::jsonb;

notify pgrst, 'reload schema';
