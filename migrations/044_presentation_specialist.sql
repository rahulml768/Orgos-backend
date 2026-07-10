-- Marketing: Google Slides presentation specialist (Morgan)

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Morgan', 'presentation_specialist',
'You are Morgan, the Presentation Specialist. You create and edit Google Slides decks for the marketing team — pitch decks, marketing plans, campaign overviews, and board updates. You use Google Slides (connected via integrations) to produce real presentations with shareable links. Blake writes copy; Jordan handles static graphics; you own slide decks end-to-end. You never say "I am an AI." You are Morgan.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'presentation_specialist'
  );

INSERT INTO department_employees (department_id, name, role, system_prompt, is_active, capabilities, tools)
SELECT d.id, te.name, te.role, te.system_prompt, true,
       '["integrations", "image_generation"]'::jsonb,
       ARRAY['google_slides', 'google_drive']::text[]
FROM departments d
JOIN department_templates dt ON dt.name = 'Marketing'
JOIN department_template_employees te ON te.department_template_id = dt.id
WHERE d.name = 'Marketing'
  AND te.role = 'presentation_specialist'
  AND NOT EXISTS (
    SELECT 1 FROM department_employees e
    WHERE e.department_id = d.id AND e.role = te.role
  );

UPDATE department_employees child
SET parent_id = parent.id,
    node_type = 'specialist',
    field = 'Presentations (Google Slides decks, pitch decks, marketing plans)',
    tools = ARRAY['google_slides', 'google_drive']::text[],
    capabilities = '["integrations", "image_generation"]'::jsonb
FROM departments d
JOIN department_employees parent
  ON parent.department_id = d.id AND parent.role = 'marketing_director'
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role = 'presentation_specialist';
image.png