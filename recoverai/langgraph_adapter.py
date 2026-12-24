"""Synchronous LangGraph observation adapter. Recovery remains native-worker only."""
import re
from threading import RLock

from langchain_core.callbacks import BaseCallbackHandler

from .adapters import AdapterRun
from .config import identifier
from .runtime import native_runtime
from .sdk import Trace


class Callback(BaseCallbackHandler):
    def __init__(self, session):
        self.session = session
        self.root = None
        self.nodes = {}
        self._lock = RLock()

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None, metadata=None, **kwargs):
        with self._lock:
            if self.session.closed:
                return
            if self.root is None:
                self.root = run_id
                return
            node = (metadata or {}).get("langgraph_node")
            if parent_run_id != self.root or not isinstance(node, str):
                return
            name = node if re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", node) else "redacted_node"
            try:
                if run_id in self.nodes:
                    raise ValueError("duplicate callback")
                self.nodes[run_id] = self.session.start_step(name, attempt_id=run_id.hex)
            except (ValueError, TypeError, AttributeError):
                self.session.gap()

    def _terminal(self, run_id, error=None):
        with self._lock:
            if self.session.closed or run_id not in self.nodes:
                return
            aid = self.nodes[run_id]
            try:
                if error is None:
                    self.session.complete_step(aid)
                else:
                    self.session.fail_step(aid, error)
            except (ValueError, TypeError):
                self.session.gap()

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        self._terminal(run_id)

    def on_chain_error(self, error, *, run_id, **kwargs):
        self._terminal(run_id, error)

    def finish(self, status, *, error=None):
        with self._lock:
            if self.root is None:
                self.session.gap()
            self.session._finish(status, error=error)


def invoke(graph, inputs, *, sink, build, config=None, capture_checkpoint=False, execution_id=None, **kwargs):
    """Observe invoke with callback-list config. Does not change graph or persist raw state."""
    cfg = dict(config or {})
    callbacks = cfg.get("callbacks") or []
    if not isinstance(callbacks, list):
        raise ValueError("This adapter supports callback lists only")
    trace = Trace(sink, "langgraph", native_runtime(), identifier(build, "workflow build"))
    if execution_id is not None:
        trace.base["execution_id"] = identifier(execution_id, "execution ID")
    session = AdapterRun(trace)
    handler = Callback(session)
    cfg["callbacks"] = [*callbacks, handler]
    try:
        value = graph.invoke(inputs, config=cfg, **kwargs)
    except BaseException as exc:
        if capture_checkpoint and isinstance(exc, Exception):
            try:
                native = graph.get_state(config).config["configurable"]
                thread, checkpoint = native["thread_id"], native["checkpoint_id"]
                if all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", x)
                       for x in (thread, checkpoint)):
                    trace.emit("checkpoint.saved", thread_ref=thread, checkpoint_ref=checkpoint)
            except Exception:
                pass
        if isinstance(exc, Exception):
            handler.finish("failed", error=exc)
        else:
            handler.finish("interrupted")
        raise
    if isinstance(value, dict) and value.get("__interrupt__"):
        handler.finish("interrupted")
    else:
        handler.finish("completed")
    return value
