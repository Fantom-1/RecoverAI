import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from recoverai import storage as s
from recoverai.api import create_app


class TraceAPI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = s.make_engine(os.environ.get("RECOVERAI_TEST_DATABASE",
                                      "sqlite:///" + str(Path(tmp.name) / "test.db")))
        self.addCleanup(self.engine.dispose)
        s.migrate(self.engine)
        s.migrate(self.engine)
        self.addCleanup(self.clean)
        self.client = TestClient(create_app(self.engine))
        self.addCleanup(self.client.close)
        _, key = s.create_owner(self.engine)
        _, other = s.create_owner(self.engine)
        self.owner = self.auth(key)
        self.other = self.auth(other)
        self.pid = self.client.post("/api/projects", headers=self.owner,
                         json={"name":"test","framework":"langgraph"}).json()["id"]
        token = self.client.post(f"/api/projects/{self.pid}/tokens", headers=self.owner).json()
        self.token_id = token["id"]
        self.writer = self.auth(token["token"])

    def clean(self):
        with self.engine.begin() as db:
            for table in (s.recovery_reconciliation,s.otel_spans,s.recovery_links,s.recovery_audit, s.recoveries, s.events, s.tokens, s.projects, s.owners):
                db.execute(delete(table))

    @staticmethod
    def auth(key):
        return {"Authorization": "Bearer " + key}

    def event(self, sequence, kind, **fields):
        return dict(schema_version=1, event_id=f"ev{sequence}", project_id=self.pid,
                    execution_id="demo", sequence=sequence, occurred_at="2026-12-23T10:15:00Z",
                    framework="langgraph", framework_version="1", workflow_version="v1", kind=kind, **fields)

    def post(self, event, headers=None):
        return self.client.post("/api/executions/events", headers=headers or self.writer, json=event)

    def graph(self):
        return self.client.get("/api/executions/demo/graph", headers=self.owner,
                               params={"project_id":self.pid}).json()

    def test_scope_revoke(self):
        self.assertEqual(self.client.get("/api/projects").status_code, 401)
        self.assertEqual(self.client.get("/api/projects", headers=self.other).json(), [])
        self.assertEqual(self.client.get("/api/projects", headers=self.writer).status_code, 403)
        self.assertEqual(self.client.get("/api/executions", headers=self.other,
                            params={"project_id":self.pid}).status_code, 404)
        event = self.event(0,"run.started")
        self.assertEqual(self.post(event,self.other).status_code,403)
        self.assertEqual(self.post(event,self.owner).status_code,403)
        self.assertEqual(self.post(event | {"project_id":"another"}).status_code,403)
        self.assertEqual(self.client.delete(f"/api/projects/{self.pid}/tokens/{self.token_id}",
                                          headers=self.other).status_code,404)
        self.assertEqual(self.client.delete(f"/api/projects/{self.pid}/tokens/{self.token_id}",
                                          headers=self.owner).status_code,204)
        self.assertEqual(self.post(event).status_code,403)

    def test_ingestion_connection_check(self):
        def status(headers,project=self.pid):
            return self.client.get("/api/ingestion/status",headers=headers,params={"project_id":project})
        self.assertEqual(status({}).status_code,401)
        self.assertEqual(status(self.owner).status_code,403)
        self.assertEqual(status(self.other).status_code,403)
        self.assertEqual(status(self.writer,"wrong-project").status_code,403)
        self.assertEqual(status(self.writer).json(),{"status":"ok","schema_version":1,"first_event_received":False})
        self.assertEqual(self.post(self.event(0,"run.started")).status_code,201)
        self.assertTrue(status(self.writer).json()["first_event_received"])
        self.assertEqual(self.client.delete(f"/api/projects/{self.pid}/tokens/{self.token_id}",headers=self.owner).status_code,204)
        self.assertEqual(status(self.writer).status_code,403)

    def test_late_events_and_conflicts(self):
        node = dict(node_id="B",node_name="lookup",attempt_id="b1")
        failure = dict(error_class="TimeoutError",error_code="TIMEOUT")
        seq = [self.event(0,"run.started"),self.event(1,"node.started",**node),
               self.event(2,"node.failed",**node,**failure),self.event(3,"run.failed",**failure)]
        self.assertEqual(self.post(seq[3]).status_code,201)
        self.assertFalse(self.graph()["complete"])
        for e in seq[:3]:
            self.assertEqual(self.post(e).status_code,201)
        self.assertEqual(self.post(seq[2]).status_code,200)
        self.assertEqual(self.post(seq[2] | {"error_code":"changed"}).status_code,409)
        self.assertEqual(self.post(seq[2] | {"event_id":"other"}).status_code,409)
        g = self.graph()
        self.assertTrue(g["complete"])
        self.assertEqual(g["nodes"][0]["status"],"failed")
        self.assertFalse(g["recoverable"])
        diagnosis = self.client.post("/api/executions/demo/diagnose", headers=self.owner,
                                     params={"project_id":self.pid}).json()
        self.assertEqual(diagnosis["failure_type"],"TIMEOUT")
        self.assertEqual(diagnosis["evidence"],["ev2"])
        self.assertEqual(self.client.post("/api/executions/demo/diagnose", headers=self.other,
                                          params={"project_id":self.pid}).status_code,404)
        self.assertEqual(self.client.get("/api/executions",headers=self.owner,
                         params={"project_id":self.pid}).json()["items"],["demo"])

    def test_validation(self):
        event = self.event(0,"run.started")
        self.assertEqual(self.post(event | {"prompt":"sensitive"}).status_code,422)
        self.assertEqual(self.post(event | {"sequence":10**30}).status_code,422)
        self.assertEqual(self.client.post("/api/executions/events", headers=self.writer,
                                         content=b"x"*65537).status_code,413)
        self.assertEqual(self.post(event).status_code,201)
        with self.engine.connect() as db:
            self.assertNotEqual(db.execute(select(s.tokens.c.digest)).scalar_one(),
                                self.writer["Authorization"].split()[1])

    def test_racing_redelivery(self):
        e = self.event(0, "run.started")
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: self.post(e).status_code, range(12)))
        self.assertEqual(results.count(201),1)
        self.assertEqual(results.count(200),11)
