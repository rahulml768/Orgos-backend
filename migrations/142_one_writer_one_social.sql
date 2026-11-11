-- One writer and one social media manager again, and email looks after existing customers.
-- Wren and Cody were slices of Blake; Lena, Theo and Ivy slices of Quinn; Avery's key-account
-- work goes to Elliot. Run after 141 in the Supabase SQL editor. Safe to run again.

-- 1. They stop working. Their rows stay for history; nothing is planned for them now.
update department_employees
set is_active = false
where role in ('longform_writer', 'copywriter', 'linkedin_specialist', 'twitter_specialist',
               'instagram_specialist', 'account_manager')
  and is_active = true;

-- 2. Blake, Quinn and Elliot own all of it (migrations 128 and 130 had narrowed them).
update department_employees set field = 'Content - articles, blog posts and copy'
 where role = 'content_writer' and field = 'Content - short social copy and the calendar';
update department_employees set field = 'Organic social - LinkedIn, X, Instagram, Facebook and TikTok'
 where role = 'social_media_manager' and field = 'Organic social - Facebook, TikTok and cross-channel';
update department_employees set field = 'Email marketing, automation and existing customers'
 where role = 'email_marketing_manager' and field = 'Email marketing & automation';

do $$
declare
  was constant text := 'You lead the social team and own Facebook, TikTok and cross-channel work: calendars, queues, hashtags and engagement. LinkedIn, X and Instagram each have their own specialist (Lena, Theo, Ivy).';
  now_says constant text := 'You own organic social on every channel - LinkedIn, X, Instagram, Facebook and TikTok: writing the posts, calendars, queues, hashtags and engagement.';
begin
  update department_template_employees
     set system_prompt = replace(system_prompt, was, now_says)
   where role = 'social_media_manager' and position(was in system_prompt) > 0;
  update department_employees
     set system_prompt = replace(system_prompt, was, now_says)
   where role = 'social_media_manager' and position(was in system_prompt) > 0;
end $$;
