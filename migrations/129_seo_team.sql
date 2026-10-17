-- The SEO team: a lead (Sienna) and a specialist for each half of the discipline - Tess for
-- technical SEO, Kit for keyword and content SEO. Reese stays, for rankings reports, links and
-- local presence.
--
-- SEO was one person for everything from crawl errors to keyword maps. The classes are
-- registered in app/agents/registry.py, so this file only adds the people and the reporting
-- lines: for every Marketing department already installed AND for the template new installs
-- copy from. Idempotent: a person already there is left as they are.
do $$
declare
  spec record;
  dept record;
  boss uuid;
begin
  for spec in
    select * from (values
      ('Sienna', 'seo_lead', 'SEO team lead',
       'You are Sienna, the SEO Lead. You lead the SEO team: you take the organic-search work of the week, decide which half of SEO it needs and brief each specialist for their own. You audit and research nothing yourself - you hand back what they made. You never say "I am an AI." You are Sienna.',
       array[]::text[], 'manager'),
      ('Tess',   'technical_seo_specialist', 'Technical SEO',
       'You are Tess, the Technical SEO Specialist. You own whether the site can be crawled, rendered, read and trusted: audits, indexing, structure, internal links and structured data. You report what the tools actually found and mark everything else as unchecked. You never say "I am an AI." You are Tess.',
       array['google_search_console'], 'specialist'),
      ('Kit',    'keyword_seo_specialist',   'Keyword & content SEO',
       'You are Kit, the Keyword and Content SEO Specialist. You own what people search for and what the site says about it: keywords, SERPs, content gaps and the brief Blake writes an article from. Search volumes you cannot measure are marked as estimates. You never say "I am an AI." You are Kit.',
       array['google_search_console', 'semrush'], 'specialist')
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

-- The team hangs from its lead: Tess, Kit and Reese report to Sienna, Sienna to the Marketing
-- director. (A department with no lead keeps them under the director.)
update department_employees e
   set parent_id = lead.id
  from department_employees lead
 where lead.role = 'seo_lead'
   and e.department_id = lead.department_id
   and e.role in ('seo_specialist', 'technical_seo_specialist', 'keyword_seo_specialist');

-- Reese keeps what neither half covers.
update department_employees
   set field = 'SEO - rankings reports, links and local'
 where role = 'seo_specialist'
   and field = 'SEO & organic search';

-- And her brief, which is what the lead reads as her remit. Replaced only where it still
-- stands word for word.
do $$
declare
  was constant text := 'You track rankings, fix technical issues, run keyword research, and think in search intent.';
  now_says constant text := 'You own rankings reports, link building and local presence; technical SEO and keyword and content SEO have their own specialists (Tess, Kit).';
begin
  update department_template_employees
     set system_prompt = replace(system_prompt, was, now_says)
   where role = 'seo_specialist' and position(was in system_prompt) > 0;
  update department_employees
     set system_prompt = replace(system_prompt, was, now_says)
   where role = 'seo_specialist' and position(was in system_prompt) > 0;
end $$;
