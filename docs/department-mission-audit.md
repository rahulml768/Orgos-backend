# Department mission audit — 6 October 2026 (Asia/Kolkata)

Marketing and Sales have director-led mission planning and delegated employee execution.
Local runs produced real employee work against the production database, and a separate
database probe verified recovery. The original Marketing deliverable remained incomplete;
a fresh director-selected Marketing step passed after the planning format fix. These results do not
establish that the new code is deployed or that its scheduler runs.

The [mission service](../app/services/departments/mission.py) turns a director's weekly
decision into a mission and dated work for installed specialists, each with a completion
condition. It holds work awaiting a connection or decision and avoids duplicating Sales
standing jobs. [Marketing](../app/services/departments/marketing.py) and the
[Sales weekly review](../app/services/departments/weekly.py) persist the resulting plan.
The [initiative runner](../app/services/company/initiative_runner.py) claims due steps,
hands each to Alex and its department director, and collects delegated specialists' work.
The department chooses the work; code enforces dates, dependencies, caps and approval
boundaries. Mission execution prepares work under restricted tools.

Returned work is checked against the saved brief and its completion condition. An
unsupported completion claim gets one correction. `stopped_short` sends unfinished work
back to the team; `could_not` records an actual external dependency. A failed or malformed
delivery check cannot certify completion, and a blocked correction retains both runs'
artifacts and the actual reason it stopped.

The [receipt store](../app/services/company/initiative_step_receipts.py) saves output
before completing a claimed step, using the existing `department_signals` table from
migration 124. Receipts progress through `prepared`, `committed`, and `reported`, or become
`superseded`. Company and claim timestamps fence status writes. The receipt's database
creation time identifies a completion whose acknowledgement was interrupted. Recovery
reuses saved output rather than rerunning employees, rotates failed report attempts,
and keeps another department's due work moving. Paused and temporary departments are
excluded from new execution. Test receipts are excluded from production recovery.

[Digest delivery](../app/services/social/digest_delivery.py) uses the receipt ID as the
chat message ID. Sequential retries reuse that message; concurrent insert losers skip
notification fan-out. An offline two-thread probe produced one chat, email call,
WhatsApp call and briefing save. These channel calls were mocked.

| Evidence | Observed result | Scope |
| --- | --- | --- |
| [Recovery probe](../storage/mission-live-tests/recovery-97a7c4f17f.json) | All 15 checks passed: a failed status write retained prepared work, a report outage retained committed work, recovery reported unchanged output once, and no employee reran. | Live database, local code, explicitly simulated employee output and local report capture. |
| [Sales employee probe](../storage/mission-live-tests/sales-93999486cb.json) | Director selected qualification work; the specialist executed and returned artifacts. The original run was blocked because the checker added a contact-email requirement absent from the brief. Acceptance revalidation of the same output now returns `the_work`. | Real models and database; the recheck did not rerun workers or change the persisted blocked status. |
| [Marketing employee probe](../storage/mission-live-tests/marketing-3596be4f40.json) | Director selected market research; the specialist executed and produced files. Acceptance revalidation still returns `part`: the required PDF/Doc brief is missing. | Real models and database; recorded outcome remains blocked. |
| [Fresh Marketing mission probe](../storage/mission-live-tests/marketing-640ffdff4d.json) | Director chose a blog draft with full Markdown as its completion criterion, delegated to the installed content writer, and returned verified work. Outcome `done`; result persisted and test fixture retired. | Local current code, real models and production DB; one director-selected due step, external delivery disabled, no deployed scheduler proof. |
| [Comparison identity recheck](../storage/mission-live-tests/identity-b1c2b410a6.json) | All six checks passed: the stored tenant domain and AI product facts identify Zavorik, its name was not searched, unrelated directory data was excluded, and requested options were retained. | Installed analyst tool path, real models/search and production DB reads; structured engine output captured locally without publishing or memory writes. |

The original interrupted [Marketing probe](../storage/mission-live-tests/marketing-e6bc02d0c2.json)
was reconciled as blocked and retired. All labelled probe initiatives were dropped after
testing. An initial workspace inspection found an ordinary Sales mission held as
`live_test_hold`; a later inspection found that plan absent. The
[current workspace snapshot](../storage/mission-live-tests/workspace-current.json),
checked at 03:10 IST on 6 October, records no active plans; its latest Sales weekly
signal is `done` but has no initiative ID, mission or work. This audit did not activate
the earlier held mission. A completed weekly signal does not prove a saved mission exists.

The Marketing research also exposed a same-name identity error: public lookup could
substitute an unrelated company for the workspace itself. The repair pins its own-company
comparison row to stored workspace profile, site knowledge and domain. The narrow live
identity recheck passed. It does not complete the earlier Marketing mission or replace
its original failed artifact. The complete recheck report contained none of the earlier
Paris or PR-agency claims. Own-company rows use conservative stored-profile output;
the recheck does not certify the completeness of the competitor's comparison row.

The [Sales runtime log](../storage/mission-live-tests/sales-current.log) records Gemini
HTTP 402 from depleted credits and attempts to continue through fallback providers.
Fallback was exercised; the billing issue was not resolved by these changes.

The selected mission, failure, delegation and notification regression suite passed
346 tests. Identity and outbound-boundary regressions also passed. No test here proves public delivery, authenticated
production HTTP execution, or deployed heartbeat pickup of the new code. Probe approvals
and outbound actions were disabled, and reports were captured locally. A crash before
the returned output is durably saved can still require reclaiming and rerunning its step.
The evidence retains original failed outcomes and separately records acceptance
revalidation; successful revalidation does not overwrite an original failed run.

The shared weekly planning prompt now requires achievable native report formats for
self-planned writing while preserving explicit human format requests. Delivery checks
also read available tenant-owned report contents instead of depending only on filenames.
The fresh Marketing test confirms that this planning and execution path produced readable
work. The public Render backend `/health` responded successfully during read-only checks,
but it exposes no deployed commit for these uncommitted changes. `/health/renderer` reported
`renderer=false`. Those HTTP checks do not establish execution of the new worker code.
