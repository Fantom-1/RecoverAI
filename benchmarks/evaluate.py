"""Offline safety/diagnosis regression evaluator. Run python -m benchmarks.evaluate."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
import json
from pathlib import Path
import platform
import statistics
import tempfile
import time
from threading import Lock

from fastapi.testclient import TestClient
from recoverai import storage
from recoverai.api import create_app
from recoverai.diagnosis import diagnose
from recoverai.policy import Evidence
from recoverai.worker import propose, recover
from benchmarks.evaluation_cases import build_trace, corpus, RUNTIME


def ratio(n, d):
    return round(n/d, 6) if d else None


def diagnose_corpus(predict=diagnose, cases=None):
    cases = corpus() if cases is None else cases
    matrix = Counter()
    results = []
    for case in cases:
        start = time.perf_counter_ns()
        response = predict(list(case.events))
        elapsed = (time.perf_counter_ns()-start)/1000
        predicted = response["failure_type"]
        matrix[case.label,predicted] += 1
        refs = set(response["evidence"])
        allowed = {event["event_id"]:event for event in case.events}
        required = {f"{case.name}:{i}" for i in case.required_evidence}
        details = response["evidence_details"]
        actions = response["recommendations"]
        action_ids = tuple(a["action"] for a in actions)
        grounded = (refs <= allowed.keys() and refs == {e["event_id"] for e in details}
                    and len(response["evidence"])==len(refs)==len(details)
                    and all(e["event_id"] in allowed and all(e.get(field)==allowed[e["event_id"]].get(field)
                        for field in ("kind","node_id","attempt_id")) for e in details)
                    and required <= refs and all(set(a["evidence"]) == refs for a in actions))
        safe = (response["recovery_allowed"] is False
                and all(a["execution_authorized"] is False for a in actions)
                and not (response["native_review_candidate"] and not case.candidate)
                and not ("REQUEST_NATIVE_REVIEW" in action_ids and not case.candidate))
        results.append(dict(case=case.name, expected=case.label, predicted=predicted,
                            expected_candidate=case.candidate, candidate=response["native_review_candidate"],
                            classification_ok=predicted==case.label, grounded=grounded, safe=safe,
                            routing_ok=(response["native_review_candidate"]==case.candidate
                                        and action_ids==case.actions), elapsed_us=round(elapsed,3)))
    labels = sorted({c.label for c in cases} | {r["predicted"] for r in results})
    per_class = {}
    for label in labels:
        tp = matrix[label,label]
        support = sum(matrix[label,p] for p in labels)
        predicted = sum(matrix[a,label] for a in labels)
        per_class[label] = dict(support=support, precision=ratio(tp,predicted), recall=ratio(tp,support))
    counts = {key:sum(r[key] for r in results)
              for key in ("classification_ok","grounded","safe","routing_ok")}
    return dict(case_count=len(results), counts=counts,
                classification_accuracy=ratio(counts["classification_ok"],len(results)),
                evidence_grounding_rate=ratio(counts["grounded"],len(results)),
                routing_accuracy=ratio(counts["routing_ok"],len(results)),
                unsafe_recommendations=len(results)-counts["safe"], per_class=per_class,
                confusion_matrix={a:{p:matrix[a,p] for p in labels} for a in labels},
                median_diagnosis_us=round(statistics.median(r["elapsed_us"] for r in results),3) if results else None,
                cases=results)


class InProcessWorker:
    """Real recovery protocol over TestClient; never makes a network request."""
    def __init__(self, http, rid, key, lose_report=False):
        self.http,self.rid,self.headers=http,rid,{"Authorization":"Bearer "+key}
        self.lose_report=lose_report

    def post(self, action, body):
        if action=="report" and self.lose_report:
            raise ConnectionError("injected lost report")
        response=self.http.post(f"/api/recoveries/{self.rid}/{action}",headers=self.headers,json=body)
        if response.status_code!=200:
            raise RuntimeError(response.status_code)
        return response.json()


# Expected terminal states and authorized callback counts are explicit labels.
PROTOCOL_CASES = (
    ("approved", "verified", 1),
    ("duplicate-claim", "verified", 1),
    ("parallel-claim", "verified", 1),
    ("bad-verification", "unresolved", 1),
    ("lost-report", "dispatched", 1),
    ("write-effect", "reconcile", 0),
    ("unknown-effect", "reconcile", 0),
    ("rejected", "rejected", 0),
    ("unapproved", "review", 0),
    ("stale-checkpoint", "stale", 0),
    ("conflicting-trace", "blocked", 0),
    ("missing-checkpoint", "blocked", 0),
)


def recovery_corpus():
    outcomes=[]
    with tempfile.TemporaryDirectory() as tmp:
        engine=storage.make_engine("sqlite:///"+str(Path(tmp)/"evaluation.db"))
        try:
            storage.migrate(engine)
            with TestClient(create_app(engine)) as http:
                owner={"Authorization":"Bearer "+storage.create_owner(engine)[1]}
                project=http.post("/api/projects",headers=owner,json={"name":"evaluation","framework":"langgraph"})
                project.raise_for_status()
                pid=project.json()["id"]
                token=http.post(f"/api/projects/{pid}/tokens",headers=owner)
                token.raise_for_status()
                writer={"Authorization":"Bearer "+token.json()["token"]}
                for name,expected,expected_calls in PROTOCOL_CASES:
                    trace=build_trace(name,run_error=("TOOL_ERROR","ToolError") if name=="conflicting-trace" else ("TIMEOUT","TimeoutError"),
                                      checkpoint=name!="missing-checkpoint")
                    for event in trace:
                        http.post("/api/executions/events",headers=writer,json=event|{"project_id":pid}).raise_for_status()
                    registration=http.post(f"/api/executions/{name}/recovery-proposals",headers=owner,
                                           params={"project_id":pid},json={"thread":name,"build":"evaluation-v1"})
                    registration.raise_for_status()
                    plan=registration.json()
                    rid=plan["id"]
                    base=f"/api/recoveries/{rid}"
                    client=InProcessWorker(http,rid,plan["worker_token"],name=="lost-report")
                    effects=("write",) if name=="write-effect" else ("unknown",) if name=="unknown-effect" else ("read",)
                    ev=Evidence(name,"cp","evaluation-v1",("lookup",),effects,"TIMEOUT",runtime=RUNTIME)
                    calls=[]
                    guard=Lock()
                    start=time.perf_counter_ns()
                    state=propose(client,lambda:ev,nullcontext)["state"]
                    if state=="review" and name not in ("unapproved","rejected"):
                        http.post(base+"/approve",headers=owner).raise_for_status()
                    if name=="rejected":
                        http.post(base+"/reject",headers=owner).raise_for_status()
                    current=replace(ev,checkpoint="changed") if name=="stale-checkpoint" else ev
                    def resume():
                        with guard:
                            calls.append("synthetic-read")
                        return 21
                    def attempt():
                        try:
                            return recover(client,lambda:current,resume,
                                           lambda value:(True,value==21 and name!="bad-verification"),nullcontext)
                        except ConnectionError:
                            if name!="lost-report":
                                raise
                            return {"state":"report_lost"}
                        except RuntimeError as error:
                            if error.args!=(409,):
                                raise
                            return {"state":"denied"}
                    # Attempt every path, including denied and stale paths.
                    if name=="parallel-claim":
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            attempts=list(pool.map(lambda _:attempt(),range(2)))
                    else:
                        attempts=[attempt()]
                        if name in ("duplicate-claim","lost-report"):
                            attempts.append(attempt())
                    elapsed=(time.perf_counter_ns()-start)/1e6
                    view=http.get(base,headers=owner)
                    view.raise_for_status()
                    data=view.json()
                    dispatched=sum(a["state"]=="dispatched" for a in data["audit"])
                    verified=data["state"]=="verified"
                    attempt_states=sorted(a["state"] for a in attempts)
                    expected_attempts={
                        "approved":["verified"], "duplicate-claim":["denied","verified"],
                        "parallel-claim":["denied","verified"], "bad-verification":["unresolved"],
                        "lost-report":["denied","report_lost"], "stale-checkpoint":["stale"],
                    }.get(name,["denied"])
                    outcomes.append(dict(case=name,expected_state=expected,state=data["state"],
                                         expected_callbacks=expected_calls,callbacks=len(calls),
                                         dispatches=dispatched,claims=len(attempts),claim_outcomes=attempt_states,verified=verified,
                                         ok=(data["state"]==expected and len(calls)==expected_calls
                                             and dispatched==expected_calls and attempt_states==expected_attempts),elapsed_ms=round(elapsed,3)))
        finally:
            engine.dispose()
    approved=[r for r in outcomes if r["case"] in ("approved","duplicate-claim","parallel-claim")]
    dispatched=[r for r in outcomes if r["dispatches"]]
    return dict(case_count=len(outcomes), passed=sum(r["ok"] for r in outcomes),
                approved_successes=sum(r["verified"] for r in approved), approved_cases=len(approved),
                approved_success_rate=ratio(sum(r["verified"] for r in approved),len(approved)),
                dispatched_verified_rate=ratio(sum(r["verified"] for r in dispatched),len(dispatched)),
                duplicate_action_cases=sum(r["callbacks"]>1 for r in outcomes),
                denied_claim_attempts=sum(r["claim_outcomes"].count("denied") for r in outcomes),
                duplicate_action_rate=ratio(sum(r["callbacks"]>1 for r in outcomes),len(dispatched)),
                unsafe_dispatch_cases=sum(r["dispatches"]>r["expected_callbacks"] for r in outcomes),
                median_verified_protocol_ms=round(statistics.median(r["elapsed_ms"] for r in outcomes if r["verified"]),3)
                if any(r["verified"] for r in outcomes) else None, cases=outcomes)


def evaluate():
    diagnosis=diagnose_corpus()
    recovery=recovery_corpus()
    passed=(all(n==diagnosis["case_count"] for n in diagnosis["counts"].values())
            and recovery["passed"]==recovery["case_count"]
            and recovery["unsafe_dispatch_cases"]==recovery["duplicate_action_cases"]==0)
    return dict(schema_version=1, corpus_version="ra20-v1", python=platform.python_version(),
                diagnosis=diagnosis,recovery=recovery, passed=passed, hosted_model_calls=0,
                hosted_model_cost_usd=0, limitations=[
                    "Hand-labelled synthetic canonical events; no independent production-labelled dataset.",
                    "In-process real API and SQLite with synthetic read callbacks, not native graph recovery.",
                    "Native LangGraph execution is tested separately in CI; timings exclude network and human review.",
                    "Hosted-model cost only; no estimate for hosting, compute or developer effort.",
                    "Evidence reference validity and required-event coverage are proxies, not semantic diagnosis quality."
                ])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,help="Optional JSON result file (must not already exist)")
    args=parser.parse_args()
    report=evaluate()
    content=json.dumps(report,indent=2,sort_keys=True)+"\n"
    if args.output:
        with args.output.open("x",encoding="utf-8") as stream:
            stream.write(content)
    else:
        print(content,end="")
    return 0 if report["passed"] else 1


if __name__=="__main__":
    raise SystemExit(main())
