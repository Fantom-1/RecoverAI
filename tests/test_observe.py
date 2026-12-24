import unittest
from recoverai.observe import observe
from recoverai.sdk import EventSink
from recoverai.contract import validator
from recoverai.projection import project_trace


class GenericObservation(unittest.TestCase):
    def test_failure_and_dependency(self):
        rows=[]
        sink=EventSink("", "test", "unused", transport=rows.append)
        try:
            with self.assertRaisesRegex(TimeoutError,"PRIVATE"):
                with observe(sink,framework="custom",build="v1") as run:
                    with run.step("first") as first:
                        value=10
                    with run.step("second",depends_on=[first]):
                        raise TimeoutError("PRIVATE")
        finally:
            self.assertTrue(sink.close())
        for row in rows:
            validator.validate(row)
        self.assertNotIn("PRIVATE",str(rows))
        graph=project_trace(rows)
        self.assertEqual(graph["status"],"failed")
        self.assertTrue(graph["complete"])
        self.assertFalse(graph["recoverable"])
        self.assertEqual(graph["edges"],[{"source":graph["nodes"][0]["attempt_id"],
                                        "target":graph["nodes"][1]["attempt_id"]}])
        self.assertEqual(value,10)

    def test_invalid_dependency_and_closed_run(self):
        rows=[]
        sink=EventSink("", "test", "unused", transport=rows.append)
        try:
            with observe(sink) as run:
                with self.assertRaises(ValueError):
                    with run.step("task",depends_on=["missing"]):
                        self.fail("invalid step ran")
            with self.assertRaises(RuntimeError):
                with run.step("task"):
                    self.fail("closed run")
        finally:
            self.assertTrue(sink.close())
        self.assertEqual([r["kind"] for r in rows],["run.started","run.completed"])
