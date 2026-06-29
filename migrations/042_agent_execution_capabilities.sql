-- Per-agent execution capabilities (e.g. ["shell"]).
-- Decided dynamically by the persona generator at agent-creation time from the
-- actual task — so an agent of ANY domain (smart-contract auditor, 3D animator,
-- bioinformatics, game dev, …) gets code/command execution when its work needs
-- it, without relying on a hardcoded keyword list. Empty = no execution tools.

ALTER TABLE department_employees
    ADD COLUMN IF NOT EXISTS capabilities jsonb DEFAULT '[]'::jsonb;
