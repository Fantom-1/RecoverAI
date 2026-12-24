import unittest
from unittest.mock import patch

from recoverai.security import RateLimit


class RateWindow(unittest.TestCase):
    def test_peer_and_global_limit_reset(self):
        with patch("recoverai.security.time.monotonic",return_value=100) as clock:
            limiter=RateLimit(2,window=10)
            self.assertIsNone(limiter.allow("a"))
            self.assertIsNone(limiter.allow("a"))
            self.assertEqual(limiter.allow("a"),10)
            for i in range(8):
                self.assertIsNone(limiter.allow(str(i)))
            self.assertEqual(limiter.allow("new"),10)
            clock.return_value=111
            self.assertIsNone(limiter.allow("new"))

    def test_bounded_peer_cardinality(self):
        limiter=RateLimit(60000)
        for i in range(4096):
            self.assertIsNone(limiter.allow(str(i)))
        self.assertIsNotNone(limiter.allow("new"))
        self.assertEqual(len(limiter.peers),4096)
