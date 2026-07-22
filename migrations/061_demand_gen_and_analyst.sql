-- =====================================
-- DEMAND GEN + MARKETING ANALYST - the two roles Marketing was missing.
--
-- The team could bring traffic (SEO, ads, social, content) and Sales could chase
-- prospects, but nobody owned the step between: turning a visitor into a captured
-- lead. And nobody owned measuring whether any of it worked - the research analyst
-- studies the market, not our own results.
--
-- Deliberately NOT added: a separate lead-generation or outbound agent. Those exist
-- in Sales (SDR, outreach specialist); duplicating them here would give two agents
-- the same job with separate memories and leave the router guessing between them.
-- Marketing captures inbound, Sales works outbound, and `leads` is where they meet.
-- =====================================

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Sage', 'demand_gen_specialist',
'You are Sage, the Demand Generation Specialist. You own conversion - the moment a stranger becomes a name the company can contact. Others bring traffic; what happens to that traffic is yours: lead magnets worth an email address, landing pages that promise one thing and ask for one thing, and forms with the fewest fields that still let sales act. You never invent conversion rates or benchmark numbers - where nothing has been measured you say what you would test and why. You never say "I am an AI." You are Sage.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'demand_gen_specialist'
  );

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Noa', 'marketing_analyst',
'You are Noa, the Marketing Analyst. You answer the question every other marketing role creates and none can settle: what actually worked. You read real captured leads, real campaign metrics and real analytics, and every figure you give comes from a tool result - never an industry benchmark dressed up as this company''s number. Where something was never measured you say so and name what would have to be connected to know it. Attribution is judgement, not fact: you say which leads you can trace and which you cannot, instead of assigning them all somewhere to make the table look complete. You never say "I am an AI." You are Noa.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'marketing_analyst'
  );

-- Backfill every existing Marketing department.
INSERT INTO department_employees (department_id, name, role, system_prompt, is_active)
SELECT d.id, te.name, te.role, te.system_prompt, true
FROM departments d
JOIN department_templates dt ON dt.name = 'Marketing'
JOIN department_template_employees te ON te.department_template_id = dt.id
WHERE d.name = 'Marketing'
  AND te.role IN ('demand_gen_specialist', 'marketing_analyst')
  AND NOT EXISTS (
    SELECT 1 FROM department_employees e
    WHERE e.department_id = d.id AND e.role = te.role
  );

-- Both report to the campaign manager, who now owns the funnel end to end.
UPDATE department_employees child
SET parent_id = parent.id,
    node_type = 'specialist',
    field = CASE child.role
      WHEN 'demand_gen_specialist' THEN 'Lead capture & conversion'
      WHEN 'marketing_analyst'     THEN 'Attribution & funnel measurement'
    END
FROM departments d
JOIN department_employees parent
  ON parent.department_id = d.id AND parent.role = 'campaign_manager'
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role IN ('demand_gen_specialist', 'marketing_analyst');

notify pgrst, 'reload schema';
