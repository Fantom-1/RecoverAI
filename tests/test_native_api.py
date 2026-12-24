"""Real checkpoint, trace, approval, and native recovery through the API."""
import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing,contextmanager
from pathlib import Path

from fastapi.testclient import TestClient
from recoverai import storage as s
from recoverai.api import create_app
from recoverai.sdk import EventSink
from recoverai.worker import propose,recover
from test_recovery_api import Client


@unittest.skipUnless(importlib.util.find_spec("langgraph"),"Install requirements-graph.txt")
class NativeAPI(unittest.TestCase):
    def test_failed_run_recovery(self):
        self.exercise_native(False)

    def test_lost_report_manual_reconciliation(self):
        self.exercise_native(True)

    def exercise_native(self,lost_report):
        from examples.restart import build,evidence
        from recoverai.langgraph_adapter import invoke
        from langgraph.checkpoint.sqlite import SqliteSaver
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            engine=s.make_engine("sqlite:///"+str(folder/"api.db"))
            self.addCleanup(engine.dispose)
            s.migrate(engine)
            with TestClient(create_app(engine)) as http:
                owner={"Authorization":"Bearer "+s.create_owner(engine)[1]}
                pid=http.post("/api/projects",headers=owner,json={"name":"demo","framework":"langgraph"}).json()["id"]
                writer={"Authorization":"Bearer "+http.post(f"/api/projects/{pid}/tokens",headers=owner).json()["token"]}
                cfg={"configurable":{"thread_id":"demo"}}
                @contextmanager
                def lock():
                    with closing(sqlite3.connect(folder/"lock.db")) as db:
                        db.execute("BEGIN IMMEDIATE")
                        yield

                def send(event):
                    response=http.post("/api/executions/events",headers=writer,json=event)
                    assert response.status_code==201,response.text

                with lock(),closing(sqlite3.connect(folder/"calls.db")) as ledger, \
                     SqliteSaver.from_conn_string(str(folder/"graph.db")) as saver:
                    ledger.execute("CREATE TABLE calls(name TEXT)")
                    graph=build(ledger,saver)
                    sink=EventSink("",pid,"unused",transport=send)
                    try:
                        with self.assertRaises(TimeoutError):
                            invoke(graph,{"value":0},sink=sink,build="abc-v1",config=cfg,
                                   execution_id="demo",capture_checkpoint=True,durability="sync")
                    finally:
                        self.assertTrue(sink.close())
                    self.assertEqual(sink.dropped,0)
                reg=http.post("/api/executions/demo/recovery-proposals",headers=owner,params={"project_id":pid},
                              json={"thread":"demo","build":"abc-v1"}).json()
                rid=reg["id"]
                client=Client(http,rid,{"Authorization":"Bearer "+reg["worker_token"]})
                with closing(sqlite3.connect(folder/"calls.db")) as ledger, \
                     SqliteSaver.from_conn_string(str(folder/"graph.db")) as saver:
                    graph=build(ledger,saver)
                    inspect=lambda:evidence(graph.get_state(cfg))
                    self.assertEqual(propose(client,inspect,lock)["state"],"review")
                    self.assertEqual(http.post(f"/api/recoveries/{rid}/approve",headers=owner).json()["state"],"approved")
                    def verify(result):
                        calls=dict(ledger.execute("SELECT name,COUNT(*) FROM calls GROUP BY name"))
                        return not graph.get_state(cfg).next,result["value"]==21 and calls=={"A":1,"B":2,"C":1}
                    def resume_traced(claim):
                        def child_send(event):
                            response=http.post("/api/executions/events",headers=client.headers,json=event)
                            assert response.status_code==201,response.text
                        sink=EventSink("",pid,"unused",transport=child_send)
                        try:
                            return invoke(graph,None,sink=sink,build="abc-v1",config=cfg,
                                execution_id=claim["child_execution"],durability="sync")
                        finally:
                            self.assertTrue(sink.close())
                            self.assertEqual(sink.dropped,0)
                    if lost_report:
                        original_post=client.post
                        def interrupted_post(action,body):
                            if action=="report":
                                raise ConnectionError("test: result report lost")
                            return original_post(action,body)
                        client.post=interrupted_post
                        with self.assertRaises(ConnectionError):
                            recover(client,inspect,None,verify,lock,resume_traced=resume_traced)
                        client.post=original_post
                        with lock():
                            snapshot=graph.get_state(cfg)
                            self.assertFalse(snapshot.next)
                            self.assertEqual(snapshot.values["value"],21)
                            self.assertEqual(dict(ledger.execute("SELECT name,COUNT(*) FROM calls GROUP BY name")),{"A":1,"B":2,"C":1})
                            observation={"thread":"demo","build":"abc-v1",
                                "checkpoint":snapshot.config["configurable"]["checkpoint_id"],"terminal":True}
                        self.assertEqual(http.post(f"/api/recoveries/{rid}/mark-unresolved",headers=owner,
                            json={"reason":"report_lost","acknowledge_no_retry":True}).status_code,200)
                        response=http.post(f"/api/recoveries/{rid}/reconcile",headers=owner,json={
                            "outcome":"confirmed_completed","worker_stopped":True,"effect_status":"not_applicable",
                            "evidence_ref":"native-test-ledger","observation":observation})
                        self.assertEqual(response.json(),{"state":"reconciled","outcome":"confirmed_completed",
                            "checkpoint_comparison":"different"})
                    else:
                        self.assertEqual(recover(client,inspect,None,verify,lock,resume_traced=resume_traced)["state"],"verified")
                    plan=http.get(f"/api/recoveries/{rid}",headers=owner).json()
                    self.assertEqual(plan["child_trace"],{"status":"completed","complete":True})
                    child=http.get(f"/api/executions/{plan['child_execution']}",headers=owner,
                                   params={"project_id":pid}).json()
                    self.assertEqual(child["lineage"]["parent"]["execution"],"demo")
                    with self.assertRaises(RuntimeError):
                        client.post("claim",{"thread":"demo","checkpoint":inspect().checkpoint,"build":"abc-v1",
                                             "pending":["B"],"effects":["read"],"failure":"TIMEOUT","complete":True})
                self.assertEqual(http.get(f"/api/recoveries/{rid}",headers=owner).json()["state"],
                                 "reconciled" if lost_report else "verified")
                engine.dispose()
