-- Quinn runs LinkedIn and X only, for now. Run after 143 in the Supabase SQL editor.
-- Safe to run again.
update department_employees set field = 'Organic social - LinkedIn and X'
 where role = 'social_media_manager'
   and field in ('Organic social - LinkedIn, X, Instagram, Facebook and TikTok',
                 'Organic social - Facebook, TikTok and cross-channel',
                 'Organic social (LinkedIn, Instagram, Facebook, X)');

do $$
declare
  now_says constant text := 'You own organic social on LinkedIn and X: writing the posts, calendars, queues, hashtags and engagement. Instagram, Facebook and TikTok are not run right now.';
  was_142 constant text := 'You own organic social on every channel - LinkedIn, X, Instagram, Facebook and TikTok: writing the posts, calendars, queues, hashtags and engagement.';
  was_128 constant text := 'You lead the social team and own Facebook, TikTok and cross-channel work: calendars, queues, hashtags and engagement. LinkedIn, X and Instagram each have their own specialist (Lena, Theo, Ivy).';
begin
  update department_template_employees
     set system_prompt = replace(replace(system_prompt, was_142, now_says), was_128, now_says)
   where role = 'social_media_manager';
  update department_employees
     set system_prompt = replace(replace(system_prompt, was_142, now_says), was_128, now_says)
   where role = 'social_media_manager';
end $$;
