# Security model and operator controls (RA-16)

RecoverAI is a **local, single-instance engineering alpha**. Default deployment binds the host API
port to loopback. A trusted owner manages projects; an application receives only a scoped ingestion
credential; a native worker receives a separate scoped recovery credential. Never deploy this
configuration on the public internet or treat the following controls as a multi-tenant security
certification.

## Credential lifecycle

Owner credentials expire after 365 days. Newly issued ingestion credentials expire after 90 days
by default; the owner can specify `expires_in_days=1..365` on issuance or rotation. All timestamps
are Unix seconds. Both credential types are random 256-bit values and only their digests and expiry
are stored. Existing revision-5 databases receive a bounded grace period (365 days for owners and
90 days for ingestion tokens) at migration; an already migrated expiration is never extended.

Use **Manage tokens** in the project sidebar to list, rotate or revoke ingestion tokens. Rotation
replaces the secret for the same token ID, and returns the replacement once; refresh the application's
secret configuration immediately. Revocation deletes the credential, not its existing trace history.
The list contains ID, expiration and active status, never the token or digest.

| API (owner credential required) | Purpose |
|---|---|
| `POST /api/projects/{pid}/tokens?expires_in_days=90` | Issue project token |
| `GET /api/projects/{pid}/tokens` | List token metadata |
| `POST /api/projects/{pid}/tokens/{tid}/rotate?expires_in_days=90` | Replace token and expiry |
| `DELETE /api/projects/{pid}/tokens/{tid}` | Revoke token |
| `POST /api/owner/rotate` | Replace current unexpired owner credential; keep owner ID/projects |

Owner rotation invalidates the old secret for new authenticated requests, not requests that already
authenticated. If the old token is lost/expired or a rotation response is lost, an operator with
**trusted direct database access** can restore the same owner locally, using the existing owner ID:

```sh
recoverai owner --rotate-owner YOUR_OWNER_ID
```

For Compose: `docker compose exec -T api recoverai owner --rotate-owner YOUR_OWNER_ID` (use the same
PostgreSQL override flags when applicable). This intentionally trusts the host/database operator;
never expose the CLI via an untrusted service. Store the replacement token in a secret manager.
Rotating an owner does not reset or remove the associated projects, approvals or audit records.
Existing worker credentials remain tied to a single registered recovery: review/claim validity is
bounded by the existing proposal expiry and state machine, while a dispatched worker can report
its outcome. Do not expire a dispatched claim by creating a new execution. A general worker-token
revocation/rotation protocol is not yet implemented.

## API resource guards

- Protected `/api/*` and `/v1/traces` requests use a fixed 60-second window: 1,200 requests per
  directly connected peer by default, 6,000 globally. Counts include unauthenticated requests;
  a full peer table rejects new peers until reset. State is bounded to 4,096 peers per process.
- Configure `RECOVERAI_REQUESTS_PER_MINUTE` (1â€“60,000) for the API process or Compose environment.
  The global limit is five times the peer limit. `429` responses include `Retry-After`.
- Standard request bodies are limited to 64 KiB, OTLP JSON to 1 MiB and 256 spans per batch.
  Oversize content-length and streamed/chunked standard bodies are rejected; path/query lengths
  are bounded before parsing. HTTP Range requests are rejected (the UI has no large downloadable
  assets), including on static files; this reduces exposure to the Starlette FileResponse range
  parsing advisory https://github.com/advisories/GHSA-7f5h-v6xp-fcq8 but does not replace dependency
  upgrades. Validation errors do not echo raw input.
- API responses, including credential issuance, carry `Cache-Control: no-store`, no-referrer,
  frame-deny and no-sniff headers. The existing dashboard stores owner credentials in memory,
  never localStorage. Uvicorn proxy header trust is disabled for the local CLI/Compose deployment.
- The SDK remains best effort: rejected/limited ingestion events count as drops, not a reason to
  repeat an agent operation. A limited worker report may require manual reconciliation.

These are simple per-process limits, not distributed rate quotas, IP reputation, TLS termination,
per-tenant storage budgets or DDoS protection. Many agents behind one proxy share the direct-peer
budget. A fixed window allows bursts around boundaries. Health and static UI endpoints are not
subject to this guard. Network-level connection limits and timeouts remain operator responsibilities.
Resource bounding follows the OWASP API4 guidance; see
https://owasp.org/API-Security/editions/2023/en/0xa4-unrestricted-resource-consumption/.

## Trace retention and deletion

An owner may explicitly delete a **complete terminal, unregistered** canonical trace or imported
observation-only OTLP trace using `DELETE /api/executions/{eid}?project_id={pid}`. The API returns
204 on successful or repeated deletion. A scoped transaction checks the project and rejects any
parent/child recovery link (all states), active or incomplete canonical trace. It removes the
payloads, stores a small project/execution-ID tombstone and rejects subsequent ingestion or
recovery registration for that ID. An OTLP batch containing a deleted execution is rejected in full.

Canonical ingest, OTLP ingest, token replacement/revocation, recovery registration and deletion
serialize on the project row, so deletion cannot race to erase evidence after a registration.
This trades write concurrency for stronger local consistency. The native application's checkpoint
files are never removed by this operation. These are logically deleted database records, not a
promise of secure physical erasure from database pages, logs or backups. Tombstones contain opaque
IDs and are retained to prevent replay. Never place personal or sensitive data in IDs. Recovery
histories and incomplete canonical traces remain protected; automated time-based retention, project
purge and compliant backup erasure need a separate governed design.

The rationale for preserving even terminal recovery-linked traces is to retain the audit chain and
avoid reopening previously claimed actions. Do not manually remove records to bypass the guards.

## Dependency checks

The separate `Dependency audit` workflow resolves the constrained API/SDK/LangGraph dependency set
in an isolated target and uses `pip-audit --strict` to check known vulnerabilities. No advisory is
suppressed by default. A finding or unresolved package/service error fails the gate; do not equate
an unavailable vulnerability database with a clean scan. The scan does not cover base image OS
packages, browser binaries or all possible weaknesses. A release also requires dependency review,
OS image scanning, versioned distribution review and a documented response to any findings.

## Upgrade and verification

Back up the database, stop the service, upgrade and run `recoverai start` (or `recoverai init`) to
migrate revision 5 to 6 before serving. Existing owner/project relationships and recovery claims
are preserved. The test suite verifies scope boundaries, expiry in canonical/OTLP/doctor routes,
rotation, protected recovery history, deletion/registration atomicity, tombstone replay, chunked
body limits, rate-limit reset and legacy schema upgrade. Browser checks exercise token management.
Do not claim production-grade security until the independent audit, deployment and external usage
acceptance gates have been completed.

## RA-16 dependency audit findings — release blocked

The [first strict dependency audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51647182187)
for commit `f40bc78` reported **28 advisory entries across five packages (15 distinct advisory
identifiers)**. This is an inventory-level finding, not proof that every vulnerable code path is
reachable in RecoverAI. Do not suppress these findings to green the release gate.

| Package | Resolved version | Distinct IDs | Highest fixed version listed by scan |
|---|---|---:|---|
| `starlette` | 0.41.3 | 7 | 1.3.1 |
| `langgraph-checkpoint` | 3.0.1 | 2 | 4.1.1 |
| `langgraph-checkpoint-sqlite` | 3.0.1 | 1 | 3.1.1 |
| `langgraph-sdk` | 0.3.15 | 1 | 0.4.4 |
| `orjson` | 3.13.0 | 4 | None listed |

The fix-version column is a minimum candidate inferred from the scanner report, not a validated
upgrade prescription. Remediation is a separate **RA-16b** gate before framework expansion:

1. Upgrade FastAPI and Starlette as a compatible, constrained set; rerun API, browser and Compose
   checks. The range-request rejection is defense in depth, not a substitute for remediation.
2. Resolve a compatible LangGraph, checkpoint, SQLite and SDK package set at patched versions.
   Test old trusted checkpoints with the candidate serializer or fail closed on incompatible
   revisions. Never silently reconstruct or reinterpret a checkpoint. Re-run native recovery and
   crash/duplicate-action proofs across both Python versions.
3. Investigate the dependency path and advisories for `orjson`. The audit did not list a fixed
   version; seek an upstream fix or supported, reviewed removal/replacement of the dependency.
   Do not use an unsupported no-dependencies installation or disable the strict audit.
4. Re-audit the resolved runtime set, test the built wheel and images and record evidence. Any
   exception would require an explicit, narrowly scoped, documented security review and user
   approval; no exceptions have been applied here.

Functional CI on `f40bc78`: both Python suites passed 73 tests and 40 API checks; both Compose
jobs passed. The Python 3.12 browser check encountered a strict locator ambiguity while awaiting an
asynchronous token rotation. The following fix-forward commit waits for the specific replacement
panel and requires a fresh green browser test. See [recovery CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51647182103)
and [deployment CI](https://github.com/Fantom-1/RecoverAI/actions/runs/51647182102).

## RA-16b checkpoint compatibility guard

Native recoveries now bind their evidence to an opaque runtime fingerprint covering Python
major/minor and LangGraph, checkpoint, SQLite saver, LangChain core and installed serializer
distributions. The trace and current worker evidence must agree at proposal and claim. Legacy
traces remain readable, but proposals without runtime provenance cannot be approved or claimed.
The supplied SQLite demo stores a runtime manifest before creating its native database and
refuses an existing store with missing or mismatched provenance before loading a checkpoint.
Applications must implement the same guard before opening their trusted native checkpoint store;
the collector cannot verify the serializer independently. Matching fingerprints are necessary,
not proof of application schema or checkpoint integrity. Existing workflow build and thread locks
remain mandatory. No cross-version migration or automatic checkpoint reconstruction is supported.

### Verified dependency remediation (RA-16b)

Candidate pins: FastAPI 0.168.4 / Starlette 1.11.2; LangGraph 1.3.4 / checkpoint 4.4.1 /
SQLite saver 3.2.0 / SDK 0.4.16 / prebuilt 1.1.3 / LangSmith 0.18.3. Upstream LangGraph
[package metadata](https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/pyproject.toml)
and [SQLite saver metadata](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-sqlite/pyproject.toml)
support this candidate family. The [SDK metadata](https://github.com/langchain-ai/langgraph/blob/main/libs/sdk-py/pyproject.toml)
and [LangSmith changes](https://github.com/langchain-ai/langsmith-python/releases) indicate
a supported move from orjson to meteorjson. Remove the obsolete orjson constraint; do not force
its removal or assume the audit is clean. The resolver and strict audit must establish that the
vulnerable dependency is absent. No compatibility or audit exceptions are applied.

The corrected dependency set at `a4dcab8` passed the [strict audit](https://github.com/Fantom-1/RecoverAI/actions/runs/51649337809)
with no known vulnerabilities reported, the [recovery matrix](https://github.com/Fantom-1/RecoverAI/actions/runs/51649337778)
including PostgreSQL and browser checks, and [both Compose variants](https://github.com/Fantom-1/RecoverAI/actions/runs/51649337812).
The verified commit was fast-forwarded to main and [PR #1](https://github.com/Fantom-1/RecoverAI/pull/1) is merged.
The earlier vulnerable set remains a historical finding. This audit covers the resolved Python
dependencies, not the OS image, production deployment, untrusted code or future vulnerabilities.
