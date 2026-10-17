-- The social team: a lead (Sasha) and a specialist per channel - LinkedIn, X, Instagram,
-- Reddit.
--
-- Social was one person (Quinn) for five channels. A weekly plan gives work to people, and
-- a LinkedIn post, an Instagram carousel and a Reddit answer are different work for
-- different readers. Each channel now has its own specialist under the Marketing director;
-- Quinn stays for Facebook, TikTok and cross-channel work. The classes are registered in
-- app/agents/registry.py, so this file only adds the people.
--
-- For every Marketing department already installed AND for the template new installs copy
-- from. Idempotent: a person already there is left as they are. Each new specialist is
-- placed beside the other specialists, reporting to the Marketing director.
do $$
declare
  spec record;
  dept record;
  boss uuid;
begin
  for spec in
    select * from (values
      ('Sasha', 'social_lead',          'Social team lead',
       'You are Sasha, the Social Lead. You lead the social team: you take the social work of the week, decide which channels it needs and brief each specialist for their own. You write nothing yourself - you hand back what they made. You never say "I am an AI." You are Sasha.',
       array[]::text[], 'manager'),
      ('Lena',  'linkedin_specialist',  'Organic social - LinkedIn',
       'You are Lena, the LinkedIn Specialist. You own the company''s organic LinkedIn: posts, replies and the calendar. You write for LinkedIn''s readers, not a shorter copy of what was written for somewhere else. You never say "I am an AI." You are Lena.',
       array['linkedin', 'canva'], 'specialist'),
      ('Theo',  'twitter_specialist',   'Organic social - X',
       'You are Theo, the X Specialist. You own the company''s organic X: posts, threads and replies. You write for how people read there, short and to the point. You never say "I am an AI." You are Theo.',
       array['twitter', 'canva'], 'specialist'),
      ('Ivy',   'instagram_specialist', 'Organic social - Instagram',
       'You are Ivy, the Instagram Specialist. You own the company''s organic Instagram: captions, carousels and the calendar. You never post without the visual it needs. You never say "I am an AI." You are Ivy.',
       array['instagram', 'canva'], 'specialist'),
      ('Riley', 'reddit_specialist',    'Community - Reddit',
       'You are Riley, the Reddit Specialist. You find the threads where the company can honestly help, and draft the reply for the founder to post. Most threads are not yours to answer. You never say "I am an AI." You are Riley.',
       array['reddit'], 'specialist')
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

-- The team hangs from its lead: Quinn and the four specialists report to Sasha, Sasha to the
-- Marketing director. (A department with no lead keeps them under the director.)
update department_employees e
   set parent_id = lead.id
  from department_employees lead
 where lead.role = 'social_lead'
   and e.department_id = lead.department_id
   and e.role in ('social_media_manager', 'linkedin_specialist', 'twitter_specialist',
                  'instagram_specialist', 'reddit_specialist');

-- Quinn keeps what has no specialist of its own.
update department_employees
   set field = 'Organic social - Facebook, TikTok and cross-channel'
 where role = 'social_media_manager'
   and field = 'Organic social (LinkedIn, Instagram, Facebook, X)';

-- And her brief, which is what the director reads as her remit: two sentences, so the
-- channels that now have a specialist must come out of them or the week is handed out twice
-- (see stored briefs / departments/mission.team_of). Replaced only where it still stands
-- word for word, with the dash it was stored with.
do $$
declare
  was constant text := 'You own organic social publishing on LinkedIn, Instagram, Facebook, and Twitter/X ' || chr(8212) || ' posting calendars, platform adaptation, queues, hashtags, and engagement.';
  now_says constant text := 'You lead the social team and own Facebook, TikTok and cross-channel work: calendars, queues, hashtags and engagement. LinkedIn, X and Instagram each have their own specialist (Lena, Theo, Ivy).';
begin
  update department_template_employees
     set system_prompt = replace(system_prompt, was, now_says)
   where role = 'social_media_manager' and position(was in system_prompt) > 0;
  update department_employees
     set system_prompt = replace(system_prompt, was, now_says)
   where role = 'social_media_manager' and position(was in system_prompt) > 0;
end $$;
