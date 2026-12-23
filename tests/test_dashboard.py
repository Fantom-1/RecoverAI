import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from recoverai.api import create_app
from recoverai.storage import make_engine,migrate


class Dashboard(unittest.TestCase):
    def test_shell_and_assets(self):
        with tempfile.TemporaryDirectory() as folder:
            engine=make_engine("sqlite:///"+str(Path(folder)/"test.db"))
            try:
                migrate(engine)
                with TestClient(create_app(engine)) as client:
                    response=client.get("/")
                    self.assertEqual(response.status_code,200)
                    self.assertIn("frame-ancestors 'none'",response.headers["content-security-policy"])
                    self.assertIn("Connect your workspace",response.text)
                    self.assertIn("Approve recovery",client.get("/assets/app.js").text)
                    self.assertEqual(client.get("/assets/style.css").status_code,200)
                    self.assertEqual(client.get("/api/projects").status_code,401)
            finally:
                engine.dispose()
