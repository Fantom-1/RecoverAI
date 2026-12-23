# RecoverAI software requirements specification

Engineering baseline 0.2  /  23 December 2026  /  Target release 0.1

RecoverAI helps a developer finish a failed agent run without repeating work that already succeeded. The first release must show what failed, what might run again and which evidence permits a safe continuation.

## 01   Release decision

Build a local, open-source Python integration first. Ship a complete self-hosted workflow under Apache-2.0. Start with one narrowly tested recovery path in LangGraph. Give other runtimes a documented way to send traces and declare capabilities without changing the dashboard.

|Decision|Commitment for the first release|
|---|---|
|Audience|Independent developers and small teams running tool-using workflows. One owner per project initially.|
|First success|A developer can see a real failure without a hosted account, model key or changes to individual nodes.|
|Proof of value|Restart the worker, approve a supported continuation and verify that earlier work ran once. Block a second run when a write may already have succeeded.|
|Status|Proposed engineering specification based on the 0.1 handoff. Requirements and performance figures are targets. No runtime compatibility is certified yet.|

## How to use this document

Read §§02–03 for user experience and integration scope, §§04–09 for implementation contracts, §§10–12 for release tests and delivery, and §§13–14 for licensing and upstream references. The companion repository contains editable requirements, decisions, fixtures and a first sprint backlog.

## Definition of done

A new contributor follows the README on a clean machine, reproduces the successful and blocked cases, and can explain each decision from the audit record. A duplicate approval or restarted worker cannot silently issue a second operation.

# 02   First use and everyday operation

A solo developer should reach the failed node before learning anything about storage, exporters or workers. The default journey runs locally. Hosted services, telemetry export and LLM assistance are optional.

|Step|Required behaviour and acceptance check|
|---|---|
|UX-01  Start|Target command “recoverai up” starts a loopback-only service, creates a local project and opens a one-use login. Print a copyable URL for headless use. No Docker or cloud account for local mode.|
|UX-02  Connect|Target install “pip install recoverai[langgraph]”. Wrap the compiled graph once with recoverai.instrument(graph). Preserve input, return values, streaming order and application exceptions. Names are provisional.|
|UX-03  Inspect|Open the latest failure directly. Show a plain-language summary, the failed attempt and a primary action. Put raw technical details behind an expandable section.|
|UX-04  Enable|If continuation is unavailable, show one reason and a fix. Example “Add a persistent checkpointer and reuse a stable thread ID.” Keep traces usable throughout.|
|UX-05  Recover|The user registers the graph factory in their own environment and declares replayable operations. Show the replay scope and effects. One approval authorises one plan revision.|
|UX-06  Verify|Display the original failure beside the new attempt. Show preserved nodes, repeated nodes, verification evidence and the final outcome. Allow export of a redacted record.|

## Setup failures must be actionable

“recoverai doctor” shall report installed adapter version, service reachability, storage health, thread identity, worker registration and missing tool policies. Mask credentials. Return a failing exit code when a requested capability is unavailable. Offer a local example using deterministic tools with no paid API.

## Usability gate

Observe five first-time Python developers on clean environments. At least four must reach the first failed trace in five minutes and complete the supplied safe recovery in ten minutes without coaching. Record setup time separately from package download time. Count abandoned attempts.

# 03   Framework support contract

Framework support is a set of tested capabilities. A framework name alone grants no permission to execute. The SDK loads only the integration selected by the developer. A missing optional dependency must leave the core usable.

## What the dashboard may promise

|Level|Evidence required before showing the capability|
|---|---|
|Observe|Map run and attempt IDs, timing, status and parent relationships. Handle missing fields explicitly. Display a timeline if the dependency graph is unavailable.|
|Inspect|Locate a native state snapshot for this run, identify its version and expose an allowlisted view. Refuse opaque or incompatible state.|
|Recover|Pass the restart, replay boundary, duplicate approval, unknown write and postcondition tests for this exact adapter and runtime range.|

## Delivery order and candidate integration points

|Runtime|Planned scope and condition for expansion|
|---|---|
|LangGraph Python [1, 2]|P0. Observe and inspect. Resume a failed, sequential, declared read-only segment with a persistent checkpointer. Defer nested graphs, parallel replay and interrupt responses.|
|OpenTelemetry [3]|P0. Map exported spans into events through a documented bridge. Trace data alone never implies replay authority.|
|OpenAI Agents SDK [4]|P1. Map tracing processors to runs and tool attempts. Test persisted run state separately before adding control.|
|Google ADK [5]|P1. Evaluate resumable invocations with persistent sessions. Test invocation identity and partial tool completion.|
|CrewAI Flows [6]|P1. Map flow events and persisted state. Verify method boundaries independently of crew task execution.|
|Microsoft Agent Framework [7]|P2. Test workflow checkpoints and pending messages across supersteps. Do not assume per-node replay.|
|Pydantic AI [8]|P2. Start with OpenTelemetry instrumentation. Any durable runtime needs its own recovery tests.|

Publish a matrix of Python, framework, adapter, checkpointer and tested features per release. Unknown versions fall back to observation when compatible, otherwise show an explicit incompatibility warning.

# 04   System boundaries and decisions

## ADR-001   Keep execution with the application

The SDK records events in the application. A customer-operated worker loads the registered graph and talks to its native checkpoint store. The API stores redacted evidence and approved commands. It never imports customer code or accepts an executable payload from the dashboard.

|Component|Responsibility and failure behaviour|
|---|---|
|Python SDK|Capture and redact at source. Enqueue events with a bounded queue. Preserve the application error even if export fails. Mark missing evidence as a gap.|
|FastAPI service|Authenticate, validate Pydantic requests and persist scoped records through SQLAlchemy. Keep policy evaluation deterministic. Expose OpenAPI and versioned migrations.|
|Web application|React, TypeScript, Vite, Tailwind and React Flow. Serve built assets with the API locally. Provide a keyboard-accessible list equivalent for every graph action.|
|Storage|SQLite in single-user local mode. PostgreSQL with JSONB for shared deployment. Keep native checkpoints in application storage. Use database transactions for claims. Redis is optional.|
|Worker|Poll outbound with scoped credentials. Resolve a local registration, check the latest native state, claim one command and report observed results. Never open an inbound code execution port.|

## ADR-002   Separate observation from authority

Loss of trace collection must not interrupt the original application. Loss of required recovery evidence must disable execution. Each adapter implements describe, observe, inspect, preview, resume and verify as separate capabilities. Unsupported calls return a reason, never a fallback restart.

## ADR-003   Keep diagnosis optional

Ship deterministic rules and local explanations first. A hosted model may rewrite a summary when enabled. It receives redacted evidence only and cannot set safety flags, approve plans or invoke the worker. This keeps the default path usable offline after installation.

# 05   Functional requirements

All requirements on this page are P0. Each ID is a release obligation. “Owner” means the authenticated project owner. Project tokens and worker identities are never equivalent to owner sessions.

|ID|Observable behaviour|
|---|---|
|FR-01  Identity|Support owner registration, sign-in, sign-out and revocation for shared installs. Local bootstrap exchanges a single-use token for a session. Reject expired or reused tokens.|
|FR-02  Projects|Create and list owned projects, issue a write-only ingestion token, rotate it and revoke it. A different owner cannot discover project names or access runs by guessing IDs.|
|FR-03  Capture|Record run lifecycle, node attempts, errors, checkpoint references, dependency edges and available usage. Deduplicate redelivery. Flag gaps, late events and interrupted workers.|
|FR-04  Inspect|Show ordered attempts, successful, failed, running and skipped nodes, timings, safe metadata, errors and checkpoint availability. Never infer “skipped” solely from missing telemetry.|
|FR-05  Diagnose|Store category, evidence IDs, confidence basis, probable cause and correction. Keep observed failure separate from inferred cause. Permit an unknown finding.|
|FR-06  Propose|Generate a reviewable plan or a blocking reason. Show repeated and preserved operations, side effects, assumptions, expiry and cost when available. Do not execute on creation.|
|FR-07  Approve|Only an owner may approve a current eligible revision. Offer rejection and stop. Stop closes the proposal and suppresses future claims. It cannot undo an external action already sent.|
|FR-08  Resume|A registered worker validates the plan again, resumes a supported checkpoint once and links the new attempt to its parent. Do not restart from initial input on failure.|
|FR-09  Verify|Record runtime completion and application postcondition separately. Show verified success, failure or unresolved outcome. Preserve the original trace and approval history.|
|FR-10  Export|Export a redacted JSON incident record including evidence, plan revision, approver, worker, timestamps, outcome and version identifiers. Enforce project scope on export.|

# 06   Event and persistence contracts

## EV-01   Canonical event v1

The normative wire format is contracts/event.schema.json in the starter kit. Events are immutable. UTC timestamps describe observations. Sequence numbers order events within one execution. Distinct attempts of a repeated node have distinct IDs. Dependencies refer to attempt IDs.

|Field group|Rules|
|---|---|
|Identity|schema_version, event_id, project_id, execution_id, sequence and occurred_at are required. Derive project authority from the token and reject mismatches.|
|Runtime|framework, framework_version and workflow_version identify the producer. Keep trace_id, span_id, checkpoint_ref and thread_ref opaque. Never use a trace ID as a credential.|
|Attempt|Node events require node_id, node_name and attempt_id. Record input and output counts or sizes by default. Never send raw arguments, responses, stack traces or exception messages.|
|Evidence|Use a bounded error code, class and retry count. Token totals and cost in USD are optional. Missing usage means unknown. Store the price basis with derived estimates.|

## DB-01   Logical records and constraints

Users own projects. Projects own credentials, worker registrations and executions. Executions own events, node attempts, checkpoint references, diagnoses and plans. A plan has immutable revisions. A recovery attempt links a revision, a worker claim, a child execution and verification evidence.

Enforce unique (project, event_id), (execution, sequence) and (execution, attempt_id) on their respective records. Store tool policies by workflow version. Index project plus start time, execution plus sequence and unresolved plans by expiry. Enforce one active recovery per native thread across runs.

## EV-02   Delivery and projection

Accept identical duplicates without mutation. Reject conflicting IDs or sequences. Persist events before acknowledging. Rebuild projections deterministically on late arrival. A gap or conflicting final state invalidates outstanding proposals until reconciled. Persist native checkpoint references separately from the optional, redacted state view.

# 07   Diagnosis and recovery policy

## DG-01   Explain only what the evidence supports

Persist rule version, triggering observations and conflicting evidence. Use high confidence for a typed, directly observed failure, medium for a matched pattern and low for ambiguity. Confidence describes classification only. It never grants permission to retry.

|Category|Minimum signal and default recommendation|
|---|---|
|TIMEOUT|Deadline exceeded. Identify the operation type before suggesting any retry. A timeout does not establish non-delivery.|
|TOOL_ERROR|Tool raised a typed application error. Inspect the tool contract and whether the request left the process.|
|INVALID_OUTPUT|A parser or schema check failed. Show the invalid field path and expected type without exposing the original value.|
|MODEL_ERROR|Provider reports a model-specific failure. Check model availability, quota or request compatibility.|
|STATE_ERROR|A required state key, type or version is incompatible. Block continuation and identify the conflicting versions.|
|RETRY_LOOP|Three matching failed attempts at the same logical step within 60 seconds. Stop further proposed retries and retain the underlying error.|
|EXTERNAL_DEPENDENCY_ERROR|Confirmed dependency outage or service unavailability. Require a health check and reconcile pending writes.|
|UNKNOWN|Insufficient or contradictory evidence. Ask for human inspection. Keep the execution blocked.|

## DG-02   Resolve overlap

Use the immediate typed cause over a wrapper exception. A detected loop takes precedence as the operational finding. Retain secondary causes and link every factual assertion to an event or checkpoint field. Reject generated evidence IDs that do not exist in this project and fall back to the rule summary.

## RP-01   Allowed plans

P0 executes only an approved native resume of a verified read-only segment. A retry occurs inside that resume. Corrected arguments and human input are review instructions for the developer in P0. Stop is always available before dispatch. Arbitrary state edits, external-write replay and model-authored commands remain disabled.

# 08   Recovery protocol and failure boundaries

## RP-02   Determine what can run again

Before the original run, the developer registers the graph factory, build ID, checkpoint backend, tool declarations and success predicate locally. A supported graph guarantees exclusive coordination of original and recovery invocations on the same native thread. If that guarantee is missing, disable recovery.

Read the latest checkpoint under the application’s thread lock. Compare the thread, namespace, graph build, state schema, checkpoint ID and pending node with the observed failure. Enumerate every operation that could execute through the next enforced stop or the end. Treat dynamic or undeclared calls as unknown. Reject any segment containing a write in version 0.1.

## RP-03   Approve and claim exactly one revision

|Stage|Required transition and invariant|
|---|---|
|Proposed|Bind revision to project, execution, checkpoint, build, policy, replay scope and evidence digest. Expire after 15 minutes. New evidence supersedes the revision.|
|Approved|Commit the owner decision, audit entry and command atomically. A repeated request with identical key and body returns the same resource. A different body conflicts.|
|Claimed|One worker claims the command by conditional update. Under the thread lock, recheck expiry, authority, state and replay scope. Stale commands become blocked.|
|Dispatched|Persist dispatch intent before invocation. Resume the failed thread with native failure semantics. A human interrupt uses a different protocol [2] and is excluded.|
|Verifying|Require terminal runtime status and the registered postcondition. Link a fresh child attempt. A successful HTTP reply alone is insufficient.|
|Terminal|Record verified, failed, blocked, rejected, expired or unresolved. No terminal state leads to an automatic retry.|

## RP-04   Crash handling

Before dispatch, an expired claim may be reassigned using a new fencing token that invalidates the previous claimant. After dispatch intent, lost contact means unresolved. Reconcile with native history before another human decision. Never promise exactly-once delivery across independent external services.

# 09   API and access contract

All paths below are relative to /api. Return JSON with a request ID. Require a scoped identity on every project resource. List routes support cursor pagination with a default of 25 and maximum of 100. Use UTC RFC 3339 timestamps and opaque IDs.

|Route|Caller and response contract|
|---|---|
|POST /auth/register, /auth/login, /auth/logout|Shared owner sessions. Restrict registration after initial setup. Local mode uses POST /auth/bootstrap once.|
|POST /projects, GET /projects|Owner creates a named project or lists owned projects. Return ID and framework defaults. Issue credentials separately.|
|POST /projects/{id}/tokens|Owner creates or rotates a scoped token. Reveal the secret once. DELETE /projects/{id}/tokens/{key} revokes it.|
|POST /executions/events|Ingestion token. Accept one v1 event. Return 201 on insert, 200 on matching duplicate, 409 on conflict.|
|GET /executions|Owner filters by project, status, workflow and time. Return cursor and execution summaries.|
|GET /executions/{id} and /executions/{id}/graph|Owner receives timeline, capabilities, safe state view or graph of attempts and edges. Include completeness flags.|
|POST /executions/{id}/diagnose|Owner creates a diagnosis for one evidence revision. Return supporting IDs and a suggested correction.|
|POST /executions/{id}/recovery-proposals|Owner requests a preview. Return plan ID, revision, eligibility, replay scope, reasons and expiry.|
|POST /recoveries/{id}/approve or /reject|Owner submits revision and Idempotency-Key. Approval returns 202 with status URL. Reject a stale revision with 409.|
|GET /recoveries/{id}|Owner reads plan, approval, audit timeline, child run and verification outcome.|
|POST /worker/claim and /worker/report|Scoped worker polls for compatible commands and reports transitions with claim token. Return 204 when idle.|

Use 401 for invalid identity, 403 for insufficient scope, 404 for inaccessible objects, 413 for oversized events, 422 for invalid payloads and 429 with a retry delay for rate limits. Return stable error codes, a safe message and a corrective action.

# 10   Quality, privacy and deployment

## Non-functional release gates

|ID|Target and measurement|
|---|---|
|NFR-01  Overhead|On a recorded 4-core, 8 GB reference host, compare 1,000 deterministic 100 ms node calls with capture on and off. Added p95 wall time ≤5 ms per node with asynchronous export.|
|NFR-02  Throughput|On PostgreSQL sustain 50 one-KiB events/s for ten minutes. Require p95 ingest latency ≤250 ms, no missing acknowledged events and p95 visibility within two seconds.|
|NFR-03  Degradation|Disconnect the collector for 60 seconds. Cap the in-memory queue at 1,000 events per process, report discarded counts and disable recovery on incomplete evidence.|
|NFR-04  Privacy|Reject events over 64 KiB. Seed passwords, API keys and personal details in inputs, errors and tool results. Assert zero matches in exports, storage, logs and optional model requests.|
|NFR-05  Retention|Default to 14 days for trace data and 90 for minimal audit metadata. Run daily cleanup, purge dependent previews and invalidate plans. Test deletion and backup expiry.|
|NFR-06  Access|Use a maintained password hashing library, secure shared-session cookies, CSRF checks and TLS for remote traffic. Scope and rotate worker credentials. Deny cross-project reads, exports and approvals.|
|NFR-07  Accessibility|Support keyboard navigation, visible focus, textual status labels and an equivalent list view. Test at 200% zoom and without colour cues.|

## Deployment and rollback

Local mode binds to loopback and serves bundled UI assets. Shared mode uses Docker Compose with web/API, migration job and PostgreSQL. Register the worker separately in the application environment. Keep providers and analytics disabled by default. Readiness checks database schema and write access. Liveness checks process health.

Before upgrading, pause claims, drain dispatched work, back up data and record image digests. Test restoration in isolation. If incompatible, restore the previous schema and image together. Reconcile outstanding commands against current native history before enabling claims.

# 11   Acceptance suite and evaluation

Use a real compiled LangGraph workflow with a persistent checkpointer, deterministic tools and an independent test service that counts writes. Inject faults at fixed boundaries. Store the seed, runtime versions, run IDs and sanitised evidence with each test.

|Test and scope|Pass condition|
|---|---|
|T01  Onboarding • UX-01–06|Fresh install meets the five-person usability gate. Missing checkpointer gives a useful trace and an actionable reason for disabled recovery.|
|T02  Scope • FR-01–02, 10|A second owner cannot list, read, approve or export the first project. A revoked ingest token fails. An active ingest token cannot approve.|
|T03  Projection • FR-03–04, EV-01–02|Out-of-order and repeated events produce one correct graph. A gap blocks recovery. A conflicting duplicate returns 409.|
|T04  Causes • FR-05, DG-01–02|Timeout, malformed result, loop, state mismatch, tool, provider, dependency and ambiguous fixtures give expected labels and valid evidence references.|
|T05  Resume • FR-06–09|Read A succeeds, B times out once. Restart process. Approve and resume. A ran once, B twice, final C once. Verify the final value and child lineage.|
|T06  Lost reply • RP-01–02|Test service commits a write then drops its reply. Even with owner approval attempted, dispatch stays blocked. Independent ledger shows exactly one record.|
|T07  Races • RP-03, DB-01|Send 100 concurrent approvals and race two workers. Exactly one dispatch. Reject a changed graph, newer checkpoint, expired plan or stale claim.|
|T08  Crash • RP-04|Kill worker before and after dispatch intent. Reassign only the former. Latter stays unresolved until independently reconciled. False postcondition prevents success.|
|T09  Operations • NFR-01–07|Run load, offline, privacy, purge, accessibility and clean Compose install plus restore tests. Attach measurements and image versions.|

## Evaluation rules

Report correct labels / labelled cases, evidence-supported claims / reviewed claims, verified completions / eligible approved runs, and duplicates / injected write cases. Publish blocked and unresolved counts separately. Report median approval-to-verification time and added model/tool cost against full restart and native resume. Never count blocked cases as successful recoveries.

# 12   Delivery plan and first sprint

The six-week plan assumes one engineer working primarily on this project. Each week ends in a working demonstration. If a gate fails, defer new adapters and generated explanations first. Preserve all duplicate-action, privacy and verification tests.

|Milestone|Work and exit evidence|
|---|---|
|Week 1  Prove resume|Lock a Python environment and inspect native checkpoint behaviour. Build A → B → C with a one-time read failure. Reopen persisted state in a second process. Demonstrate T05 with CLI approval and T06 with dispatch blocked.|
|Week 2  Capture|Implement event validation, redaction, SQLite and PostgreSQL migrations, owner bootstrap and scoped ingestion. Pass schema tests and replay out-of-order fixtures.|
|Week 3  Enforce policy|Implement deterministic diagnoses, immutable plans, claims, fencing, audit and worker verification. Pass duplicate, stale-state and crash tests before connecting UI controls.|
|Week 4  Make usable|Build dashboard, graph, accessible timeline, state inspector, review and outcome pages. Connect shared authentication and project controls. Complete T02–T04 end to end.|
|Week 5  Test portability|Implement the OpenTelemetry bridge and adapter conformance harness. Test unsupported capabilities. Measure setup with new users and fix friction.|
|Week 6  Release candidate|Test clean installs, upgrades, restore, package metadata and licence notices. Publish evidence with README, API guide, deployment guide, examples and a short recorded demo after review.|

## First three engineering sessions

1. Run the starter contract tests. Pin Python and LangGraph dependencies in an isolated project. Inspect the checkpoint after a thrown exception and record the exact pending task. Keep the graph deterministic.

2. Add a durable counter outside the graph. Restart the interpreter and invoke the same thread from its latest checkpoint after explicit confirmation. Assert the call counts in T05.

3. Make the test service commit before losing the response. Demonstrate the blocked plan and independently count writes. Record a regression test before building the dashboard.

## Release decision

Do not tag 0.1 until T01–T09 pass. A reviewer must reproduce both paths without project-specific credentials. A failure in the unsafe-write case blocks release even if all performance goals are exceeded.

# 13   Open-source licensing and stewardship

## ADR-004   Apache License 2.0 for the complete tool

Use SPDX identifier Apache-2.0 for original SDK, API, worker, UI, adapters, examples, tests and documentation. The proposed distribution includes the full self-hosted recovery path without a paid key. Commercial use, modification and redistribution are permitted under the licence terms, including its explicit contributor patent grant and termination provisions [9, 10].

Permissive licensing also allows a third party to host a modified version without publishing its changes. Accept that trade-off to reduce integration friction. If mandatory sharing of hosted modifications becomes a goal, reconsider before accepting outside contributions.

## Release checklist

|Owner|Required action before distribution|
|---|---|
|Maintainer|Confirm ownership of original work and the right to release it, including any institute or employer terms. Confirm project, package and trademark availability. Do not imply endorsement.|
|Packager|Ship full LICENSE text in repository, wheels, source archives and container distributions. Preserve required attribution notices and mark modified upstream files. Carry applicable NOTICE content when required.|
|Dependency reviewer|Inventory direct and transitive dependencies, fonts, sample data and bundled assets. Record source, version and licence. Resolve unknown or conflicting terms before bundling. Generate a release-specific dependency inventory.|
|Contributor|Use a signed-off commit under Developer Certificate of Origin 1.1 [11]. Submit only work you can license. Include relevant tests, user-facing changes and migration notes.|
|Release reviewer|Require a second reviewer for execution-policy changes. Verify clean installs, tagged source, release notes, dependency inventory and private vulnerability reporting before publication.|

## Maintenance policy

Document support per tested version range. Run adapter tests at each release and weekly against candidate upgrades. Quarantine failed runtime combinations by disabling recovery. Keep trace access where compatible. Announce breaking changes with an upgrade path and retain a reader for the preceding event schema through one minor release.

# 14   Technical references and open decisions

These sources guide adapter discovery and distribution. The conformance tests determine which combinations RecoverAI supports. Recheck upstream changes when pinning each release.

## Primary references

[1. LangGraph persistence — checkpoints, threads and pending writes](https://docs.langchain.com/oss/python/langgraph/persistence)
[2. LangGraph interrupts — pause and resume semantics](https://docs.langchain.com/oss/python/langgraph/interrupts)
[3. OpenTelemetry — GenAI semantic conventions and migration](https://opentelemetry.io/docs/specs/semconv/gen-ai/)
[4. OpenAI Agents SDK — tracing processors and spans](https://openai.github.io/openai-agents-python/tracing/)
[5. Google ADK — resumable invocations](https://google.github.io/adk-docs/runtime/resume/)
[6. CrewAI — Flows and state persistence](https://docs.crewai.com/en/concepts/flows)
[7. Microsoft Agent Framework — workflow checkpoints](https://learn.microsoft.com/en-us/agent-framework/workflows/checkpoints)
[8. Pydantic AI — instrumentation and monitoring](https://ai.pydantic.dev/logfire/)
[9. Apache Software Foundation — Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0)
[10. Choose a License — Apache-2.0 permissions and conditions](https://choosealicense.com/licenses/apache-2.0/)
[11. Developer Certificate of Origin — contributor sign-off](https://developercertificate.org/)

## Decisions to confirm through evidence

|Question|Default and decision deadline|
|---|---|
|Which Python versions ship?|Start testing on Python 3.12. Publish only combinations passing restart and concurrency tests. Lock versions in week 1.|
|What if the application can run the same thread elsewhere?|Require all invocations to participate in the same lock or use a runtime with equivalent exclusion. Otherwise limit the adapter to observation and inspection.|
|Which second native adapter?|Evaluate Google ADK and CrewAI after 0.1 using real pilot demand, durable state fidelity and ability to constrain replay. Trace-only bridges can ship independently.|
|What remains outside 0.1?|Autonomous retries, external-write replay, arbitrary edits, production source changes, broad orchestration, multi-agent optimisation, clustering and hosted analytics.|

## Change control

For any new executable capability, document the replay boundary, failure fixtures and rollback behaviour in an architecture decision record. Update the matrix, event compatibility tests and operator guide in the same change.
