"""Optional real CrewAI execution with a deterministic offline model."""
import importlib.util
import os
import socket
import unittest
from unittest.mock import patch

from recoverai import RecoverAI
from recoverai.contract import validator
from recoverai.diagnosis import diagnose
from recoverai.projection import project_trace
from recoverai.sdk import EventSink

HAS = importlib.util.find_spec("crewai") is not None


def local_host(host):
    return host in ("localhost", "127.0.0.1", "::1", None)


def bounded_connect(original):
    def connect(sock, address):
        if isinstance(address, tuple) and not local_host(address[0]):
            raise AssertionError("External network is forbidden in the offline CrewAI fixture")
        return original(sock, address)
    return connect


def bounded_resolve(original):
    def resolve(host, *args, **kwargs):
        if not local_host(host):
            raise AssertionError("External DNS is forbidden in the offline CrewAI fixture")
        return original(host, *args, **kwargs)
    return resolve


@unittest.skipUnless(HAS, "Install isolated CrewAI extra")
class CrewAIAdapter(unittest.TestCase):
    def setUp(self):
        # Enforce privacy before importing the native SDK.
        self.env = patch.dict(os.environ, {"CREWAI_DISABLE_TELEMETRY": "true",
            "CREWAI_TRACING_ENABLED": "false", "OTEL_SDK_DISABLED": "true"})
        self.env.start()
        self.addCleanup(self.env.stop)
        for attr in ("connect", "connect_ex"):
            p = patch.object(socket.socket, attr, new=bounded_connect(getattr(socket.socket, attr)))
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(socket, "getaddrinfo", new=bounded_resolve(socket.getaddrinfo))
        p.start()
        self.addCleanup(p.stop)

    def make_crew(self, callback=None, two=False):
        from crewai import Agent, Crew, Task
        from crewai.llms.base_llm import BaseLLM

        class LocalModel(BaseLLM):
            calls: int = 0
            def call(self, *args, **kwargs):
                self.calls += 1
                return "Final Answer: PRIVATE_RESULT"
            def supports_function_calling(self):
                return False

        model = LocalModel(model="local-test-model", context_window_size=8192)
        agent = Agent(role="PRIVATE_ROLE", goal="PRIVATE_GOAL", backstory="PRIVATE_STORY",
                      llm=model, allow_delegation=False, max_retry_limit=0)
        first = Task(description="PRIVATE_TASK", expected_output="PRIVATE_OUTPUT",
                     agent=agent, callback=callback)
        tasks = [first]
        if two:
            tasks.append(Task(description="PRIVATE_SECOND", expected_output="PRIVATE_OUTPUT",
                              agent=agent))
        return Crew(agents=[agent], tasks=tasks, verbose=False, memory=False,
                    share_crew=False, tracing=False), model

    def capture(self, client, rows):
        return patch.object(client._sink, "transport", side_effect=rows.append)

    def assert_safe(self, rows):
        self.assertTrue(rows)
        for event in rows:
            validator.validate(event)
        self.assertEqual([e["sequence"] for e in rows], list(range(len(rows))))
        self.assertNotIn("PRIVATE", str(rows))
        graph = project_trace(rows)
        self.assertFalse(graph["recoverable"])
        self.assertFalse(graph["checkpoints"])
        d = diagnose(rows)
        self.assertFalse(d["recovery_allowed"])
        self.assertFalse(d["native_review_candidate"])
        self.assertTrue(all(not a["execution_authorized"] for a in d["recommendations"]))
        return graph, d

    def test_real_success_and_existing_listener(self):
        from crewai.events import TaskCompletedEvent
        from crewai.events.event_bus import crewai_event_bus
        crew, model = self.make_crew(two=True)
        observed = []
        def external(source, event):
            observed.append(source)
        crewai_event_bus.register_handler(TaskCompletedEvent, external)
        try:
            rows = []
            with RecoverAI(project="project", token="k"*43, build="release") as client:
                with self.capture(client, rows):
                    result = client.run_crewai(crew, inputs={})
                    self.assertTrue(client.close(timeout=5))
            self.assertIn("PRIVATE_RESULT", result.raw)
            self.assertEqual(model.calls, 2)
            graph, _ = self.assert_safe(rows)
            self.assertEqual(graph["status"], "completed")
            self.assertTrue(graph["complete"], graph)
            self.assertCountEqual([n["node_name"] for n in graph["nodes"]],
                                  ["task-1", "task-1-agent-1", "task-2", "task-2-agent-1"])
            self.assertEqual(len(observed), 2)
            # A subsequent uninstrumented run still reaches the existing listener.
            other, _ = self.make_crew()
            other.kickoff()
            self.assertTrue(crewai_event_bus.flush(timeout=5))
            self.assertEqual(len(observed), 3)
            self.assertEqual(len(rows), 10)
        finally:
            crewai_event_bus.off(TaskCompletedEvent, external)

    def test_real_task_failure_preserves_exception(self):
        actual = []
        error = TimeoutError("PRIVATE_ERROR")
        def fail(_):
            actual.append(1)
            raise error
        crew, model = self.make_crew(callback=fail)
        rows = []
        with RecoverAI(project="project", token="k"*43, build="release") as client:
            with self.capture(client, rows):
                with self.assertRaises(TimeoutError) as raised:
                    client.run_crewai(crew)
                self.assertIs(raised.exception, error)
                self.assertTrue(client.close(timeout=5))
        self.assertEqual(actual, [1])
        self.assertEqual(model.calls, 1)
        graph, diagnosis = self.assert_safe(rows)
        self.assertEqual(graph["status"], "failed")
        self.assertEqual(diagnosis["failure_type"], "TIMEOUT")

    def test_real_tool_usage_is_correlated_without_payloads(self):
        self.check_tool_usage(False)

    def test_reported_tool_failure_is_advisory_even_if_run_completes(self):
        self.check_tool_usage(True)

    def check_tool_usage(self, reported_failure):
        from crewai import Agent, Crew, Task
        from crewai.llms.base_llm import BaseLLM
        from crewai.tools import tool
        from crewai.tools.tool_failure import ToolFailure
        calls = []

        @tool("PRIVATE_TOOL")
        def compute(value: int) -> str:
            """Return a local value."""
            calls.append(value)
            return ToolFailure(message="PRIVATE_TOOL_ERROR", code="PRIVATE_CODE") if reported_failure else "PRIVATE_TOOL_RESULT"

        class ToolModel(BaseLLM):
            calls: int = 0
            def call(self, *args, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    return 'Thought: Use tool.\\nAction: PRIVATE_TOOL\\nAction Input: {"value": 7}'
                return "Final Answer: PRIVATE_RESULT"
            def supports_function_calling(self):
                return False

        model = ToolModel(model="local-tool-model", context_window_size=8192)
        agent = Agent(role="PRIVATE_ROLE", goal="PRIVATE_GOAL", backstory="PRIVATE_STORY",
                      llm=model, tools=[compute], allow_delegation=False, max_retry_limit=0)
        task = Task(description="PRIVATE_TASK", expected_output="PRIVATE_OUTPUT", agent=agent)
        crew = Crew(agents=[agent], tasks=[task], memory=False, share_crew=False, tracing=False)
        rows = []
        with RecoverAI(project="project", token="k"*43, build="release") as client:
            with self.capture(client, rows):
                result = client.run_crewai(crew)
                self.assertTrue(client.close(timeout=5))
        self.assertIn("PRIVATE_RESULT", result.raw)
        self.assertEqual(calls, [7])
        self.assertEqual(model.calls, 2)
        graph, diagnosis = self.assert_safe(rows)
        self.assertEqual(graph["status"], "completed")
        self.assertCountEqual([n["node_name"] for n in graph["nodes"]],
                              ["task-1", "task-1-agent-1", "task-1-agent-1-tool-1"])
        failures = [e for e in rows if e["kind"] == "node.failed"]
        if reported_failure:
            # The shared projection treats an unreconciled failed attempt in a
            # completed run conservatively; this is not a missing callback.
            self.assertFalse(graph["complete"])
            self.assertEqual(graph["issues"], ["failed_attempt_in_completed_run"])
            self.assertEqual(len(failures), 1)
            self.assertEqual(failures[0]["error_code"], "TOOL_ERROR")
            self.assertEqual(diagnosis["failure_type"], "TOOL_ERROR")
            self.assertEqual(diagnosis["recommendations"][0]["action"], "STOP")
        else:
            self.assertTrue(graph["complete"], graph)
            self.assertEqual(graph["issues"], [])
            self.assertFalse(failures)


    def test_unrelated_context_and_mismatched_terminal_fail_closed(self):
        from recoverai.crewai_adapter import Capture, _ACTIVE
        from recoverai.adapters import adapter_session
        from crewai.events import CrewKickoffStartedEvent, CrewKickoffCompletedEvent, TaskStartedEvent, TaskCompletedEvent
        crew, _ = self.make_crew()
        unrelated, _ = self.make_crew()
        capture = Capture(crew)
        task = crew.tasks[0]
        # Construct native event metadata, exercising correlation independently of
        # the native runner. No task descriptions or result payload are exported.
        def event(kind, **fields):
            return kind.model_construct(**fields)
        start = event(CrewKickoffStartedEvent, emission_sequence=1, event_id="root", started_event_id=None)
        capture.handler(crew, start)
        self.assertEqual(capture.rows, [])
        token = _ACTIVE.set(capture)
        try:
            capture.handler(unrelated, start)
            self.assertEqual(capture.rows, [])
            capture.handler(crew, start)
            capture.handler(task, event(TaskStartedEvent, emission_sequence=2, event_id="task-start", started_event_id=None))
            capture.handler(task, event(TaskCompletedEvent, emission_sequence=3, event_id="task-end", started_event_id="wrong-start"))
            capture.handler(crew, event(CrewKickoffCompletedEvent, emission_sequence=4, event_id="end", started_event_id="root"))
        finally:
            _ACTIVE.reset(token)
        rows = []
        sink = EventSink("", "project", "unused", transport=rows.append)
        with adapter_session(sink, framework="crewai") as session:
            capture.finish(session, "completed")
        self.assertTrue(sink.close())
        graph, _ = self.assert_safe(rows)
        self.assertFalse(graph["complete"])
        self.assertIn("event_gap", graph["issues"])
        self.assertIn("unfinished_attempt", graph["issues"])
        self.assertFalse(any(e["kind"] == "node.completed" for e in rows))

    def test_closed_client_passes_through_once(self):
        crew, model = self.make_crew()
        client = RecoverAI(project="project", token="k"*43, build="release")
        self.assertTrue(client.close())
        result = client.run_crewai(crew)
        self.assertIn("PRIVATE_RESULT", result.raw)
        self.assertEqual(model.calls, 1)
        self.assertEqual(client.stats()["skipped_invocations"], 1)
