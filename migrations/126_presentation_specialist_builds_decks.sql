
do $$
declare
  now_says constant text := 'You build the company''s slide decks - pitch decks, marketing plans, campaign overviews, board updates - from its own records. Each deck is handed back here as slide previews, a PDF and an editable PowerPoint file; no outside app is needed.';
  said_end constant text := ' You use Google Slides (connected via integrations) to produce real presentations with shareable links.';
  said_starts constant text[] := array[
    'You create and edit Google Slides decks for the marketing team ' || chr(8212) || ' pitch decks, marketing plans, campaign overviews, and board updates.',
    'You create and edit Google Slides decks for the marketing team - pitch decks, marketing plans, campaign overviews, and board updates.'];
  said_start text;
begin
  foreach said_start in array said_starts loop
    -- the Marketing template: every department installed from now on
    update department_template_employees
       set system_prompt = replace(system_prompt, said_start || said_end, now_says)
     where role = 'presentation_specialist'
       and position(said_start || said_end in system_prompt) > 0;
    -- and everyone already installed
    update department_employees
       set system_prompt = replace(system_prompt, said_start || said_end, now_says)
     where role = 'presentation_specialist'
       and position(said_start || said_end in system_prompt) > 0;
  end loop;
end $$;

-- Her line in a director's roster, where 044 set it.
update department_employees
   set field = 'Presentations (slide decks: pitch decks, marketing plans, campaign overviews)'
 where role = 'presentation_specialist'
   and field = 'Presentations (Google Slides decks, pitch decks, marketing plans)';
