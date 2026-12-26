"""Safety gates for the packaged developer demo."""
import os
import unittest
from unittest.mock import patch

from recoverai.demo import run_demo


class DemoGuards(unittest.TestCase):
    def test_missing_credentials_never_connects(self):
        with patch.dict(os.environ, {}, clear=True), patch("recoverai.demo.check") as check:
            code, result = run_demo()
            self.assertEqual(code, 2)
            self.assertEqual(result["status"], "not_started")
            check.assert_not_called()

    def test_nonloopback_never_connects(self):
        token = "k" * 43
        with patch.dict(os.environ, {"RECOVERAI_URL": "https://collector.example",
            "RECOVERAI_PROJECT_ID": "project", "RECOVERAI_INGESTION_TOKEN": token}, clear=True), \
            patch("recoverai.demo.check") as check:
            code, result = run_demo()
            self.assertEqual(code, 2)
            self.assertNotIn(token, str(result))
            check.assert_not_called()

    def test_rejected_connection_never_executes(self):
        with patch.dict(os.environ, {"RECOVERAI_PROJECT_ID": "project",
            "RECOVERAI_INGESTION_TOKEN": "k" * 43}, clear=True), \
            patch("recoverai.demo.check", return_value=(1, {"next_step": "Check token."})), \
            patch("recoverai.demo.RecoverAI") as client:
            code, result = run_demo(fail=True)
            self.assertEqual(code, 1)
            self.assertEqual(result["status"], "not_started")
            client.assert_not_called()
