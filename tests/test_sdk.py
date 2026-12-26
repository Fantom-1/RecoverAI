import importlib.util
import threading
import unittest
from unittest.mock import patch
from recoverai.sdk import EventSink, Trace


class SDK(unittest.TestCase):
    def test_queue_and_sequence(self):
        rows=[]
        sink=EventSink("", "project", "test", transport=rows.append)
        trace=Trace(sink,"test","1","v1")
        trace.emit("run.started")
        trace.emit("run.completed")
        self.assertTrue(sink.close())
        self.assertEqual([r["sequence"] for r in rows],[0,1])
        self.assertEqual(sink.dropped,0)

    def test_offline_never_raises(self):
        def fail(_):
            raise OSError("offline")
        sink=EventSink("", "project", "test", transport=fail)
        Trace(sink,"test","1","v1").emit("run.started")
        self.assertTrue(sink.close())
        self.assertEqual(sink.dropped,1)

    def test_request_timeout_is_bounded_and_never_retries(self):
        for bad in (0, 11, True, 2.5):
            with self.assertRaises(ValueError):
                EventSink("http://127.0.0.1:1", "project", "token", request_timeout=bad)
        with patch("recoverai.sdk.collector_opener") as opener:
            opener.return_value.open.side_effect = TimeoutError("deliberate timeout")
            sink = EventSink("http://127.0.0.1:1", "project", "token", request_timeout=8)
            Trace(sink, "python", "1", "v1").emit("run.started")
            self.assertTrue(sink.close())
            self.assertEqual(sink.stats()["dropped"], 1)
            opener.return_value.open.assert_called_once()
            self.assertEqual(opener.return_value.open.call_args.kwargs["timeout"], 8)

    def test_bounded_backpressure_stats(self):
        started,release=threading.Event(),threading.Event()
        def slow(_):
            started.set()
            release.wait(5)
        sink=EventSink("","project","test",transport=slow,capacity=1)
        try:
            trace=Trace(sink,"test","1","v1")
            trace.emit("run.started")
            self.assertTrue(started.wait(1))
            trace.emit("node.started")
            trace.emit("run.completed")
            self.assertEqual(sink.stats(),{"delivered":0,"dropped":1,"queued_or_in_flight":2})
            self.assertFalse(sink.close(timeout=0))
        finally:
            release.set()
            self.assertTrue(sink.close())
        self.assertEqual(sink.stats(),{"delivered":2,"dropped":1,"queued_or_in_flight":0})

    @unittest.skipUnless(importlib.util.find_spec("langgraph"),"Install requirements-graph.txt")
    def test_real_invoke(self):
        from langgraph.graph import StateGraph, START, END
        from typing import TypedDict
        from recoverai.langgraph_adapter import invoke

        class State(TypedDict):
            text: str

        def lookup(state):
            raise TimeoutError("PRIVATE_RESPONSE")

        builder=StateGraph(State)
        builder.add_node("lookup", lookup)
        builder.add_edge(START,"lookup")
        builder.add_edge("lookup",END)
        graph=builder.compile()
        rows=[]
        sink=EventSink("", "project", "test", transport=rows.append)
        try:
            with self.assertRaises(TimeoutError):
                invoke(graph,{"text":"PRIVATE_INPUT"},sink=sink,build="v1")
        finally:
            self.assertTrue(sink.close())
        kinds=[r["kind"] for r in rows]
        self.assertEqual(kinds,["run.started","node.started","node.failed","run.failed"])
        self.assertNotIn("PRIVATE",str(rows))
