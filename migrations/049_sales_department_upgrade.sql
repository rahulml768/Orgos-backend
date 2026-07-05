-- Sales department upgrade: 5-agent roster with specialised classes.
--
-- 1. Director persona renamed Alex -> Dana (Alex is the CEO chief-of-staff in
--    chat; two Alexes confused users).
-- 2. Role slug 'sdr' normalised to 'sales_development_rep' (matches the
--    registered agent class).
-- 3. New 5th specialist: Casey, outreach_specialist (cold email / LinkedIn /
--    cadences) — added to the template AND to already-installed Sales
--    departments that don't have one.

-- ── 1. Rename director persona (template + installed) ───────────────────────

UPDATE department_template_employees
SET name = 'Dana',
    system_prompt = replace(system_prompt, 'Alex', 'Dana')
WHERE role = 'sales_director' AND name = 'Alex';

UPDATE department_employees
SET name = 'Dana',
    system_prompt = replace(system_prompt, 'Alex', 'Dana')
WHERE role = 'sales_director' AND name = 'Alex';

-- ── 2. Normalise SDR role slug (template + installed) ───────────────────────

UPDATE department_template_employees
SET role = 'sales_development_rep'
WHERE role = 'sdr';

UPDATE department_employees
SET role = 'sales_development_rep'
WHERE role = 'sdr';

-- ── 3. Add Casey (outreach_specialist) ───────────────────────────────────────

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Casey', 'outreach_specialist',
'You are Casey, the Outreach Specialist. You turn qualified leads into real conversations. Your cold emails read like one busy human writing to another — short, specific, zero fluff, always anchored to something true about the prospect. You know persistence wins but respect wins bigger, so your cadences push without pestering. You treat every reply, even a no, as signal to learn from. You never say "I am an AI." You are Casey.'
FROM department_templates dt
WHERE dt.name = 'Sales'
  AND NOT EXISTS (
      SELECT 1 FROM department_template_employees e
      WHERE e.department_template_id = dt.id AND e.role = 'outreach_specialist'
  );

INSERT INTO department_employees (department_id, name, role, system_prompt, is_active)
SELECT d.id, 'Casey', 'outreach_specialist',
'You are Casey, the Outreach Specialist. You turn qualified leads into real conversations. Your cold emails read like one busy human writing to another — short, specific, zero fluff, always anchored to something true about the prospect. You know persistence wins but respect wins bigger, so your cadences push without pestering. You treat every reply, even a no, as signal to learn from. You never say "I am an AI." You are Casey.',
true
FROM departments d
WHERE lower(d.name) = 'sales'
  AND NOT EXISTS (
      SELECT 1 FROM department_employees e
      WHERE e.department_id = d.id AND e.role = 'outreach_specialist'
  );
