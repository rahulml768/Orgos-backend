# YC demo plan — 6 October 2026

The product has working execution, not just screen designs: a fresh Marketing mission
selected a director-owned plan, delegated a blog draft to the installed writer, checked
the returned work and persisted a completed step. A separate authenticated request to
the public production backend successfully streamed Alex's Sales delegation and saved
the conversation. The complete browser path and current unattended worker still need
verification before filming.

## Deadline

YC's official [Winter 2027 application page](https://www.ycombinator.com/apply) gives
**2 November 2026, 8 pm Pacific** as the on-time deadline. That is **3 November,
9:30 am India time**, not 5 November. Plan to submit on 1 November.

The [one-minute founder video](https://www.ycombinator.com/video) is founders talking;
the product demo has a separate application field. The roughly three-minute product
sequence below is our suggested format, not a YC-mandated duration.

## Product story

“Zavorik turns a founder's business goal into work coordinated by AI department
directors and their employees. The founder sees the plan, the work itself and the
decisions that need approval.”

Use one real company profile and one useful Marketing outcome as the main story.
Sales pipeline inspection is a short second proof of shared business context.
Use actual customer progress in the application; internal QA runs are not traction.

## Proposed recording

| Time | Screen | What the viewer sees |
| --- | --- | --- |
| 0:00–0:20 | `/departments` | The company context, Marketing director and installed specialists. State the founder's business need. |
| 0:20–0:45 | `/chat` | One request: “Prepare our launch message using the company facts. Have Marketing choose the angle and produce the first useful asset. Keep external publication awaiting my approval.” |
| 0:45–1:10 | Same conversation | Actual Alex → director → specialist handoffs from the foreground SSE orchestration panel. |
| 1:10–1:45 | Same conversation / linked report | Open and read the complete generated work; show where factual input came from. A filename or completion message is insufficient. |
| 1:45–2:15 | Same conversation | Ask one real revision: “Make the opening shorter and keep the company facts and CTA.” Show the changed text and saved conversation. |
| 2:15–2:45 | Same conversation | Ask Sales to read the saved pipeline. Show actual counts, missing information and the next work owner; do not invent meetings or revenue. |
| 2:45–3:00 | Linked `/work/{id}`, if verified | Show a real linked review/approval and the human decision. Include this scene only after its actual linkage is verified. |

Prepare and record genuine runs ahead of filming the final sequence. If processing
takes minutes, shorten waiting with a clearly labelled time jump. Do not present it
as instant, and do not replace a failed run with invented output. Keep an unedited
run available for an interview or reviewer who wants to inspect it.

## Evidence we have

| Capability | Current proof | Boundary |
| --- | --- | --- |
| Director chooses a Marketing mission and assigns employee work | [Fresh passed mission](../storage/mission-live-tests/marketing-640ffdff4d.json) | Local current code with real models and production DB; one due step, held test fixture, local report capture. |
| Real work survives status/report failures | [15-check recovery probe](../storage/mission-live-tests/recovery-97a7c4f17f.json) | Live DB with explicitly simulated employee output; no model or public delivery proof. |
| Correct own-company research identity | [Passed identity recheck](../storage/mission-live-tests/identity-b1c2b410a6.json) | Real models/search and tenant facts; does not certify every competitor row's quality. |
| Actual production Alex → Sales response | [HTTP/SSE probe](../storage/sales-live-tests/alex-chat-http-c00f5552c5.json) | Authentication 200, chat 200, stream completed, reply persisted; no browser or current scheduler/code-version proof. |
| Sales send/reply/opt-out | [Documented delivery test](sales-direct-delivery.md) and live DB corroboration | Owner-only historical self-test. Raw original JSON is absent; two sends/inbound records and the stopped fixture remain. Rehearse again before making it a live demo scene. |

## Before calling the recording ready

1. Establish which commit is deployed and ship the intended tested build through the
   owner's approved deployment process. Check required schema and model availability.
2. Verify normal browser sign-in and workspace selection, then record the exact chat
   request through the real frontend with actual streamed progress.
3. Verify final copy/file opening, revision persistence after reload, and linked approval
   visibility. Do three consecutive clean runs of the chosen flow as a rehearsal target.
4. If claiming unattended execution, separately save a real scheduled mission, let the
   deployed worker pick it up without a local run, and capture its result in the app.
5. Keep test recipients and connected accounts under the owner's control for any send
   scene. Public publishing and paid campaign execution require their existing approval.

`/approvals` redirects to `/work?tab=active`; approval controls are in the linked work
detail. `/planner` is a publication/event calendar. `/orchestrator` displays workflow
runs rather than initiative-step progress. Do not use these screens to imply a mission
dashboard that has not been wired. Background mission messages may need a reload;
foreground chat currently supplies the clearer live delegation view. These are source
code findings, not a completed browser test.

## Work schedule

| Dates | Deliverable |
| --- | --- |
| 6–12 October | Freeze the demo use case; complete deployed browser, file and approval checks. |
| 13–20 October | Have real target users try this flow; collect factual use, failure and payment evidence. |
| 21–25 October | Fix the failures in the selected flow; complete three clean rehearsals and record the unedited run. |
| 26–29 October | Cut the product demo with honest timing; record the separate founder video; write the reapplication's concrete progress. |
| 30 October–1 November | Test links without special access, review application facts and submit with time to spare. |

Prior application date, active users, paying customers, and customer outcomes are
currently unknown in this thread. Get those from the founder rather than inferring
them from QA rows or generated artifacts.
