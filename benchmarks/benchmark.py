"""Reproducible local microbenchmark. Run python -m benchmarks.benchmark."""
import argparse
import io
from contextlib import redirect_stdout
import importlib.util
import json
import platform
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from recoverai import storage as s
from recoverai.api import create_app
from recoverai.observe import observe
from recoverai.sdk import EventSink


def timing(values):
    values=sorted(values)
    return {"p50_us":round(statistics.median(values)/1000,2),
            "p95_us":round(values[min(len(values)-1,int(.95*len(values)))]/1000,2)}


def bench(count):
    control=[]
    observed=[]
    rows=[]
    sink=EventSink("", "bench", "unused",transport=rows.append,capacity=count*2+4)
    for _ in range(count):
        t=time.perf_counter_ns()
        result=10*2+1
        control.append(time.perf_counter_ns()-t)
    with observe(sink) as run:
        for _ in range(count):
            t=time.perf_counter_ns()
            with run.step("calculation"):
                result=10*2+1
            observed.append(time.perf_counter_ns()-t)
    t=time.perf_counter_ns()
    assert sink.close(timeout=30) and sink.dropped==0 and len(rows)==2*count+2
    flush_ms=round((time.perf_counter_ns()-t)/1e6,2)
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        engine=s.make_engine("sqlite:///"+str(folder/"bench.db"))
        s.migrate(engine)
        _,key=s.create_owner(engine)
        owner={"Authorization":"Bearer "+key}
        try:
            with TestClient(create_app(engine)) as client:
                project=client.post("/api/projects",headers=owner,
                         json={"name":"benchmark","framework":"python"}).json()["id"]
                token=client.post(f"/api/projects/{project}/tokens",headers=owner).json()["token"]
                writer={"Authorization":"Bearer "+token}
                ingest=[]
                for row in rows[:count]:
                    event=row|{"project_id":project}
                    t=time.perf_counter_ns()
                    response=client.post("/api/executions/events",headers=writer,json=event)
                    ingest.append(time.perf_counter_ns()-t)
                    assert response.status_code==201,response.text
        finally:
            engine.dispose()
        native=None
        if importlib.util.find_spec("langgraph"):
            from examples.restart import run as native_run
            t=time.perf_counter_ns()
            with redirect_stdout(io.StringIO()):
                failure=native_run(folder/"native","start")
            failed_ms=(time.perf_counter_ns()-t)/1e6
            assert failure["route"]=="review"
            with patch("builtins.input",return_value="APPROVE"):
                t=time.perf_counter_ns()
                with redirect_stdout(io.StringIO()):
                    outcome=native_run(folder/"native","resume")
                resume_ms=(time.perf_counter_ns()-t)/1e6
            assert outcome["route"]=="verified" and outcome["value"]==21
            native={"fail_and_checkpoint_ms":round(failed_ms,2),
                    "approved_native_resume_ms":round(resume_ms,2),"counts":outcome["counts"]}
    return {"python":platform.python_version(),"platform":platform.platform(),
            "sample_count":count,"baseline_calculation":timing(control),
            "observed_step_enqueue":timing(observed),"queue_flush_ms":flush_ms,
            "in_process_http_ingest":timing(ingest),
            "ingest_events_per_second":round(count/(sum(ingest)/1e9),2),
            "native_langgraph":native,
            "limitations":["Single process, synthetic calculation, in-memory sink transport",
                           "Sequential TestClient requests against temporary local SQLite",
                           "Native timing excludes human review, network and external services"]}


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--count",type=int,default=300)
    args=parser.parse_args()
    if not 10<=args.count<=5000:
        parser.error("count must be between 10 and 5000")
    print(json.dumps(bench(args.count),indent=2))
