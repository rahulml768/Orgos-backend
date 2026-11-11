-- More activity actions: onboarding finished and the Marketing playbook being prepared.
-- Run after 137. Safe to run again.
alter type activity_action add value if not exists 'onboarding_completed';
alter type activity_action add value if not exists 'playbook_started';
alter type activity_action add value if not exists 'playbook_ready';
alter type activity_action add value if not exists 'playbook_failed';
