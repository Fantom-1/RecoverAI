# Adapter lifecycle and compatibility (RA-17)

## ADR: Separate observation from execution authority

**Status:** implemented for the synchronous LangGraph adapter and framework-neutral Python
callback sessions; further framework-specific adapters require their own conformance proof.

RecoverAI will not become an orchestration engine. An integration author wraps the native
entry point once, observes callbacks in an adapter session and leaves retries, scheduling,
model selection, and return values to the original runtime. The collector sees the same v1
event contract regardless of the framework. A separate registered native worker is still
the only supported route to human-approved checkpoint recovery.

| Integration | Observe | Native recovery |
| --- | --- | --- |
| LangGraph (pinned tested Python version family; synchronous invoke) | Yes | Restricted compatible SQLite workflow, explicit worker and read-only policy |
| LangChain Core 1.9.6 (RA-26 candidate) | Synchronous Runnable invoke callback lifecycle | No |
| OpenAI Agents SDK 0.30.0 (verified on existing Linux CI) | Async nonstreaming run hooks | No |
| Pydantic AI slim 2.84.0 (verified on existing Linux CI) | Async graph iterator, aggregate response/tool stages | No |
| Generic Python context manager or callback session | Yes | No |
| OTLP/HTTP JSON bridge | Yes, redacted span topology only | No |
| Other agent frameworks | Adapter authors can use the session contract | Not supported without a dedicated native compatibility and safety proof |

No custom adapter registration over the network, dynamic import from trace metadata, or
automatic conversion of another framework's state into a LangGraph checkpoint is allowed.

## Integration-author API

The base SDK has no framework dependencies. Use `RecoverAI.adapter_session` for custom
callbacks, or `RecoverAI.observe` for manually marked steps (the latter is unchanged for
ordinary Python and custom framework identifiers).

```python
from recoverai import RecoverAI

with RecoverAI(build="app-v3") as client:
    with client.adapter_session(framework="my-runtime", version="1") as run:
        retrieve = run.start_step("retrieve")
        try:
            documents = retrieve_documents()
        except Exception as error:
            run.fail_step(retrieve, error)
            raise
        else:
            run.complete_step(retrieve)

        with run.step("reason", depends_on=[retrieve]):
            result = reason(documents)

    print(client.stats())
```

The integration author provides stable non-sensitive framework/build/step identifiers.
Do not pass user data, prompt fragments, external resource names, model outputs or
exception messages as identifiers. `start_step` generates opaque attempt IDs by default.
If a framework requires supplied IDs, map native callback identifiers to non-sensitive
opaque values. Every retry gets a new ID even if the node name is identical.

| Method | Contract |
| --- | --- |
| `start_step(name, depends_on=(), attempt_id=None)` | Starts a new attempt; parents must already exist in this run. |
| `complete_step(attempt_id)` | Completes an active attempt once. |
| `fail_step(attempt_id, error)` | Ends an active attempt using a redacted exception category. |
| `skip_step(name, depends_on=(), attempt_id=None)` | Explicit skip event, not an inferred skip. |
| `step(name, depends_on=())` | Explicit context-managed step; dependencies must be finished. |
| `gap()` | Marks missing/malformed callbacks once; do not fabricate a completion. |

The context manager emits exactly one run start and one terminal event for each entered and
exited session: completed, failed, or interrupted. It preserves application exceptions,
including asynchronous cancellation. The same synchronous context can surround an async
call with `await`; no separate asynchronous SDK dependency is needed. Callbacks can report
from multiple threads, but callers must join the tasks before exiting the session. A
started step without its terminal callback remains unfinished. Callback ordering does not
imply workflow edges; only explicitly known dependencies are recorded.

A malformed adapter call raises before emitting the invalid event. A framework-specific
hook should handle its own metadata/lifecycle errors, call `gap()` while the session is open,
and allow the application to proceed exactly once. Do not retry a failed application call
to repair its telemetry. The exporter is bounded and best effort; collector outages
do not change application return values or automatically trigger recovery. The local
session stores its attempts for the run lifetime; very long-lived sessions should be
split into bounded workflow invocations.

The generic API reserves the exact framework identifiers `langgraph` and `opentelemetry`
for bundled integrations. This prevents accidental mislabeling, not impersonation by
an authorized raw-event producer. The API rejects native recovery registration for
non-LangGraph events; the existing approval/claim checks still validate complete trace,
runtime fingerprint, workflow build, checkpoint, thread, failure classification, operation
effect declarations and worker credentials. Merely naming a framework does not prove its
native checkpoint is trusted.

## Conformance gates for each new integration

1. Use documented hooks in a tested, pinned framework version. No monkeypatching private
   internals or reproducing an existing workflow runtime.
2. Execute a real local framework workflow with deterministic fake tools/model only where
   needed to avoid costs and external side effects. Verify success, failure, interruption,
   dependency mapping, retries, and callbacks on parallel tasks.
3. Verify schema v1, one terminal event, unique attempts, valid dependency edges, data
   minimization, bounded exporter failure handling and correct gap detection.
4. Verify actual application results, errors and cancellation remain unchanged; do not
   claim unattended recovery from spans or callback evidence.
5. Exercise ingestion, diagnosis, dashboard inspection and rejection of native recovery
   registration for observation-only integrations. Run both Python CI versions, PostgreSQL,
   browser, Compose, and strict runtime dependency audit.
6. Native recovery support is a separate milestone: demonstrate stable trusted checkpoints,
   exclusion, explicit approval, atomic claim, effect reconciliation, recovery after a real
   process restart and verification of the actual result.

## Suggested implementation order

Start with one independently installable modern Python agent framework in observation-only
mode, then add a second framework using the same lifecycle. Choose documented callback or
tracing interfaces after checking released versions and licences. Keep OTLP as a fallback,
not as evidence of replay safety. Document installation extras and supported versions rather
than automatically installing all frameworks for every user.

See [onboarding](ONBOARDING.md) and the [conformance tests](../tests/test_adapters.py).

RA-26: see [LangChain Core adapter](LANGCHAIN.md) for scope and limits.

RA-18 and RA-22: see [Agents SDK integration](AGENTS_SDK.md) and [Pydantic AI integration](PYDANTIC_AI.md) for installation and evidence limits. RA-25 adds cross-platform installed-wheel conformance checks; a new platform is not supported merely because it is in the matrix. Additional framework integrations remain observation-only until their own conformance gate passes. Native continuation requires a separate framework-specific safety proof.
