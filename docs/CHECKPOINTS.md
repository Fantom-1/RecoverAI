# Delivery checkpoints

Reference the RA issue code from [SPRINT](SPRINT.md) in each focused commit. Attach test commands, expected values and the CI link to each change. Compare the latest passing main SHA with the candidate. Do not tag a release until the full SRS suite passes.

|Phase|Evidence to advance|Failure route|
|---|---|---|
|1 / RA-01..06|T05 restart yields 21 and counts 1/2/1. T06 ledger has one write. Archive the exact dependency lock and clean setup result.|Disable resume on failing combinations, retain the failed trace and add a regression case.|
|2 / RA-07|T02 isolation and T03 replay, conflicts and event gaps pass on both databases.|Reject scope errors. Quarantine incomplete runs and rebuild projections before proposing.|
|3 / RA-08..09|T04 evidence mapping, T07 fencing across workers and T08 process kills pass.|Block dispatch, keep unresolved outcomes and reconcile against native history.|
|4 / RA-10|Owner can review, reject and approve from accessible graph or list. Verify child lineage and export.|Keep review read-only when evidence or authorisation fails.|
|5 / RA-11|T01 usability and adapter conformance. Four of five new users meet setup and recovery targets.|Expose only passing capabilities. Retest the setup step that caused abandonment.|
|6 / RA-12|T09 load, redaction, retention, restore, package and licence checks plus T01-T08.|Hold release. Pause claims, restore compatible versions and reconcile dispatched work.|

## Prototype routes

|Observation|Decision|Operator action|
|---|---|---|
|One timed-out read, complete checkpoint and known read-only remainder|review|Approve once or reject.|
|Unknown effect or possible write|reconcile|Check the external ledger. No replay in this version.|
|Missing evidence, interrupt or parallel scope|missing_evidence, inspect or unsupported|Inspect native state. Do not restart blindly.|
|Changed build or checkpoint, or expired approval|stale or expired|Review fresh evidence. No reuse of the old decision.|
|Concurrent or repeated approvals|one dispatched, remaining blocked|Read the original journal.|
|Crash after intent, missing response or failed postcondition|dispatched or unresolved|Investigate externally. Never reassign automatically.|
|Terminal graph and matching postcondition|verified|Preserve counts and audit trail.|

## Development failure handling

A red check blocks promotion. Capture the failing SHA, environment and smallest redacted reproduction. Fix forward in a separate commit or revert through a reviewed commit. Re-run the affected tests and full matrix. Keep history intact. Checkpoints are measured by evidence, not elapsed time or commit count.

## Recorded proof

[Run 1](https://github.com/Fantom-1/RecoverAI/actions/runs/51334279698) at 86efb62 passed 18 tests on Ubuntu with Python 3.12 and 3.13. Both jobs installed the same package versions recorded in constraints-ci.txt. These are version constraints for the proof, not a cross-platform hash lock. Multi-worker fencing, production credential handling and the full release suite are pending.

## API recovery checkpoint

[CI run](https://github.com/Fantom-1/RecoverAI/actions/runs/51344044559) at 4ce6eef passed the
35-test suite and 12 API checks on each Python version. The native integration reproduces a
real LangGraph timeout, exports checkpoint references, requires an owner approval, reopens
the checkpoint and verifies the value 21 and node counts 1/2/1. The database enforces
one dispatch across concurrent claims. No automatic claim reassignment is implemented.
Production fencing across independently hosted invocations and kill-process tests remain pending.


## Release preparation checkpoint

The OTLP/HTTP JSON bridge adds observation-only imports under a reserved execution namespace.
It stores opaque IDs, timestamps and numeric status without span content. Recovery is blocked.
Process-exit tests terminate a claimed worker before and after a durable test action. A
replacement process must receive a conflict and the ledger must contain at most one action.
This demonstrates fail-closed dispatch; it does not prove safe automatic reconciliation.

Reproduce the synthetic local timing benchmark:

```sh
python -m benchmarks.benchmark --count 300
```

The 24 Dec 2026 Windows Python 3.13.9 run produced:
- Observed step enqueue p50 36.8 us, p95 57.4 us
- Queue close/drain 114.38 ms (602 total events)
- In-process HTTP/SQLite ingest p50 8.396 ms, p95 10.737 ms
- Sequential ingestion 114.79 events/s

These measurements use synthetic work and in-process TestClient requests. They do not
represent production network throughput or end-to-end recovery time. LangGraph was not
installed in that local environment; the CI benchmark additionally measures native resume.

## Remaining release gates in priority order

|Gate|Acceptance evidence|Status|
|---|---|---|
|Reproducible deployment|Fresh-machine Docker Compose start, migration and persistence across restart|Passed CI|
|Plug-and-play onboarding|One command setup, secure owner/ingestion credential handling and five independent user trials|SDK and doctor implemented; external trials pending|
|Crash reconciliation|Explicit unresolved state on process loss, native state comparison and auditable operator resolution|Passed CI|
|Security|Project isolation, token lifecycle, rate limits, retention/deletion, malicious payload tests and dependency review|Blocked: dependency findings; RA-16b remediation required|
|OTLP compatibility|Real exporter/collector integration, documented protobuf/compression support or explicit JSON-only limit|Partial|
|Second native framework|Adapter conformance, checkpoint identity, safe action policy and end-to-end proof|Pending|
|Recovery benchmark|Repeat runs over failure fixtures with recovery latency, recomputation, cost and safe-refusal rates|Partial|
|Release|All gates reviewed, docs and examples, SBOM/licences, versioned wheel and tagged release|Pending|

No automatic retry of an uncertain dispatch is allowed. Release readiness is based on the
acceptance evidence, not the number of commits or tests.


## RA-13 deployment gate

- `recoverai start` migrates before serving and refuses unsupported revisions. It does not emit
  credentials; `recoverai owner` provisions explicitly from a trusted terminal.
- Local Compose defaults to SQLite and a loopback-only port; the PostgreSQL override requires an
  operator-supplied password and does not publish the database port.
- Deployment CI validates both images and credentials/trace persistence across container recreation.
- Promotion requires both Compose jobs and the full recovery matrix to pass. Five independent
  onboarding trials, public hosting hardening and digest-pinned images remain release gates.


RA-13 verification: [deployment CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51641631855)
passed both SQLite and PostgreSQL image tests (health, owner authentication, scoped ingestion,
container recreation, persistence and deduplication). [Recovery CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51641631836)
passed 51 tests and 21 PostgreSQL API tests on Python 3.12 and 3.13, plus browser review and benchmark
on 3.12. Commit dc4704c. Local Docker engine was unavailable; container execution was verified on CI.

The final frontend design pass is explicitly sequenced after the remaining core engineering gates.
See [interface design direction](DESIGN.md) for the accepted user experience and acceptance checks.


## RA-14 interrupted recovery reconciliation

- `dispatched` age is an advisory review hint, not detection of worker death. The owner can mark
  uncertainty without cancelling a worker or reopening a claim.
- Immutable operator closure records checkpoint consistency and effect status independently of
  worker verification; state `reconciled` never allows a fresh claim.
- Schema revision 5 migrates existing claims; race, wrong-scope, evidence-consistency, real process
  crash, real native lost-report and browser reconciliation checks form the promotion gate.
- Remaining limitations: no heartbeat-based worker liveness proof, distributed fencing, automatic
  retry or trusted remote checkpoint introspection. See [reconciliation guide](RECOVERY.md).


RA-14 proof: [recovery CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51643297352)
passed 56 tests and 26 API tests per Python version, including browser reconciliation on 3.12.
[Deployment CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51643297241) passed both Compose
backends. Commit 873347a.

## RA-15 SDK onboarding

- Environment-based, validated settings and dependency-light `RecoverAI()` facade; synchronous
  invoke and generic observation only. Callback-manager pass-through and bounded queue losses
  are visible through export statistics, never silently retried.
- `recoverai doctor --framework langgraph` checks collector health, ingestion scope, event schema,
  project first-event presence and framework installation without creating a synthetic trace.
- Real loopback API onboarding test, credential revocation/redirect protection, SDK result/exception
  preservation, queue backpressure and browser setup checks are the promotion gate.
- [Onboarding guide](ONBOARDING.md) documents masked credential entry, source installation and
  limitations. Independent developer trials, distributed fencing, broader adapter support and
  public PyPI publication are not claimed.

RA-15 proof: [recovery CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51644959421) passed
64 tests and 33 API tests on both Python versions, plus browser onboarding on 3.12.
[Deployment CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51644959389) passed both backends.
Commit 086a6a3. Independent developer trials remain pending.

## RA-16 local security hardening

Schema revision 6 adds owner/ingestion credential expiry and tombstones, scoped rotation and
protected trace deletion. API request limits and redacted errors reduce resource and disclosure
risks. The CI dependency audit is a separate strict gate; failures must not be ignored.
See [security model](SECURITY.md) for threat model, configuration and limitations. Distributed
quotas, automatic retention, worker revocation, OS image scanning and public hosting security
are not claimed by this checkpoint.


RA-16 first proof at `f40bc78`: local 73 tests passed; [recovery CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51647182103)
passed both 73-test/40-API-test matrices, but the 3.12 browser check failed on an ambiguous test
locator during asynchronous token rotation. A fix-forward test adjustment is required. Both
[Compose backend checks](https://github.com/Fantom-1/RecoverAI/actions/runs/51647182102) passed.
The [strict dependency audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51647182187) failed
with 28 reported entries across five packages, 15 distinct IDs. Keep this gate red until reviewed
remediation is verified. RA-16b is the next priority, ahead of framework expansion; see
[dependency audit findings](SECURITY.md#ra-16-dependency-audit-findings--release-blocked).

## RA-16b runtime compatibility

The native evidence contract now requires a runtime fingerprint, checked against the original trace
and again at claim. Legacy traces remain inspectable; missing or changed runtime provenance
blocks recovery rather than silently attempting a migration. The SQLite reference demos refuse
unmarked or mismatched stores before opening the native database. Tests cover missing evidence,
runtime mismatch before approval, changed runtime after approval, and legacy local stores.
Dependency remediation and fresh strict CI evidence remain separate release requirements.

RA-16b passed and was promoted to main at `a4dcab8`: both Python suites, PostgreSQL,
browser, both Compose backends and strict dependency audit passed on the corrected pins.
See [PR #1](https://github.com/Fantom-1/RecoverAI/pull/1) and
[verified dependency remediation](SECURITY.md#verified-dependency-remediation-ra-16b).

## RA-17 shared adapter lifecycle

A dependency-free callback session underpins generic Python observation and the existing
LangGraph callback adapter. Adapter authors can report thread-safe attempt lifecycle,
explicit dependencies, skips, retries and gaps without exporting raw application data.
Run-terminal status is owned by the wrapper context; invalid/unfinished attempts remain
incomplete rather than being repaired by inference. Observation-only frameworks cannot
register native recovery workers through the API. The dashboard hides unsupported registration.
No new native framework recovery authority is granted.

Acceptance: v1 schema conformance, parallel callback tests, redaction, duplicate/gap handling,
async cancellation, real native recovery regression, API routing and full CI. The
[adapter decision and conformance guide](ADAPTERS.md) documents the contract and next choices.

RA-17 verified: [recovery](https://github.com/Fantom-1/RecoverAI/actions/runs/51650402265), [deployment](https://github.com/Fantom-1/RecoverAI/actions/runs/51650402297), and [audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51650402289) passed.

## RA-18 verified: OpenAI Agents SDK

Optional observation-only adapter under [issue #2](https://github.com/Fantom-1/RecoverAI/issues/2). See [ADR and support limits](AGENTS_SDK.md). Promotion requires real offline SDK workflows, API denial of unsupported recovery, and full CI/audit on the expanded dependency set.

RA-18 promoted to main at `ba18a09` via [PR #3](https://github.com/Fantom-1/RecoverAI/pull/3).
[Recovery matrix](https://github.com/Fantom-1/RecoverAI/actions/runs/51754052831):
94 tests and 45 PostgreSQL API checks per Python version, browser passed.
[Deployment](https://github.com/Fantom-1/RecoverAI/actions/runs/51754052798) and
[strict audit and licence inventory](https://github.com/Fantom-1/RecoverAI/actions/runs/51754052886)
passed. Issue #2 closed. The next priority is richer evidence-grounded diagnosis
and recovery recommendations without expanding native replay authority.

## RA-19 evidence-grounded diagnosis (verified)

Rule version 2 adds bounded event references, qualitative confidence, uncertainties,
trace integrity and structured advisory actions. Native timeout eligibility has a
separate strict gate; advisory output grants no execution permission. See
[contract and evaluation](DIAGNOSIS.md) and [issue #4](https://github.com/Fantom-1/RecoverAI/issues/4).
Promotion requires all existing CI checks and adversarial conflict/unknown-effect tests.

RA-19 promoted at `1bbfb15` via [PR #5](https://github.com/Fantom-1/RecoverAI/pull/5).
[Recovery matrix](https://github.com/Fantom-1/RecoverAI/actions/runs/51755801591),
[deployment](https://github.com/Fantom-1/RecoverAI/actions/runs/51755801680), and
[dependency audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51755801592)
all passed, including PostgreSQL, browser, both Compose backends and both Python versions.

## RA-20 evaluation corpus (verified)

[Issue #6](https://github.com/Fantom-1/RecoverAI/issues/6): executable classification,
grounding, routing and real API/worker protocol regression corpus. Local baseline:
32/32 diagnosis and 12/12 recovery protocol expectations, zero duplicate callbacks
and unsafe dispatches. See [evaluation details](EVALUATION.md). Full CI required before
promotion; these synthetic cases do not establish real-world accuracy or reliability.

RA-20 promoted at `677b66f` via [PR #7](https://github.com/Fantom-1/RecoverAI/pull/7).
[Recovery](https://github.com/Fantom-1/RecoverAI/actions/runs/51758368346),
[deployment](https://github.com/Fantom-1/RecoverAI/actions/runs/51758368342), and
[audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51758368343) passed.

## RA-21 multi-provider assisted diagnosis (verified)

[Issue #8](https://github.com/Fantom-1/RecoverAI/issues/8). Native REST adapters for
Google Gemini, OpenAI and Anthropic, explicit owner consent, strict schema/evidence
validation, process-level quotas, deterministic fallback, no added dependencies and
dashboard provider selection. See [AI diagnosis setup and safety](AI_DIAGNOSIS.md).
Local tests use synthetic responses only. CI and live operator-authorized checks
are distinct checkpoints; never claim real-provider quality from fixtures.

Initial RA-21 candidate `036a0a4`: [recovery CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51759804998) passed Python suites and PostgreSQL but failed the browser provider-selector label lookup. Deployment and dependency audit passed. Fix-forward explicitly associates the label and select; promotion requires fresh browser evidence.

RA-21 promoted at `741d64e` via [PR #9](https://github.com/Fantom-1/RecoverAI/pull/9).
The corrected [recovery matrix](https://github.com/Fantom-1/RecoverAI/actions/runs/51760245970),
[deployment](https://github.com/Fantom-1/RecoverAI/actions/runs/51760246013) and
[dependency audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51760245947) passed.
Live provider checks remain operator-opt-in and unverified.

## RA-22 Pydantic AI observation adapter (candidate)

[Issue #10](https://github.com/Fantom-1/RecoverAI/issues/10) and
[adapter decision and scope](PYDANTIC_AI.md). Optional native iterator integration,
aggregate response/tool stages, redacted observation, real offline SDK tests and
explicit denial of replay. The local SDK package is absent; full CI is required
to establish actual framework interoperability and dependency compatibility.

Initial RA-22 candidate e5c531d: [strict audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51950345125) passed, with MIT license metadata for the four new packages. [Recovery CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51950345115) exposed a test setup incompatibility: the 2.84 Agent constructor does not accept instrument=False. Remove that argument; CI disables the OpenTelemetry SDK and test models prohibit hosted model requests. Pin the additional audited dependencies. Fresh verification required.

RA-22 fix candidate 6cb2bd4: [deployment](https://github.com/Fantom-1/RecoverAI/actions/runs/51950714684) and [audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51950714690) passed. The [recovery matrix](https://github.com/Fantom-1/RecoverAI/actions/runs/51950714686) reached real SDK execution; Python 3.12 passed 122/123 tests, with a handled-retry message fixture assumption failing. Correct the fixture to verify actual callback counts, model rounds, privacy and terminal integrity rather than requiring an SDK-specific message representation. All gates must rerun.


RA-22 verified and promoted at 677cf71 via [PR #13](https://github.com/Fantom-1/RecoverAI/pull/13).
Both Python versions passed all 123 tests; [recovery matrix](https://github.com/Fantom-1/RecoverAI/actions/runs/51950994635),
[deployment](https://github.com/Fantom-1/RecoverAI/actions/runs/51950994622) and
[audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51950994621) passed.

## RA-23 dashboard and first-run experience (candidate)

[Issue #11](https://github.com/Fantom-1/RecoverAI/issues/11). Original responsive UI
with no additional frontend runtime dependencies; page-bounded execution summaries,
loaded-run filtering, provider-aware onboarding and a node evidence inspector.
See [dashboard contract and acceptance](DASHBOARD.md). Local SQLite API tests:
13 passed, 2 optional SDK skips; OTLP: 5 passed; dashboard assets: 1 passed.
CI must establish both database backends, browser workflow, packaging and strict audit.

RA-23 was merged via [PR #14](https://github.com/Fantom-1/RecoverAI/pull/14).
Candidate 15478a3 passed [recovery](https://github.com/Fantom-1/RecoverAI/actions/runs/51952613835),
[deployment](https://github.com/Fantom-1/RecoverAI/actions/runs/51952613897) and
[strict audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51952613886).

## RA-24 beta distribution candidate

[Issue #12](https://github.com/Fantom-1/RecoverAI/issues/12).
Version 0.1.0b1, source archive and wheel built from source, artifact
hashes and isolated installation gates. See [release checklist](RELEASE.md).
Candidate only; public release and security reporting remain explicit holds.
