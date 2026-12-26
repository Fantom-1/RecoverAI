"""Conformance tests for custom adapters and the shared observation lifecycle."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import importlib.util
from json import JSONDecodeError
import unittest
from uuid import uuid4

from recoverai import RecoverAI
from recoverai.adapters import adapter_session
from recoverai.contract import validator
from recoverai.diagnosis import diagnose
from recoverai.projection import project_trace
from recoverai.sdk import EventSink


class Adapters(unittest.TestCase):
    @contextmanager
    def capture(self):
        events = []
        sink = EventSink("", "project", "test", transport=events.append)
        try:
            yield sink, events
        finally:
            self.assertTrue(sink.close())
            for event in events:
                validator.validate(event)
            self.assertEqual([e["sequence"] for e in events], list(range(len(events))))
            self.assertEqual(len({e["event_id"] for e in events}), len(events))

    def test_parallel_callbacks_and_dependencies(self):
        with self.capture() as (sink, events):
            with adapter_session(sink, framework="custom", version="2", build="r1") as run:
                first = run.start_step("initialize")
                run.complete_step(first)
                def work(i):
                    attempt = run.start_step("compute", depends_on=[first])
                    run.complete_step(attempt)
                    return attempt
                with ThreadPoolExecutor(8) as pool:
                    children = list(pool.map(work, range(24)))
                join = run.start_step("join", depends_on=children)
                run.complete_step(join)
                run.skip_step("optional", depends_on=[join])
        graph = project_trace(events)
        self.assertEqual(graph["status"], "completed")
        self.assertTrue(graph["complete"])
        self.assertFalse(graph["recoverable"])
        self.assertEqual(len(graph["nodes"]), 27)
        self.assertEqual(len(graph["edges"]), 49)
        self.assertEqual(len(set(children)), 24)

    def test_retry_failure_and_redaction(self):
        with self.capture() as (sink, events):
            with self.assertRaisesRegex(TimeoutError, "PRIVATE"):
                with adapter_session(sink, framework="custom") as run:
                    for _ in range(3):
                        attempt = run.start_step("lookup")
                        run.fail_step(attempt, TimeoutError("PRIVATE"))
                    raise TimeoutError("PRIVATE")
        self.assertNotIn("PRIVATE", str(events))
        self.assertEqual(diagnose(events)["failure_type"], "RETRY_LOOP")
        self.assertTrue(project_trace(events)["complete"])
        self.assertEqual(len(project_trace(events)["nodes"]), 3)
        self.assertFalse(any(e["kind"] == "checkpoint.saved" for e in events))

    def test_typed_failure_signals_and_ambiguous_errors(self):
        # Class-name and message lookalikes must not be interpreted as typed failures.
        FakeConnectionError = type("ConnectionError", (Exception,), {})
        wrapped = RuntimeError("PRIVATE timeout")
        wrapped.__cause__ = TimeoutError("PRIVATE nested cause")
        cases = [
            (JSONDecodeError("PRIVATE", "PRIVATE", 0), "INVALID_OUTPUT"),
            (ConnectionError("PRIVATE"), "EXTERNAL_DEPENDENCY_ERROR"),
            (ConnectionResetError("PRIVATE"), "EXTERNAL_DEPENDENCY_ERROR"),
            (TimeoutError("PRIVATE"), "TIMEOUT"),
            (ValueError("PRIVATE JSONDecodeError"), "UNKNOWN"),
            (OSError("PRIVATE unavailable"), "UNKNOWN"),
            (FakeConnectionError("PRIVATE"), "UNKNOWN"),
            (wrapped, "UNKNOWN"),
        ]
        for error, expected in cases:
            with self.subTest(expected=expected, exception=type(error)):
                with self.capture() as (sink, events):
                    with self.assertRaises(type(error)) as raised:
                        with adapter_session(sink) as run:
                            with run.step("work"):
                                raise error
                self.assertIs(raised.exception, error)
                result = diagnose(events)
                self.assertEqual(result["failure_type"], expected)
                self.assertTrue(result["trace_complete"])
                self.assertFalse(result["native_review_candidate"])
                self.assertFalse(result["recovery_allowed"])
                self.assertTrue(result["evidence"])
                self.assertNotIn("PRIVATE", str(events))
                self.assertTrue(all(not a["execution_authorized"] for a in result["recommendations"]))

    def test_callback_gap_and_unfinished_attempt(self):
        with self.capture() as (sink, events):
            with adapter_session(sink) as run:
                aid = run.start_step("work", attempt_id="work1")
                with self.assertRaises(ValueError):
                    run.start_step("duplicate", attempt_id=aid)
                run.gap()
                run.gap()
                with self.assertRaises(ValueError):
                    run.start_step("bad", depends_on=["missing"])
        graph = project_trace(events)
        self.assertFalse(graph["complete"])
        self.assertIn("event_gap", graph["issues"])
        self.assertIn("unfinished_attempt", graph["issues"])
        self.assertEqual(sum(e["kind"] == "trace.gap" for e in events), 1)
        with self.assertRaises(RuntimeError):
            run.complete_step(aid)

    def test_duplicate_terminal_is_not_emitted(self):
        with self.capture() as (sink, events):
            with adapter_session(sink) as run:
                aid = run.start_step("work")
                run.complete_step(aid)
                with self.assertRaises(ValueError):
                    run.fail_step(aid, TimeoutError("private"))
                # Don't hide a real adapter bug; make the run non-recoverable.
                run.gap()
        self.assertEqual([e["kind"] for e in events],
                         ["run.started", "node.started", "node.completed", "trace.gap", "run.completed"])

    def test_async_cancellation_preserved(self):
        with self.capture() as (sink, events):
            async def application():
                with adapter_session(sink, framework="custom-async") as run:
                    with run.step("wait"):
                        raise asyncio.CancelledError("PRIVATE")
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(application())
        self.assertEqual(project_trace(events)["status"], "interrupted")
        self.assertNotIn("PRIVATE", str(events))

    def test_reserved_native_names_and_invalid_identifiers(self):
        with self.capture() as (sink, events):
            for framework in ("langgraph", "opentelemetry", "private input"):
                with self.assertRaises(ValueError):
                    with adapter_session(sink, framework=framework):
                        self.fail("invalid session created")
        self.assertEqual(events, [])

    def test_facade_and_manual_share_lifecycle(self):
        from unittest.mock import patch
        events = []
        with patch.object(EventSink, "_send", side_effect=events.append):
            with RecoverAI(project="project", token="k"*43, build="release") as client:
                with client.adapter_session(framework="custom", version="2") as session:
                    with session.step("compute"):
                        result = 21
                with client.observe() as manual:
                    with manual.step("work"):
                        pass
        self.assertEqual(result, 21)
        self.assertEqual(len(events), 8)
        self.assertEqual({e["workflow_version"] for e in events}, {"release"})
        self.assertFalse(any(e["kind"] == "checkpoint.saved" for e in events))
        self.assertEqual(client.stats()["delivered"], 8)

    @unittest.skipUnless(importlib.util.find_spec("langgraph"), "Install graph extra")
    def test_native_duplicate_callback_marks_gap(self):
        from recoverai.adapters import AdapterRun
        from recoverai.langgraph_adapter import Callback
        from recoverai.sdk import Trace
        with self.capture() as (sink, events):
            session = AdapterRun(Trace(sink, "langgraph", "1", "dev"))
            handler = Callback(session)
            root, node = uuid4(), uuid4()
            handler.on_chain_start(None, {}, run_id=root)
            handler.on_chain_start(None, {}, run_id=node, parent_run_id=root,
                                   metadata={"langgraph_node": "step"})
            handler.on_chain_end({}, run_id=node)
            handler.on_chain_end({}, run_id=node)
            handler.finish("completed")
        self.assertFalse(project_trace(events)["complete"])
        self.assertIn("event_gap", project_trace(events)["issues"])
