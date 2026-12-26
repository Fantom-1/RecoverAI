import importlib.util
import os
import time
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update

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
            for table in (s.deleted_executions,s.recovery_reconciliation,s.otel_spans,s.recovery_links,s.recovery_audit, s.recoveries, s.events, s.tokens, s.projects, s.owners):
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

    def test_execution_summary_is_scoped_and_paginated(self):
        def add(eid, sequence, kind, **fields):
            row=self.event(sequence,kind,**fields) | {"execution_id":eid,"event_id":eid+str(sequence)}
            self.assertEqual(self.post(row).status_code,201)
        add("a-failed",0,"run.started")
        add("a-failed",1,"run.failed",error_code="TIMEOUT",error_class="TimeoutError")
        add("b-running",0,"run.started")
        add("c-conflict",0,"run.started")
        add("c-conflict",1,"run.completed")
        add("c-conflict",2,"run.failed",error_code="TIMEOUT",error_class="TimeoutError")
        add("d-completed",0,"run.started")
        add("d-completed",1,"run.completed")
        add("e-interrupted",0,"run.started")
        add("e-interrupted",1,"run.interrupted")
        route="/api/executions"
        params={"project_id":self.pid,"limit":2}
        legacy=self.client.get(route,headers=self.owner,params=params).json()
        self.assertEqual(legacy,{"items":["a-failed","b-running"],"next_cursor":"b-running"})
        params["summary"]=True
        first=self.client.get(route,headers=self.owner,params=params).json()
        self.assertEqual(first["items"],legacy["items"])
        self.assertEqual(first["summaries"],[
            {"id":"a-failed","status":"failed","framework":"langgraph","started_at":"2026-12-23T10:15:00Z","event_count":2},
            {"id":"b-running","status":"running","framework":"langgraph","started_at":"2026-12-23T10:15:00Z","event_count":1}])
        second=self.client.get(route,headers=self.owner,params=params|{"cursor":first["next_cursor"]}).json()
        self.assertEqual([r["status"] for r in second["summaries"]],["unknown","completed"])
        last=self.client.get(route,headers=self.owner,params=params|{"cursor":second["next_cursor"]}).json()
        self.assertEqual([r["status"] for r in last["summaries"]],["interrupted"])
        self.assertIsNone(last["next_cursor"])
        self.assertEqual(self.client.get(route,headers=self.other,params=params).status_code,404)
        self.assertEqual(self.client.get(route,headers=self.writer,params=params).status_code,403)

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

    def test_token_expiry_rotation_and_owner_scope(self):
        route=f"/api/projects/{self.pid}/tokens/{self.token_id}/rotate"
        self.assertEqual(self.client.post(route,headers=self.other).status_code,404)
        self.assertEqual(self.client.post(route,headers=self.writer).status_code,403)
        with self.engine.begin() as db:
            db.execute(update(s.tokens).where(s.tokens.c.id==self.token_id).values(expires_at=0))
        self.assertEqual(self.post(self.event(0,"run.started")).status_code,403)
        self.assertEqual(self.client.get("/api/ingestion/status",headers=self.writer,params={"project_id":self.pid}).status_code,403)
        row=self.client.post(route+"?expires_in_days=1",headers=self.owner).json()
        self.assertEqual(row["id"],self.token_id)
        self.assertGreater(row["expires_at"],int(time.time()))
        self.assertEqual(self.post(self.event(0,"run.started")).status_code,403)
        self.assertEqual(self.post(self.event(0,"run.started"),self.auth(row["token"])).status_code,201)
        listed=self.client.get(f"/api/projects/{self.pid}/tokens",headers=self.owner).json()
        self.assertEqual(listed,[{"id":self.token_id,"expires_at":row["expires_at"],"active":True}])
        self.assertEqual(self.client.post(route+"?expires_in_days=0",headers=self.owner).status_code,422)

    def test_owner_rotation_expiration_and_local_restore(self):
        self.assertEqual(self.client.post("/api/owner/rotate",headers=self.writer).status_code,403)
        response=self.client.post("/api/owner/rotate",headers=self.owner)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.headers["Cache-Control"],"no-store")
        result=response.json()
        new=self.auth(result["token"])
        self.assertEqual(self.client.get("/api/projects",headers=self.owner).status_code,403)
        self.assertEqual(self.client.get("/api/projects",headers=new).json()[0]["id"],self.pid)
        with self.engine.begin() as db:
            db.execute(update(s.owners).where(s.owners.c.id==result["owner"]).values(expires_at=0))
        self.assertEqual(self.client.get("/api/projects",headers=new).status_code,403)
        self.assertEqual(self.client.post("/api/owner/rotate",headers=new).status_code,403)
        restored=s.rotate_owner(self.engine,result["owner"])
        self.assertEqual(self.client.get("/api/projects",headers=self.auth(restored["token"])).json()[0]["id"],self.pid)
        self.assertEqual(self.client.get("/api/projects",headers=new).status_code,403)

    def test_migrate_revision_five_legacy_credentials(self):
        self.assertEqual(self.post(self.event(0,"run.started")).status_code,201)
        with self.engine.begin() as db:
            s.deleted_executions.drop(db)
            db.exec_driver_sql("ALTER TABLE owners DROP COLUMN expires_at")
            db.exec_driver_sql("ALTER TABLE tokens DROP COLUMN expires_at")
            db.execute(update(s.versions).values(version=5))
        s.migrate(self.engine)
        s.migrate(self.engine)
        self.assertEqual(self.client.get("/api/projects",headers=self.owner).status_code,200)
        self.assertEqual(self.post(self.event(1,"run.completed")).status_code,201)
        self.assertTrue(self.graph()["complete"])

    def test_trace_deletion_scope_tombstone_and_running_protection(self):
        route=f"/api/executions/demo?project_id={self.pid}"
        self.assertEqual(self.post(self.event(0,"run.started")).status_code,201)
        self.assertEqual(self.client.delete(route,headers=self.owner).status_code,409)
        self.assertEqual(self.post(self.event(1,"run.completed")).status_code,201)
        self.assertEqual(self.client.delete(route,headers=self.other).status_code,404)
        self.assertEqual(self.client.delete(route,headers=self.writer).status_code,403)
        self.assertEqual(self.client.delete(route,headers=self.owner).status_code,204)
        self.assertEqual(self.client.delete(route,headers=self.owner).status_code,204)
        self.assertEqual(self.client.get(route,headers=self.owner).status_code,404)
        self.assertEqual(self.post(self.event(0,"run.started")).status_code,410)
        self.assertEqual(self.client.post(f"/api/executions/demo/recovery-proposals?project_id={self.pid}",headers=self.owner,
            json={"thread":"t","build":"v1"}).status_code,410)

    @unittest.skipUnless(importlib.util.find_spec("agents"), "Install Agents extra")
    def test_real_agents_adapter_ingestion(self):
        import asyncio
        from unittest.mock import patch
        from agents import Agent, RunConfig
        from recoverai import RecoverAI
        from recoverai.sdk import EventSink
        from test_agents import ScriptedModel
        rows=[]
        with patch.object(EventSink,"_send",side_effect=rows.append):
            with RecoverAI(project=self.pid,token="k"*43,build="r1") as client:
                with self.assertRaises(TimeoutError):
                    asyncio.run(client.run_agents(Agent(name="PRIVATE_AGENT",
                        model=ScriptedModel([TimeoutError("PRIVATE_ERROR")])),
                        "PRIVATE_INPUT",run_config=RunConfig(tracing_disabled=True)))
        self.assertTrue(rows)
        self.assertNotIn("PRIVATE",str(rows))
        for row in rows:
            self.assertEqual(self.post(row).status_code,201)
        route=f"/api/executions/{rows[0]['execution_id']}"
        data=self.client.get(route,headers=self.owner,params={"project_id":self.pid}).json()
        self.assertEqual(data["graph"]["status"],"failed")
        self.assertFalse(data["graph"]["recoverable"])
        diagnosed=self.client.post(route+"/diagnose",headers=self.owner,params={"project_id":self.pid})
        self.assertEqual(diagnosed.json()["failure_type"],"TIMEOUT")
        response=self.client.post(route+"/recovery-proposals",headers=self.owner,
            params={"project_id":self.pid},json={"thread":"t","build":"r1"})
        self.assertEqual(response.status_code,409)

    @unittest.skipUnless(importlib.util.find_spec("pydantic_ai"),"Install Pydantic AI extra")
    def test_real_pydantic_adapter_ingestion(self):
        import asyncio
        from unittest.mock import patch
        from pydantic_ai import Agent, models
        from pydantic_ai.models.function import FunctionModel
        from recoverai import RecoverAI
        from recoverai.sdk import EventSink
        async def fail(*args):
            raise TimeoutError("PRIVATE_ERROR")
        rows=[]
        with patch.object(models,"ALLOW_MODEL_REQUESTS",False), patch.object(EventSink,"_send",side_effect=rows.append):
            with RecoverAI(project=self.pid,token="k"*43,build="r1") as client:
                with self.assertRaises(TimeoutError):
                    asyncio.run(client.run_pydantic(Agent(FunctionModel(fail)),"PRIVATE_INPUT"))
        self.assertTrue(rows)
        self.assertNotIn("PRIVATE",str(rows))
        for row in rows:
            self.assertEqual(self.post(row).status_code,201)
        route=f"/api/executions/{rows[0]['execution_id']}"
        params={"project_id":self.pid}
        data=self.client.get(route,headers=self.owner,params=params).json()
        self.assertEqual(data["graph"]["status"],"failed")
        self.assertFalse(data["graph"]["recoverable"])
        diagnosed=self.client.post(route+"/diagnose",headers=self.owner,params=params).json()
        self.assertEqual(diagnosed["failure_type"],"TIMEOUT")
        self.assertFalse(diagnosed["native_review_candidate"])
        self.assertEqual(self.client.post(route+"/recovery-proposals",headers=self.owner,
                    params=params,json={"thread":"t","build":"r1"}).status_code,409)

    def test_custom_adapter_cannot_register_native_recovery(self):
        from recoverai.adapters import adapter_session
        from recoverai.sdk import EventSink
        rows=[]
        sink=EventSink("","unused","unused",transport=rows.append)
        try:
            with self.assertRaises(TimeoutError):
                with adapter_session(sink,framework="custom",build="v1") as run:
                    with run.step("lookup"):
                        raise TimeoutError("PRIVATE")
        finally:
            self.assertTrue(sink.close())
        for row in rows:
            self.assertEqual(self.post(dict(row,project_id=self.pid)).status_code,201)
        route=f"/api/executions/{run.execution_id}"
        detail=self.client.get(route,params={"project_id":self.pid},headers=self.owner).json()
        self.assertEqual(detail["graph"]["status"],"failed")
        self.assertTrue(detail["graph"]["complete"])
        self.assertFalse(detail["graph"]["recoverable"])
        self.assertEqual(self.client.post(route+"/diagnose",headers=self.owner,
            params={"project_id":self.pid}).json()["failure_type"],"TIMEOUT")
        response=self.client.post(route+"/recovery-proposals",headers=self.owner,
            params={"project_id":self.pid},json={"thread":"t","build":"v1"})
        self.assertEqual(response.status_code,409)
        self.assertNotIn("worker_token",response.json())

    def test_deletion_races_recovery_registration(self):
        self.assertEqual(self.post(self.event(0,"run.started")).status_code,201)
        self.assertEqual(self.post(self.event(1,"run.failed",error_code="TIMEOUT",error_class="TimeoutError")).status_code,201)
        with ThreadPoolExecutor(2) as pool:
            deletion=pool.submit(self.client.delete,f"/api/executions/demo?project_id={self.pid}",headers=self.owner)
            registration=pool.submit(self.client.post,f"/api/executions/demo/recovery-proposals?project_id={self.pid}",headers=self.owner,
                json={"thread":"t","build":"v1"})
            pair=(deletion.result().status_code,registration.result().status_code)
        self.assertIn(pair,[(204,410),(409,201)])

    def test_request_guards_and_redacted_validation(self):
        self.assertEqual(self.client.get("/",headers={"Range":"bytes=0-1"}).status_code,416)
        self.assertEqual(self.client.get("/assets/app.js",headers={"Range":"bytes=0-1"}).status_code,416)
        response=self.client.post("/api/projects",headers=self.owner,json={"name":"test","framework":"PRIVATE SECRET"})
        self.assertEqual(response.status_code,422)
        self.assertNotIn("PRIVATE",response.text)
        self.assertEqual(response.headers["Cache-Control"],"no-store")
        response=self.client.post("/api/projects",headers=self.owner,content=b"x"*65537)
        self.assertEqual(response.status_code,413)
        response=self.client.post("/api/projects",headers=self.owner,content=iter([b"x"*40000,b"x"*40000]))
        self.assertEqual(response.status_code,413)
        with TestClient(create_app(self.engine,rate_limit=2)) as limited:
            for _ in range(2):
                self.assertEqual(limited.get("/api/projects",headers=self.owner).status_code,200)
            response=limited.get("/api/projects",headers=self.owner|{"X-Forwarded-For":"198.51.100.7"})
            self.assertEqual(response.status_code,429)
            self.assertGreater(int(response.headers["Retry-After"]),0)
            self.assertEqual(response.headers["Cache-Control"],"no-store")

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
