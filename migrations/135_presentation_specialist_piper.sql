-- Marketing had two Morgans: the Research Analyst (023) and the Presentation Specialist (044)
-- were given the same name, so the org chart showed "Morgan" twice and "ask Morgan" meant
-- either. The Presentation Specialist becomes Piper - a name no other agent, template or the
-- temporary-agent name pool uses.
--
-- Only rows still called Morgan change: a workspace that already renamed its presentation
-- specialist keeps its own name. Safe to run more than once.

UPDATE department_template_employees
   SET name = 'Piper',
       system_prompt = replace(system_prompt, 'You are Morgan', 'You are Piper')
 WHERE role = 'presentation_specialist'
   AND name = 'Morgan';

UPDATE department_employees
   SET name = 'Piper',
       system_prompt = replace(system_prompt, 'You are Morgan', 'You are Piper')
 WHERE role = 'presentation_specialist'
   AND name = 'Morgan';
