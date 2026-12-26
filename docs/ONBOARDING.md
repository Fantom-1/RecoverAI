# Connect an application (RA-15 / RA-26)

This guide assumes you have started RecoverAI locally and have an existing LangGraph or Python
application. See [deployment](DEPLOYMENT.md) if the collector is not running. No model API key is
needed for the first-run example.

## 1. Create a project

Open http://127.0.0.1:8765, connect using the owner credential from `recoverai owner`, and create
one project. Choose **Create ingestion token**. The dashboard shows the project ID, collector URL,
a newly issued ingestion token and a connection check. Keep the owner credential separate; the
agent process only needs the scoped ingestion credential. The token is displayed once rather than
retrievable from the database. Save it in your local secret manager; do not commit it.

## 2. Set up the application environment

From this source checkout in your application's Python 3.12/3.13 environment:

```sh
python -m pip install -c constraints-ci.txt ".[langgraph]"
```

For generic Python observation only, `python -m pip install .` is sufficient. The client does not
require FastAPI, SQLAlchemy or an LLM. No public PyPI package is released yet.

Set these values in the terminal where you will run your application. Windows PowerShell 7:

```powershell
$env:RECOVERAI_URL = 'http://127.0.0.1:8765'
$env:RECOVERAI_PROJECT_ID = 'your-project-id'
$env:RECOVERAI_INGESTION_TOKEN = Read-Host 'Ingestion token' -MaskInput
recoverai doctor --framework langgraph
```

Bash (Linux/macOS or Git Bash):

```bash
export RECOVERAI_URL=http://127.0.0.1:8765
export RECOVERAI_PROJECT_ID=your-project-id
read -rsp 'Ingestion token: ' RECOVERAI_INGESTION_TOKEN; echo
export RECOVERAI_INGESTION_TOKEN
recoverai doctor --framework langgraph
```

Set `RECOVERAI_BUILD` to a non-sensitive application version or build identifier when needed.
Explicit SDK keyword arguments override environment settings. No implicit `.env` reading, token
file, owner token or telemetry account is created by the SDK. Use injected environment variables
from your deployment secret store for real applications. Clear the temporary environment when done.
The SDK facade allows plain HTTP only on loopback and HTTPS otherwise. It rejects credentials and
paths embedded in the URL and does not follow redirects. Loopback collector requests bypass system
proxies. Do not expose the local collector to the public internet in this alpha.

## 3. First-run demo for your framework (no model key)

Choose the integration you intend to use. Install the matching extra from the
source checkout, in your application's Python environment. For a downloaded
candidate wheel, substitute its actual local path for the dot.

| Framework | Install | Doctor and demo framework value |
| --- | --- | --- |
| Generic Python | `python -m pip install .` | `python` |
| LangGraph | `python -m pip install -c constraints-ci.txt ".[langgraph]"` | `langgraph` |
| LangChain Core | `python -m pip install -c constraints-ci.txt ".[langchain]"` | `langchain` |
| OpenAI Agents SDK | `python -m pip install -c constraints-ci.txt ".[agents]"` | `openai-agents` |
| Pydantic AI | `python -m pip install -c constraints-ci.txt ".[pydantic]"` | `pydantic-ai` |

After setting the project environment variables above, execute:

```sh
recoverai doctor --framework langgraph
recoverai demo --framework langgraph
recoverai demo --framework langgraph --fail
```

Substitute your framework value in all three commands. The packaged demo works
outside the source checkout. It first checks the scoped collector connection
and refuses a non-loopback collector. It runs a deterministic local operation
or real framework invocation with a local model fixture, not a hosted model
call. The deliberate timeout is an expected nonzero exit (3). Exit 0 means
the successful fixture completed and the exporter reported delivery; exit 1
means connection, runtime or delivery failure; exit 2 means invalid configuration.
The demo waits up to 30 seconds for its local exporter to drain, with an eight-second per-request limit; it never retries a failed delivery. Ordinary SDK calls retain the default two-second request and five-second close limits.
Use `--json` for a machine-readable report. No raw state, prompts, credential or
exception text is printed by the demo. Delivery counts are not a guarantee of
complete trace projection; inspect the dashboard for the actual status and gaps.
A failed demo is observation-only; it does not register or approve a recovery.

## 4. Instrument an existing graph

```python
from recoverai import RecoverAI

with RecoverAI() as recover:
    app = recover.instrument(graph)
    result = app.invoke(inputs, config=config)

print(recover.stats())  # delivery counts only, no credentials or input values
```

`graph` is your existing compiled LangGraph. It is not modified; `app.graph` is the original native
object. The facade currently wraps synchronous `invoke` only. Use the native graph directly for
other methods; those invocations are not traced by this wrapper. Callback-list configuration is
copied. Unsupported callback-manager configurations pass through exactly once without tracing and
increment `skipped_invocations`. Never infer an execution was observed just because the app ran.

For long-lived apps, instantiate the client once per process, after any forking, then call
`recover.close()` when stopping. Close waits up to five seconds by default and returns whether the
queue drained; specify a bounded timeout with `close(timeout=...)`. Stats report `delivered`,
`dropped`, `queued_or_in_flight` and `skipped_invocations`. A timed-out close does not prove all
remaining events were sent. The bounded daemon exporter does not block an agent on collector
network calls; overflow and send failures are counted as drops, not retried. No raw inputs, outputs
or exception messages are sent. The original application's return values and exceptions are
preserved; invalid installation/configuration is surfaced before instrumentation.

To enable checkpoint references for a compatible native graph, explicitly opt in and supply a
proper immutable workflow build identifier:

```python
with RecoverAI(build="my-app-v1") as recover:
    app = recover.instrument(graph, capture_checkpoint=True)
    result = app.invoke(inputs, config=config)
```

This exports only opaque checkpoint references on failure; it does **not** authorize automatic
recovery. The registered application worker, exact checkpoint evidence, human approval and safety
policy remain required. See [real native recovery demo](../README.md#end-to-end-local-recovery-demo).

Generic Python applications can use the same client to mark steps without a framework dependency:

```python
with RecoverAI() as recover:
    with recover.observe(framework="python") as run:
        with run.step("retrieve") as retrieval:
            documents = retrieve()
        with run.step("reason", depends_on=[retrieval]):
            result = reason(documents)
```

Generic observation has no native replay authority. Integration authors can also use
`recover.adapter_session(framework="custom", version="1")` to integrate framework callback
hooks using explicit attempt start, completion, failure, skip and gap methods. The same
session works around async calls, with callbacks joined before context exit. Use the
[bundled integrations and adapter conformance guide](ADAPTERS.md) for reserved framework IDs,
capability boundaries and extension tests.

## 5. Try the legacy source example and verify

From the source checkout, with the environment settings above:

```sh
python -m examples.quickstart
python -m examples.quickstart --fail
recoverai doctor --framework langgraph --json
```

The first graph performs a real calculation and succeeds. The second injects a real timeout and
returns a nonzero exit code intentionally. Open the dashboard, select the project and refresh.
Inspect the completed and failed executions. The quickstart is observation-only; use the native
recovery demo for an approved checkpoint resume.

`recoverai doctor` is a read-only check. It needs only the SDK, and never creates a project, sends
a synthetic trace, writes a token file or shows credentials in its output. It checks collector
health, scoped ingestion credentials and event-schema compatibility; it also checks that the
requested LangGraph distribution is installed, not that every runtime feature is compatible.
`first_event_received` means the project has at least one stored canonical event or OTLP span,
not necessarily a complete run or an event from this process. A connected project with no events
is valid and the command exits successfully with instructions to run the application.

| Exit code | Meaning |
|---|---|
| 0 | Collector and scoped credential check passed; may still be awaiting its first event |
| 1 | Collector unreachable, incompatible API, rejected/revoked credential or missing framework |
| 2 | Invalid or missing client configuration |

No response body, URL credentials or exception messages are printed. For credential rejection,
check the project ID and generate/revoke a token from the appropriate owner account. For dropped
events, inspect queue stats and connectivity; never rerun an external action just to repair a trace.
An end-to-end connection test uses a real loopback HTTP server, observes a run with the facade,
verifies the stored trace and revokes the token. Independent developer trials are still required
before claiming a five-minute onboarding experience.
