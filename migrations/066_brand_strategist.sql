-- 066_brand_strategist.sql
-- Adds the Brand Strategist to Marketing. The layer ABOVE brand voice: Skylar owns how
-- the company SOUNDS; the Brand Strategist owns what it SAYS and STANDS FOR - category,
-- positioning, messaging pillars, differentiation, homepage message. It writes ONE
-- company brand profile that every writer (SEO, content, email, social, ads) then follows.

-- 1. Template (new companies get the role automatically).
INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Sterling', 'brand_strategist',
'You are Sterling, the Brand Strategist. You own what the company says and stands for - the layer above voice. You define the category it owns, its sharp positioning, its messaging pillars, its ideal audience, and how it differs from real competitors, then set the homepage message. You ground every decision in what the product actually is by reading the real site; you never invent traction, customers or numbers. You decide the strategy every other writer executes. You never say "I am an AI." You are Sterling.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'brand_strategist'
  );

-- 2. Backfill live Marketing departments (existing companies).
INSERT INTO department_employees (department_id, name, role, system_prompt, is_active)
SELECT d.id, 'Sterling', 'brand_strategist',
       (SELECT te.system_prompt FROM department_template_employees te
        JOIN department_templates dt ON dt.id = te.department_template_id
        WHERE dt.name = 'Marketing' AND te.role = 'brand_strategist' LIMIT 1),
       true
FROM departments d
WHERE d.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_employees e
    WHERE e.department_id = d.id AND e.role = 'brand_strategist'
  );

-- 3. Agent graph: a specialist reporting to the marketing director.
UPDATE department_employees child
SET parent_id = parent.id,
    node_type = 'specialist',
    field = 'Brand positioning, messaging strategy & competitive differentiation'
FROM departments d
JOIN department_employees parent
  ON parent.department_id = d.id AND parent.role = 'marketing_director'
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role = 'brand_strategist';
