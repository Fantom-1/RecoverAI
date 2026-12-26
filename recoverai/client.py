"""Small, opt-in synchronous facade. Instrumentation does not grant recovery authority."""
import threading

from .config import Settings, identifier
from .sdk import EventSink
from .adapters import adapter_session


class InstrumentedGraph:
    """Invoke wrapper, not a replacement for the native compiled graph."""
    def __init__(self, graph, client, build, capture_checkpoint, adapter):
        self.graph, self._client = graph, client
        self._build, self._capture, self._adapter = build, capture_checkpoint, adapter

    def invoke(self, input, config=None, **kwargs):
        # Do not alter an existing application's callback manager. Deliberate unobserved
        # pass-through is visible in client stats; never retry an invocation on an exception.
        if (config is not None and not isinstance(config,dict)) or (
            isinstance(config,dict) and config.get("callbacks") is not None and
            not isinstance(config["callbacks"],list)):
            self._client._skip()
            return self.graph.invoke(input,config=config,**kwargs)
        if self._client._sink.closed:
            self._client._skip()
            return self.graph.invoke(input,config=config,**kwargs)
        return self._adapter(self.graph,input,sink=self._client._sink,build=self._build,
                             config=config,capture_checkpoint=self._capture,**kwargs)


class RecoverAI:
    """Connect using environment variables or explicitly supplied project credentials.

    No network request or stored credential at initialization. Use one client per process,
    not per node, and close it on application shutdown to drain the bounded queue.
    """
    def __init__(self, *, url=None, project=None, token=None, build=None, capacity=1000, request_timeout=2):
        self.settings=Settings.from_env(url=url,project=project,token=token,build=build)
        self._sink=EventSink(self.settings.url,self.settings.project,self.settings.token,capacity=capacity,
                             request_timeout=request_timeout)
        self._lock=threading.Lock()
        self._skipped=0

    def instrument(self, graph, *, build=None, capture_checkpoint=False):
        """Wrap synchronous LangGraph invoke only; the original graph is accessible via .graph."""
        if not callable(getattr(graph,"invoke",None)):
            raise TypeError("An existing compiled LangGraph with invoke() is required")
        resolved=build if build is not None else self.settings.build
        if capture_checkpoint and resolved is None:
            raise ValueError("Checkpoint capture requires an explicit workflow build identifier")
        resolved=identifier(resolved if resolved is not None else "dev","workflow build")
        try:
            from .langgraph_adapter import invoke
        except ModuleNotFoundError:
            raise RuntimeError("Install the LangGraph extra: pip install recoverai[langgraph]") from None
        return InstrumentedGraph(graph,self,resolved,capture_checkpoint,invoke)

    def run_langchain(self, runnable, input, *, config=None, build=None, **kwargs):
        """Observe a synchronous LangChain Core Runnable.invoke (optional extra)."""
        if not callable(getattr(runnable, "invoke", None)):
            raise TypeError("An existing Runnable with invoke() is required")
        resolved = identifier(build if build is not None else (self.settings.build or "dev"),
                              "workflow build")
        if self._sink.closed or (config is not None and not isinstance(config, dict)) or (
            isinstance(config, dict) and config.get("callbacks") is not None and
            not isinstance(config["callbacks"], list)
        ):
            self._skip()
            return runnable.invoke(input, config=config, **kwargs)
        try:
            from .langchain_adapter import invoke
        except ModuleNotFoundError as error:
            if error.name == "langchain_core":
                raise RuntimeError("Install the LangChain extra: pip install recoverai[langchain]") from None
            raise
        return invoke(runnable, input, sink=self._sink, build=resolved, config=config, **kwargs)

    async def run_agents(self, starting_agent, input, *, build=None, hooks=None, **kwargs):
        """Observe one OpenAI Agents SDK Runner.run invocation (optional extra)."""
        resolved=identifier(build if build is not None else (self.settings.build or "dev"),
                            "workflow build")
        try:
            from .agents_adapter import run_agents, Runner
        except ModuleNotFoundError as error:
            if error.name == "agents":
                raise RuntimeError("Install the Agents extra: pip install recoverai[agents]") from None
            raise
        if self._sink.closed:
            self._skip()
            return await Runner.run(starting_agent,input,hooks=hooks,**kwargs)
        return await run_agents(self._sink,resolved,starting_agent,input,hooks=hooks,**kwargs)

    async def run_pydantic(self, agent, prompt, *, build=None, **kwargs):
        """Observe the public Pydantic AI graph iterator (optional extra)."""
        resolved=identifier(build if build is not None else (self.settings.build or "dev"),
                            "workflow build")
        try:
            from .pydantic_adapter import run_pydantic, drive
        except ModuleNotFoundError as error:
            if error.name in ("pydantic_ai","pydantic_graph"):
                raise RuntimeError("Install the Pydantic AI extra: pip install recoverai[pydantic]") from None
            raise
        if self._sink.closed:
            self._skip()
            return await drive(agent,prompt,**kwargs)
        return await run_pydantic(self._sink,resolved,agent,prompt,**kwargs)

    def run_crewai(self, crew, *, build=None, **kwargs):
        """Observe one supported CrewAI kickoff; unsupported modes pass through."""
        if not callable(getattr(crew, "kickoff", None)):
            raise TypeError("An existing CrewAI Crew with kickoff() is required")
        resolved = identifier(build if build is not None else (self.settings.build or "dev"), "workflow build")
        if self._sink.closed:
            self._skip()
            return crew.kickoff(**kwargs)
        try:
            from .crewai_adapter import invoke, supported
        except ModuleNotFoundError as error:
            if error.name == "crewai":
                raise RuntimeError("Install the CrewAI extra in a separate environment: pip install recoverai[crewai]") from None
            raise
        if not supported(crew, kwargs):
            self._skip()
            return crew.kickoff(**kwargs)
        return invoke(crew, sink=self._sink, build=resolved, **kwargs)

    def adapter_session(self, *, framework="python", version="1", build=None):
        resolved=build if build is not None else (self.settings.build or "dev")
        return adapter_session(self._sink,framework=framework,version=version,build=resolved)

    def observe(self, *, framework="python", version="1", build=None):
        return self.adapter_session(framework=framework,version=version,build=build)

    def _skip(self):
        with self._lock:
            self._skipped+=1

    def stats(self):
        with self._lock:
            return self._sink.stats() | {"skipped_invocations":self._skipped}

    def close(self, timeout=5):
        return self._sink.close(timeout=timeout)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
