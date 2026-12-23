import unittest
from recoverai.diagnosis import diagnose


class Diagnosis(unittest.TestCase):
    def test_exact_codes(self):
        for error, expected in [("TimeoutError","TIMEOUT"), ("ValidationError","INVALID_OUTPUT"),
                                ("MadeUpFailure","UNKNOWN"), ("STATE_ERROR","STATE_ERROR"),
                                ("MODEL_ERROR","MODEL_ERROR"), ("DEPENDENCY_UNAVAILABLE","EXTERNAL_DEPENDENCY_ERROR"),
                                ("TOOL_ERROR","TOOL_ERROR")]:
            result = diagnose([dict(kind="node.failed",event_id="e",error_class=error)])
            self.assertEqual(result["failure_type"], expected)
            self.assertEqual(result["evidence"], ["e"])
            self.assertFalse(result["recovery_allowed"])

    def test_repeat_and_empty(self):
        rows = [dict(kind="node.failed",event_id=str(i),node_id="a",error_code="TIMEOUT",occurred_at=f"2026-12-23T10:00:0{i}Z")
                for i in range(3)]
        self.assertEqual(diagnose(rows)["failure_type"],"RETRY_LOOP")
        self.assertEqual(diagnose([])["evidence"],[])
