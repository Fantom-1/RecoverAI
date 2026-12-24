"""Framework-neutral synchronous observation. No replay authority is granted."""
from contextlib import contextmanager
import re
from uuid import uuid4

from .sdk import Trace


def opaque(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", value):
        raise ValueError("Use a non-sensitive static identifier (1-96 ASCII characters)")
    return value


def failure(error):
    if isinstance(error, TimeoutError):
        return {"error_class":"TimeoutError","error_code":"TIMEOUT"}
    return {"error_class":"UnhandledError","error_code":"UNKNOWN"}


class Run:
    def __init__(self, trace):
        self.trace = trace
        self.execution_id = trace.base["execution_id"]
        self.known = set()
        self.closed = False

    @contextmanager
    def step(self, name, *, depends_on=()):
        if self.closed:
            raise RuntimeError("Run already finished")
        name = opaque(name)
        parents = list(depends_on)
        if len(parents)>128 or len(set(parents))!=len(parents) or not set(parents)<=self.known:
            raise ValueError("Dependencies must identify distinct earlier attempts in this run")
        attempt = uuid4().hex
        fields = {"node_id":name,"node_name":name,"attempt_id":attempt}
        if parents:
            fields["depends_on"] = parents
        self.trace.emit("node.started", **fields)
        try:
            yield attempt
        except BaseException as error:
            self.trace.emit("node.failed", **fields, **failure(error))
            raise
        else:
            self.trace.emit("node.completed", **fields)
        finally:
            self.known.add(attempt)


@contextmanager
def observe(sink, *, framework="python", version="1", build="v1"):
    """Wrap an existing workflow and explicitly mark steps and their dependencies.

    Identifiers must be non-sensitive. Inputs, outputs and exception messages are never captured.
    This observer intentionally has no checkpoint or recovery methods.
    """
    trace = Trace(sink, opaque(framework), opaque(version), opaque(build))
    run = Run(trace)
    trace.emit("run.started")
    try:
        yield run
    except Exception as error:
        trace.emit("run.failed", **failure(error))
        raise
    except BaseException:
        trace.emit("run.interrupted")
        raise
    else:
        trace.emit("run.completed")
    finally:
        run.closed = True
