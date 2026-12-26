"""Dependency-free adapter lifecycle. Observation is not recovery authority."""
from contextlib import contextmanager
from json import JSONDecodeError
from threading import RLock
from uuid import uuid4

from .config import identifier
from .sdk import Trace


class ToolFailureSignal(Exception):
    """An observed tool lifecycle reports failure without a typed cause."""


def failure(error):
    """Map recognized exceptions without exporting exception text or user data."""
    if isinstance(error, TimeoutError):
        return {"error_class": "TimeoutError", "error_code": "TIMEOUT"}
    # Only allowlisted, typed signals; never inspect text, nested causes or class names.
    if isinstance(error, JSONDecodeError):
        return {"error_class": "JSONDecodeError", "error_code": "INVALID_OUTPUT"}
    if isinstance(error, ConnectionError):
        return {"error_class": "ConnectionError", "error_code": "EXTERNAL_DEPENDENCY_ERROR"}
    if isinstance(error, ToolFailureSignal):
        return {"error_class": "ToolFailureSignal", "error_code": "TOOL_ERROR"}
    return {"error_class": "UnhandledError", "error_code": "UNKNOWN"}


class AdapterRun:
    """One invocation; callbacks may report steps concurrently.

    Adapter code supplies static, non-sensitive identifiers, never payloads.
    Invalid adapter calls raise before emitting; a hook should catch these and mark
    a gap, rather than interrupting or repeating the underlying workload.
    """

    def __init__(self, trace):
        self._trace = trace
        self._lock = RLock()
        self._attempts = {}
        self._closed = False
        self._gap = False
        self.execution_id = trace.base["execution_id"]
        trace.emit("run.started")

    @property
    def closed(self):
        with self._lock:
            return self._closed

    def _require_open(self):
        if self._closed:
            raise RuntimeError("Run already finished")

    def _new(self, name, depends_on, kind, attempt_id):
        self._require_open()
        name = identifier(name, "step name")
        parents = list(depends_on)
        if (len(parents) > 128 or any(not isinstance(p, str) for p in parents)
                or len(set(parents)) != len(parents)
                or not set(parents) <= self._attempts.keys()):
            raise ValueError("Dependencies must identify distinct earlier attempts in this run")
        aid = identifier(attempt_id if attempt_id is not None else uuid4().hex, "attempt ID")
        if aid in self._attempts:
            raise ValueError("Attempt ID already exists; use a fresh ID for every retry")
        fields = dict(node_id=name, node_name=name, attempt_id=aid)
        if parents:
            fields["depends_on"] = parents
        self._attempts[aid] = (fields, kind)
        self._trace.emit("node." + kind, **fields)
        return aid

    def start_step(self, name, *, depends_on=(), attempt_id=None):
        with self._lock:
            return self._new(name, depends_on, "started", attempt_id)

    def skip_step(self, name, *, depends_on=(), attempt_id=None):
        with self._lock:
            return self._new(name, depends_on, "skipped", attempt_id)

    def _finish_step(self, attempt_id, kind, extra):
        with self._lock:
            self._require_open()
            value = self._attempts.get(attempt_id)
            if not value or value[1] != "started":
                raise ValueError("Attempt is unknown or already terminal")
            self._attempts[attempt_id] = (value[0], kind)
            self._trace.emit("node." + kind, **value[0], **extra)

    def complete_step(self, attempt_id):
        self._finish_step(attempt_id, "completed", {})

    def fail_step(self, attempt_id, error):
        if not isinstance(error, BaseException):
            raise TypeError("Pass an exception object, not error text")
        self._finish_step(attempt_id, "failed", failure(error))

    def gap(self):
        """Record a lost/invalid callback once; never invent missing events."""
        with self._lock:
            self._require_open()
            if not self._gap:
                self._gap = True
                self._trace.emit("trace.gap")

    def _finish(self, status, *, error=None):
        with self._lock:
            self._require_open()
            if status not in ("completed", "failed", "interrupted"):
                raise ValueError("Invalid terminal status")
            if status == "failed" and not isinstance(error, BaseException):
                raise TypeError("Failed run requires an exception object")
            # Unfinished attempts remain unfinished, making the projection incomplete.
            self._trace.emit("run." + status, **(failure(error) if status == "failed" else {}))
            self._closed = True

    @contextmanager
    def step(self, name, *, depends_on=()):
        """Convenience context for explicit application steps."""
        # Unlike callback nesting, explicit sequential dependencies must be finished.
        with self._lock:
            parents = list(depends_on)
            if any(not isinstance(p, str) or p not in self._attempts
                   or self._attempts[p][1] == "started" for p in parents):
                raise ValueError("Explicit step dependencies must identify finished attempts")
            aid = self.start_step(name, depends_on=parents)
        try:
            yield aid
        except BaseException as error:
            self.fail_step(aid, error)
            raise
        else:
            self.complete_step(aid)


@contextmanager
def adapter_session(sink, *, framework="python", version="1", build="v1"):
    """Framework-neutral callback session; cannot issue native checkpoint events."""
    framework = identifier(framework, "framework")
    if framework in ("langgraph", "opentelemetry"):
        raise ValueError("Use the bundled integration for reserved framework identifiers")
    session = AdapterRun(Trace(sink, framework, identifier(version, "framework version"),
                               identifier(build, "workflow build")))
    try:
        yield session
    except Exception as error:
        if not session.closed:
            session._finish("failed", error=error)
        raise
    except BaseException:
        if not session.closed:
            session._finish("interrupted")
        raise
    else:
        if not session.closed:
            session._finish("completed")
