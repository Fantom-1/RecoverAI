# CrewAI observation (RA-28A)
 
Draft engineering integration. CrewAI 1.15.54 supports Python 3.12 and 3.13; use a separate SDK environment because its HTTPX, OpenAI, MCP and aiosqlite requirements conflict with RecoverAI's existing combined profile. Start the RecoverAI collector independently using the existing server instructions. Do not combine the CrewAI extra with other framework extras unless separately verified.

```sh
python -m pip install ".[crewai]"  # from a local checkout; not published
```

In your existing synchronous sequential Crew:

```python
from recoverai import RecoverAI

with RecoverAI() as client:
    result = client.run_crewai(crew, inputs={"topic": "example"})
```

The adapter observes the existing call once. It records task lifecycle events with static task labels and typed error signals only. It does not export prompts, outputs, roles, task descriptions, native event IDs, or tool arguments. Callback registration/removal uses only the adapter's own handler; a context-local run marker filters unrelated executions. Task events are projected after the invocation using observed emission order, not native timestamps; do not use these timings for latency profiling. A bounded event drain and correlation checks mark missing or contradictory evidence incomplete. It never retries, resumes, or exposes native checkpoints.

Initial scope is non-streaming, non-planning, synchronous sequential crews using ordinary synchronous tasks, without checkpoint replay. Unsupported modes are passed through once and counted as skipped invocations. Flow, hierarchical, concurrent task, agent-level and tool-level observation are not yet verified. Recovery remains LangGraph-only; CrewAI is observation and advisory only.

CrewAI has its own telemetry and tracing configuration. For offline tests, set CREWAI_DISABLE_TELEMETRY=true, CREWAI_TRACING_ENABLED=false and OTEL_SDK_DISABLED=true before importing CrewAI; use local models and keep payload sharing disabled. RecoverAI does not silently change the application's telemetry policy.

Before integration acceptance: real CrewAI execution, failure, callback cleanup, unrelated-run isolation, redaction, platform wheel installation and dependency audit must pass. Do not claim production compatibility until validated.

## Collector and quickstart

Create a CrewAI project using the dashboard and set its scoped SDK environment values. Check the connection using `recoverai doctor --framework crewai`. After setting the three telemetry opt-out variables above, try `recoverai demo --framework crewai` and `recoverai demo --framework crewai --fail`. Both use a deterministic local model; the second deliberately raises a task callback timeout. The collector runs in a separate environment.

## Initial platform checkpoint

Commit `59bb3fbb40221e111b62d594a46fb3a825a99e71` passed the six-platform wheel matrix (Python 3.12/3.13 on Linux, Windows and macOS) and strict isolated dependency audit. Three native execution tests per cell verified success, user listener preservation, failure propagation and closed-client pass-through. [Workflow evidence](https://github.com/Fantom-1/RecoverAI/actions/runs/51997836033). The dashboard and collector onboarding extension requires fresh CI; no release is authorized.
