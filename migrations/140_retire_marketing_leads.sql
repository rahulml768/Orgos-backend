-- Marketing without team leads. The content, SEO and social leads only passed work between
-- the director and the people who do it; the director now hands it to them directly.
-- Run once in the Supabase SQL editor. Safe to run again.
--
-- 1. Each lead's people report to their department's director instead.
update department_employees e
set parent_id = d.id
from department_employees l, department_employees d
where e.parent_id = l.id
  and l.role in ('content_lead', 'seo_lead', 'social_lead')
  and d.department_id = l.department_id
  and d.role = 'marketing_director';

-- 2. The leads stop working. Their rows stay (history, Activity, old chats still name them);
--    they are no longer installed, planned for, or handed work.
update department_employees
set is_active = false
where role in ('content_lead', 'seo_lead', 'social_lead')
  and is_active = true;
