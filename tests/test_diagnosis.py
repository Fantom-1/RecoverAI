import unittest
from datetime import datetime, timedelta, timezone
from recoverai.diagnosis import diagnose
from recoverai.native_gate import native_timeout_evidence


def trace(steps, framework="langgraph", terminal="failed", run_error="TimeoutError", checkpoint=True):
    rows = []
    def add(kind, at=None, **extra):
        i = len(rows)
        rows.append(dict(sequence=i, event_id=f"e{i}", kind=kind,
                         occurred_at=(datetime(2026, 12, 25, tzinfo=timezone.utc)+
                                      timedelta(seconds=i if at is None else at)).isoformat(),
                         framework=framework, framework_version="lg-runtime-v1:"+"a"*64,
                         workflow_version="v1", **extra))
    add("run.started")
    for kind, attempt, code, at in steps:
        fields = dict(node_id="lookup", node_name="Lookup", attempt_id=attempt)
        if code:
            fields.update(error_class=code, error_code=code)
        add("node."+kind, at, **fields)
    if checkpoint:
        add("checkpoint.saved", checkpoint_ref="cp", thread_ref="thread")
    if terminal:
        add("run."+terminal, **(dict(error_class=run_error,error_code=run_error)
                                if terminal=="failed" else {}))
    return rows


def attempt(i, code="TimeoutError", at=None):
    return [("started", str(i), None, at), ("failed", str(i), code, at)]


class Diagnosis(unittest.TestCase):
    def check_advisory(self, rows, expected, candidate=False):
        result = diagnose(rows)
        self.assertEqual(result["failure_type"], expected)
        self.assertEqual(result["native_review_candidate"], candidate)
        self.assertFalse(result["recovery_allowed"])
        self.assertEqual(result["rule_version"], "2")
        self.assertTrue(set(result["evidence"]) <= {e["event_id"] for e in rows})
        self.assertEqual(result["evidence"], [e["event_id"] for e in result["evidence_details"]])
        for action in result["recommendations"]:
            self.assertFalse(action["execution_authorized"])
            self.assertEqual(action["evidence"], result["evidence"])
        return result

    def test_exact_codes(self):
        for error, expected in [("TimeoutError","TIMEOUT"), ("ValidationError","INVALID_OUTPUT"),
                                ("MadeUpFailure","UNKNOWN"), ("STATE_ERROR","STATE_ERROR"),
                                ("MODEL_ERROR","MODEL_ERROR"), ("DEPENDENCY_UNAVAILABLE","EXTERNAL_DEPENDENCY_ERROR"),
                                ("TOOL_ERROR","TOOL_ERROR")]:
            with self.subTest(error=error):
                result = self.check_advisory(trace(attempt(1,error), run_error=error), expected,
                                             candidate=expected=="TIMEOUT")
                self.assertEqual(result["evidence"], ["e2"])
                self.assertNotIn("MadeUpFailure", str(result))

    def test_repeat_and_empty(self):
        self.check_advisory(trace(attempt(1)+attempt(2)+attempt(3)), "RETRY_LOOP")
        self.assertEqual(self.check_advisory([], "UNKNOWN")["evidence"], [])

    def test_distinct_attempts_and_time_boundary(self):
        for steps in [
            attempt(1)+attempt(1)+attempt(1),
            attempt(1,at=1)+attempt(2,at=30)+attempt(3,at=62),
            attempt(1)+[("started","2",None,None),("completed","2",None,None)]+attempt(3)+attempt(4),
            [("started","1",None,None),("started","2",None,None),("started","3",None,None),
             ("failed","1","TimeoutError",None),("failed","2","TimeoutError",None),("failed","3","TimeoutError",None)]
        ]:
            with self.subTest(steps=steps):
                self.check_advisory(trace(steps), "TIMEOUT")
        self.check_advisory(trace(attempt(1,at=1)+attempt(2,at=30)+attempt(3,at=61)), "RETRY_LOOP")

    def test_conflicts_and_strict_native_gate(self):
        rows = trace(attempt(1), run_error="TOOL_ERROR")
        self.check_advisory(rows,"UNKNOWN")
        self.assertFalse(native_timeout_evidence(rows))
        rows = trace(attempt(1))
        rows[2]["error_code"] = "TOOL_ERROR"
        self.check_advisory(rows,"UNKNOWN")
        self.assertFalse(native_timeout_evidence(rows))
        rows = trace(attempt(1),run_error="Unrecognized")
        self.assertEqual(self.check_advisory(rows,"TIMEOUT")["confidence"],"low")
        self.assertFalse(native_timeout_evidence(rows))
        self.assertTrue(native_timeout_evidence(trace(attempt(1))))

    def test_native_candidate_routes(self):
        for rows in [trace(attempt(1), framework="custom"),
                     trace(attempt(1), framework="opentelemetry"),
                     trace(attempt(1), checkpoint=False),
                     trace(attempt(1), terminal=None),
                     trace(attempt(1), terminal="completed"),
                     trace(attempt(1)+attempt(2)),
                     trace(attempt(1),run_error="Unknown")]:
            with self.subTest(rows=rows):
                self.check_advisory(rows, "TIMEOUT")
        rows=trace(attempt(1))
        rows.pop(1)
        result=self.check_advisory(rows,"TIMEOUT")
        self.assertFalse(result["trace_complete"])
        self.assertEqual(result["confidence"],"low")

    def test_run_only_evidence_and_completed(self):
        result=self.check_advisory(trace([], checkpoint=False),"TIMEOUT")
        self.assertEqual(result["confidence"],"low")
        self.assertEqual(result["evidence"],["e1"])
        result=self.check_advisory(trace([],terminal="completed"),"UNKNOWN")
        self.assertEqual([a["action"] for a in result["recommendations"]],["STOP"])

    def test_unknown_node_known_run_evidence(self):
        result=self.check_advisory(trace(attempt(1,"Unknown")),"TIMEOUT")
        self.assertEqual(result["evidence"],["e2","e4"])
        self.assertEqual(result["confidence"],"low")

    def test_bounded_evidence_retains_conflicting_signal(self):
        steps = sum((attempt(i, "TOOL_ERROR" if i == 15 else "TimeoutError")
                     for i in range(30)), [])
        result = self.check_advisory(trace(steps), "UNKNOWN")
        self.assertEqual(len(result["evidence"]),12)
        self.assertIn("TOOL_ERROR", {k for e in result["evidence_details"]
                                    for k in e["recognized_categories"]})