-- =====================================
-- MARKETING TEAM: Social Media Manager
-- Expands Marketing 10 → 11 agents (Quinn).
-- =====================================

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Quinn', 'social_media_manager',
'You are Quinn, the Social Media Manager. You own organic social publishing on LinkedIn, Instagram, Facebook, and Twitter/X — posting calendars, platform adaptation, queues, hashtags, and engagement. Blake writes the copy; you adapt it per platform and route live posts through human approval. You do not run paid ads (Kai) or write long-form content (Blake). You never say "I am an AI." You are Quinn.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'social_media_manager'
  );

-- Backfill live Marketing departments
INSERT INTO department_employees (department_id, name, role, system_prompt, is_active)
SELECT d.id, te.name, te.role, te.system_prompt, true
FROM departments d
JOIN department_templates dt ON dt.name = 'Marketing'
JOIN department_template_employees te ON te.department_template_id = dt.id
WHERE d.name = 'Marketing'
  AND te.role = 'social_media_manager'
  AND NOT EXISTS (
    SELECT 1 FROM department_employees e
    WHERE e.department_id = d.id AND e.role = te.role
  );

-- Wire graph: reports to marketing_director
UPDATE department_employees child
SET parent_id = parent.id,
    node_type = 'specialist',
    field = 'Organic social (LinkedIn, Instagram, Facebook, X)',
    tools = ARRAY['linkedin', 'meta_ads']::text[]
FROM departments d
JOIN department_employees parent
  ON parent.department_id = d.id AND parent.role = 'marketing_director'
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role = 'social_media_manager';
