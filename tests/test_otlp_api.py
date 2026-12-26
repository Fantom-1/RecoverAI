import json
import os
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from sqlalchemy import delete,update
from recoverai import storage as s
from recoverai.api import create_app


class OtlpAPI(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine=s.make_engine(os.environ.get("RECOVERAI_TEST_DATABASE",
                                  "sqlite:///"+str(Path(tmp.name)/"otel.db")))
        self.addCleanup(self.engine.dispose)
        s.migrate(self.engine)
        self.addCleanup(self.clean)
        self.http=TestClient(create_app(self.engine))
        self.addCleanup(self.http.close)
        self.owner=self.auth(s.create_owner(self.engine)[1])
        self.other=self.auth(s.create_owner(self.engine)[1])
        self.pid=self.http.post("/api/projects",headers=self.owner,
                       json={"name":"otel","framework":"opentelemetry"}).json()["id"]
        self.writer=self.auth(self.http.post(f"/api/projects/{self.pid}/tokens",
                                    headers=self.owner).json()["token"])
        self.writer["X-RecoverAI-Project"]=self.pid
        self.trace="ab"*16
        self.eid="otel:"+self.trace

    def clean(self):
        with self.engine.begin() as db:
            for table in (s.deleted_executions,s.recovery_reconciliation,s.otel_spans,s.recovery_links,s.recovery_audit,s.recoveries,s.events,s.tokens,s.projects,s.owners):
                db.execute(delete(table))

    @staticmethod
    def auth(key):
        return {"Authorization":"Bearer "+key}

    def span(self,identifier,parent="",code=0):
        return dict(traceId=self.trace,spanId=identifier,parentSpanId=parent,
                    startTimeUnixNano="1800000000000000000",endTimeUnixNano="1800000001000000000",
                    name="PRIVATE_NAME",attributes=[{"key":"secret","value":{"stringValue":"PRIVATE_VALUE"}}],
                    status={"code":code,"message":"PRIVATE_STATUS"})

    def post(self,*spans,headers=None):
        return self.http.post("/v1/traces",headers=headers or self.writer,json={
            "resourceSpans":[{"resource":{"attributes":[{"key":"password","value":{"stringValue":"PRIVATE_RESOURCE"}}]},
                              "scopeSpans":[{"spans":list(spans)}]}]})

    def detail(self,headers=None):
        return self.http.get("/api/executions/"+self.eid,headers=headers or self.owner,
                             params={"project_id":self.pid})

    def test_late_parent_and_redaction(self):
        root="11"*8
        child=self.span("22"*8,root,2)
        self.assertEqual(self.post(child).status_code,200)
        before=self.detail().json()
        self.assertFalse(before["graph"]["complete"])
        evidence=self.http.post("/api/executions/"+self.eid+"/diagnose",headers=self.owner,
                                params={"project_id":self.pid}).json()["evidence"]
        self.assertEqual(self.post(self.span(root)).status_code,200)
        after=self.detail().json()
        self.assertEqual(after["graph"]["status"],"failed")
        self.assertIn("otel_observation_only",after["graph"]["issues"])
        self.assertFalse(after["graph"]["complete"])
        self.assertFalse(after["graph"]["recoverable"])
        self.assertEqual(after["graph"]["edges"],[{"source":root,"target":"22"*8}])
        self.assertNotIn("PRIVATE",json.dumps(after))
        self.assertEqual(evidence,self.http.post("/api/executions/"+self.eid+"/diagnose",
                    headers=self.owner,params={"project_id":self.pid}).json()["evidence"])
        self.assertEqual(self.post(child).status_code,200)
        self.assertEqual(len(self.detail().json()["graph"]["nodes"]),2)
        self.assertEqual(self.http.get("/api/executions",headers=self.owner,
                                 params={"project_id":self.pid}).json()["items"],[self.eid])
        self.assertEqual(self.detail(self.other).status_code,404)
        self.assertEqual(self.http.post("/api/executions/"+self.eid+"/recovery-proposals",
             headers=self.owner,params={"project_id":self.pid},json={"thread":"t","build":"observation"}).status_code,409)

    def test_execution_summary_keeps_otlp_observation_only(self):
        self.assertEqual(self.post(self.span("11"*8,code=2)).status_code,200)
        result=self.http.get("/api/executions",headers=self.owner,
            params={"project_id":self.pid,"summary":True}).json()
        self.assertEqual(result["items"],[self.eid])
        self.assertEqual(result["summaries"],[{"id":self.eid,"status":"observed",
            "framework":"opentelemetry","started_at":None,"span_count":1}])
        self.assertIsNone(result["next_cursor"])

    def test_atomic_conflict(self):
        a=self.span("11"*8)
        self.assertEqual(self.post(a).status_code,200)
        self.assertEqual(self.post(self.span("00"*7+"01"),a|{"status":{"code":2}}).status_code,409)
        self.assertEqual(len(self.detail().json()["graph"]["nodes"]),1)

    def test_validation_and_scope(self):
        span=self.span("11"*8)
        self.assertEqual(self.post(span,headers=self.owner|{"X-RecoverAI-Project":self.pid}).status_code,403)
        self.assertEqual(self.post(span,headers=self.writer|{"X-RecoverAI-Project":"other"}).status_code,403)
        self.assertEqual(self.post(span|{"traceId":"bad"}).status_code,400)
        self.assertEqual(self.post(span|{"endTimeUnixNano":"1"}).status_code,400)
        self.assertEqual(self.http.post("/v1/traces",headers=self.writer|{"Content-Type":"application/x-protobuf"},content=b"x").status_code,415)
        self.assertEqual(self.http.post("/v1/traces",headers=self.writer|{"Content-Type":"application/json"},content=b"x"*(1024*1024+1)).status_code,413)

    def test_expiry_and_deleted_batch_is_atomic(self):
        span=self.span("11"*8)
        self.assertEqual(self.post(span).status_code,200)
        route=f"/api/executions/{self.eid}?project_id={self.pid}"
        self.assertEqual(self.http.delete(route,headers=self.other).status_code,404)
        self.assertEqual(self.http.delete(route,headers=self.owner).status_code,204)
        self.assertEqual(self.post(span,span|{"traceId":"cd"*16}).status_code,410)
        self.assertEqual(self.http.get("/api/executions",headers=self.owner,params={"project_id":self.pid}).json()["items"],[])
        with self.engine.begin() as db:
            db.execute(update(s.tokens).where(s.tokens.c.project==self.pid).values(expires_at=0))
        self.assertEqual(self.post(span).status_code,403)
