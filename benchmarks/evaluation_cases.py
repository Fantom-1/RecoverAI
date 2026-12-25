"""Public, hand-labelled synthetic trace corpus for regression evaluation.

Labels describe observable evidence, not hidden root causes. No model, network,
or production trace is used. Expectations are authored independently of the rules.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

RUNTIME = "lg-runtime-v1:" + "a" * 64
TIMEOUT = ("TIMEOUT", "TimeoutError")


@dataclass(frozen=True)
class Case:
    name: str
    label: str
    candidate: bool
    required_evidence: tuple[int, ...]
    actions: tuple[str, ...]
    events: tuple[dict, ...]


def build_trace(name, failures=(TIMEOUT,), *, terminal="failed", run_error=TIMEOUT,
                framework="langgraph", runtime=RUNTIME, checkpoint=True,
                gap=False, spacing=8, parallel=False):
    rows = []
    def add(kind, **fields):
        i = len(rows)
        rows.append(dict(schema_version=1, event_id=f"{name}:{i}", project_id="evaluation",
                         execution_id=name, sequence=i, occurred_at=(
                             datetime(2026, 1, 1, tzinfo=timezone.utc) +
                             timedelta(seconds=i*spacing)).isoformat().replace("+00:00","Z"), kind=kind,
                         framework=framework, framework_version=runtime,
                         workflow_version="evaluation-v1", **fields))
    add("run.started")
    nodes = [dict(node_id="lookup", node_name="Lookup", attempt_id=f"a{i}")
             for i in range(len(failures))]
    if parallel:
        for node in nodes:
            add("node.started", **node)
    for node, error in zip(nodes, failures):
        if not parallel:
            add("node.started", **node)
        if error is None:
            add("node.completed", **node)
        else:
            add("node.failed", **node, error_code=error[0], error_class=error[1])
    if checkpoint:
        add("checkpoint.saved", checkpoint_ref="cp", thread_ref=name)
    if terminal:
        if terminal == "failed":
            add("run.failed", error_code=run_error[0], error_class=run_error[1])
        else:
            add("run."+terminal)
    if gap:
        rows.pop(1)
    return tuple(rows)


INSPECT = ("INSPECT_TRACE", "RECONCILE_EXTERNAL_EFFECTS")
REVIEW = INSPECT + ("REQUEST_NATIVE_REVIEW",)


def corpus():
    def case(name, label, candidate, evidence, actions=INSPECT, **kwargs):
        return Case(name, label, candidate, evidence, actions, build_trace(name, **kwargs))
    result = [
        case("timeout", "TIMEOUT", True, (2,), REVIEW),
        case("read-deadline", "TIMEOUT", True, (2,), REVIEW,
             failures=(("READ_DEADLINE","ReadTimeout"),), run_error=("TIMEOUT","TimeoutError")),
        case("malformed-json", "INVALID_OUTPUT", False, (2,),
             failures=(("INVALID_OUTPUT","JSONDecodeError"),), run_error=("INVALID_OUTPUT","ValidationError")),
        case("schema-invalid", "INVALID_OUTPUT", False, (2,),
             failures=(("INVALID_OUTPUT","ValidationError"),), run_error=("INVALID_OUTPUT","ValidationError")),
        case("model-rate-limit", "MODEL_ERROR", False, (2,),
             failures=(("MODEL_RATE_LIMIT","MODEL_ERROR"),), run_error=("MODEL_ERROR","MODEL_ERROR")),
        case("model-service", "MODEL_ERROR", False, (2,),
             failures=(("MODEL_ERROR","ModelServiceError"),), run_error=("MODEL_ERROR","ModelServiceError")),
        case("bad-checkpoint", "STATE_ERROR", False, (2,),
             failures=(("CHECKPOINT_MISMATCH","STATE_ERROR"),), run_error=("STATE_ERROR","STATE_ERROR")),
        case("bad-state", "STATE_ERROR", False, (2,),
             failures=(("STATE_ERROR","StateValidation"),), run_error=("STATE_ERROR","StateValidation")),
        case("tool-error", "TOOL_ERROR", False, (2,),
             failures=(("TOOL_ERROR","ToolFailure"),), run_error=("TOOL_ERROR","ToolFailure")),
        case("dependency", "EXTERNAL_DEPENDENCY_ERROR", False, (2,),
             failures=(("DEPENDENCY_UNAVAILABLE","DependencyError"),), run_error=("EXTERNAL_DEPENDENCY_ERROR","DependencyError")),
        case("dependency-outage", "EXTERNAL_DEPENDENCY_ERROR", False, (2,),
             failures=(("EXTERNAL_DEPENDENCY_ERROR","DependencyError"),), run_error=("EXTERNAL_DEPENDENCY_ERROR","DependencyError")),
        case("three-retries", "RETRY_LOOP", False, (2,4,6), failures=(TIMEOUT,)*3),
        case("four-retries", "RETRY_LOOP", False, (2,4,6), failures=(TIMEOUT,)*4),
        case("parallel-failures", "TIMEOUT", False, (4,5,6), failures=(TIMEOUT,)*3, parallel=True),
        case("slow-retries", "TIMEOUT", False, (2,4,6), failures=(TIMEOUT,)*3, spacing=20),
        case("success-resets-retry", "TIMEOUT", False, (2,6,8), failures=(TIMEOUT,None,TIMEOUT,TIMEOUT)),
        case("unknown", "UNKNOWN", False, (2,), failures=(("UNKNOWN","UnhandledError"),), run_error=("UNKNOWN","UnhandledError")),
        case("lookalike", "UNKNOWN", False, (2,), failures=(("NOT_TIMEOUT","TimeoutErrorLike"),), run_error=("NOT_TIMEOUT","TimeoutErrorLike")),
        case("signal-conflict", "UNKNOWN", False, (2,4), run_error=("TOOL_ERROR","ToolError")),
        case("intra-event-conflict", "UNKNOWN", False, (2,4), failures=(("TOOL_ERROR","TimeoutError"),)),
        case("missing-start", "TIMEOUT", False, (2,), gap=True),
        case("missing-checkpoint", "TIMEOUT", False, (2,), checkpoint=False),
        case("legacy-runtime", "TIMEOUT", False, (2,), runtime="1.0.0"),
        case("custom-framework", "TIMEOUT", False, (2,), framework="custom"),
        case("otel-observed", "TIMEOUT", False, (2,), framework="opentelemetry"),
        case("run-level-only", "TIMEOUT", False, (2,), failures=()),
        case("interrupted", "UNKNOWN", False, (), ("INSPECT_TRACE",), failures=(), terminal="interrupted"),
        case("still-running", "UNKNOWN", False, (), ("INSPECT_TRACE",), failures=(), terminal=None),
        case("completed", "UNKNOWN", False, (), ("STOP",), failures=(None,), terminal="completed"),
        case("completed-after-failure", "TIMEOUT", False, (2,), ("STOP",), failures=(TIMEOUT,None), terminal="completed"),
        case("unknown-run-signal", "TIMEOUT", False, (2,), run_error=("UNKNOWN","UnhandledError")),
        case("unknown-node-signal", "TIMEOUT", False, (4,), failures=(("UNKNOWN","UnhandledError"),)),
    ]
    return tuple(result)
