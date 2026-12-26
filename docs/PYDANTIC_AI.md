# RA-22: Pydantic AI observation adapter

Candidate tracked in [issue #10](https://github.com/Fantom-1/RecoverAI/issues/10).

## Decision

Use the framework's public asynchronous graph iterator (Agent.iter,
AgentRun.next_node, AgentRun.next and End). The wrapper drives each native
node exactly once and returns the framework's native run result. It does not
patch native internals, model settings, tools, instrumentation or error handling.
The optional dependency is pydantic-ai-slim 2.84.0; provider-specific extras
remain the application owner's choice. The core SDK stays dependency-free.

## Install and connect

    pip install "recoverai[pydantic]"
    recoverai doctor --framework pydantic-ai

Reuse the same project ingestion environment as other integrations. In an
existing asynchronous application:

    from recoverai import RecoverAI

    async def execute(agent, prompt):
        with RecoverAI() as observer:
            return await observer.run_pydantic(agent, prompt)

The wrapper accepts the documented Agent.iter keyword arguments. In a service,
reuse one RecoverAI client per process and drain it on shutdown instead of
creating one per invocation. All framework model and tool credentials remain
owned by the application. The adapter does not change the SDK's telemetry policy;
configure external framework tracing separately. No hosted-model call is
required for the regression tests.

## Scope and state routing

| Native stage | Canonical observation |
|---|---|
| User prompt preparation | user-prompt (no content) |
| Model request | model-request |
| Response handling, potentially parallel tools | response-and-tools (aggregate stage) |
| Actual raised exception | Failed attempt and failed run, with sanitized code |
| Cancellation or interrupted iterator | Interrupted run; unresolved attempt and gap when appropriate |
| New unrecognized node | Explicit gap, no invented node semantics |
| Closed exporter | Execute once through native iterator, increment skipped count |

Each completed observed stage links to the preceding observed stage. Distinct
attempt IDs preserve repeated model and response stages. Tool calls within a
stage may execute concurrently; the adapter does not infer their individual
ordering, retry intent or effects. Handled ModelRetry is not a failed graph
step; additional native stages remain visible. No prompt, model result,
tool argument, user-defined tool name, exception text, or state is exported.
No checkpoint markers are generated. Recovery registrations are rejected
for this framework; native recovery remains exclusively supported for
the existing trusted LangGraph path.

## Verification

The real SDK tests use TestModel and FunctionModel with ALLOW_MODEL_REQUESTS
false, and the CI OpenTelemetry SDK disabled. They exercise a successful tool call,
actual failure in model and response stages, handled retries, multiple tool
calls, cancellation, closed exporter and actual API ingestion/diagnosis.
The optional package is absent in the local Windows checkout; these tests
must run rather than skip in the CI matrix. CI explicitly imports Agent
before running the tests, resolves and audits the optional extra alongside
existing dependencies. Do not promote until both Python versions, PostgreSQL,
browser, both Compose backends and the dependency/ licence audit pass.

References:
- https://pydantic.dev/docs/ai/core-concepts/agent/
- https://pydantic.dev/docs/ai/guides/testing/
- https://pypi.org/project/pydantic-ai-slim/2.84.0/
