-- Invite a human as a specific role that exists in the department (not just a
-- manager/head). NULL department_role + authority_type='head' == department manager.

ALTER TABLE invitations
    ADD COLUMN IF NOT EXISTS department_role text;

ALTER TABLE department_authorities
    ADD COLUMN IF NOT EXISTS department_role text;
