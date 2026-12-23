import importlib.util
import threading
import unittest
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
