import os
import json
import sys
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import asdict, replace
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from recoverai import storage as s
from recoverai.api import create_app
from recoverai.policy import Evidence
from recoverai.worker import propose,recover


class Client:
    def __init__(self,http,rid,headers):
        self.http,self.rid,self.headers=http,rid,headers

    def post(self,action,body):
        response=self.http.post(f"/api/recoveries/{self.rid}/{action}",headers=self.headers,json=body)
        if response.status_code>=400:
            raise RuntimeError(response.status_code)
        return response.json()


class RecoveryAPI(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.engine=s.make_engine(os.environ.get("RECOVERAI_TEST_DATABASE",
                                     "sqlite:///"+str(self.folder/"api.db")))
        self.addCleanup(self.engine.dispose)
        s.migrate(self.engine)
        self.addCleanup(self.clean)
        self.http=TestClient(create_app(self.engine))
        self.addCleanup(self.http.close)
        self.owner=self.auth(s.create_owner(self.engine)[1])
        self.other=self.auth(s.create_owner(self.engine)[1])
        self.pid=self.http.post("/api/projects",headers=self.owner,
                                   json={"name":"test","framework":"langgraph"}).json()["id"]
        self.writer=self.auth(self.http.post(f"/api/projects/{self.pid}/tokens",
                                             headers=self.owner).json()["token"])
        self.ev=Evidence("thread","cp1","v1",("B",),("read",),"TIMEOUT",runtime="lg-runtime-v1:"+"a"*64)
        self.prepare_trace(self.ev)
        self.register()

    def clean(self):
        with self.engine.begin() as db:
            for table in (s.deleted_executions,s.recovery_reconciliation,s.otel_spans,s.recovery_links,s.recovery_audit,s.recoveries,s.events,s.tokens,s.projects,s.owners):
                db.execute(delete(table))

    @staticmethod
    def auth(token):
        return {"Authorization":"Bearer "+token}

    def prepare_trace(self,evidence):
        self.eid="demo"
        node=dict(node_id="B",node_name="B",attempt_id="b")
        failure=dict(error_code="TIMEOUT",error_class="TimeoutError")
        for seq,(kind,extra) in enumerate([
            ("run.started",{}),("node.started",node),("node.failed",node|failure),
            ("checkpoint.saved",dict(checkpoint_ref=evidence.checkpoint,thread_ref=evidence.thread)),
            ("run.failed",failure)]):
            e=dict(schema_version=1,event_id=f"event{seq}",project_id=self.pid,
                   execution_id=self.eid,sequence=seq,occurred_at="2026-12-23T10:15:00Z",
                   framework="langgraph",framework_version=evidence.runtime,workflow_version=evidence.build,kind=kind,**extra)
            self.assertEqual(self.http.post("/api/executions/events",headers=self.writer,json=e).status_code,201)

    def register(self):
        res=self.http.post(f"/api/executions/{self.eid}/recovery-proposals",params={"project_id":self.pid},
                           headers=self.owner,json=dict(thread=self.ev.thread,build=self.ev.build))
        self.assertEqual(res.status_code,201)
        row=res.json()
        self.rid=row["id"]
        self.worker=self.auth(row["worker_token"])
        self.client=Client(self.http,self.rid,self.worker)

    def request(self,action,headers=None,body=None):
        return self.http.post(f"/api/recoveries/{self.rid}/{action}",
                              headers=headers or self.owner,json=body)

    def approved(self):
        self.assertEqual(propose(self.client,lambda:self.ev,nullcontext)["state"],"review")
        self.assertEqual(self.request("approve").json()["state"],"approved")

    def test_full_protocol(self):
        self.assertEqual(self.request("approve").status_code,409)
        self.assertEqual(self.request("evidence",self.writer,asdict(self.ev)).status_code,403)
        self.assertEqual(propose(self.client,lambda:self.ev,nullcontext)["state"],"review")
        self.assertEqual(self.request("approve",self.other).status_code,404)
        self.assertEqual(self.request("approve",self.worker).status_code,403)
        self.assertEqual(self.request("approve").status_code,200)
        calls=[]
        self.assertEqual(recover(self.client,lambda:self.ev,lambda:calls.append("once"),
                                 lambda _: (True,True),nullcontext)["state"],"verified")
        with self.assertRaises(RuntimeError):
            recover(self.client,lambda:self.ev,lambda:calls.append("twice"),lambda _: (True,True),nullcontext)
        self.assertEqual(calls,["once"])
        view=self.http.get(f"/api/recoveries/{self.rid}",headers=self.owner).json()
        self.assertNotIn("worker_digest",view)
        self.assertEqual([e["state"] for e in view["audit"]],
                         ["registered","review","approved","dispatched","verified"])

    def test_advisory_cannot_authorize_or_override_native_gate(self):
        endpoint=f"/api/executions/{self.eid}/diagnose"
        response=self.http.post(endpoint,params={"project_id":self.pid},headers=self.owner)
        self.assertEqual(response.status_code,200)
        result=response.json()
        self.assertTrue(result["native_review_candidate"])
        self.assertFalse(result["recovery_allowed"])
        self.assertEqual(self.request("approve").status_code,409)
        ev=replace(self.ev,effects=("unknown",))
        self.assertEqual(propose(self.client,lambda:ev,nullcontext)["state"],"reconcile")
        self.assertEqual(self.request("approve").status_code,409)

    def test_conflicting_failure_blocks_native_proposal(self):
        with self.engine.begin() as db:
            for row in db.execute(select(s.events)).mappings():
                if row["project"]==self.pid and row["payload"]["kind"]=="run.failed":
                    payload=dict(row["payload"],error_code="TOOL_ERROR",error_class="TOOL_ERROR")
                    db.execute(update(s.events).where(s.events.c.project==self.pid,
                               s.events.c.execution==self.eid,
                               s.events.c.sequence==payload["sequence"]).values(payload=payload))
        self.assertEqual(propose(self.client,lambda:self.ev,nullcontext)["state"],"blocked")
        self.assertEqual(self.request("approve").status_code,409)


    def test_unsafe(self):
        ev=replace(self.ev,effects=("write",))
        self.assertEqual(propose(self.client,lambda:ev,nullcontext)["state"],"reconcile")
        self.assertEqual(self.request("approve").status_code,409)

    def test_stale(self):
        self.approved()
        self.assertEqual(self.client.post("claim",asdict(replace(self.ev,checkpoint="cp2")))["state"],"stale")
        self.assertEqual(self.request("claim",self.worker,asdict(self.ev)).status_code,409)

    def test_runtime_mismatch_blocks_proposal(self):
        with self.engine.begin() as db:
            for row in db.execute(select(s.events)).mappings():
                if row["project"] == self.pid:
                    payload = dict(row["payload"], framework_version="1.0.10")
                    db.execute(update(s.events).where(s.events.c.project == self.pid,
                               s.events.c.execution == self.eid,
                               s.events.c.sequence == payload["sequence"]).values(payload=payload))
        self.assertEqual(propose(self.client,lambda:self.ev,nullcontext)["state"],"blocked")
        self.assertEqual(self.request("approve").status_code,409)

    def test_runtime_change_after_approval(self):
        self.approved()
        changed=replace(self.ev,runtime="lg-runtime-v1:"+"b"*64)
        calls=[]
        self.assertEqual(recover(self.client,lambda:changed,lambda:calls.append(1),
                                 lambda _: (True,True),nullcontext)["state"],"stale")
        self.assertEqual(calls,[])

    def test_missing_runtime_rejected(self):
        body=asdict(self.ev)
        del body["runtime"]
        self.assertEqual(self.request("evidence",self.worker,body).status_code,422)

    def test_parallel_claim(self):
        self.approved()
        with ThreadPoolExecutor(8) as pool:
            results=list(pool.map(lambda _:self.request("claim",self.worker,asdict(self.ev)),range(50)))
        self.assertEqual(sum(r.status_code==200 for r in results),1)
        winner=next(r.json() for r in results if r.status_code==200)
        self.assertEqual(winner["state"],"dispatched")
        self.assertEqual(self.request("reject").status_code,409)
        self.assertEqual(self.request("report",self.worker,dict(claim=s.secret(),terminal=True,verified=True)).status_code,403)
        # A lost claim is deliberately never reassigned.
        self.assertEqual(self.request("claim",self.worker,asdict(self.ev)).status_code,409)

    def test_expired(self):
        self.approved()
        with self.engine.begin() as db:
            db.execute(update(s.recoveries).where(s.recoveries.c.id==self.rid).values(expires_at=0))
        self.assertEqual(self.client.post("claim",asdict(self.ev))["state"],"expired")

    def test_traces_must_match(self):
        self.assertEqual(propose(self.client,lambda:replace(self.ev,checkpoint="fake"),nullcontext)["state"],"blocked")
        self.assertEqual(self.request("approve").status_code,409)

    def test_rejection(self):
        self.approved()
        self.assertEqual(self.request("reject").json()["state"],"rejected")
        self.assertEqual(self.request("claim",self.worker,asdict(self.ev)).status_code,409)

    def test_unverified_and_lost_dispatch(self):
        self.approved()
        calls=[]
        result=recover(self.client,lambda:self.ev,lambda:calls.append("once"),
                       lambda _: (True,False),nullcontext)
        self.assertEqual(result["state"],"unresolved")
        with self.assertRaises(RuntimeError):
            recover(self.client,lambda:self.ev,lambda:calls.append("twice"),lambda _: (True,True),nullcontext)
        self.assertEqual(calls,["once"])

    def mark(self, **extra):
        return self.request("mark-unresolved",body={"reason":"worker_unreachable",
            "acknowledge_no_retry":True} | extra)

    def resolution(self, **extra):
        return {"worker_stopped":True,"outcome":"confirmed_not_applied",
            "effect_status":"not_applied","evidence_ref":"incident-1",
            "observation":{"thread":"thread","build":"v1","checkpoint":"cp1","terminal":False}} | extra

    def plan(self):
        return self.http.get(f"/api/recoveries/{self.rid}",headers=self.owner).json()

    def test_manual_resolution_scope_and_evidence(self):
        self.assertEqual(self.mark().status_code,409)
        self.approved()
        claim=self.client.post("claim",asdict(self.ev))
        with self.engine.begin() as db:
            db.execute(update(s.recovery_audit).where(s.recovery_audit.c.recovery_id==self.rid,
                s.recovery_audit.c.state=="dispatched").values(at_ms=0))
        self.assertTrue(self.plan()["review_recommended"])
        self.assertEqual(self.plan()["state"],"dispatched")  # Age is only a hint.
        self.assertEqual(self.request("mark-unresolved",self.other,{"reason":"worker_unreachable","acknowledge_no_retry":True}).status_code,404)
        self.assertEqual(self.request("mark-unresolved",self.worker,{"reason":"worker_unreachable","acknowledge_no_retry":True}).status_code,403)
        self.assertEqual(self.mark(acknowledge_no_retry=False).status_code,422)
        self.assertEqual(self.mark(acknowledge_no_retry=1).status_code,422)
        self.assertEqual(self.request("reconcile",body=self.resolution()).status_code,409)
        self.assertEqual(self.mark().json(),{"state":"unresolved"})
        self.assertEqual(self.mark().status_code,409)
        self.assertEqual(self.request("report",self.worker,dict(claim=claim["claim"],terminal=True,verified=True)).status_code,409)
        self.assertEqual(self.request("reconcile",self.other,self.resolution()).status_code,404)
        self.assertEqual(self.request("reconcile",self.worker,self.resolution()).status_code,403)
        for invalid in (self.resolution(worker_stopped=False),self.resolution(worker_stopped=1),
                        self.resolution(effect_status="unknown"),self.resolution(observation=None),
                        self.resolution(outcome="confirmed_completed"),self.resolution(evidence_ref="raw data!"),
                        self.resolution(observation={"thread":"other","build":"v1","checkpoint":"cp1","terminal":False})):
            self.assertEqual(self.request("reconcile",body=invalid).status_code,422)
        self.assertEqual(self.request("reconcile",body=self.resolution()).json(),
            {"state":"reconciled","outcome":"confirmed_not_applied","checkpoint_comparison":"unchanged"})
        plan=self.plan()
        self.assertEqual(plan["state"],"reconciled")
        self.assertEqual([x["action"] for x in plan["reconciliation"]],["mark_unresolved","reconcile"])
        self.assertEqual(plan["reconciliation"][-1]["record"]["source"],"operator_attestation")
        self.assertNotIn("verified",[x["state"] for x in plan["audit"]])
        for endpoint,headers,body in [("claim",self.worker,asdict(self.ev)),("approve",self.owner,None),
                  ("reject",self.owner,None),("reconcile",self.owner,self.resolution())]:
            self.assertEqual(self.request(endpoint,headers,body).status_code,409)
        child_event=dict(schema_version=1,event_id="late-child",project_id=self.pid,
            execution_id=claim["child_execution"],sequence=0,occurred_at="2026-12-23T10:15:00Z",
            framework="langgraph",framework_version="1",workflow_version="v1",kind="run.started")
        self.assertEqual(self.http.post("/api/executions/events",headers=self.worker,json=child_event).status_code,403)
        self.assertEqual(self.http.post(f"/api/executions/{self.eid}/recovery-proposals",params={"project_id":self.pid},
            headers=self.owner,json={"thread":"thread","build":"v1"}).status_code,409)

    def test_manual_unknown_and_concurrent_closure(self):
        self.approved()
        claim=self.client.post("claim",asdict(self.ev))
        self.assertEqual(self.client.post("report",dict(claim=claim["claim"],terminal=False,verified=False))["state"],"unresolved")
        body=self.resolution(outcome="unknown",observation=None,effect_status="unknown")
        with ThreadPoolExecutor(6) as pool:
            responses=list(pool.map(lambda _:self.request("reconcile",body=body),range(12)))
        self.assertEqual(sum(r.status_code==200 for r in responses),1)
        self.assertTrue(all(r.status_code in (200,409) for r in responses))
        plan=self.plan()
        self.assertEqual(plan["reconciliation"][0]["record"]["outcome"],"unknown")
        self.assertEqual(plan["reconciliation"][0]["record"]["checkpoint_comparison"],"unavailable")
        self.assertEqual([e["state"] for e in plan["audit"]].count("reconciled"),1)

    def test_worker_report_races_operator(self):
        self.approved()
        claim=self.client.post("claim",asdict(self.ev))
        with ThreadPoolExecutor(2) as pool:
            a=pool.submit(self.mark)
            b=pool.submit(self.request,"report",self.worker,dict(claim=claim["claim"],terminal=True,verified=True))
            outcomes=[a.result().status_code,b.result().status_code]
        self.assertEqual(sorted(outcomes),[200,409])
        plan=self.plan()
        self.assertEqual(plan["state"],"unresolved" if outcomes[0]==200 else "verified")
        self.assertEqual(len(plan["reconciliation"]),int(outcomes[0]==200))
        self.assertEqual(self.request("claim",self.worker,asdict(self.ev)).status_code,409)

    def test_migrate_revision_four_preserves_dispatched(self):
        self.approved()
        self.client.post("claim",asdict(self.ev))
        with self.engine.begin() as db:
            s.recovery_reconciliation.drop(db)
            db.execute(update(s.versions).values(version=4))
        s.migrate(self.engine)
        s.migrate(self.engine)
        self.assertEqual(self.plan()["state"],"dispatched")
        self.assertEqual(self.mark().status_code,200)
        self.assertEqual(self.request("claim",self.worker,asdict(self.ev)).status_code,409)

    def test_migration_from_revision_one(self):
        with self.engine.begin() as db:
            s.recovery_reconciliation.drop(db)
            s.recovery_links.drop(db)
            s.recovery_audit.drop(db)
            s.recoveries.drop(db)
            db.execute(update(s.versions).values(version=1))
        s.migrate(self.engine)
        s.migrate(self.engine)
        self.assertEqual(self.http.get("/health").json(),{"status":"ok"})
        self.assertEqual(self.http.get("/api/projects",headers=self.owner).json()[0]["id"],self.pid)
        self.register()

    def test_child_scope_and_lineage(self):
        self.approved()
        claim=self.client.post("claim",asdict(self.ev))
        child=claim["child_execution"]
        for protected in (self.eid,child):
            self.assertEqual(self.http.delete(f"/api/executions/{protected}",headers=self.owner,
                params={"project_id":self.pid}).status_code,409)
        base=dict(schema_version=1,event_id="child0",project_id=self.pid,execution_id=child,
                  sequence=0,occurred_at="2026-12-23T10:15:00Z",framework="langgraph",
                  framework_version="1",workflow_version="v1",kind="run.started")
        post=lambda e,headers:self.http.post("/api/executions/events",headers=headers,json=e)
        self.assertEqual(post(base,self.writer).status_code,403)
        self.assertEqual(post(base|{"execution_id":"unrelated"},self.worker).status_code,403)
        self.assertEqual(post(base|{"workflow_version":"wrong"},self.worker).status_code,403)
        self.assertEqual(post(base,self.worker).status_code,201)
        self.assertEqual(post(base,self.worker).status_code,200)
        self.assertEqual(post(base|{"kind":"run.completed","sequence":1,"event_id":"child1"},self.worker).status_code,201)
        self.assertEqual(self.client.post("report",dict(claim=claim["claim"],terminal=True,verified=True))["state"],"verified")
        response=self.http.get(f"/api/executions/{child}",headers=self.owner,params={"project_id":self.pid})
        self.assertEqual(response.json()["lineage"]["parent"]["execution"],self.eid)
        self.assertEqual(self.http.get(f"/api/executions/{child}",headers=self.other,params={"project_id":self.pid}).status_code,404)
        plan=self.http.get(f"/api/recoveries/{self.rid}",headers=self.owner).json()
        self.assertEqual(plan["child_trace"],{"status":"completed","complete":True})
        parent=self.http.get(f"/api/executions/{self.eid}",headers=self.owner,params={"project_id":self.pid}).json()
        self.assertEqual(parent["lineage"]["children"],[{"execution":child,"recovery":self.rid}])

    def test_migrate_revision_two(self):
        with self.engine.begin() as db:
            s.recovery_links.drop(db)
            db.execute(update(s.versions).values(version=2))
        s.migrate(self.engine)
        self.approved()
        self.assertTrue(self.client.post("claim",asdict(self.ev))["child_execution"])


    def simulate_crash(self,stage):
        self.approved()
        data=dict(url=self.engine.url.render_as_string(hide_password=False),rid=self.rid,
                  headers=self.worker,evidence=asdict(self.ev),stage=stage,folder=str(self.folder))
        script=r'''
import json,sys,os,sqlite3
from pathlib import Path
from contextlib import closing,contextmanager
from fastapi.testclient import TestClient
from recoverai import storage as s
from recoverai.api import create_app
from recoverai.policy import Evidence
from recoverai.worker import recover

data=json.load(sys.stdin)
engine=s.make_engine(data["url"])
http=TestClient(create_app(engine))
folder=Path(data["folder"])
ev=Evidence(**(data["evidence"]|{"pending":tuple(data["evidence"]["pending"]),
                               "effects":tuple(data["evidence"]["effects"])}))
class Client:
    def post(self,action,body):
        res=http.post(f"/api/recoveries/{data['rid']}/{action}",headers=data["headers"],json=body)
        if res.status_code==409:
            sys.exit(41)
        res.raise_for_status()
        return res.json()
@contextmanager
def lock():
    with closing(sqlite3.connect(folder/"crash-lock.db")) as db:
        db.execute("BEGIN IMMEDIATE")
        yield
def resume():
    if data["stage"]=="before":
        os._exit(73)
    with closing(sqlite3.connect(folder/"crash-ledger.db")) as db,db:
        db.execute("CREATE TABLE IF NOT EXISTS ledger(id INTEGER)")
        db.execute("INSERT INTO ledger VALUES(1)")
    os._exit(73)
recover(Client(),lambda:ev,resume,lambda _: (True,True),lock)
'''
        first=subprocess.run([sys.executable,"-c",script],input=json.dumps(data),text=True,
                             capture_output=True,timeout=30)
        self.assertEqual(first.returncode,73,first.stderr)
        plan=self.http.get(f"/api/recoveries/{self.rid}",headers=self.owner).json()
        self.assertEqual(plan["state"],"dispatched")
        self.assertEqual([x["state"] for x in plan["audit"]].count("dispatched"),1)
        second=subprocess.run([sys.executable,"-c",script],input=json.dumps(data),text=True,
                              capture_output=True,timeout=30)
        self.assertEqual(second.returncode,41,second.stderr)
        self.assertEqual(self.mark().status_code,200)
        self.assertEqual(self.request("reconcile",body=self.resolution(outcome="unknown",observation=None,
            effect_status="unknown")).status_code,200)
        third=subprocess.run([sys.executable,"-c",script],input=json.dumps(data),text=True,
                             capture_output=True,timeout=30)
        self.assertEqual(third.returncode,41,third.stderr)
        ledger=self.folder/"crash-ledger.db"
        if stage=="before":
            self.assertFalse(ledger.exists())
        else:
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(ledger)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],1)

    def test_worker_crash_before_native_action(self):
        self.simulate_crash("before")

    def test_worker_crash_after_native_action(self):
        self.simulate_crash("after")
