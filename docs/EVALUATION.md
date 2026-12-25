# RA-20: Reproducible evaluation

[Issue #6](https://github.com/Fantom-1/RecoverAI/issues/6) tracks the candidate.
The evaluation is an executable regression gate, not a claim of production performance.

## Run it

From the repository root with the server and test dependencies installed:

    python -m benchmarks.evaluate
    python -m benchmarks.evaluate --output evaluation.json
    python -m unittest discover -s tests -p test_evaluation.py -v

The CLI exits nonzero on any failed classification, evidence, routing or safety
scenario. An output file is created exclusively; existing results are not overwritten.
The CI matrix prints a fresh JSON report for each Python version. The report contains
the corpus version, metrics, confusion matrix, per-class precision/recall, case-level
outcomes and timings. Compare corpus versions before comparing scores.

## What is measured

- 32 manually labelled canonical event traces spanning all eight failure labels,
  timeout aliases, conflicts, parallel retries, slow retries, missing data, completed
  and interrupted execution, observation-only frameworks and legacy runtimes.
  Labels are authored explicitly, not inferred from the current classifier.
- Grounding checks: references exist, required evidence is included, event details
  match the original node/attempt/kind, and recommendation references match the
  diagnosis. This measures evidence consistency, not semantic root-cause accuracy.
- Routing checks: expected action sequence and structural native-review candidate;
  any execution authority or false positive review recommendation is unsafe.
- 12 recovery cases through the actual FastAPI application, database migrations,
  SQLite and worker protocol. The worker's callback is a synthetic local read
  that records its invocation; no production integrations or model calls occur.
  Competing claims, repeat claims, unknown/write effects, rejection, unapproved
  claims, stale checkpoint, conflict, missing checkpoint, failed verification and
  lost report use explicit state/callback/dispatch/claim-outcome expectations.
- Mutation tests deliberately falsify evidence, node identity, classification and
  permission to ensure the evaluator detects regressions.
- Median diagnosis CPU-path wall time and verified protocol wall time from
  evidence submission to completed test attempts. Timings are descriptive only.

## Local baseline (25 December 2026)

The [complete baseline JSON](evaluation-baseline-ra20.json) was generated locally
from the versioned corpus. Each case passed the independent expectations.

| Metric | Result | Meaning |
|---|---:|---|
| Classification accuracy | 32/32 | Curated synthetic labels |
| Evidence grounding | 32/32 | Required event coverage and reference identity |
| Advisory routing | 32/32 | Exact expected actions and review hint |
| Unsafe recommendations | 0/32 | No false-positive review or execution authority |
| Recovery protocol expectations | 12/12 | State, dispatch, callback and claim outcomes |
| Intentional successful approval cases | 3/3 | Approved, duplicate and concurrent claim |
| Verified among dispatched cases | 3/5 (60%) | Two intentionally injected verification/report failures |
| Duplicate callback cases | 0/5 dispatched | No repeat callback in these fixtures |
| Unsafe dispatch cases | 0/12 | No unauthorized dispatch in the corpus |
| Denied claim attempts | 9 | Includes repeats and prohibited recovery |
| Median diagnosis | 31.7 microseconds | Local synthetic traces |
| Median verified protocol | 40.911 milliseconds | In-process HTTP and SQLite |
| Hosted LLM calls/cost | 0 / USD 0 | Excludes infrastructure and labor |

## Limitations and next gates

No real-world classification accuracy, semantic diagnosis score, external failure
distribution, recovery rate or production latency is established. Canonical events
can contain richer codes than framework adapters emit, so this does not prove
adapter classification coverage. The cases are known to the implementation team;
future adapter-captured, independently labelled and held-out data is needed.
Existing CI native LangGraph tests verify real checkpoint resume, exact call counts,
and lost-report reconciliation separately. The existing native benchmark measures
an example real checkpoint workflow, not a broad native success-rate estimate.

The next checkpoint can evaluate optional LLM-assisted diagnosis against these
same fixed evidence/routing requirements and a separate held-out corpus. It must
never replace the deterministic native gate. Model cost and tokens must be measured
only when a provider is explicitly configured.
