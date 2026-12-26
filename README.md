# RecoverAI

[![Recovery checks](https://github.com/Fantom-1/RecoverAI/actions/workflows/checks.yml/badge.svg)](https://github.com/Fantom-1/RecoverAI/actions/workflows/checks.yml)
[![Dependency audit](https://github.com/Fantom-1/RecoverAI/actions/workflows/dependency-audit.yml/badge.svg)](https://github.com/Fantom-1/RecoverAI/actions/workflows/dependency-audit.yml)

RecoverAI is a local-first experiment in human-approved recovery for AI agents. The first milestone resumes a failed LangGraph workflow from SQLite and blocks an uncertain external write.

## Documentation

Read the [complete RecoverAI documentation](https://yashkhedekar.me/docs/recoverai-overview) for installation, system architecture, framework integrations, diagnosis and recovery, API reference, security, and evaluation.

## Start RecoverAI locally

With Docker running, clone this repository and run:

```sh
docker compose up --build -d --wait
docker compose exec -T api recoverai owner
```

Open http://127.0.0.1:8765 and connect using the owner token. Create a project, issue an ingestion
token and connect your application. Keep the owner token private; the owner command creates a
new account each time, so reuse your existing token after restart. SQLite is the default and persists
in a named volume. PostgreSQL is available through a Compose override.

Without Docker, install `.[server]` in a virtual environment and run `recoverai start` followed by
`recoverai owner` in a second terminal. See the [deployment guide](docs/DEPLOYMENT.md) for full
instructions, PostgreSQL, upgrades and troubleshooting.

## Connect an existing application

Install from this checkout with `python -m pip install -c constraints-ci.txt ".[langgraph]"`.
Create a project and issue an ingestion token in the dashboard. Configure `RECOVERAI_URL`,
`RECOVERAI_PROJECT_ID` and `RECOVERAI_INGESTION_TOKEN` in your application environment, then run
`recoverai doctor --framework langgraph` to check the connection.

```python
from recoverai import RecoverAI

with RecoverAI() as recover:
    app = recover.instrument(graph)
    result = app.invoke(inputs, config=config)
```

This wraps an existing synchronous LangGraph invocation without replacing the compiled graph.
It is observation-only unless the separate native recovery protocol is explicitly configured.
See [onboarding and troubleshooting](docs/ONBOARDING.md) for safe token entry, first-run examples,
export statistics, and framework-neutral Python observation.

For synchronous LangChain Core Runnables, see the [LangChain integration guide](docs/LANGCHAIN.md). Observation only; native replay is not supported.

For an optional async OpenAI Agents SDK observation adapter, see the [Agents SDK integration guide](docs/AGENTS_SDK.md). Native replay remains LangGraph-only.

## Try your first observed execution

After configuring the scoped ingestion credential, run these commands with the
installed optional extra of your choice:

```sh
recoverai doctor --framework langgraph
recoverai demo --framework langgraph
recoverai demo --framework langgraph --fail
```

The deliberate timeout exits with code 3. Substitute `python`, `langchain`, `openai-agents`
or `pydantic-ai` for LangGraph, using the matching installation extra. CrewAI uses a separate SDK environment and explicit telemetry opt-out for its local demo; see the [CrewAI guide](docs/CREWAI.md).
The demo requires a local loopback collector and no model key or source checkout.
Inspect the result in the dashboard; the demo is observation-only and does
not grant recovery authority. See [onboarding](docs/ONBOARDING.md).

## Try the recovery proof

Use Python 3.12 or 3.13 in a fresh virtual environment. No model key, hosted service or Docker installation is required.

```sh
git clone https://github.com/Fantom-1/RecoverAI.git
cd RecoverAI
python -m venv .venv
```

Activate the environment with `.\.venv\Scripts\Activate.ps1` on Windows PowerShell or `source .venv/bin/activate` on Linux and macOS.

```sh
python -m pip install -c constraints-ci.txt -r requirements-dev.txt -r requirements-graph.txt
python -m examples.restart start .recoverai/demo1
python -m examples.restart resume .recoverai/demo1
```

The first command after installation deliberately times out in B after A finishes. Review the proposed continuation in the second process. Enter **APPROVE** to resume or press Enter to reject permanently. Expect a verified value of 21 with one call to A, two to B and one to C. Repeat the resume command to see the duplicate blocked. Use a different directory for each new experiment.

The demo directory contains the native checkpoint, call ledger, coordination lock and audit journal. Use only local directories created by this example. Do not load untrusted checkpoints or attach production tools.

## Run all checks

```sh
python -m unittest discover -s tests -v
```

The restart test skips when LangGraph is absent. CI checks for the SQLite integration before running the suite. The order test runs a loopback HTTP supplier that commits a write and loses its response. It must still have one order after an attempted approval.

## Limits

This is a local engineering alpha. Native recovery is restricted to explicitly registered compatible LangGraph checkpoints and effect declarations. A crash after dispatch leaves a non-reclaimable record needing manual reconciliation. Shared login, a production recovery worker and hosted multi-tenant deployment are pending.

## Development

- [Phase checkpoints and routing](docs/CHECKPOINTS.md)
- [Interface design direction](docs/DESIGN.md)
- [Application onboarding](docs/ONBOARDING.md)
- [Dashboard and execution summary contract](docs/DASHBOARD.md)
- [Framework adapter contract and support matrix](docs/ADAPTERS.md)
- [Security and data lifecycle](docs/SECURITY.md)
- [First sprint](docs/SPRINT.md)
- [Software requirements](docs/SRS.md)
- [Canonical event schema](contracts/event.schema.json)
- [Contributing](CONTRIBUTING.md)

Original materials use [Apache-2.0](LICENSE). Dependencies retain their respective licences.

## Local trace service (development)

Install the API dependencies in the same environment.

```sh
python -m pip install -r requirements-api.txt
python -m recoverai init
python -m recoverai owner
python -m recoverai serve
```

Keep the printed owner token private. Open http://127.0.0.1:8765/docs for the interactive API.
Authorize with the owner token, create a project, and issue a project-specific ingestion token.
Use that token to post a v1 event. Switch back to the owner token to inspect the execution.
The service binds only to loopback. Credentials expire and can be rotated; [manual trace deletion and local rate limits](docs/SECURITY.md) are available. Shared login and automated retention remain pending. Only send opaque IDs and bounded metadata, never raw state or credentials.
SQLite is the local default. The CI suite also exercises PostgreSQL with a disposable database.

## Observe an existing LangGraph invocation

Use the project ingestion token from the local API, and choose a non-secret build ID.

```python
from recoverai.sdk import EventSink
from recoverai.langgraph_adapter import invoke

sink = EventSink("http://127.0.0.1:8765", project_id, ingestion_token)
try:
    result = invoke(graph, inputs, sink=sink, build="v1", config=config)
finally:
    sink.close()
```

The experimental adapter supports synchronous invoke with callback lists. Export is best effort
and bounded; lost events are visible as gaps or incomplete runs. Check sink.dropped at shutdown.
The adapter records names of graph nodes and typed failure categories, never state or exception
messages. Use non-sensitive static names. Dependency inference, async/streaming integration,
persistent diagnosis remain pending. Native checkpoint references are available by opt-in.
The [diagnosis endpoint](docs/DIAGNOSIS.md) returns versioned rule matches, evidence IDs, uncertainties and advisory actions, with no execution permission.
Optional [AI-assisted diagnosis](docs/AI_DIAGNOSIS.md) supports Google Gemini, OpenAI and Anthropic with opt-in server keys and grounded investigation suggestions. Local diagnosis requires no provider.

## End-to-end local recovery demo

With graph and API dependencies installed, first run the following in one terminal.

```sh
python -m recoverai init
python -m recoverai owner
python -m recoverai serve
```

Keep the owner token private. In a second terminal run:

```sh
python -m examples.api_demo start .recoverai/demo2
```

Enter the owner token when prompted. The example records an actual failure and registers a
worker with a matching native checkpoint. Keep the printed recovery ID and worker token private.
Visit http://127.0.0.1:8765, connect using the owner token, select the Recovery demo project
and the demo execution. Review the pending node and read-only effect declarations, then approve.

```sh
python -m examples.api_demo resume .recoverai/demo2
```

Enter the recovery ID and worker token. The worker reopens persisted native state under the
same application lock, checks the approved evidence and resumes. Refresh the dashboard to
see the audit history and verified result. A rejected or already dispatched proposal cannot run.
Use a new directory for each demonstration.

The local dashboard is a dependency-free HTML/CSS/JS preview. The worker uses trusted,
developer-registered callbacks and all original invocations must share the native thread lock.
The API deliberately allows only one recovery registration per project/thread, never automatically
reassigns a dispatched command, and stores only a scoped worker-token hash and claim hash.
A worker lost after dispatch requires [manual reconciliation](docs/RECOVERY.md); closing a case never authorizes another claim. Full production worker orchestration,
multiple recovery revisions, and broader framework support remain open.

## Install from source

Python 3.12 and 3.13 are supported by the CI matrix. From a checkout:

```sh
python -m pip install ".[server,langgraph]"
recoverai init
recoverai owner
recoverai serve
```

The core SDK itself has no runtime dependencies. Use `pip install .` for trace emission only;
add `[postgres]` when running the API on PostgreSQL. The distribution is a development
package built from this repository; a public PyPI release has not been made.

### Recovery lineage

A successful claim reserves a unique child execution ID. The scoped worker credential can
publish events for that child only, using the same project and workflow build. Project ingestion
credentials cannot publish to a reserved child. The dashboard links the original failure with
the resumed trace and displays its completeness separately from native application verification.
Older recovery records remain readable after `recoverai init` upgrades the database to the current schema revision.

### Observe another Python agent framework

The framework-neutral observer needs no framework dependency. Wrap existing synchronous calls
and supply explicit attempt relationships:

```python
from recoverai.observe import observe
from recoverai.sdk import EventSink

sink = EventSink("http://127.0.0.1:8765", project_id, ingestion_token)
try:
    with observe(sink, framework="custom", build="v1") as run:
        with run.step("retrieve") as retrieval:
            documents = retrieve()
        with run.step("reason", depends_on=[retrieval]):
            result = reason(documents)
finally:
    sink.close()
```

This is an observation-only integration point for custom Python workflows and framework
wrappers. It preserves application exceptions, exports no raw inputs or outputs, and never
authorizes native replay. Use only non-sensitive static identifiers. LangGraph remains the
sole tested native recovery adapter.


## Import OpenTelemetry traces (experimental)

Send uncompressed OTLP/HTTP JSON to `POST /v1/traces`. Authenticate with a project
ingestion token and supply the project ID as `X-RecoverAI-Project`. Example from
PowerShell when a JSON trace batch has been exported to `trace.json`:

```powershell
$headers = @{ Authorization = "Bearer $env:RECOVERAI_INGESTION_TOKEN"; "X-RecoverAI-Project" = $env:RECOVERAI_PROJECT_ID }
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/v1/traces -Headers $headers -ContentType application/json -InFile trace.json
```

The bridge supports hexadecimal trace/span/parent IDs, decimal-string nanosecond
timestamps and numeric status codes (0/1/2). It ignores span names, status messages,
attributes, logs, links and resources. The UI uses opaque span IDs as labels; an ended
span without an error status does not prove task success. Traces appear under the
reserved `otel:` execution prefix, support delayed parents and cannot authorize
recovery. Project credentials cannot submit canonical events under that prefix.
Batches are capped at 1 MiB and 256 spans, and conflicting span replays roll back
the batch. Protobuf, gRPC, compression and live exporter compatibility are pending.
Run `recoverai init` before serving to upgrade existing databases to the current schema revision.
The bridge follows the JSON subset described in the [OTLP specification](https://opentelemetry.io/docs/specs/otlp/).


## Performance and crash tests

Run `python -m benchmarks.evaluate` for the [versioned diagnosis and safety evaluation](docs/EVALUATION.md), or `python -m benchmarks.benchmark --count 300` for a JSON timing baseline.
The benchmark measures bounded SDK enqueue overhead, sequential API ingestion and (when
LangGraph is installed) native checkpoint resume. See [delivery checkpoints](docs/CHECKPOINTS.md)
for measured results and limitations. CI also kills test worker processes before and after
a durable test action to verify that dispatched recovery is never automatically reassigned.

## Reconcile a lost worker

Use the dashboard to mark a dispatched recovery unresolved and record a scoped operator attestation
after inspecting native state and external effects. Closing a case does not stop a worker, verify
automatically or enable retry. See the [reconciliation guide](docs/RECOVERY.md).

Optional [Pydantic AI observation adapter](docs/PYDANTIC_AI.md): use `recoverai[pydantic]` and `await client.run_pydantic(agent, prompt)`. Native recovery remains LangGraph-only.

Optional [CrewAI observation adapter](docs/CREWAI.md): use `recoverai[crewai]` in a separate SDK environment and `client.run_crewai(crew, inputs={})` for supported synchronous sequential crews. Task, assigned-agent and tool-usage observation only; native continuation is not supported.

## Beta candidate distribution

See the [release checklist](docs/RELEASE.md) for versioned source and wheel
builds, clean-install verification, recovery evidence and release holds.
This candidate is not yet published to a package index.
