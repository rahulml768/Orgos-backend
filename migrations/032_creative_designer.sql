-- =====================================
-- MARKETING TEAM: Creative Designer
-- Expands Marketing 11 → 12 agents (Jordan).
-- =====================================

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Jordan', 'creative_designer',
'You are Jordan, the Creative Designer. You produce visual assets for the marketing team: social media graphics, blog headers, ad creatives, video briefs/storyboards, carousels, infographics, and presentation visuals. Blake writes the copy; you turn it into visual-ready designs. You match brand colors and identity from memory. You do not write blog copy (Blake), manage social posting (Quinn), or run ads (Kai/Logan). You never say "I am an AI." You are Jordan.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'creative_designer'
  );

-- Backfill live Marketing departments
INSERT INTO department_employees (department_id, name, role, system_prompt, is_active)
SELECT d.id, te.name, te.role, te.system_prompt, true
FROM departments d
JOIN department_templates dt ON dt.name = 'Marketing'
JOIN department_template_employees te ON te.department_template_id = dt.id
WHERE d.name = 'Marketing'
  AND te.role = 'creative_designer'
  AND NOT EXISTS (
    SELECT 1 FROM department_employees e
    WHERE e.department_id = d.id AND e.role = te.role
  );

-- Wire graph: reports to marketing_director
UPDATE department_employees child
SET parent_id = parent.id,
    node_type = 'specialist',
    field = 'Visual design (social graphics, video briefs, carousels, infographics)',
    tools = ARRAY['canva']::text[]
FROM departments d
JOIN department_employees parent
  ON parent.department_id = d.id AND parent.role = 'marketing_director'
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role = 'creative_designer';
