-- =====================================
-- AGENT GRAPH - turns department_employees into executable agent nodes
-- Each employee becomes a node in a hierarchy: a director delegates to
-- specialists/managers (children), who can have their own children (e.g. an
-- Ads team lead over per-channel ad managers). All structure is data-driven -
-- the executor builds the graph from these rows at runtime, no hardcoding.
-- =====================================

alter table department_employees
    add column if not exists parent_id uuid references department_employees(id) on delete set null,
    add column if not exists node_type text default 'specialist',  -- director | manager | team_lead | specialist | analyst
    add column if not exists field text,                            -- specialization domain (e.g. "Meta paid social")
    add column if not exists tools text[];                          -- scoped capabilities/providers for this agent

create index if not exists idx_dept_employees_parent on department_employees(parent_id);
