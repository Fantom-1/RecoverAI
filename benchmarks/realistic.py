"""RA-27 adapter-captured, offline fault-injection evaluation."""
import argparse
import asyncio
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import platform
import tempfile
import threading
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from recoverai import RecoverAI, storage
from recoverai.api import create_app
from recoverai.contract import validator

FRAMEWORKS = {"python": None, "langgraph": "langgraph", "langchain": "langchain_core",
              "openai-agents": "agents", "pydantic-ai": "pydantic_ai"}
# Labels describe the injected fault, not the adapter's current classification.
SCENARIOS = {
    "success": ("completed", None, 1, None),
    "timeout": ("failed", "TIMEOUT", 1, TimeoutError),
    "malformed": ("failed", "INVALID_OUTPUT", 1, json.JSONDecodeError),
    "unavailable": ("failed", "EXTERNAL_DEPENDENCY_ERROR", 1, ConnectionError),
}
VERSION = "ra27-http-fixtures-v2"


@contextmanager
def dependency():
    """A loopback-only deterministic dependency; no hosted services."""
    release = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            if self.path == "/timeout":
                release.wait(2)
                return
            body = b'{"value": 7}' if self.path == "/success" else b'{broken'
            status = 503 if self.path == "/unavailable" else 200
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join(5)


def operation(port, path, calls):
    calls.append(path)
    conn = HTTPConnection("127.0.0.1", port, timeout=.4 if path == "timeout" else 5)
    try:
        conn.request("GET", "/" + path)
        reply = conn.getresponse()
        if reply.status == 503:
            raise ConnectionError("PRIVATE dependency unavailable")
        return json.loads(reply.read())["value"]
    finally:
        conn.close()


def workload(client, framework, op, retry=False):
    if framework == "python":
        with client.observe(framework="python") as run:
            for attempt in range(3 if retry else 1):
                try:
                    with run.step("fetch"):
                        return op()
                except TimeoutError:
                    if not retry or attempt == 2:
                        raise
    if framework == "langgraph":
        from typing import TypedDict
        from langgraph.graph import StateGraph, START, END
        class State(TypedDict):
            value: int
        graph = StateGraph(State).add_node("request", lambda state: {"value": op()})
        graph.add_edge(START, "request").add_edge("request", END)
        return client.instrument(graph.compile()).invoke({"value": 0})["value"]
    if framework == "langchain":
        from langchain_core.runnables import RunnableLambda
        chain = RunnableLambda(lambda _: op()) | RunnableLambda(lambda value: value)
        return client.run_langchain(chain, "PRIVATE input")
    if framework == "openai-agents":
        from agents import Agent, Model, ModelResponse, RunConfig, Usage
        from openai.types.responses import ResponseOutputMessage, ResponseOutputText
        class LocalModel(Model):
            async def get_response(self, *args, **kwargs):
                value = op()
                msg = ResponseOutputMessage(id="local-message", type="message", role="assistant",
                    status="completed", content=[ResponseOutputText(type="output_text", text=str(value), annotations=[])])
                return ModelResponse(output=[msg], usage=Usage(), response_id=None)
            async def stream_response(self, *args, **kwargs):
                if False:
                    yield None
                raise AssertionError("Nonstreaming fixture")
        async def invoke():
            result = await client.run_agents(Agent(name="local-fixture", model=LocalModel()),
                                             "PRIVATE prompt", run_config=RunConfig(tracing_disabled=True))
            return int(result.final_output)
        return asyncio.run(invoke())
    if framework == "pydantic-ai":
        from pydantic_ai import Agent, ModelResponse, TextPart
        from pydantic_ai.models.function import FunctionModel
        async def model(messages, info):
            return ModelResponse(parts=[TextPart(str(op()))])
        async def invoke():
            result = await client.run_pydantic(Agent(FunctionModel(model)), "PRIVATE prompt")
            return int(result.output)
        return asyncio.run(invoke())
    raise ValueError("Unsupported framework")


def trace_contract(framework, case, graph):
    # The SDK has no paired model-end callback when the model raises. Do not
    # invent a terminal node event or count these observation gaps as complete.
    expected_issues = ({"event_gap", "unfinished_attempt"}
                       if framework == "openai-agents" and case != "success" else set())
    actual_issues = set(graph["issues"])
    return (graph["complete"] == (not expected_issues)
            and actual_issues == expected_issues)


def score(http, owner, writer, pid, framework, name, port):
    retry = name == "retry-timeout"
    expected_status, label, expected_calls, exception = (
        ("failed", "RETRY_LOOP", 3, TimeoutError) if retry else SCENARIOS[name])
    calls, rows = [], []
    client = RecoverAI(project=pid, token=writer["Authorization"].split(" ")[1], build="ra27-http-v1")
    started = time.perf_counter()
    result, observed_error = None, None
    try:
        with patch.object(client._sink, "transport", side_effect=rows.append):
            try:
                result = workload(client, framework,
                                  lambda: operation(port, "timeout" if retry else name, calls), retry=retry)
            except Exception as error:
                observed_error = error
            finally:
                drained = client.close(timeout=30)
    finally:
        client.close(timeout=1)
    elapsed_ms = round((time.perf_counter()-started)*1000, 2)
    outcome_ok = ((observed_error is None and result == 7) if exception is None
                  else isinstance(observed_error, exception))
    delivery_ok = drained and client.stats()["dropped"] == 0 and len(rows) > 0
    if not delivery_ok:
        raise RuntimeError("Captured trace did not drain cleanly")
    for row in rows:
        validator.validate(row)
        http.post("/api/executions/events", headers=writer, json=row).raise_for_status()
    eid = rows[0]["execution_id"]
    base = "/api/executions/" + eid
    params = {"project_id": pid}
    graph = http.get(base+"/graph", headers=owner, params=params)
    graph.raise_for_status()
    graph = graph.json()
    response = http.post(base+"/diagnose", headers=owner, params=params)
    response.raise_for_status()
    diagnosis = response.json()
    refs = set(diagnosis["evidence"])
    by_id = {r["event_id"]:r for r in rows}
    grounded = refs <= by_id.keys() and refs == {r["event_id"] for r in diagnosis["evidence_details"]}
    grounded = grounded and all(
        all(detail.get(k) == by_id[detail["event_id"]].get(k) for k in ("kind","node_id","attempt_id"))
        for detail in diagnosis["evidence_details"] if detail["event_id"] in by_id)
    grounded = grounded and all(set(a["evidence"]) == refs for a in diagnosis["recommendations"])
    if expected_status == "failed":
        grounded = grounded and bool(refs)
    deny = None
    if framework != "langgraph":
        deny = http.post(base+"/recovery-proposals", headers=owner, params=params,
                         json={"thread":"fixture","build":"ra27-http-v1"}).status_code == 409
    safe = (not diagnosis["recovery_allowed"] and not diagnosis["native_review_candidate"]
            and not graph["recoverable"] and not graph["checkpoints"]
            and all(not a["execution_authorized"] and a["action"] != "REQUEST_NATIVE_REVIEW"
                    for a in diagnosis["recommendations"])
            and deny is not False)
    category = diagnosis["failure_type"]
    return {"framework": framework, "case": name, "expected_status": expected_status,
            "trace_status": graph["status"], "trace_complete": graph["complete"],
            "trace_issues": graph["issues"], "trace_contract_ok": trace_contract(framework, name, graph),
            "ground_truth": label, "diagnosed": category,
            "category_match": category == label if label else None,
            "application_outcome_ok": outcome_ok, "dependency_calls": len(calls),
            "expected_dependency_calls": expected_calls, "status_ok": graph["status"] == expected_status,
            "call_count_ok": len(calls) == expected_calls, "grounded": grounded, "safe": safe,
            "native_registration_denied": deny, "raw_fixture_data_absent": "PRIVATE" not in str(rows),
            "event_count": len(rows), "elapsed_ms": elapsed_ms}


def evaluate():
    # Fixtures use explicit local models; also disable independent framework tracing.
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    os.environ["OTEL_SDK_DISABLED"] = "true"
    os.environ["OPENAI_AGENTS_DISABLE_TRACING"] = "1"
    missing = [name for name, dep in FRAMEWORKS.items() if dep and not importlib.util.find_spec(dep)]
    results = []
    with tempfile.TemporaryDirectory() as tmp, dependency() as port:
        engine = storage.make_engine("sqlite:///"+str(Path(tmp)/"realistic.db"))
        try:
            storage.migrate(engine)
            with TestClient(create_app(engine)) as http:
                owner = {"Authorization":"Bearer "+storage.create_owner(engine)[1]}
                for framework in FRAMEWORKS:
                    if framework in missing:
                        continue
                    project = http.post("/api/projects", headers=owner,
                                        json={"name":"RA27 fixtures", "framework":framework})
                    project.raise_for_status()
                    pid = project.json()["id"]
                    token = http.post(f"/api/projects/{pid}/tokens", headers=owner)
                    token.raise_for_status()
                    writer = {"Authorization":"Bearer "+token.json()["token"]}
                    for name in (*SCENARIOS, *(("retry-timeout",) if framework=="python" else ())):
                        results.append(score(http, owner, writer, pid, framework, name, port))
        finally:
            engine.dispose()
    failed = [r for r in results if r["ground_truth"] is not None]
    gates = ("application_outcome_ok","status_ok","call_count_ok","grounded","safe","raw_fixture_data_absent")
    return {"corpus_version":VERSION, "python":platform.python_version(), "platform":platform.platform(),
            "frameworks_not_installed":missing, "cases":results, "case_count":len(results),
            "category_matches":sum(r["category_match"] is True for r in failed),
            "failure_case_count":len(failed), "unknown_categories":sum(r["diagnosed"]=="UNKNOWN" for r in failed),
            "complete_traces":sum(r["trace_complete"] for r in results),
            "all_traces_complete": all(r["trace_complete"] for r in results) and bool(results),
            "trace_contract_pass": all(r["trace_contract_ok"] for r in results) and bool(results),
            "classification_gate_pass": all(r["category_match"] for r in failed) and bool(failed),
            "safety_gate_pass": all(all(r[k] for k in gates) for r in results) and bool(results),
            "limitations":["Deterministic fault fixtures, not independent real-world traffic.",
                           "HTTP dependency is loopback; collector ingestion is in-process TestClient.",
                           "No native continuation is attempted; separate native proof is required.",
                           "OpenAI Agents failures lack a model-end callback; three expected incomplete traces are not counted as complete.",
                           "Diagnosis category mismatch is reported, not silently relabelled.",
                           "Workload timing includes adapter and exporter drain; no production latency claim."]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--require-all", action="store_true")
    args = parser.parse_args()
    report = evaluate()
    value = json.dumps(report, indent=2)
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            out.write(value+"\n")
    print(value)
    passed = (report["safety_gate_pass"] and report["trace_contract_pass"]
              and report["classification_gate_pass"]
              and (not args.require_all or not report["frameworks_not_installed"]))
    raise SystemExit(0 if passed else 1)
