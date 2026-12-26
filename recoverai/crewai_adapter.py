"""Pinned CrewAI observation-only adapter for synchronous sequential kickoff."""
from contextvars import ContextVar
from importlib.metadata import version
from json import JSONDecodeError
from threading import RLock

from crewai import Crew, Process, Task
from crewai.events import (
    CrewKickoffStartedEvent, CrewKickoffCompletedEvent, CrewKickoffFailedEvent,
    TaskStartedEvent, TaskCompletedEvent, TaskFailedEvent,
)
from crewai.events.event_bus import crewai_event_bus

from .adapters import adapter_session

FRAMEWORK = "crewai"
_ACTIVE = ContextVar("recoverai_crewai_run", default=None)
EVENTS = (CrewKickoffStartedEvent, CrewKickoffCompletedEvent, CrewKickoffFailedEvent,
          TaskStartedEvent, TaskCompletedEvent, TaskFailedEvent)
LIMIT = 8192


def supported(crew, kwargs):
    # Unsupported native modes must run unmodified, without a fabricated trace.
    return (version("crewai") == "1.15.54"
            and isinstance(crew, Crew) and crew.process == Process.sequential
            and not crew.stream and not crew.planning
            and kwargs.get("from_checkpoint") is None
            and all(type(task) is Task and not task.async_execution for task in crew.tasks)
            and len({id(task) for task in crew.tasks}) == len(crew.tasks))


def safe_error(cls):
    """Map a typed callback signal, not its content or a dynamic exception name."""
    if isinstance(cls, type) and issubclass(cls, BaseException):
        if issubclass(cls, TimeoutError):
            return TimeoutError()
        if issubclass(cls, JSONDecodeError):
            return JSONDecodeError("", "", 0)
        if issubclass(cls, ConnectionError):
            return ConnectionError()
    return RuntimeError()


class Capture:
    def __init__(self, crew):
        self.crew = crew
        self.tasks = {id(task): (task, f"task-{i+1}") for i, task in enumerate(crew.tasks)}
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
                if kind in EVENTS[:3]:
                    if source is not self.crew:
                        return
                    label = None
                else:
                    entry = self.tasks.get(id(source))
                    if entry is None or entry[0] is not source:
                        return
                    label = entry[1]
                seq, eid = event.emission_sequence, event.event_id
                if type(seq) is not int or not isinstance(eid, str) or len(eid) > 128 or len(self.rows) >= LIMIT:
                    self.gap = True
                    return
                if kind is TaskFailedEvent:
                    error = safe_error(event.error_type)
                else:
                    error = None
                self.rows.append((seq, eid, kind, label, event.started_event_id, error))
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
        for seq, eid, kind, label, started, error in rows:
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
            if kind is TaskStartedEvent:
                if label in pending:
                    gap = True
                    continue
                pending[label] = (eid, session.start_step(label))
                labels.add(label)
            else:
                previous = pending.get(label)
                if previous is None or (started is not None and started != previous[0]):
                    gap = True
                    continue
                pending.pop(label)
                if kind is TaskCompletedEvent:
                    session.complete_step(previous[1])
                else:
                    session.fail_step(previous[1], error)
        if (gap or pending or not root or not ended
                or (outcome == "completed" and labels != {v[1] for v in self.tasks.values()})):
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
