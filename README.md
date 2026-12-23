# RecoverAI

[![Recovery checks](https://github.com/Fantom-1/RecoverAI/actions/workflows/checks.yml/badge.svg)](https://github.com/Fantom-1/RecoverAI/actions/workflows/checks.yml)

RecoverAI is a local-first experiment in human-approved recovery for AI agents. The first milestone resumes a failed LangGraph workflow from SQLite and blocks an uncertain external write.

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

This is a single-host prototype for a fixed graph. The effect declarations are explicit test assumptions. A crash after dispatch leaves a non-reclaimable record needing manual reconciliation. There is no general-purpose SDK, multi-user authentication, hosted dashboard or production recovery worker yet.

## Development

- [Phase checkpoints and routing](docs/CHECKPOINTS.md)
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
The service binds only to loopback. Shared login, token expiry, retention and the actual worker
connection are pending. Only send opaque IDs and bounded metadata, never raw state or credentials.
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
checkpoint references, recovery registration and persistent diagnosis remain pending.
The diagnosis endpoint returns rule matches and evidence IDs, with no execution permission.
