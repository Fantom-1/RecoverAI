"""Synchronous LangGraph observation adapter. Recovery remains native-worker only."""
from importlib.metadata import version
import re

from langchain_core.callbacks import BaseCallbackHandler
from .sdk import Trace


def error_fields(error):
    name = "TimeoutError" if isinstance(error, TimeoutError) else "UnhandledError"
    return dict(error_class=name, error_code="TIMEOUT" if name == "TimeoutError" else "UNKNOWN")


class Callback(BaseCallbackHandler):
    def __init__(self, trace):
        self.trace = trace
        self.root = None
        self.nodes = {}

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, metadata=None, **kwargs):
        if self.root is None:
            self.root = run_id
            return
        node = (metadata or {}).get("langgraph_node")
        if parent_run_id != self.root or not isinstance(node,str):
            return
        name = node if re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}",node) else "redacted_node"
        self.nodes[run_id] = dict(node_id=name,node_name=name,attempt_id=run_id.hex)
        self.trace.emit("node.started", **self.nodes[run_id])

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        if run_id in self.nodes:
            self.trace.emit("node.completed", **self.nodes.pop(run_id))

    def on_chain_error(self, error, *, run_id, **kwargs):
        if run_id in self.nodes:
            self.trace.emit("node.failed", **self.nodes.pop(run_id), **error_fields(error))


def invoke(graph, inputs, *, sink, build, config=None, capture_checkpoint=False, execution_id=None, **kwargs):
    """Observe invoke with callback-list config. Does not change graph or persist raw state."""
    trace = Trace(sink,"langgraph",version("langgraph"),build)
    if execution_id is not None:
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}",execution_id):
            raise ValueError("execution_id must be an opaque identifier")
        trace.base["execution_id"] = execution_id
    cfg = dict(config or {})
    callbacks = cfg.get("callbacks") or []
    if not isinstance(callbacks, list):
        raise ValueError("This adapter supports callback lists only")
    handler = Callback(trace)
    cfg["callbacks"] = [*callbacks, handler]
    trace.emit("run.started")
    try:
        value = graph.invoke(inputs, config=cfg, **kwargs)
    except BaseException as exc:
        if capture_checkpoint:
            try:
                native = graph.get_state(config).config["configurable"]
                thread, checkpoint = native["thread_id"], native["checkpoint_id"]
                if all(isinstance(x,str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}",x)
                       for x in (thread,checkpoint)):
                    trace.emit("checkpoint.saved",thread_ref=thread,checkpoint_ref=checkpoint)
            except Exception:
                pass
        trace.emit("run.failed", **error_fields(exc))
        raise
    if isinstance(value,dict) and value.get("__interrupt__"):
        trace.emit("run.interrupted")
    else:
        trace.emit("run.completed")
    return value
