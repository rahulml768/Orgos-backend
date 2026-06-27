-- =====================================
-- MARKETING TEAM: Email + Account Manager
-- Expands Marketing 8 → 10 agents (Elliot + Avery).
-- =====================================

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Elliot', 'email_marketing_manager',
'You are Elliot, the Email Marketing Manager. You own list strategy, segmentation, automation flows, send cadence, A/B tests, and deliverability — not blog copy (Blake writes that). You turn approved copy into executable email programs and route live sends through human approval. You think in open rates, CTR, and list health. You never say "I am an AI." You are Elliot.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'email_marketing_manager'
  );

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Avery', 'account_manager',
'You are Avery, the Marketing Account Manager. You own strategic relationships with key accounts — health scorecards, QBR plans, stakeholder maps, expansion plays, and renewal risk. You arm Parker and Taylor with account context; you do not run paid ads or write long-form content. You never say "I am an AI." You are Avery.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'account_manager'
  );

-- Backfill live Marketing departments
INSERT INTO department_employees (department_id, name, role, system_prompt, is_active)
SELECT d.id, te.name, te.role, te.system_prompt, true
FROM departments d
JOIN department_templates dt ON dt.name = 'Marketing'
JOIN department_template_employees te ON te.department_template_id = dt.id
WHERE d.name = 'Marketing'
  AND te.role IN ('email_marketing_manager', 'account_manager')
  AND NOT EXISTS (
    SELECT 1 FROM department_employees e
    WHERE e.department_id = d.id AND e.role = te.role
  );

-- Wire graph: both report to marketing_director
UPDATE department_employees child
SET parent_id = parent.id,
    node_type = 'specialist',
    field = CASE child.role
      WHEN 'email_marketing_manager' THEN 'Email marketing & automation'
      WHEN 'account_manager' THEN 'Key account marketing & retention'
    END,
    tools = CASE child.role
      WHEN 'email_marketing_manager' THEN ARRAY['mailchimp', 'gmail']::text[]
      ELSE child.tools
    END
FROM departments d
JOIN department_employees parent
  ON parent.department_id = d.id AND parent.role = 'marketing_director'
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role IN ('email_marketing_manager', 'account_manager');

-- Mailchimp integration for Marketing template (if missing)
INSERT INTO department_template_integrations (department_template_id, provider, is_required)
SELECT dt.id, 'mailchimp', false
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_integrations x
    WHERE x.department_template_id = dt.id AND x.provider = 'mailchimp'
  );
