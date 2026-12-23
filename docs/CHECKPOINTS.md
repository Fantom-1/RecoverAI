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
