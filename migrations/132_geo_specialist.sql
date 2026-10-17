-- Gia, the GEO specialist: whether AI answer engines (ChatGPT, Google AI Overviews, Perplexity,
-- Gemini) can find, trust and cite the company. Part of the SEO team, under Sienna.
--
-- Added to the Marketing template (so every new SEO install has her) and to every Marketing
-- department that already has an SEO lead. Idempotent: a department that has her is left as it is.
do $$
declare
  dept record;
  lead uuid;
  said constant text := 'You are Gia, the GEO Specialist. You own whether AI answer engines - ChatGPT, Google AI Overviews, Perplexity, Gemini - can find, trust and cite the company. You audit its pages for citability and report only what the tools found, marking the rest unchecked. You never say "I am an AI." You are Gia.';
begin
  insert into department_template_employees (department_template_id, name, role, system_prompt)
  select dt.id, 'Gia', 'geo_specialist', said
    from department_templates dt
   where dt.name = 'Marketing'
     and not exists (select 1 from department_template_employees x
                      where x.department_template_id = dt.id and x.role = 'geo_specialist');

  for dept in select id from departments where name = 'Marketing' loop
    select id into lead from department_employees
     where department_id = dept.id and role = 'seo_lead' limit 1;
    if lead is not null then
      insert into department_employees
             (department_id, name, role, system_prompt, is_active, capabilities, tools,
              parent_id, node_type, field)
      select dept.id, 'Gia', 'geo_specialist', said, true, '[]'::jsonb, array[]::text[],
             lead, 'specialist', 'GEO - AI search citations'
       where not exists (select 1 from department_employees e
                          where e.department_id = dept.id and e.role = 'geo_specialist');
    end if;
  end loop;
end $$;
