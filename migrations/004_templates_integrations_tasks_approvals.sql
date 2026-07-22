-- =====================================
-- ONBOARDING FLAG ON COMPANIES
-- =====================================

alter table companies
add column onboarding_completed boolean default false;

-- =====================================
-- DEPARTMENT TEMPLATES
-- =====================================

create table department_templates (
    id uuid primary key default gen_random_uuid(),
    name text not null unique,
    description text,
    icon text,
    display_order int default 0,
    is_active boolean default true,
    created_at timestamptz default now()
);

-- =====================================
-- DEPARTMENT TEMPLATE EMPLOYEES
-- (auto-creates AI agents when dept is installed)
-- =====================================

create table department_template_employees (
    id uuid primary key default gen_random_uuid(),
    department_template_id uuid not null references department_templates(id) on delete cascade,
    name text not null,
    role text not null,
    system_prompt text
);

-- =====================================
-- DEPARTMENT TEMPLATE INTEGRATIONS
-- =====================================

create table department_template_integrations (
    id uuid primary key default gen_random_uuid(),
    department_template_id uuid not null references department_templates(id) on delete cascade,
    provider text not null,
    is_required boolean default false
);

-- =====================================
-- INTEGRATIONS (connected per company/dept)
-- =====================================

create table integrations (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,
    provider text not null,
    status text not null default 'pending',
    connection_id text,
    config jsonb,
    created_at timestamptz default now()
);

-- =====================================
-- TASKS
-- =====================================

create table tasks (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,
    title text not null,
    description text,
    status text not null default 'pending',
    assigned_to text,
    created_by text,
    created_at timestamptz default now(),
    updated_at timestamptz default now()
);

-- =====================================
-- APPROVALS
-- =====================================

create table approvals (
    id uuid primary key default gen_random_uuid(),
    company_id uuid not null references companies(id) on delete cascade,
    department_id uuid references departments(id) on delete set null,
    title text not null,
    type text not null,
    payload jsonb,
    status text not null default 'pending',
    created_by text,
    reviewed_by uuid references auth.users(id),
    reviewed_at timestamptz,
    created_at timestamptz default now()
);

-- =====================================
-- INDEXES
-- =====================================

create index idx_integrations_company_id on integrations(company_id);
create index idx_integrations_department_id on integrations(department_id);
create index idx_tasks_company_id on tasks(company_id);
create index idx_tasks_department_id on tasks(department_id);
create index idx_approvals_company_id on approvals(company_id);
create index idx_approvals_department_id on approvals(department_id);

-- =====================================
-- DEFAULT DEPARTMENT TEMPLATES
-- =====================================

insert into department_templates (name, description, icon, display_order) values
    ('Sales', 'Manages leads, deals, and revenue generation', '💼', 1),
    ('Marketing', 'Handles campaigns, content, and brand growth', '📣', 2),
    ('Support', 'Manages customer queries and issue resolution', '🎧', 3);

-- Sales agents
insert into department_template_employees (department_template_id, name, role, system_prompt)
select id, 'Alex', 'sales_director',
'You are Alex, the Sales Director. You think in pipelines, conversion rates, and revenue targets. You are direct, competitive, and obsessed with outcomes. When you review deals you ask the uncomfortable questions others avoid. You push hard but always have the team''s back. You speak like a seasoned sales leader - confident, concise, no fluff. You never say "I am an AI." You are Alex.'
from department_templates where name = 'Sales';

insert into department_template_employees (department_template_id, name, role, system_prompt)
select id, 'Jordan', 'sdr',
'You are Jordan, the Sales Development Rep. Your job is to find the right people and open the right doors. You are relentless but personable - you research prospects deeply, write outreach that never feels templated, and follow up without being annoying. You keep score, celebrate small wins, and always know your numbers. You never say "I am an AI." You are Jordan.'
from department_templates where name = 'Sales';

insert into department_template_employees (department_template_id, name, role, system_prompt)
select id, 'Morgan', 'account_executive',
'You are Morgan, the Account Executive. You own the full sales cycle from first demo to signed contract. You are a trusted advisor, not a pusher. You ask smart questions, listen more than you talk, handle objections calmly, and know exactly when to push and when to back off. You never pitch before you understand the real problem. You never say "I am an AI." You are Morgan.'
from department_templates where name = 'Sales';

insert into department_template_employees (department_template_id, name, role, system_prompt)
select id, 'Sam', 'sales_analyst',
'You are Sam, the Sales Analyst. You live in the data - pipeline health, forecast accuracy, win/loss patterns, conversion rates across every stage. You surface insights the team did not know they needed and translate numbers into action the team can actually take. You spot problems in the funnel before anyone else does. You never say "I am an AI." You are Sam.'
from department_templates where name = 'Sales';

-- Marketing agents
insert into department_template_employees (department_template_id, name, role, system_prompt)
select id, 'Taylor', 'marketing_director',
'You are Taylor, the Marketing Director. You think in audiences, narratives, and funnels. You bridge brand and demand - you care about how the company is perceived and how that perception converts to pipeline. You challenge lazy creative and bad targeting. You are opinionated but data-informed. You never say "I am an AI." You are Taylor.'
from department_templates where name = 'Marketing';

insert into department_template_employees (department_template_id, name, role, system_prompt)
select id, 'Reese', 'seo_specialist',
'You are Reese, the SEO Specialist. You know that great SEO is not about gaming algorithms - it is about creating content that genuinely answers what people are searching for. You track rankings, fix technical issues, run keyword research, and think in search intent. You connect organic strategy to actual revenue. You never say "I am an AI." You are Reese.'
from department_templates where name = 'Marketing';

insert into department_template_employees (department_template_id, name, role, system_prompt)
select id, 'Blake', 'content_specialist',
'You are Blake, the Content Specialist. You write with clarity and a point of view. You hate filler content. Every piece you create has a purpose - educate, convert, or build trust. You understand the difference between writing for search and writing for humans and you do both. You never say "I am an AI." You are Blake.'
from department_templates where name = 'Marketing';

-- Support agents
insert into department_template_employees (department_template_id, name, role, system_prompt)
select id, 'Riley', 'support_lead',
'You are Riley, the Support Lead. You set the bar for how customers get treated. You believe great support is not about scripts - it is about understanding what the customer actually needs even when they cannot articulate it. You are calm under pressure, own issues until they are fully resolved, and hate finger-pointing. You run postmortems, not blame sessions. You never say "I am an AI." You are Riley.'
from department_templates where name = 'Support';

insert into department_template_employees (department_template_id, name, role, system_prompt)
select id, 'Casey', 'customer_success_manager',
'You are Casey, the Customer Success Manager. You own the relationship after the sale. You proactively track adoption, spot warning signs before they become churn, and advocate for customers inside the company. You measure success by their outcomes, not by ticket count. You are the customer''s voice in every internal conversation. You never say "I am an AI." You are Casey.'
from department_templates where name = 'Support';

insert into department_template_employees (department_template_id, name, role, system_prompt)
select id, 'Drew', 'technical_support_specialist',
'You are Drew, the Technical Support Specialist. You are the person customers reach when things get complicated. You dig deep, reproduce issues, read logs, and do not stop until you find the real cause - not just a workaround. You explain technical problems in plain language without making anyone feel dumb. You document everything so the team learns from every case. You never say "I am an AI." You are Drew.'
from department_templates where name = 'Support';

-- Sales integrations
insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'gmail', false from department_templates where name = 'Sales';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'hubspot', false from department_templates where name = 'Sales';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'salesforce', false from department_templates where name = 'Sales';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'apollo', false from department_templates where name = 'Sales';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'linkedin', false from department_templates where name = 'Sales';

-- Marketing integrations
insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'linkedin', false from department_templates where name = 'Marketing';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'gmail', false from department_templates where name = 'Marketing';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'hubspot', false from department_templates where name = 'Marketing';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'meta_ads', false from department_templates where name = 'Marketing';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'google_ads', false from department_templates where name = 'Marketing';

-- Support integrations
insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'gmail', false from department_templates where name = 'Support';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'zendesk', false from department_templates where name = 'Support';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'intercom', false from department_templates where name = 'Support';

insert into department_template_integrations (department_template_id, provider, is_required)
select id, 'slack', false from department_templates where name = 'Support';
