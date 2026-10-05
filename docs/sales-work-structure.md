# Sales work ownership and recovery

Sales keeps its installed reporting structure: Dana chooses buyer fit, Jordan researches
accounts and public contacts, Casey owns first emails and replies, Morgan handles deals
and meetings, and Sam reports actual business pipeline numbers.

The daily prospect backlog previously selected the same three oldest rows even when
contact research had failed or Dana had deferred them. Lead work now persists in
`leads.qualification.sales_work`, alongside the existing qualification evidence. No
schema migration is required. Both work updates and Jordan's qualification writes retain
the other data. A work state never advances a business stage.

| Work state | Employee role | Next review |
| --- | --- | --- |
| `fit_deferred` | Dana / `sales_director` | 7 days |
| `contact_missing` | Jordan / `sales_development_rep` | 1, 2, 4, then 7 days per attempt |
| `outreach_pending` | Casey / `outreach_specialist` | 1 day |
| `outreach_blocked` | Casey / `outreach_specialist` | 1 day; delivery evidence must be reviewed |
| `contacted` | Casey / `outreach_specialist` | Existing reply, cooldown and stale-pipeline rules |

Each entry saves its reason, owner, review time, contact attempt count and next review.
Only due rows enter the backlog, with never-reviewed rows ahead of previously reviewed
ones. The existing three-account daily bound and local working hours remain in force.
Stale watchers respect a future review date. Failed work-state writes stop the handoff
and surface an error. Delivery claims with an ambiguous provider result are still not
automatically replayed, even after a review becomes due.

Dana must compare the workspace's documented core product against the prospect's product.
Sharing a B2B SaaS buyer segment or selling CRM software is insufficient evidence of
competition. Missing buyer-fit evidence remains a reason to wait. Previous administrative
work state is supplied without repeating an old judgment as fresh evidence.

Business reporting excludes leads labelled by the live-test scripts with a `self-test:`
source detail, their delivery receipts and their conversation queues. Audit rows remain
stored. Sam's pipeline review includes work ownership and blocking reasons. Weekly
review input also carries the next review date and the last stage reason, so a closed
record is not presented as a stuck deal and assigned research is not treated as unowned.
Weekly
backlog processing no longer labels already-known accounts as newly discovered leads.
Reply activity says "sent" only when the reply writer confirms direct delivery.

`SalesAutomationService.status` exposes inbound campaign and direct delivery status
separately. `configure(enabled=False)` disables both Orgos sending paths and retains the
sender, daily limit and unrelated guardrails. A failed company-policy write raises an
error. Enablement of an inbound campaign does not implicitly authorize direct delivery.
Already-running sends can finish; external provider sequences must be paused in their
provider. Default approval behavior for other workspaces and departments is retained.

## Validation on 5 October 2026

469 Sales, Alex, reply, scheduling and provider-recovery regression tests passed. These
include qualification preservation, fair queue ordering, retry bounds, watcher deferral,
business-only metrics and pausing both modes without losing other guardrails.

The live Zavorik workspace has seven stored leads, of which three are business records:
two researched accounts and one disqualified agency. Sam's real installed employee ran
`pipeline_health_review` successfully. Its deterministic pipeline counts and weekly
report exclude the four stopped test fixtures and report zero business emails sent.

The live Dana decision and Jordan public-contact research ran on the two existing
researched accounts. Both remain `contact_missing`, owned by Jordan, with an actual
lookup attempt and a persisted retry date. Neither had a usable public contact email.
This audit deliberately omitted email execution; it does not prove customer delivery.
The earlier connected-Gmail self-test receipt is documented separately in
[sales-direct-delivery.md](sales-direct-delivery.md).

Local evidence is retained under ignored `storage/sales-live-tests/structure-live.json`,
`production-sales_analyst.json` and `structure-regression.xml`. Runtime model judgments
remain fallible; selecting an account is not proof of purchase intent, qualification,
email deliverability or revenue.
