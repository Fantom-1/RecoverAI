"""Real local demonstration against a running RecoverAI API."""
import argparse
import json
import sqlite3
from contextlib import closing, contextmanager
from getpass import getpass
from pathlib import Path
from urllib.request import Request

from langgraph.checkpoint.sqlite import SqliteSaver

from recoverai.langgraph_adapter import invoke
from recoverai.sdk import EventSink
from recoverai.runtime import check_sqlite_runtime
from recoverai.worker import RecoveryClient, collector_opener, propose, recover
from .restart import build, evidence

BASE="http://127.0.0.1:8765"


def post(path, key, payload):
    req=Request(BASE+path, data=json.dumps(payload).encode(),method="POST",
                headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
    with collector_opener(BASE).open(req,timeout=5) as response:
        return json.load(response)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["start","resume"])
    parser.add_argument("folder",type=Path)
    args=parser.parse_args()
    args.folder.mkdir(parents=True,exist_ok=True)
    check_sqlite_runtime(args.folder, create=args.action == "start")
    cfg={"configurable":{"thread_id":"demo"}}

    @contextmanager
    def lock():
        with closing(sqlite3.connect(args.folder/"lock.db")) as db:
            db.execute("BEGIN IMMEDIATE")
            yield

    with closing(sqlite3.connect(args.folder/"calls.db")) as ledger, \
         SqliteSaver.from_conn_string(str(args.folder/"graph.db")) as saver:
        ledger.execute("CREATE TABLE IF NOT EXISTS calls(name TEXT)")
        graph=build(ledger,saver)
        inspect=lambda:evidence(graph.get_state(cfg))
        if args.action=="start":
            with lock():
                if ledger.execute("SELECT COUNT(*) FROM calls").fetchone()[0]:
                    raise SystemExit("Use a fresh demo directory for start.")
                owner=getpass("Owner token: ")
                project=post("/api/projects",owner,{"name":"Recovery demo","framework":"langgraph"})["id"]
                token=post(f"/api/projects/{project}/tokens",owner,{})["token"]
                sink=EventSink(BASE,project,token)
                try:
                    invoke(graph,{"value":0},sink=sink,build="abc-v1",config=cfg,
                           execution_id="demo",capture_checkpoint=True,durability="sync")
                except TimeoutError:
                    pass
                finally:
                    flushed=sink.close(timeout=30)
                if not flushed or sink.dropped:
                    raise SystemExit("Trace delivery incomplete. No recovery proposed.")
            row=post(f"/api/executions/demo/recovery-proposals?project_id={project}",owner,
                     {"thread":"demo","build":"abc-v1"})
            client=RecoveryClient(BASE,row["id"],row["worker_token"])
            state=propose(client,inspect,lock)
            print("Proposal:",state["state"])
            print("Recovery ID:",row["id"])
            print("Worker token (copy privately):",row["worker_token"])
            print("Open "+BASE+", connect as owner, select Recovery demo, select demo and review.")
            return
        rid=input("Recovery ID: ").strip()
        if len(rid)!=32 or any(c not in "0123456789abcdef" for c in rid):
            raise SystemExit("Invalid recovery ID")
        client=RecoveryClient(BASE,rid,getpass("Worker token: "))

        def verify(result):
            counts=dict(ledger.execute("SELECT name,COUNT(*) FROM calls GROUP BY name"))
            return not graph.get_state(cfg).next,result["value"]==21 and counts=={"A":1,"B":2,"C":1}

        def resume_traced(claim):
            sink=EventSink(BASE,claim["project_id"],client.token)
            try:
                return invoke(graph,None,sink=sink,build="abc-v1",config=cfg,
                              execution_id=claim["child_execution"],capture_checkpoint=True,durability="sync")
            finally:
                if not sink.close(timeout=30) or sink.dropped:
                    print("Recovery trace incomplete; inspect the native verification outcome separately.")

        outcome=recover(client,inspect,None,verify,lock,resume_traced=resume_traced)
        print(json.dumps(outcome))


if __name__=="__main__":
    main()
