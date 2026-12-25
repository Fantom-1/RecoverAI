"""Optional OpenAI Agents SDK adapter. It never exports application payloads."""
from importlib.metadata import version

from agents import RunHooks, Runner

from .adapters import adapter_session

FRAMEWORK = "openai-agents"


class ObservationHooks(RunHooks):
    """One hook instance per native run; original hooks are awaited exactly once.

    Callback arguments are passed unmodified to the caller's hooks, never to the
    exporter. The SDK's end hooks attest callback completion, not business success.
    """
    def __init__(self, session, delegate=None):
        self.session = session
        self.delegate = delegate
        self.agents = {}
        self.tools = {}
        self.pending = {}
        self.ambiguous = set()

    def _safe(self, action, *args):
        if self.session.closed:
            return
        try:
            action(*args)
        except Exception:
            self.session.gap()

    async def _delegate(self, method, args, kwargs):
        if self.delegate is not None:
            await getattr(self.delegate, method)(*args, **kwargs)

    @staticmethod
    def _arg(args, kwargs, position, name):
        return args[position] if len(args) > position else kwargs[name]

    def _agent_label(self, agent):
        key = id(agent)
        if key not in self.agents:
            # Retain a local reference to avoid identity reuse; never serialize it.
            self.agents[key] = (agent, f"agent-{len(self.agents)+1}")
        return self.agents[key][1]

    def _tool_label(self, tool):
        key = id(tool)
        if key not in self.tools:
            self.tools[key] = (tool, f"tool-{len(self.tools)+1}")
        return self.tools[key][1]

    def _marker(self, label):
        aid = self.session.start_step(label)
        self.session.complete_step(aid)

    def _start(self, key, label):
        if key in self.ambiguous or key in self.pending:
            # We cannot reliably correlate an overlapping callback using this key.
            self.ambiguous.add(key)
            self.session.gap()
            return
        self.pending[key] = self.session.start_step(label)

    def _end(self, key):
        if key in self.ambiguous or key not in self.pending:
            self.session.gap()
            return
        self.session.complete_step(self.pending.pop(key))

    @staticmethod
    def _tool_key(context, agent):
        # Native call IDs are only in-memory correlation keys, never event fields.
        call_id = getattr(context, "tool_call_id", None)
        if not isinstance(call_id, str) or not call_id or len(call_id) > 512:
            raise ValueError("Tool callback lacks a usable call identifier")
        return ("tool", id(agent), call_id)

    async def on_agent_start(self, *args, **kwargs):
        self._safe(lambda: self._marker(self._agent_label(self._arg(args, kwargs, 1, "agent")) + "-entry"))
        await self._delegate("on_agent_start", args, kwargs)

    async def on_agent_end(self, *args, **kwargs):
        self._safe(lambda: self._marker(self._agent_label(self._arg(args, kwargs, 1, "agent")) + "-answer"))
        await self._delegate("on_agent_end", args, kwargs)

    async def on_handoff(self, *args, **kwargs):
        self._safe(lambda: self._marker(self._agent_label(self._arg(args, kwargs, 1, "from_agent")) +
                                        "-handoff-" + self._agent_label(self._arg(args, kwargs, 2, "to_agent"))))
        await self._delegate("on_handoff", args, kwargs)

    def _model_start(self, agent):
        self._start(("model", id(agent)), self._agent_label(agent) + "-model")

    async def on_llm_start(self, *args, **kwargs):
        self._safe(lambda: self._model_start(self._arg(args, kwargs, 1, "agent")))
        await self._delegate("on_llm_start", args, kwargs)

    async def on_llm_end(self, *args, **kwargs):
        self._safe(lambda: self._end(("model", id(self._arg(args, kwargs, 1, "agent")))))
        await self._delegate("on_llm_end", args, kwargs)

    async def on_tool_start(self, *args, **kwargs):
        self._safe(lambda: self._start(self._tool_key(self._arg(args, kwargs, 0, "context"),
                                                       self._arg(args, kwargs, 1, "agent")),
                                       self._tool_label(self._arg(args, kwargs, 2, "tool"))))
        await self._delegate("on_tool_start", args, kwargs)

    async def on_tool_end(self, *args, **kwargs):
        self._safe(lambda: self._end(self._tool_key(self._arg(args, kwargs, 0, "context"),
                                                     self._arg(args, kwargs, 1, "agent"))))
        await self._delegate("on_tool_end", args, kwargs)

    def finish(self):
        if self.pending or self.ambiguous:
            self.session.gap()


async def run_agents(sink, build, starting_agent, input, *, hooks=None, **kwargs):
    """Await one real Runner.run call; preserve native responses and exceptions.

    No automatic changes to agent, model, SDK tracing policy, run_config or
    application hooks. No checkpoint, state, tool arguments or result is exported.
    """
    with adapter_session(sink, framework=FRAMEWORK, version=version("openai-agents"),
                         build=build) as session:
        observer = ObservationHooks(session, hooks)
        try:
            result = await Runner.run(starting_agent, input, hooks=observer, **kwargs)
        finally:
            observer.finish()
        if result.interruptions or result.checkpoint_reason is not None:
            session._finish("interrupted")
        return result
