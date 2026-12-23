import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.client import HTTPConnection, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from recoverai.policy import Evidence, Journal


class LostReply(unittest.TestCase):
    def test_committed_order_is_never_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "orders.db"

            class Supplier(BaseHTTPRequestHandler):
                def do_POST(self):
                    with closing(sqlite3.connect(db)) as conn, conn:
                        conn.execute("CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY)")
                        conn.execute("INSERT INTO orders DEFAULT VALUES")
                    self.close_connection = True

            with HTTPServer(("127.0.0.1", 0), Supplier) as server, \
                 closing(Journal(Path(tmp) / "journal.db")) as journal:
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    def place():
                        with closing(HTTPConnection(*server.server_address, timeout=5)) as client:
                            client.request("POST", "/orders")
                            client.getresponse()

                    with self.assertRaises(RemoteDisconnected):
                        place()
                    ev = Evidence("purchase", "cp1", "v1", ("place",), ("write",), "TIMEOUT")
                    self.assertEqual(journal.propose(ev), "reconcile")
                    action = journal.claim(ev, True)
                    if action == "dispatched":
                        place()
                    self.assertEqual(action, "blocked")
                    with closing(sqlite3.connect(db)) as conn:
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 1)
                finally:
                    server.shutdown()
                    worker.join()
