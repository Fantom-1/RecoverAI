import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from recoverai.policy import Evidence, Journal


class Routing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "plans.db"
        self.j = Journal(self.path)
        self.addCleanup(self.j.close)
        self.e = Evidence("order", "cp1", "v1", ("B",), ("read", "read"), "TIMEOUT")

    def test_review_then_verify(self):
        self.assertEqual(self.j.propose(self.e), "review")
        self.assertEqual(self.j.claim(self.e, True), "dispatched")
        self.assertEqual(self.j.finish("order", terminal=True, verified=True), "verified")
        self.assertEqual(self.j.claim(self.e, True), "blocked")
        self.assertEqual([r[0] for r in self.j.db.execute("SELECT state FROM audit ORDER BY id")],
                         ["review", "dispatched", "verified"])

    def test_denied(self):
        self.j.propose(self.e)
        self.assertEqual(self.j.claim(self.e, False), "rejected")
        self.assertEqual(self.j.claim(self.e, True), "blocked")

    def test_expired(self):
        with patch("recoverai.policy.time.time", return_value=1):
            self.j.propose(self.e)
        self.assertEqual(self.j.claim(self.e, True), "expired")

    def test_fail_closed(self):
        for fields, reason in [
            (dict(effects=("read", "write")), "reconcile"),
            (dict(effects=("unknown",)), "reconcile"),
            (dict(effects=()), "reconcile"),
            (dict(complete=False), "missing_evidence"),
            (dict(checkpoint=""), "missing_evidence"),
            (dict(pending=("A","B")), "unsupported"),
            (dict(failure="INTERRUPT"), "inspect")]:
            with self.subTest(fields=fields):
                self.assertEqual(replace(self.e, **fields).route(), reason)

    def test_stale(self):
        for field in ["checkpoint", "build"]:
            e = replace(self.e, thread=field)
            self.j.propose(e)
            self.assertEqual(self.j.claim(replace(e, **{field:"changed"}), True), "stale")

    def test_ambiguous_write(self):
        e = replace(self.e, effects=("write",))
        self.assertEqual(self.j.propose(e), "reconcile")
        self.assertEqual(self.j.claim(e, True), "blocked")
        self.assertEqual(self.j.propose(self.e), "duplicate")

    def test_racing_claims_and_restart(self):
        self.j.propose(self.e)
        def claim(_):
            j = Journal(self.path)
            try:
                return j.claim(self.e, True)
            finally:
                j.close()
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(claim, range(100)))
        self.assertEqual(results.count("dispatched"), 1)
        self.assertEqual(results.count("blocked"), 99)
        self.assertEqual(self.j.claim(self.e, True), "blocked")
        self.assertEqual(self.j.finish("order", terminal=True, verified=False), "unresolved")
        self.assertEqual(self.j.claim(self.e, True), "blocked")
