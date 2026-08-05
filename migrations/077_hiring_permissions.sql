-- Permissions for the hiring pipeline.
--
-- Every hiring endpoint has until now been gated on one question: are you a member of
-- this workspace. That was survivable when the board only moved candidates between
-- columns. It stopped being survivable when the same router grew the ability to destroy
-- a person's data irreversibly, sweep the whole pool, read demographic breakdowns of the
-- workforce, and change what the company's public website says.
--
-- The split below is by CONSEQUENCE, not by seniority - which is why there are six slugs
-- rather than a "hiring admin" flag:
--
--   view        reading the board. Includes résumés and contact details, which is why it
--               is a permission at all and not simply open to the workspace.
--   interview   the one thing a panel member must do - file an assessment - without the
--               power to make an offer on the strength of it.
--   manage      moving the pipeline: sourcing, screening, offers, interview kits.
--   publish     changes what strangers can read on the company's website.
--   deploy      creates an employee, or starts paying a vendor. Money and capability.
--   audit       demographic breakdowns of who the screen selects.
--   erase       irreversible destruction of personal data, one row or in bulk.
--
-- Owner and admin bypass all of this through `is_full_access` in RbacService; the grants
-- below are written for them anyway, so the tables tell the whole story rather than
-- relying on a constant in the code to explain a gap.

INSERT INTO permissions (slug, name, description) VALUES
    ('hiring.view', 'View hiring',
     'See requisitions, candidates, résumés and reporting'),
    ('hiring.interview', 'Interview candidates',
     'File interview feedback and read the interview kit'),
    ('hiring.manage', 'Manage hiring',
     'Open requisitions, source, screen, interview and make offers'),
    ('hiring.publish', 'Publish roles',
     'Put roles on the public careers page and take them down'),
    ('hiring.deploy', 'Deploy hires',
     'Deploy and onboard a hire, and manage paid external agents'),
    ('hiring.audit', 'Hiring compliance',
     'Read the adverse-impact audit and the retention position'),
    ('hiring.data.erase', 'Erase candidate data',
     'Irreversibly destroy candidate personal data, individually or in bulk')
ON CONFLICT (slug) DO NOTHING;

-- ── Grants ──────────────────────────────────────────────────────────────────

-- owner and admin: everything, including anything added before this migration ran.
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
CROSS JOIN permissions p
WHERE r.name IN ('owner', 'admin')
ON CONFLICT DO NOTHING;

-- manager: runs hiring day to day, including putting a role on the careers page.
-- Deliberately WITHOUT deploy, audit or erase: creating an employee, reading demographic
-- breakdowns and destroying someone's record are decisions that should sit with the
-- people who answer for them.
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
JOIN permissions p ON p.slug IN (
    'hiring.view',
    'hiring.interview',
    'hiring.manage',
    'hiring.publish'
)
WHERE r.name = 'manager'
ON CONFLICT DO NOTHING;

-- member: read the board and file feedback on people they interview.
--
-- This grant exists to avoid locking existing users out of a page they can use today.
-- It is the loosest defensible default, not a recommendation: a workspace that treats
-- candidate contact details and résumés as need-to-know should revoke 'hiring.view'
-- from member, and nothing else has to change.
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
JOIN permissions p ON p.slug IN (
    'hiring.view',
    'hiring.interview'
)
WHERE r.name = 'member'
ON CONFLICT DO NOTHING;
