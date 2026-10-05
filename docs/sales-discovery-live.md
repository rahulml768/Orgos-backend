# Sales discovery and customer outreach audit — 5 October 2026

Low lead volume had several separate causes. Fresh account discovery ran only in the
weekly review. Open records without emails and accounts deferred by Dana were counted
as sufficient backlog, suppressing fresh discovery. Broad list searches returned
directories, agencies and familiar enterprise accounts instead of reachable buyers.
The public contact reader truncated visible text before extracting email addresses and
could exclude footer Contact links after the first 80 links.

The live audit also found a name-based identity error: Outshine was assigned a music
band's website from a SaaS founder ranking. Casey repeatedly converted recipient data
enrichment features into unsupported Zavorik capabilities. Those drafts were blocked
by the product fact check. The operator stopped that audit, verified zero provider
receipts, suppressed the incorrect account, and preserved the failed signal and its
Alex report. Failed audits are retained rather than labelled successful.

## Runtime structure

After the weekly review, enabled Sales now refills low reachable first-contact coverage
daily during the company's 08:00–20:00 working hours. Deferred, missing-contact,
suppressed and internal test records do not fill that coverage. The saved, owner-confirmed
`sales_delivery.buyer_segment` is used; an unknown segment still requires an evidenced
director decision. A durable UUID claim prevents two workers handling the same request.
Each pass requests at most three accounts and respects the existing remaining weekly
prospect budget (15 in Zavorik). The Gmail limit remains ten sends per day.

Jordan searches buyer contact pages, founder/product evidence and launch news, excluding
known domains. B2B SaaS discovery rotates business-software product categories inside
the confirmed segment: buyers' sites describe their products, whereas agencies often
describe their customers as "B2B SaaS". An empty daily search is therefore not repeated
with identical queries forever. Domain resolution supplies search titles and page descriptions rather
than URLs alone. Before contact research, an account's actual site must evidence its
membership in the confirmed buyer segment. The model selects numbered website excerpt
IDs, and code copies their exact source text into `qualification.buyer_identity` and
passes it to Dana. This avoids false holds caused by model-added ellipses or typography
while keeping evidence grounded in the real page. A missing or
contradictory identity is deferred to Jordan before any email job begins.

Dana chooses fit using verified product evidence; Jordan attaches a published contact.
Casey's background first-contact job composes one email and calls the existing delivery
tool directly. Copy refusals allow at most two rewrites. Provider failures, duplicate
claims and ambiguous outcomes are returned without another attempt. Recipient features
are separated from sender capabilities. Existing opt-out, sender-account, daily-limit,
product-claim and Gmail receipt checks still apply. Replies and follow-ups retain their
existing employee and conversation ownership.

The result goes to Alex's standing Sales chat through the same idempotent report path.
Only provider delivery receipts contribute to confirmed sent counts. Lead discovery
does not imply a reply, meeting, customer or revenue.

## Live evidence

The initial real B2B SaaS search returned zero accounts. Revised queries subsequently
saved three enterprise accounts whose public contacts were unavailable, then found
Surfe and two accounts requiring identity correction/research. Surfe's own website
confirmed its B2B software product; its published `hello@surfe.com` address was retained.
The revised Dana → Casey → Gmail path sent a real first email to that address, with
provider and persisted delivery evidence. No approval draft was created for that send.

Local raw evidence lives under ignored `storage/sales-live-tests/`: the original
`discovery-baseline.json`, `direct-discovery.json`, the honestly interrupted
`discovery-interrupted.json`, and `surfe-first-contact.json`. The deployed-worker
observer `scripts/live_sales_pickup.py --discovery --request` queues one bounded request
and observes the actual worker signal and Alex chat receipt without executing a local
employee. Its observations are recorded separately from local runtime tests.

The first deployed-worker observation completed in 205 seconds and posted its report
to Alex's existing Sales chat. That batch truthfully reported zero new matching accounts;
it was a successful worker/report test, not proof of another customer email. This finding
led to the rotating product-category queries described above. A repeat of Surfe's actual
first-contact payload returned `already_contacted`; its sent receipt count remained one.
The revised deployed discovery subsequently saved Help Scout, Hiver and Genesys and
reported those three accounts to Alex. Their initial quote-format holds were retained
in the audit, then corrected through the source-excerpt identity check. Operator backlog
retries can select up to three explicit workspace business lead IDs with `--lead-id`,
so correcting those accounts does not repeatedly select unrelated deferred enterprises.
That selection applies only to the fresh owner request; scheduled work retains its queue.

Public websites cannot supply every buyer's email. No Apollo or Hunter account is
connected in this workspace; unpublished addresses remain blocked rather than guessed.
