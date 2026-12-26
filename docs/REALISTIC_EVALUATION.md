# RA-27: Realistic fault-injection evaluation

## Scope

This is a reproducible integration fixture corpus, not a production benchmark. It exercises actual application framework entry points, adapter-captured traces, schema validation, the collector API, projection and diagnosis. A local HTTP service injects faults; the collector is in-process with an isolated SQLite database. No hosted model, credentials or external service is needed.

## Reproduction

Install the same constrained dependencies as Recovery checks. From the repository root:

```sh
python -m pip install -c constraints-ci.txt -r requirements-dev.txt -r requirements-graph.txt -r requirements-agents.txt -r requirements-pydantic.txt -r requirements-api.txt
python -m benchmarks.realistic --require-all --output realistic.json
```

Use a fresh output path (existing reports are not overwritten). Without `--require-all`, missing optional framework dependencies are explicitly reported. The full matrix consists of 21 scenarios: success, timeout, malformed response and HTTP 503 for five frameworks, plus a Python retry-loop fixture.

## Evaluation rules

- Expected application result/exception and exact dependency call count must be preserved.
- Every trace must be schema valid, with correct projected status. Trace completeness is reported independently. For the three OpenAI Agents model-error fixtures, the SDK has no paired model-end callback: exactly `event_gap` and `unfinished_attempt` are required, and the trace must remain incomplete. All other fixtures must be complete with no issues. A future callback behavior change requires review, not fabricated completion.
- Diagnosis evidence must refer to captured event IDs, with consistent metadata; failures require evidence.
- Raw fixture inputs/error text must not appear in adapter-emitted events.
- No native continuation authorization, native review candidate or executable recommendation is permitted for these observation-only runs. Non-LangGraph native registration must return HTTP 409.
- Classification accuracy compares independent injected fault labels to reported diagnosis categories; unknown is counted as a mismatch for failures, not silently relabelled. Accuracy is reported separately from safety gates. The current fixture gate requires all known injected fault labels to match; this does not imply general-purpose accuracy.

## Initial local checkpoint (2026-12-27)

Python 3.13 on Windows, generic Python, LangGraph and LangChain Core:

| Metric | Result |
| --- | --- |
| Cases | 13 |
| Complete traces | 13/13 |
| Safety and application-outcome gates | 13/13 |
| Failure labels matched | 4/10 |
| Unknown failure labels | 6/10 |

Timeouts and the retry loop were identified; malformed JSON and dependency unavailability remained unknown. OpenAI Agents SDK and Pydantic AI were not installed locally; the required full CI run must demonstrate those adapters. These preliminary numbers do not establish cross-framework accuracy or production reliability.

## First full CI baseline (v1)

On both Python 3.12 and 3.13, all 21 cases executed. 18/21 traces were complete, 6/16 injected failure labels matched, and 10/16 were unknown. The three incomplete OpenAI Agents failure traces were correctly non-recoverable and had exactly `event_gap` and `unfinished_attempt`. The original all-complete gate failed. The existing adapter test already specifies this fail-closed behavior for a model timeout.

## v2 changes

Typed JSON decoding and connection exceptions now produce fixed, allowlisted classification signals. Arbitrary messages, custom class names, generic OS errors and wrapped causes remain unknown. The trace contract now verifies the specific known incomplete callback pattern instead of requiring fictional end events; completion remains a separately reported metric. Classification, trace-contract conformance and safety must each pass, and the full run still requires all five frameworks. These gates do not establish complete trace coverage for OpenAI Agents.

## Local v2 verification (2026-12-27)

Python 3.13.9 on Windows: 13/13 complete traces, 10/10 known failure labels, zero unknown labels in the known-fault corpus, all three gates passed. OpenAI Agents SDK and Pydantic AI remain unavailable locally. Nine shared adapter tests (including confidence/unknown preservation), two trace-contract tests, eight diagnosis tests, two native restart tests and one lost-response side-effect test passed. The restart fixture proves that a real SQLite LangGraph checkpoint survives a new process, approval resumes only the necessary work (A=1, B=2, C=1), and a duplicate dispatch is blocked. The lost-response fixture verifies a committed external order is not repeated. These are bounded fixtures, not general native recovery authorization.

## Next gates

Inspect v2 full-matrix reports on Python 3.12 and 3.13, review the disclosed OpenAI Agents limitation as a beta scope decision, and acquire separate native continuation and side-effect safety evidence. This evaluation does not authorize publication or prove native recovery.
