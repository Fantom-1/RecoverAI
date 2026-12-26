"""Pinned CrewAI observation-only adapter for synchronous sequential kickoff."""
from contextvars import ContextVar
from importlib.metadata import version
from json import JSONDecodeError
from threading import RLock

from crewai import Crew, Process, Task
from crewai.events import (
    CrewKickoffStartedEvent, CrewKickoffCompletedEvent, CrewKickoffFailedEvent,
    TaskStartedEvent, TaskCompletedEvent, TaskFailedEvent,
    AgentExecutionStartedEvent, AgentExecutionCompletedEvent, AgentExecutionErrorEvent,
    ToolUsageStartedEvent, ToolUsageFinishedEvent, ToolUsageErrorEvent,
)
from crewai.events.event_bus import crewai_event_bus

from .adapters import adapter_session, ToolFailureSignal

FRAMEWORK = "crewai"
_ACTIVE = ContextVar("recoverai_crewai_run", default=None)
ROOT_EVENTS = (CrewKickoffStartedEvent, CrewKickoffCompletedEvent, CrewKickoffFailedEvent)
TASK_EVENTS = (TaskStartedEvent, TaskCompletedEvent, TaskFailedEvent)
AGENT_EVENTS = (AgentExecutionStartedEvent, AgentExecutionCompletedEvent, AgentExecutionErrorEvent)
TOOL_EVENTS = (ToolUsageStartedEvent, ToolUsageFinishedEvent, ToolUsageErrorEvent)
EVENTS = ROOT_EVENTS + TASK_EVENTS + AGENT_EVENTS + TOOL_EVENTS
STARTS = (TaskStartedEvent, AgentExecutionStartedEvent, ToolUsageStartedEvent)
COMPLETES = (TaskCompletedEvent, AgentExecutionCompletedEvent, ToolUsageFinishedEvent)
LIMIT = 8192


def supported(crew, kwargs):
    # Unsupported native modes must run unmodified, without a fabricated trace.
    return (version("crewai") == "1.15.54"
            and isinstance(crew, Crew) and crew.process == Process.sequential
            and not crew.stream and not crew.planning
            and kwargs.get("from_checkpoint") is None
            and all(type(task) is Task and not task.async_execution for task in crew.tasks)
            and len({id(task) for task in crew.tasks}) == len(crew.tasks))


def safe_error(cls, fallback=RuntimeError):
    """Map a typed callback signal, not its content or a dynamic exception name."""
    if isinstance(cls, type) and issubclass(cls, BaseException):
        if issubclass(cls, TimeoutError):
            return TimeoutError()
        if issubclass(cls, JSONDecodeError):
            return JSONDecodeError("", "", 0)
        if issubclass(cls, ConnectionError):
            return ConnectionError()
    return fallback()


class Capture:
    def __init__(self, crew):
        self.crew = crew
        self.tasks = {id(task): (task, f"task-{i+1}") for i, task in enumerate(crew.tasks)}
        self.agents = {id(agent): (agent, f"agent-{i+1}") for i, agent in enumerate(crew.agents)}
        self.sources = {}  # retain tool source identity until projection; never export it
        self.rows = []
        self.lock = RLock()
        self.closed = False
        self.gap = False

    def handler(self, source, event):
        # CrewAI copies ContextVars into callback worker threads. Never correlate
        # independent runs using task name, serialized event payload or timing.
        if _ACTIVE.get() is not self:
            return
        with self.lock:
            if self.closed:
                return
            try:
                kind = type(event)
                label, scope, parent_scope, error = None, None, None, None
                if kind in ROOT_EVENTS:
                    if source is not self.crew:
                        return
                elif kind in TASK_EVENTS:
                    entry = self.tasks.get(id(source))
                    if entry is None or entry[0] is not source:
                        return
                    label = entry[1]
                    scope = ("task", label)
                    if kind is TaskFailedEvent:
                        error = safe_error(event.error_type)
                elif kind in AGENT_EVENTS or kind in TOOL_EVENTS:
                    task = event.task if kind in AGENT_EVENTS else getattr(source, "task", None)
                    entry = self.tasks.get(id(task))
                    if entry is None or entry[0] is not task:
                        # Unrelated nested/unobserved crew activity must not be attributed.
                        return
                    agent = source if kind in AGENT_EVENTS else getattr(source, "agent", None)
                    agent_entry = self.agents.get(id(agent))
                    if (agent_entry is None or agent_entry[0] is not agent or task.agent is not agent
                            or (kind in AGENT_EVENTS and event.agent is not agent)):
                        self.gap = True
                        return
                    task_label, agent_label = entry[1], agent_entry[1]
                    agent_scope = ("agent", task_label, agent_label)
                    if kind in AGENT_EVENTS:
                        label = task_label + "-" + agent_label
                        scope, parent_scope = agent_scope, ("task", task_label)
                        if kind is AgentExecutionErrorEvent:
                            # The event exposes text, not a typed exception.
                            error = RuntimeError()
                    else:
                        if event.task_id != str(task.id) or (event.agent_id is not None
                                and event.agent_id != str(agent.id)):
                            self.gap = True
                            return
                        if len(self.sources) >= LIMIT:
                            self.gap = True
                            return
                        self.sources[id(source)] = source
                        scope, parent_scope = ("tool", task_label, agent_label, id(source)), agent_scope
                        label = task_label + "-" + agent_label
                        if kind is ToolUsageErrorEvent:
                            # The lifecycle proves a tool error, not a root cause.
                            error = safe_error(type(event.error), ToolFailureSignal)
                        elif kind is ToolUsageFinishedEvent and event.failure is not None:
                            error = ToolFailureSignal()
                else:
                    return
                seq, eid, started = event.emission_sequence, event.event_id, event.started_event_id
                if (type(seq) is not int or not isinstance(eid, str) or len(eid) > 128
                        or (started is not None and (not isinstance(started, str) or len(started) > 128))
                        or len(self.rows) >= LIMIT):
                    self.gap = True
                    return
                self.rows.append((seq, eid, kind, label, scope, parent_scope, started, error))
            except Exception:
                self.gap = True

    def finish(self, session, outcome):
        with self.lock:
            self.closed = True
            rows = sorted(self.rows, key=lambda row: row[0])
            gap = self.gap
        pending, seen, labels = {}, set(), set()
        root, ended = None, False
        last = None
        tool_count = 0
        agent_seen = set()
        for seq, eid, kind, label, scope, parent_scope, started, error in rows:
            if eid in seen or (last is not None and seq <= last):
                gap = True
                continue
            seen.add(eid)
            last = seq
            if kind is CrewKickoffStartedEvent:
                if root is not None or ended:
                    gap = True
                else:
                    root = eid
                continue
            if root is None or ended:
                gap = True
                continue
            if kind in (CrewKickoffCompletedEvent, CrewKickoffFailedEvent):
                expected = CrewKickoffCompletedEvent if outcome == "completed" else CrewKickoffFailedEvent
                if kind is not expected or (started is not None and started != root):
                    gap = True
                ended = True
                continue
            if kind in STARTS:
                if scope in pending or (parent_scope is not None and parent_scope not in pending):
                    gap = True
                    continue
                if kind is ToolUsageStartedEvent:
                    tool_count += 1
                    label += f"-tool-{tool_count}"
                elif kind is TaskStartedEvent:
                    labels.add(label)
                elif kind is AgentExecutionStartedEvent:
                    agent_seen.add(scope[1])
                pending[scope] = (eid, session.start_step(label), parent_scope)
            else:
                previous = pending.get(scope)
                if (previous is None or (started is not None and started != previous[0])
                        or any(value[2] == scope for value in pending.values())):
                    gap = True
                    continue
                pending.pop(scope)
                if kind in COMPLETES and error is None:
                    session.complete_step(previous[1])
                else:
                    session.fail_step(previous[1], error or RuntimeError())
        if (gap or pending or not root or not ended
                or (outcome == "completed" and (labels != {v[1] for v in self.tasks.values()}
                    or agent_seen != labels))):
            session.gap()


def invoke(crew, *, sink, build, **kwargs):
    """Observe exactly one kickoff; leave native result, exception and hooks intact."""
    with adapter_session(sink, framework=FRAMEWORK, version=version("crewai"), build=build) as session:
        capture = Capture(crew)
        token = _ACTIVE.set(capture)
        registered = []
        handler = capture.handler
        outcome = "interrupted"
        try:
            try:
                for kind in EVENTS:
                    crewai_event_bus.register_handler(kind, handler)
                    registered.append(kind)
            except Exception:
                capture.gap = True
            try:
                result = crew.kickoff(**kwargs)
            except Exception:
                outcome = "failed"
                raise
            else:
                outcome = "completed"
                return result
        finally:
            # Bounded drain; unlike scoped_handlers, removal affects only our callback.
            try:
                if not crewai_event_bus.flush(timeout=2):
                    capture.gap = True
            except Exception:
                capture.gap = True
            for kind in registered:
                try:
                    crewai_event_bus.off(kind, handler)
                except Exception:
                    capture.gap = True
            _ACTIVE.reset(token)
            try:
                capture.finish(session, outcome)
            except Exception:
                session.gap()
