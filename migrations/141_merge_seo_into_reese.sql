-- One SEO specialist again. Tess (technical SEO) and Kit (keyword and content SEO) were slices
-- of Reese's own tools; Reese does SEO whole, and Gia (GEO) stays its own person.
-- Run after 140 in the Supabase SQL editor. Safe to run again.

-- 1. Tess and Kit stop working. Their rows stay for history; nothing is planned for them now.
update department_employees
set is_active = false
where role in ('technical_seo_specialist', 'keyword_seo_specialist')
  and is_active = true;

-- 2. Reese's field and brief say she owns all of it (migration 129 had narrowed them).
update department_employees
set field = 'SEO - technical, keywords, rankings and links'
where role = 'seo_specialist'
  and field in ('SEO - rankings reports, links and local', 'SEO & organic search');

do $$
declare
  was constant text := 'You own rankings reports, link building and local presence; technical SEO and keyword and content SEO have their own specialists (Tess, Kit).';
  now_says constant text := 'You own organic search whole: technical SEO (crawling, indexing, speed, structured data), keyword research and the briefs articles are written from, rankings, links and local presence. Being cited by AI answer engines is Gia''s.';
begin
  update department_template_employees
     set system_prompt = replace(system_prompt, was, now_says)
   where role = 'seo_specialist' and position(was in system_prompt) > 0;
  update department_employees
     set system_prompt = replace(system_prompt, was, now_says)
   where role = 'seo_specialist' and position(was in system_prompt) > 0;
end $$;
