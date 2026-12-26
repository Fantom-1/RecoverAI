"""Bounded best-effort event export, independent of the agent runtime."""
import json
import queue
import threading
from datetime import datetime, timezone
from urllib.request import Request
from .worker import collector_opener
from uuid import uuid4


class EventSink:
    def __init__(self, url, project, token, *, transport=None, capacity=1000, request_timeout=2):
        if capacity < 1:
            raise ValueError("capacity must be positive")
        if type(request_timeout) is not int or not 1 <= request_timeout <= 10:
            raise ValueError("request_timeout must be an integer from 1 to 10 seconds")
        self.request_timeout = request_timeout
        self.url, self.project, self.token = url, project, token
        self.transport = transport or self._send
        self.pending = queue.Queue(maxsize=capacity)
        self.lock = threading.Lock()
        self.dropped = 0
        self.delivered = 0
        self.outstanding = 0
        self.closed = False
        self.worker = threading.Thread(target=self._drain, daemon=True)
        self.worker.start()

    def _send(self, event):
        req = Request(self.url.rstrip("/") + "/api/executions/events",
                      data=json.dumps(event).encode(), method="POST",
                      headers={"Authorization":"Bearer " + self.token, "Content-Type":"application/json"})
        with collector_opener(self.url).open(req, timeout=self.request_timeout) as response:
            if response.status not in (200, 201):
                raise RuntimeError("collector rejected event")

    def _drain(self):
        while True:
            try:
                event = self.pending.get(timeout=.1)
            except queue.Empty:
                with self.lock:
                    if self.closed and self.pending.empty():
                        return
                continue
            failed = True
            try:
                self.transport(event)
                failed = False
            except Exception:
                pass
            finally:
                with self.lock:
                    if failed:
                        self.dropped += 1
                    else:
                        self.delivered += 1
                    self.outstanding -= 1
                self.pending.task_done()

    def emit(self, event):
        with self.lock:
            if not self.closed:
                try:
                    self.pending.put_nowait(event)
                    self.outstanding += 1
                    return
                except queue.Full:
                    pass
            self.dropped += 1

    def stats(self):
        with self.lock:
            return {"delivered":self.delivered,"dropped":self.dropped,
                    "queued_or_in_flight":self.outstanding}

    def close(self, timeout=5):
        with self.lock:
            self.closed = True
        self.worker.join(timeout)
        return not self.worker.is_alive()


class Trace:
    def __init__(self, sink, framework, version, build):
        self.sink = sink
        self.base = dict(schema_version=1, project_id=sink.project, execution_id=uuid4().hex,
                         framework=framework, framework_version=version, workflow_version=build)
        self.sequence = 0
        self.lock = threading.Lock()

    def emit(self, kind, **fields):
        with self.lock:
            event = dict(self.base, event_id=uuid4().hex, sequence=self.sequence,
                         occurred_at=datetime.now(timezone.utc).isoformat().replace("+00:00","Z"),
                         kind=kind, **fields)
            self.sequence += 1
            self.sink.emit(event)
