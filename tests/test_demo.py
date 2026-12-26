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

    def test_demo_uses_bounded_drain_and_never_accepts_drops(self):
        with patch.dict(os.environ, {"RECOVERAI_PROJECT_ID": "project",
            "RECOVERAI_INGESTION_TOKEN": "k" * 43}, clear=True), \
            patch("recoverai.demo.check", return_value=(0, {})), \
            patch("recoverai.demo.RecoverAI") as factory, \
            patch("recoverai.demo._python", return_value=2) as fixture:
            client = factory.return_value
            client.close.return_value = True
            client.stats.return_value = {"delivered": 3, "dropped": 1,
                                         "queued_or_in_flight": 0, "skipped_invocations": 0}
            code, result = run_demo()
            self.assertEqual(code, 1)
            self.assertEqual(result["status"], "completed")
            factory.assert_called_once()
            self.assertEqual(factory.call_args.kwargs["request_timeout"], 8)
            client.close.assert_called_once_with(timeout=30)
            fixture.assert_called_once_with(client, False)

    def test_demo_reports_incomplete_drain_even_without_known_drops(self):
        with patch.dict(os.environ, {"RECOVERAI_PROJECT_ID": "project",
            "RECOVERAI_INGESTION_TOKEN": "k" * 43}, clear=True), \
            patch("recoverai.demo.check", return_value=(0, {})), \
            patch("recoverai.demo.RecoverAI") as factory, \
            patch("recoverai.demo._python", return_value=2):
            client = factory.return_value
            client.close.return_value = False
            client.stats.return_value = {"delivered": 2, "dropped": 0,
                                         "queued_or_in_flight": 1, "skipped_invocations": 0}
            code, _ = run_demo()
            self.assertEqual(code, 1)
