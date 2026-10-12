-- The presentation specialist builds the deck herself: laid-out slides, a PDF and an
-- editable PowerPoint file. Her stored brief (044) still said she works in Google Slides
-- and hands back share links.
--
-- That brief is read twice: by her, as who she is, and by her director, as what she owns
-- (departments/mission.team_of shows a director the first two sentences of it). Measured on
-- the first weekly mission that gave her a deck, 12 Oct: the director wrote "Done when:
-- Google Slides deck with shareable link"; she built the deck - ten slides, PDF and PPTX -
-- and also asked the founder's approval to "create a Google Slides deck"; the delivery check
-- looked for the link, sent the step back, a second deck was built, and the founder was
-- told the step was stuck because "the work is not there to open", above two links to it.
-- Dry runs of the director's week over the same workspaces: shown the old brief, 4 decks
-- of 4 were asked for as a Google Slides link; shown this one, 3 of 3 as a PDF and an
-- editable PowerPoint file.
--
-- Only the two stale sentences are replaced, where they still stand word for word (with
-- the dash they were stored with, or the one 044 was written with). The employee's name
-- and the rest of the brief stay, and a brief somebody has rewritten is left alone.
-- Running it again changes nothing.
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
