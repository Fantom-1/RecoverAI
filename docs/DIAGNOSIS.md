# RA-19: Evidence-grounded diagnosis and advisory planning

Status: candidate checkpoint ([issue #4](https://github.com/Fantom-1/RecoverAI/issues/4)).
No LLM provider, API key, database migration or new dependency is required.

## Contract

The project-scoped POST /api/executions/{id}/diagnose reads immutable canonical
events and returns rule_version "2". Existing response fields remain; added fields:

- trace_status, trace_complete, trace_issues: conservative projection integrity.
- evidence_details: event ID, kind, node/attempt ID, recognized categories.
  Evidence references are capped at 12; raw payloads and error messages are not echoed.
- confidence: low or medium, a qualitative rule assessment, not a probability.
- probable_root_cause: a bounded interpretation of the recorded signal, not proof.
- uncertainties: known gaps, conflicting signals, unknown effects and multiple failures.
- recommendations: action, rationale, preconditions, potential side effects, evidence,
  execution_authorized (always false).
- native_review_candidate: a structural trace hint, not recovery permission.
  recovery_allowed stays false in every diagnosis.

## Routing

| Evidence | Advisory route | Native execution |
|---|---|---|
| Complete LangGraph timeout with explicit matching node/run signals, runtime fingerprint and checkpoint | Inspect, reconcile external effects, request native review | Separate live validation and approval required |
| Unknown or conflicting codes, missing events, interrupted execution | Inspect, reconcile if failure recorded | Blocked |
| Three sequential distinct failures of the same node/category within 60 seconds | Possible retry loop; inspect and reconcile | Blocked |
| Tool, model, output, dependency or state error | Inspect, reconcile | Blocked |
| Completed run | Stop: no replay | Blocked |
| Other frameworks and OTLP | Inspect only; reconcile uncertain effects | Blocked |

Classification uses exact recorded error code/class matches, not substrings or model-generated
evidence. A retry-loop label is a repetition signal, not a claim about retry intent.
Parallel attempts, duplicate lifecycle, intervening completion and timing outside the window
cannot establish the repetition rule. Multiple recognized categories yield UNKNOWN.

## Isolation and safety

Native eligibility lives in native_gate.py, distinct from diagnosis.py. The worker
protocol independently requires the existing policy, a complete LangGraph trace,
runtime and workflow identity, exact pending node and checkpoint, precisely one
node failure plus a failed run with explicit timeout signals, read-only effect evidence,
human approval, claim-time revalidation, and audit/duplicate safeguards. An advisory
candidate cannot authorize a claim. No corrected arguments or write retries are executed.

## Evaluation

Run python -m unittest discover -s tests -p test_diagnosis.py -v for deterministic
classification fixtures and adversarial routing, and test_recovery_api.py for API
approval and effect safeguards. CI additionally gates promotion on real LangGraph
recovery, PostgreSQL, browser, package, dependency and Compose checks. These fixture
results do not establish real-world classification accuracy, diagnosis quality,
recovery rate or latency. LLM-assisted diagnosis and independently labelled
production-like evaluation are deferred.
