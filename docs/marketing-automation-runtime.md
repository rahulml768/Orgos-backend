# Marketing automation on Windows

`scripts/install-marketing-automation.ps1 -CompanyId <workspace UUID>` registers
a per-user Windows task, starts its first pass, and repeats every 30 minutes.
The task also starts at sign-in and catches up after missed runs. The PC must be
awake, online and signed in; this setup does not deploy code to the production host.

Each pass runs the existing Marketing director review, then the initiative runner
with `department="Marketing"`. It honors saved dates, dependencies, active department
status and `monitoring_enabled`. Prepared output is verified, persisted and reported
using the normal mission receipt path. Recovery is limited to Marketing receipts.
Production keeps ownership of social publishing, including its channel, quality,
claims and approval checks. No paid-spend authority is added.

Task Scheduler ignores overlapping runs. An OS file lock also excludes concurrent
manual invocations on this PC, and database step claims fence employee execution.
The existing Marketing director review has no distributed lease; do not install
this additional review worker on multiple PCs. If production is later verified to
run the same current mission code reliably, disable this local task and use that
single scheduler. The initial inspection found a live production API but did not
establish that it was running the new mission worker.

Inspect the last completed pass without executing work:

```powershell
venv\Scripts\python.exe scripts\run_marketing_automation.py --company-id <workspace UUID> --status
```

Current status and the latest pass logs are under
`storage/marketing-automation/<workspace UUID>/`. `status.json` records phase,
start/end times, review result, execution counts and scheduled mission steps.
Logs are overwritten for each pass. A failed pass exits nonzero so Windows can retry
up to three times at five-minute intervals. Completed mission work is not rerun.

To stop future passes (substitute the same UUID):

```powershell
Disable-ScheduledTask -TaskName 'Zavorik-Marketing-<workspace UUID>'
```

Disabling the task allows an already running employee to finish. To remove the
schedule after it finishes, use `Unregister-ScheduledTask` for that same task name.

## Activation verified on 6 October 2026

Zavorik workspace `f0f8c524-ab08-4552-8262-b9d82cabe9ca` has explicit saved
`monitoring_enabled=true` and `auto_publish_organic=true`; its Sales policy was
preserved. Task `Zavorik-Marketing-f0f8c524-ab08-4552-8262-b9d82cabe9ca` ran at
11:16 IST and returned exit code 0. Its indefinite 30-minute trigger next runs at
11:46 IST, with a separate sign-in trigger and `IgnoreNew` instance policy.

The first pass returned `review=quiet`, no execution failures and no new employee
runs: today's brand brief was already done. Four mission steps remain pending;
the next is the competitor dossier on 7 October. The worker did not move those
dates forward. The live snapshot still has no connected social channels and zero
published posts, so this activation does not establish public campaign delivery.

The runtime, department scope, Marketing planning, mission, initiative execution
and receipt recovery regression suite passed 150 tests. That includes separate
Windows processes proving file-lock exclusion and release. A live successful
empty pass proves scheduler invocation; the upcoming dated employee work still
needs observation when it becomes due.

## Immediate execution requested later on 6 October

The owner subsequently asked to produce the pending work immediately. The four
pending dates were moved to 6 October, retaining their original schedule in
`storage/marketing-automation/<workspace UUID>/expedite-*.json`. A bounded
`--limit 4` pass started the real work; the recurring Windows task still defaults
to one step per pass. All five saved mission steps now show `done`, including the
earlier brand brief. A final normal pass completed successfully without rerunning
finished work; the Windows task returned 0 and its next run was scheduled for 13:16 IST.

Execution exposed unrelated work being delegated from a single mission step.
Named weekly steps now resolve their exact installed specialist and run as a
restricted leaf with only their assigned brief and completed prerequisite context.
Paused missions, inactive teams and invalid/ambiguous owners block execution;
generic department work keeps its existing director route.

The presentation specialist now exports actual ordered PNG slides to a local PDF.
After an image provider fails, it can compose real typography slides from the
finished slide copy; it does not claim that those are AI-generated art. This avoids
the missing Google Slides account for the director's self-planned local export.
An explicit human request for a Google Slides export is not satisfied by a local
PDF. Missing slide content or incomplete slide counts cannot certify PDF creation.

Live outputs required factual editing. Earlier competitor research copied company
positioning into competitors, and the first deck included unsupported exclusions,
pricing and proof claims. Research and presentation planning now use neutral
stored identity and supplied evidence instead of writer branding directives.
Prompt regressions establish input boundaries, not semantic correctness. The final
local package was separately reviewed and corrected; earlier files/receipts remain
preserved. Requested blog filenames were added to actual employee-written articles,
and their incorrect blanket approval claim was corrected against the Sales policy.

The reviewed package is in `storage/marketing-automation/<workspace UUID>/outputs/`:
a three-competitor dossier, two blog Markdown files, a ten-page Marketing PDF and a
lead-capture flow grounded in the current public endpoint. The lead flow labels
missing CRM/notification integrations as proposed. One model check rejected a
corrected image-PDF as a claim; its ten PDF pages and ten real source PNGs were
independently verified. File existence/page count is not proof of factual accuracy.
The review index and `final-output-verification.json` record that distinction.

Final relevant regressions: 214 passed, three skipped because this Windows account
cannot create symlinks. Public publishing remains at zero; these runs prepared
local artifacts and did not connect a social account or deploy the new code.
