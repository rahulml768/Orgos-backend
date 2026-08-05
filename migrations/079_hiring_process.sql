-- The hiring process a company actually runs, expressed against the canonical spine.
--
-- Until now every company hired the same way, because the pipeline WAS the process:
-- sourced → screened → interviewed → offer → hired. That ordering is sound - it is what
-- reporting, the adverse-impact audit, the stage guard and the careers page are all built
-- on - but it is not a process. One company runs a take-home before anyone talks to the
-- candidate; another runs three panels and a founder call; a third screens by phone and
-- makes an offer the same week. Asking all of them to describe that as "interviewed" loses
-- the thing they care most about.
--
-- So the spine stays and the steps move:
--
--   SPINE (fixed, ours)      sourced → screened → interviewed → offer → hired → onboarded
--   STEPS (theirs)           every step declares which spine stage it belongs to
--
-- A step is where the work happens ("Take-home", "Panel with the founders", "Reference
-- check"); the stage it declares is what every existing system continues to read. Three
-- interview rounds are three steps that all sit on `interviewed`, so time-to-hire, the
-- funnel and the audit keep meaning exactly what they meant before, while the board can
-- finally show a candidate as "waiting on the take-home" instead of "interviewed".
--
-- Two levels of ownership, for the two different lifetimes:
--
--   `hiring_processes`   the company's reusable process. Edited once, offered as the
--                        default the next time a role opens.
--   role_spec.hiring_process
--                        the SNAPSHOT attached to one requisition, taken when the owner
--                        confirms it. Editing the company default must not silently
--                        rewrite the process a candidate is already halfway through -
--                        that would move people between steps that never existed for
--                        them, and no report built on it could be corrected afterwards.

CREATE TABLE IF NOT EXISTS hiring_processes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name text NOT NULL,
    -- Which hires this process is written for. NULL = any track. A company that hires
    -- engineers and salespeople differently keeps two rows, not one process with
    -- branches nobody can read.
    hire_type text CHECK (hire_type IN ('human', 'agent', 'paid_external_agent')),
    department_id uuid REFERENCES departments(id) ON DELETE CASCADE,
    -- [{key, name, stage, owner, required, sla_days, interview:{mode, duration_minutes,
    --   panel, focus, scoring}}] - validated in HiringProcessService, not here, because
    -- the rule that matters (steps never run backwards along the spine) is an ordering
    -- constraint no CHECK can express against a jsonb array.
    steps jsonb NOT NULL DEFAULT '[]'::jsonb,
    is_default boolean NOT NULL DEFAULT false,
    created_by text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_hiring_processes_company
    ON hiring_processes(company_id);

-- One default per (company, hire_type). Enforced here rather than in the service: two
-- defaults is not a bug you notice, it is a bug where the next requisition silently picks
-- whichever row sorted first.
CREATE UNIQUE INDEX IF NOT EXISTS idx_hiring_processes_one_default
    ON hiring_processes(company_id, COALESCE(hire_type, ''), COALESCE(department_id::text, ''))
    WHERE is_default;

-- ── Where a candidate actually is ─────────────────────────────────────────────
-- `stage` still answers "how far along the spine" and nothing about it changes. These
-- answer "which of OUR steps" - the question a recruiter is really asking when they look
-- at the board, and the one a stage alone has never been able to answer.

ALTER TABLE candidates ADD COLUMN IF NOT EXISTS process_step_key text;
ALTER TABLE candidates ADD COLUMN IF NOT EXISTS process_step_index int;

CREATE INDEX IF NOT EXISTS idx_candidates_process_step
    ON candidates(requisition_id, process_step_key);
