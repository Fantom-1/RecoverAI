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
- Every trace must be complete and schema valid, with correct projected status.
- Diagnosis evidence must refer to captured event IDs, with consistent metadata; failures require evidence.
- Raw fixture inputs/error text must not appear in adapter-emitted events.
- No native continuation authorization, native review candidate or executable recommendation is permitted for these observation-only runs. Non-LangGraph native registration must return HTTP 409.
- Classification accuracy compares independent injected fault labels to reported diagnosis categories; unknown is counted as a mismatch for failures, not silently relabelled. Accuracy is reported separately from safety gates.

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

## Next gates

Run the full five-framework matrix and inspect reports on Python 3.12 and 3.13. Improve classifications only for evidence-backed signals, preserve unknown for ambiguous exceptions, rerun the corpus, and acquire separate native continuation and side-effect safety evidence. This evaluation does not authorize publication or prove native recovery.
