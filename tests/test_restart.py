import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(importlib.util.find_spec("langgraph"), "Install requirements-graph.txt")
class Restart(unittest.TestCase):
    def test_real_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            def invoke(action, reply=""):
                output = subprocess.check_output(
                    [sys.executable, "-m", "examples.restart", action, folder],
                    input=reply, text=True, timeout=60)
                return json.loads(output.splitlines()[-1])

            failed = invoke("start")
            self.assertEqual(failed["route"], "review")
            self.assertTrue(failed["checkpoint"])
            self.assertEqual(failed["counts"], {"A": 1, "B": 1})
            resumed = invoke("resume", "APPROVE\n")
            self.assertEqual(resumed, {"route":"verified", "value":21,
                                       "counts":{"A":1,"B":2,"C":1}})
            duplicate = invoke("resume", "APPROVE\n")
            self.assertEqual(duplicate["route"], "blocked")
            self.assertEqual(duplicate["counts"], resumed["counts"])
