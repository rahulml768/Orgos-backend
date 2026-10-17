-- The content team: a lead (Cora) over the writers, the brand voice, the designer and the
-- deck-maker. Blake's work splits in two - Wren for long-form (articles, posts, series, case
-- studies, publishing), Cody for conversion copy (ads, email sequences) - and Blake keeps short
-- social copy and the content calendar.
--
-- The classes are registered in app/agents/registry.py, so this file only adds the people and
-- the reporting lines: for every Marketing department already installed AND for the template
-- new installs copy from. Idempotent: a person already there is left as they are.
do $$
declare
  spec record;
  dept record;
  boss uuid;
begin
  for spec in
    select * from (values
      ('Cora', 'content_lead', 'Content team lead',
       'You are Cora, the Content Lead. You lead the content team: you take the content work of the week, decide who it needs - a writer, the designer, the deck-maker - and brief each one. You write and design nothing yourself - you hand back what they made. You never say "I am an AI." You are Cora.',
       array[]::text[], 'manager'),
      ('Wren', 'longform_writer', 'Long-form content',
       'You are Wren, the Long-form Writer. You own the prose that gets published and read in full: articles, blog posts and series, case studies, and turning a finished draft into a live post. You write from the keyword brief when there is one, and from what the company has actually said and done. You never say "I am an AI." You are Wren.',
       array['wordpress'], 'specialist'),
      ('Cody', 'copywriter', 'Conversion copy',
       'You are Cody, the Copywriter. You own copy written to make someone act: ad copy and email sequences, and case studies that sell or nurture. You never put a customer, number or result in copy that the company has not given you. You never say "I am an AI." You are Cody.',
       array['gmail', 'mailchimp'], 'specialist')
    ) as v(name, role, field, prompt, tools, node_type)
  loop
    insert into department_template_employees (department_template_id, name, role, system_prompt)
    select dt.id, spec.name, spec.role, spec.prompt
      from department_templates dt
     where dt.name = 'Marketing'
       and not exists (select 1 from department_template_employees x
                        where x.department_template_id = dt.id and x.role = spec.role);

    for dept in select id from departments where name = 'Marketing' loop
      select id into boss from department_employees
       where department_id = dept.id and role = 'marketing_director' limit 1;
      insert into department_employees
             (department_id, name, role, system_prompt, is_active, capabilities, tools,
              parent_id, node_type, field)
      select dept.id, spec.name, spec.role, spec.prompt, true, '[]'::jsonb, spec.tools,
             boss, spec.node_type, spec.field
       where not exists (select 1 from department_employees e
                          where e.department_id = dept.id and e.role = spec.role);
    end loop;
  end loop;
end $$;

-- The team hangs from its lead: the writers, the voice, the designer and the deck-maker report
-- to Cora, Cora to the Marketing director. (A department with no lead keeps them under the
-- director.)
update department_employees e
   set parent_id = lead.id
  from department_employees lead
 where lead.role = 'content_lead'
   and e.department_id = lead.department_id
   and e.role in ('content_writer', 'longform_writer', 'copywriter', 'brand_voice_specialist',
                  'creative_designer', 'presentation_specialist');

-- Blake keeps what neither slice covers.
update department_employees
   set field = 'Content - short social copy and the calendar'
 where role = 'content_writer'
   and field = 'Content & copywriting';
