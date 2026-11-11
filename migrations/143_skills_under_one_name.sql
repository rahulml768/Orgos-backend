-- Marketing as twelve people. Five roles become another person's skill and work under their
-- name: Skylar (brand voice) as Sterling, Piper (decks) as Jordan, Kai (Meta ads), Logan (Google
-- ads) and Sage (landing pages) as Parker. Their machinery is unchanged; the founder meets one
-- person per job. Run after 142 in the Supabase SQL editor. Safe to run again.

update department_employees set name = 'Sterling'
 where role = 'brand_voice_specialist' and name = 'Skylar';
update department_employees set name = 'Jordan'
 where role = 'presentation_specialist' and name in ('Piper', 'Morgan');
update department_employees set name = 'Parker'
 where role in ('meta_ads_manager', 'google_ads_manager', 'demand_gen_specialist')
   and name in ('Kai', 'Logan', 'Sage');

-- The catalog new workspaces are installed from.
update department_template_employees set name = 'Sterling'
 where role = 'brand_voice_specialist' and name = 'Skylar';
update department_template_employees set name = 'Jordan'
 where role = 'presentation_specialist' and name in ('Piper', 'Morgan');
update department_template_employees set name = 'Parker'
 where role in ('meta_ads_manager', 'google_ads_manager', 'demand_gen_specialist')
   and name in ('Kai', 'Logan', 'Sage');

-- Their briefs open with "You are <old name>"; they answer to the new one.
update department_employees set system_prompt = replace(replace(system_prompt, 'You are Skylar', 'You are Sterling'), 'You are Skylar.', 'You are Sterling.')
 where role = 'brand_voice_specialist';
update department_employees set system_prompt = replace(system_prompt, 'You are Piper', 'You are Jordan')
 where role = 'presentation_specialist';
update department_employees set system_prompt = replace(replace(replace(system_prompt, 'You are Kai', 'You are Parker'), 'You are Logan', 'You are Parker'), 'You are Sage', 'You are Parker')
 where role in ('meta_ads_manager', 'google_ads_manager', 'demand_gen_specialist');
update department_template_employees set system_prompt = replace(system_prompt, 'You are Skylar', 'You are Sterling')
 where role = 'brand_voice_specialist';
update department_template_employees set system_prompt = replace(system_prompt, 'You are Piper', 'You are Jordan')
 where role = 'presentation_specialist';
update department_template_employees set system_prompt = replace(replace(replace(system_prompt, 'You are Kai', 'You are Parker'), 'You are Logan', 'You are Parker'), 'You are Sage', 'You are Parker')
 where role in ('meta_ads_manager', 'google_ads_manager', 'demand_gen_specialist');
