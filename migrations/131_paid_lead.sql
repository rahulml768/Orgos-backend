-- Parker, the campaign manager, leads the paid and campaign team: Kai (Meta ads) and Logan
-- (Google Ads) already reported to her; Sage (landing pages and conversion) and Elliot (email)
-- now do too, so the Marketing director plans the team through her instead of person by person.
--
-- No one is added; only reporting lines change, and only in departments that have a campaign
-- manager. Idempotent.
update department_employees e
   set parent_id = lead.id
  from department_employees lead
 where lead.role = 'campaign_manager'
   and e.department_id = lead.department_id
   and e.role in ('demand_gen_specialist', 'email_marketing_manager');
