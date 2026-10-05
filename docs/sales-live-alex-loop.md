# Sales results return to Alex

Alex's chat delegates pipeline questions to installed Sam. Sam's `pipeline_status`
returns business counts, saved work owners/review dates and evidence for closed leads.
The response must not invent an uninstalled team or claim an empty queue while work is
scheduled. The Alex reply and user message persist in the same app chat session.

The daily prospect backlog previously persisted a department signal without posting a
chat result. It now posts one assistant message in the standing Alex department thread
(`department_report:<department_id>`), shared with Sales weekly reports. Its content
names Dana's selection, confirmed send count, installed next owner, blockers and next
review. It does not send an extra founder email or broadcast to another channel.

The report's message ID is derived from company and signal IDs. Duplicate publication
returns the same message. The signal saves its chat references and `report_status`.
An unavailable chat store leaves reporting pending; a subsequent heartbeat retries
report publication independently of email work. Interrupted work reports the send count
as unreconciled rather than claiming that nothing was sent.

An owner-authorized immediate retry can set
`companies.guardrails.sales_delivery.resume_requested_at` to the current UTC timestamp.
The deployed department heartbeat consumes that request without a direct agent call.
It admits at most three eligible business accounts, excludes opt-outs/test fixtures and
invalid addresses, requires Sales enabled and local working hours, and retains all
direct-send suppression, claim and daily email limits. Old/future timestamps do not
bypass cooldown. A stable request signal ID prevents two workers claiming the same
retry. Requests do not rewrite prior audit dates. The normal scheduled backlog still
runs at its original daily cadence.

## Repeatable live probes

Start a local authenticated API with global background jobs disabled:

```powershell
venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8766 --lifespan off
venv/Scripts/python.exe scripts/live_alex_chat_http.py --company-id <workspace-id>
```

The HTTP probe uses normal JWT and workspace RBAC checks, the frontend's SSE route,
actual models and database, then reads persisted messages. It verifies delegation to
Sam's pipeline tool and rejects error/correction actions. Signing keys must match the
target; a locally signed token rejected by production does not prove production HTTP
chat access. No browser UI interaction or production-auth bypass is claimed.

Observe an actual deployed worker, without running DepartmentLoop locally:

```powershell
venv/Scripts/python.exe scripts/live_sales_pickup.py --company-id <workspace-id> --request
```

This queues the explicitly authorized retry and only polls for its specific worker
signal, outcome, chat references, assistant message and tenant-owned Alex session.
Run it around deployment or wait for the normal heartbeat. Local API lifespan must
remain disabled so a local worker cannot be mistaken for the deployed one.

After pickup, the HTTP probe can continue the exact result thread with `--session-id`.
Live reports go to ignored `storage/sales-live-tests/alex-chat-http-*.json` and
`sales-pickup-*.json`; bearer tokens are never written to evidence files.

477 relevant regression tests passed, including idempotent chat publication, reporting
retry without re-executing work, owner retry consumption and business work in Sam's
pipeline status. The live authenticated local SSE test returned and persisted Alex's
Sales reply. A complete deployed-worker test additionally requires the pickup receipt;
successful chat streaming alone is insufficient evidence of automatic pickup.

The deployed worker consumed request `4a6ae1d0-035f-567c-a014-e1c25fac2e1b`
on 5 October 2026 and posted message `cfa17833-e639-5562-ab8f-2de2bab4da6c`
in Alex session `f3bbb119-a577-433b-906b-417f0f0c5eef` (Sales - weekly).
The observer did not run the department service or agents locally. Dana deferred the
two reviewed accounts for insufficient buyer-fit evidence; zero customer emails were
sent in that pass. This proves automatic pickup, director review and result posting,
not successful prospect contact or customer conversion. A separate live HTTP probe
verified Alex -> Sam -> Alex return and persistence with normal authentication locally.
