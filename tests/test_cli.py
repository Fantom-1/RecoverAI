import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from recoverai import storage as s
from recoverai.__main__ import database_url, main


class Startup(unittest.TestCase):
    def test_configuration_precedence_and_escaped_password(self):
        with patch.dict(os.environ, {"RECOVERAI_POSTGRES_HOST": "db",
                                     "RECOVERAI_POSTGRES_PASSWORD": "x@:/?# with spaces"}, clear=True):
            url = database_url()
            self.assertEqual(url.password, "x@:/?# with spaces")
            self.assertEqual(url.host, "db")
            self.assertNotIn(url.password, str(url))
            with patch.dict(os.environ, {"RECOVERAI_DATABASE_URL": "sqlite:///env.db"}):
                self.assertEqual(database_url(), "sqlite:///env.db")
                self.assertEqual(database_url("sqlite:///explicit.db"), "sqlite:///explicit.db")
            del os.environ["RECOVERAI_POSTGRES_PASSWORD"]
            with self.assertRaises(ValueError):
                database_url()

    def test_start_migrates_idempotently_and_owner_is_explicit(self):
        with tempfile.TemporaryDirectory() as folder:
            url = "sqlite:///" + str(Path(folder) / "trace.db")
            def boot(app, **options):
                self.assertEqual(options["host"], "127.0.0.1")
                with TestClient(app) as client:
                    self.assertEqual(client.get("/health").json(), {"status": "ok"})
                    self.assertEqual(client.get("/api/projects").status_code, 401)
            with patch.dict(os.environ, {"RECOVERAI_DATABASE_URL": url}, clear=True):
                with patch("sys.argv", ["recoverai", "start"]), patch("uvicorn.run", side_effect=boot) as run:
                    main()
                    main()
                    self.assertEqual(run.call_count, 2)
                engine = s.make_engine(url)
                try:
                    with engine.connect() as db:
                        self.assertEqual(db.execute(select(s.owners)).all(), [])
                    out = io.StringIO()
                    with patch("sys.argv", ["recoverai", "owner"]), contextlib.redirect_stdout(out):
                        main()
                    credential = json.loads(out.getvalue())
                    with engine.connect() as db:
                        self.assertEqual(db.execute(select(s.owners.c.digest)).scalar_one(),
                                         s.digest(credential["token"]))
                finally:
                    engine.dispose()

    def test_unsupported_schema_refuses_start(self):
        with tempfile.TemporaryDirectory() as folder:
            url = "sqlite:///" + str(Path(folder) / "future.db")
            engine = s.make_engine(url)
            try:
                with engine.begin() as db:
                    s.versions.create(db)
                    db.execute(insert(s.versions).values(version=999))
            finally:
                engine.dispose()
            with patch("sys.argv", ["recoverai", "start", "--database", url]), patch("uvicorn.run") as run:
                with self.assertRaisesRegex(RuntimeError, "Unsupported database revision"):
                    main()
                run.assert_not_called()
