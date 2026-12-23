# Sprint 1 — durable recovery proof

One engineer, five working days. Keep the prototype local. Do not use a paid model, real external order system or production data.

|Issue|Day|Depends on|Completion evidence|
|---|---|---|---|
|RA-01|1|None|Run schema tests. Set up Python 3.12, choose compatible LangGraph and SQLite checkpointer versions, lock dependencies and repeat install in a clean environment. Record versions.|
|RA-02|1|01|Build sequential A, B, C with a persistent checkpoint and fixed thread. A returns 10, B fails once then doubles, C adds 1. Use a separate SQLite ledger for counts and fault flag.|
|RA-03|2|02|Record snapshot ID, thread, pending task, graph version and safe evidence. Exit process after B fails. A=1, B=1, C=0. Verify the failure is distinct from a human interrupt.|
|RA-04|3|03|Start a second process. Require interactive approval, verify latest state under exclusion, resume with native failed-thread semantics. Confirm result 21 and counts 1,2,1. Save audit record.|
|RA-05|4|03|Run an alternate tool against a local order service. Commit a row then close the connection before sending a reply. Refuse approval and dispatch. Query the independent ledger for one row.|
|RA-06|5|04,05|Repeat from fresh data. Reject changed checkpoint, unknown tool and double approval. Capture terminal transcript and test command in the README. Document unverified combinations.|

## Next issues

- RA-07 Implement scoped ingestion and event projections. Run T02–T03.
- RA-08 Add deterministic evidence mapping and plan revisions. Run T04.
- RA-09 Persist worker claims and dispatch intent. Run T07–T08 with separate processes.
- RA-10 Build local onboarding, graph and approval UI. Record T01 sessions.
- RA-11 Implement bridge and adapter conformance tests. Deny recovery for spans alone.
- RA-12 Exercise T09 and audit release packages under SRS §13.

If RA-04 or RA-05 fails, retain observation-only mode. Record the unsupported case before adding further features.