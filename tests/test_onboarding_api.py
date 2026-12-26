import contextlib
import importlib.util
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn
from recoverai import RecoverAI
from recoverai.__main__ import main
from recoverai.api import create_app
from recoverai.config import Settings
from recoverai.doctor import check
from recoverai.sdk import EventSink
from recoverai.storage import create_owner, make_engine, migrate


class Configuration(unittest.TestCase):
    def test_safe_settings_and_explicit_precedence(self):
        key="x"*43
        with patch.dict(os.environ,{"RECOVERAI_URL":"https://collector.example/","RECOVERAI_PROJECT_ID":"project",
                                    "RECOVERAI_INGESTION_TOKEN":key,"RECOVERAI_BUILD":"release-1"},clear=True):
            config=Settings.from_env()
            self.assertEqual(config.url,"https://collector.example")
            self.assertNotIn(key,repr(config))
            self.assertEqual(Settings.from_env(url="http://127.0.0.1:8765",project="override").project,"override")
            self.assertEqual(config.build,"release-1")
            for invalid in ("http://example.org","https://user:password@example.org","https://host/path",
                            "https://host?", "https://host/#", "https://host:0", "http://localhost:65536",
                            "file:///tmp/test", "https://host\\x", "\x00https://host"):
                with self.subTest(url=invalid),self.assertRaises(ValueError):
                    Settings.from_env(url=invalid)
            self.assertEqual(Settings.from_env(url="http://[::1]:8765").url,"http://[::1]:8765")

    def test_missing_configuration_cli_no_secret_output(self):
        with patch.dict(os.environ,{"RECOVERAI_INGESTION_TOKEN":"private-invalid-value"},clear=True), \
            patch("sys.argv",["recoverai","doctor","--json"]),contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as exc:
                main()
            self.assertEqual(exc.exception.code,2)
            self.assertEqual(json.loads(output.getvalue())["configuration"],"invalid")
            self.assertNotIn("private-invalid-value",output.getvalue())

    def test_doctor_does_not_follow_redirect_with_token(self):
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        seen=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                seen.append(self.path)
                if self.path=="/health":
                    self.send_response(200); self.end_headers(); self.wfile.write(b'{"status":"ok"}')
                else:
                    self.send_response(302); self.send_header("Location","/unexpected"); self.end_headers()
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        try:
            with patch.dict(os.environ,{"RECOVERAI_URL":f"http://127.0.0.1:{server.server_port}",
                    "RECOVERAI_PROJECT_ID":"project","RECOVERAI_INGESTION_TOKEN":"s"*43}):
                code,result=check()
                self.assertEqual(code,1)
                self.assertEqual(result["ingestion"],"incompatible",(result,seen))
                self.assertEqual(seen,["/health","/api/ingestion/status?project_id=project"])
                self.assertNotIn("s"*43,str(result))
        finally:
            server.shutdown(); server.server_close(); thread.join(5)


@unittest.skipUnless(importlib.util.find_spec("langgraph"),"Install requirements-graph.txt")
class Facade(unittest.TestCase):
    def test_native_graph_preserved_and_offline_error_does_not_change_result(self):
        from langgraph.graph import StateGraph, START, END
        from typing import TypedDict
        class State(TypedDict):
            value: int
        calls=[]
        def node(state):
            calls.append(state["value"])
            if state["value"]==0:
                raise TimeoutError("application-private-error")
            return {"value":state["value"]+1}
        graph=StateGraph(State).add_node("work",node).add_edge(START,"work").add_edge("work",END).compile()
        def offline(*args):
            raise OSError("collector unreachable")
        with patch.dict(os.environ,{"RECOVERAI_PROJECT_ID":"project","RECOVERAI_INGESTION_TOKEN":"k"*43},clear=True), \
             patch.object(EventSink,"_send",side_effect=offline):
            with RecoverAI() as client:
                with self.assertRaises(ValueError):
                    client.instrument(graph,capture_checkpoint=True)
                wrapper=client.instrument(graph)
                self.assertIs(wrapper.graph,graph)
                cfg={"callbacks":[]}
                self.assertEqual(wrapper.invoke({"value":1},cfg),{"value":2})
                self.assertEqual(cfg,{"callbacks":[]})
                with self.assertRaisesRegex(TimeoutError,"application-private-error"):
                    wrapper.invoke({"value":0})
            self.assertEqual(calls,[1,0])
            self.assertEqual(client.stats(),{"delivered":0,"dropped":8,"queued_or_in_flight":0,"skipped_invocations":0})
            self.assertEqual(wrapper.invoke({"value":2}),{"value":3})
            self.assertEqual(client.stats()["skipped_invocations"],1)

    def test_unsupported_callback_manager_is_passed_through_once(self):
        class Graph:
            def __init__(self): self.calls=[]
            def invoke(self,input,config=None,**kwargs):
                self.calls.append((input,config,kwargs)); return input
        graph=Graph(); manager=object(); config={"callbacks":manager}
        with RecoverAI(project="project",token="k"*43) as client:
            wrapper=client.instrument(graph)
            self.assertEqual(wrapper.invoke(42,config,other=True),42)
        self.assertEqual(graph.calls,[(42,config,{"other":True})])
        self.assertEqual(client.stats()["skipped_invocations"],1)


class LiveOnboarding(unittest.TestCase):
    def test_real_connection_scope_and_first_event(self):
        with tempfile.TemporaryDirectory() as folder:
            engine=make_engine("sqlite:///"+str(Path(folder)/"onboarding.db"))
            migrate(engine)
            _,owner=create_owner(engine)
            sock=socket.socket(); sock.bind(("127.0.0.1",0)); sock.listen()
            url=f"http://127.0.0.1:{sock.getsockname()[1]}"
            server=uvicorn.Server(uvicorn.Config(create_app(engine),log_level="error",access_log=False))
            thread=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True); thread.start()
            try:
                for _ in range(100):
                    if server.started: break
                    time.sleep(.05)
                self.assertTrue(server.started)
                with httpx.Client(base_url=url,timeout=5,trust_env=False,headers={"Authorization":"Bearer "+owner}) as api:
                    pid=api.post("/api/projects",json={"name":"Onboarding","framework":"python"}).json()["id"]
                    token=api.post(f"/api/projects/{pid}/tokens").json()
                    env={"RECOVERAI_URL":url,"RECOVERAI_PROJECT_ID":pid,"RECOVERAI_INGESTION_TOKEN":token["token"]}
                    with patch.dict(os.environ,env):
                        code,result=check()
                        self.assertEqual(code,0)
                        self.assertFalse(result["first_event_received"])
                        with RecoverAI() as client:
                            with client.observe() as run:
                                with run.step("work"):
                                    self.assertEqual(2+2,4)
                        self.assertEqual(client.stats(),{"delivered":4,"dropped":0,"queued_or_in_flight":0,"skipped_invocations":0})
                        code,result=check()
                        self.assertEqual(code,0)
                        self.assertTrue(result["first_event_received"])
                        detail=api.get(f"/api/executions/{run.execution_id}",params={"project_id":pid}).json()
                        self.assertEqual(detail["graph"]["status"],"completed")
                        self.assertTrue(detail["graph"]["complete"])
                        if importlib.util.find_spec("langgraph"):
                            for args,expected in (([],0),(["--fail"],2)):
                                run_example=subprocess.run([sys.executable,"-m","examples.quickstart",*args],
                                    capture_output=True,text=True,timeout=30)
                                self.assertEqual(run_example.returncode,expected,run_example.stderr)
                                self.assertEqual(json.loads(run_example.stdout.splitlines()[-1])["dropped"],0)
                            ids=api.get("/api/executions",params={"project_id":pid}).json()["items"]
                            statuses=[api.get(f"/api/executions/{item}/graph",params={"project_id":pid}).json()["status"] for item in ids]
                            self.assertCountEqual(statuses,["completed","completed","failed"])
                        # Installed CLI demos exercise each real supported integration.
                        profiles = {"python": None, "langgraph": "langgraph", "langchain": "langchain_core",
                                    "openai-agents": "agents", "pydantic-ai": "pydantic_ai"}
                        for framework, dependency in profiles.items():
                            if dependency and importlib.util.find_spec(dependency) is None:
                                continue
                            for fail, expected in ((False, 0), (True, 3)):
                                with self.subTest(framework=framework, fail=fail):
                                    before = set(api.get("/api/executions", params={"project_id":pid}).json()["items"])
                                    command = [sys.executable, "-m", "recoverai", "demo", "--framework", framework, "--json"]
                                    if fail:
                                        command.append("--fail")
                                    process = subprocess.run(command, capture_output=True, text=True, timeout=45)
                                    self.assertEqual(process.returncode, expected, process.stdout + process.stderr)
                                    self.assertNotIn(token["token"], process.stdout + process.stderr)
                                    report = json.loads(process.stdout)
                                    self.assertEqual(report["status"], "failed_as_requested" if fail else "completed")
                                    self.assertGreater(report["delivery"]["delivered"], 0)
                                    self.assertEqual(report["delivery"]["dropped"], 0)
                                    after = set(api.get("/api/executions", params={"project_id":pid}).json()["items"])
                                    self.assertEqual(len(after - before), 1)
                                    detail = api.get(f"/api/executions/{next(iter(after-before))}/graph",
                                                     params={"project_id":pid}).json()
                                    self.assertEqual(detail["status"], "failed" if fail else "completed")
                                    self.assertFalse(detail["recoverable"])
                                    if framework != "langgraph" and fail:
                                        eid = next(iter(after-before))
                                        denied = api.post(f"/api/executions/{eid}/recovery-proposals",
                                            params={"project_id":pid}, json={"thread":"demo","build":"quickstart-v2"})
                                        self.assertEqual(denied.status_code, 409)
                                        self.assertIn("observation-only", denied.json()["detail"])
                        api.delete(f"/api/projects/{pid}/tokens/{token['id']}").raise_for_status()
                        blocked = subprocess.run([sys.executable, "-m", "recoverai", "demo", "--json"],
                                                 capture_output=True, text=True, timeout=20)
                        self.assertEqual(blocked.returncode, 1)
                        self.assertEqual(json.loads(blocked.stdout)["status"], "not_started")
                        self.assertNotIn(token["token"], blocked.stdout + blocked.stderr)
                        code,result=check()
                        self.assertEqual((code,result["ingestion"]),(1,"credential_rejected"))
                        self.assertNotIn(token["token"],str(result))
            finally:
                server.should_exit=True; thread.join(5); sock.close(); engine.dispose()
