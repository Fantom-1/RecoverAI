# Interrupted recovery reconciliation (RA-14)

RecoverAI never automatically reassigns a dispatched claim. A missing reply does not establish
that an external action did not happen. This workflow is for the owner of a trusted local agent
application; it is not a process supervisor, a lease service, or automatic cancellation.

## Operator workflow

1. Inspect the recovery's state, original trace, approved checkpoint and any recovered child trace.
2. If a dispatch is still recorded but the worker or result report is unreachable, use **Mark
   unresolved** on the dashboard. This records uncertainty and prevents a later report from
   changing the result. It does not stop the worker or make another dispatch safe.
3. Establish that the original worker has stopped using the application's own process supervision
   and thread coordination. Inspect the native state under the same application lock used by
   invocations and check any external side effects against their durable source of truth. If the
   worker might still be running, leave the case unresolved.
4. Record an opaque, non-secret evidence reference and choose the operator's outcome. Supply the
   actual observed thread/build/checkpoint and terminal status for a known outcome. Do not infer
   external completion just because a trace is missing or a checkpoint has changed.
5. The case becomes `reconciled`. It stays permanently non-dispatchable. The operator's outcome is
   stored separately from the automated `verified` state. Even a confirmed-not-applied outcome
   does not create a retry or a replacement recovery in this release.

The dashboard suggests reviewing a dispatch older than five minutes. This is only an age hint,
not a heartbeat or evidence of worker death; a long-running worker may be healthy. Manual closure
is a human attestation, not a cryptographic proof of worker termination or business outcome.

## Routing rules

| Current state | Event | New state | Execution permission |
|---|---|---|---|
| `dispatched` | Valid worker report wins race | `verified` or `unresolved` | No new claim |
| `dispatched` | Owner records interruption | `unresolved` | No new claim; late worker report rejected |
| `unresolved` | Original worker still running or unknown | Unchanged | No new claim |
| `unresolved` | Contradictory positive outcome evidence | Unchanged (422) | No new claim |
| `unresolved` | Owner confirms worker stopped and submits consistent manual record | `reconciled` | No new claim |
| `reconciled` | Any further approve, claim, reject, report or reconcile | Unchanged (409 for valid scoped credentials) | No new claim |

One database transaction records each compare-and-set state change, audit event and operator
record. Competing close attempts or a worker report racing an interruption cannot both succeed.
The immutable manual record includes owner ID, timestamp, categorical reason or outcome,
checkpoint comparison, and evidence reference. New child event requests after closure are rejected; an already authorized in-flight write may still
finish. The child trace may be incomplete and is not a proof of business outcome. The original native thread and its
checkpoint remain the application's responsibility.

## Manual outcome checks

- `confirmed_completed`: matching thread/build, different checkpoint reference, terminal state,
  effects reported as applied or not applicable.
- `confirmed_not_applied`: matching thread/build, original checkpoint reference, nonterminal state,
  effects reported as not applied or not applicable.
- `unknown`: an operator can close the inquiry while explicitly preserving uncertainty, after
  determining the worker has stopped. No checkpoint observation is required. Identity mismatch
  or unavailable checkpoint is recorded rather than silently treated as compatible.

A different checkpoint ID does not establish chronology. An unchanged checkpoint ID does not
prove an external action was not performed. The API checks consistency of the supplied attestation;
only the application and operator can establish the facts. Never enter raw state, credentials,
customer data or unrestricted text in the reference fields.

## API

Both endpoints require the scoped owner credential. Use the dashboard or the API docs at `/docs`.

`POST /api/recoveries/{id}/mark-unresolved`

```json
{"reason":"report_lost","acknowledge_no_retry":true}
```

Allowed reasons: `worker_unreachable`, `report_lost`, `operator_stopped`.

`POST /api/recoveries/{id}/reconcile`

```json
{
  "outcome":"confirmed_not_applied",
  "worker_stopped":true,
  "effect_status":"not_applied",
  "evidence_ref":"incident-123",
  "observation":{"thread":"workflow-1","build":"v1","checkpoint":"cp1","terminal":false}
}
```

`GET /api/recoveries/{id}` exposes `reconciliation`, `dispatch_age_ms` (only when dispatched)
and `review_recommended`, alongside the existing audit entries and child trace. The source of a
manual result is `operator_attestation` and the state is never `verified` as a consequence of
reconciliation. Existing databases migrate from revision 4 to 5 with `recoverai start` or
`recoverai init`, preserving prior claims. Back up the database before upgrading.

## Proof and remaining limits

Tests terminate real worker processes immediately before or after a durable action and verify
that both replacement claims and post-reconciliation claims are rejected. A separate real
LangGraph test completes a checkpoint, loses its report and reconciles using an actual terminal
snapshot and ledger. Scope checks, contradictory evidence, concurrent operator closure, a race
against a late report, and revision-4 migration run in the test suite. The browser smoke exercises
marking and manual closure through the UI. The SQLite/API and PostgreSQL suites remain gates.

This alpha does not detect remote process death, fence an independently running agent, reassign
leases, resolve arbitrary external writes or offer automatic retry of a manually closed recovery.
Those capabilities need separate framework-specific protocols and stronger distributed fencing.
