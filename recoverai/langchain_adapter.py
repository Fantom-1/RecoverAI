"""Observation-only LangChain Core Runnable invoke adapter."""
from importlib.metadata import version
from threading import RLock
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

from .adapters import adapter_session


class RunnableCallbacks(BaseCallbackHandler):
    """Track documented callback lifecycles without recording application data."""
    run_inline = True

    def __init__(self, session):
        self.session = session
        self._lock = RLock()
        self._runs = {}
        self._active = set()

    def _start(self, run_id, kind):
        with self._lock:
            if self.session.closed:
                return
            try:
                if not isinstance(run_id, UUID) or run_id in self._runs:
                    raise ValueError("Invalid or duplicate callback ID")
                # Native IDs never leave the callback map. Parent containment is
                # not a dependency edge, so no edges are inferred from callbacks.
                self._runs[run_id] = self.session.start_step(kind)
                self._active.add(run_id)
            except (ValueError, TypeError, RuntimeError):
                self.session.gap()

    def _end(self, run_id, error=None):
        with self._lock:
            if self.session.closed:
                return
            try:
                if run_id not in self._active:
                    raise ValueError("Unknown or duplicate terminal callback")
                aid = self._runs[run_id]
                if error is None:
                    self.session.complete_step(aid)
                else:
                    self.session.fail_step(aid, error)
                self._active.remove(run_id)
            except (ValueError, TypeError, RuntimeError):
                self.session.gap()

    def on_chain_start(self, serialized, inputs, *, run_id, **kwargs):
        self._start(run_id, "chain")

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        self._end(run_id)

    def on_chain_error(self, error, *, run_id, **kwargs):
        self._end(run_id, error)

    def on_llm_start(self, serialized, prompts, *, run_id, **kwargs):
        self._start(run_id, "model")

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self._start(run_id, "model")

    def on_llm_end(self, response, *, run_id, **kwargs):
        self._end(run_id)

    def on_llm_error(self, error, *, run_id, **kwargs):
        self._end(run_id, error)

    def on_tool_start(self, serialized, input_str, *, run_id, **kwargs):
        self._start(run_id, "tool")

    def on_tool_end(self, output, *, run_id, **kwargs):
        self._end(run_id)

    def on_tool_error(self, error, *, run_id, **kwargs):
        self._end(run_id, error)

    def on_retriever_start(self, serialized, query, *, run_id, **kwargs):
        self._start(run_id, "retriever")

    def on_retriever_end(self, documents, *, run_id, **kwargs):
        self._end(run_id)

    def on_retriever_error(self, error, *, run_id, **kwargs):
        self._end(run_id, error)

    def finish(self):
        with self._lock:
            if not self._runs or self._active:
                self.session.gap()


def invoke(runnable, inputs, *, sink, build, config=None, **kwargs):
    cfg = dict(config or {})
    callbacks = cfg.get("callbacks") or []
    if not isinstance(callbacks, list):
        raise ValueError("This adapter supports callback lists only")
    with adapter_session(sink, framework="langchain", version=version("langchain-core"), build=build) as run:
        handler = RunnableCallbacks(run)
        cfg["callbacks"] = [*callbacks, handler]
        try:
            return runnable.invoke(inputs, config=cfg, **kwargs)
        finally:
            handler.finish()
