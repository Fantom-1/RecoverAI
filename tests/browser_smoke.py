"""Exercise the review UI against a real local API in Chromium."""
import tempfile
import threading
import socket
import shutil
import time
from pathlib import Path

import httpx
import uvicorn
from playwright.sync_api import sync_playwright, expect

from recoverai.api import create_app
from recoverai.ai_diagnosis import AssistedDiagnosis
from recoverai.ai_providers import Provider
from test_ai_diagnosis import response,KEY
from recoverai.storage import create_owner,make_engine,migrate


def smoke():
    with tempfile.TemporaryDirectory() as folder:
        engine=make_engine("sqlite:///"+str(Path(folder)/"ui.db"))
        migrate(engine)
        _,owner=create_owner(engine)
        provider_calls=[]
        def fake_provider(url,*args):
            name="google" if "googleapis.com" in url else "anthropic" if "anthropic.com" in url else "openai"
            provider_calls.append(name)
            return response(name)
        assistant=AssistedDiagnosis({name:Provider(name,"offline-test",KEY) for name in ("google","openai","anthropic")},fake_provider,max_calls=10)
        app=create_app(engine,ai_assistant=assistant)
        sock=socket.socket()
        sock.bind(("127.0.0.1",0))
        sock.listen()
        url=f"http://127.0.0.1:{sock.getsockname()[1]}"
        server=uvicorn.Server(uvicorn.Config(app,log_level="error",access_log=False))
        thread=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            with httpx.Client(base_url=url,timeout=5) as api:
                def post(path,key,body=None):
                    response=api.post(path,headers={"Authorization":"Bearer "+key},json=body)
                    response.raise_for_status()
                    return response.json() if response.content else None
                pid=post("/api/projects",owner,{"name":"Browser test","framework":"langgraph"})["id"]
                writer=post(f"/api/projects/{pid}/tokens",owner)["token"]
                base=dict(schema_version=1,project_id=pid,execution_id="failed-run",
                          occurred_at="2026-12-23T10:15:00Z",framework="langgraph",
                          framework_version="lg-runtime-v1:"+"a"*64,workflow_version="v1")
                node=dict(node_id="lookup",node_name="lookup",attempt_id="a")
                failure=dict(error_code="TIMEOUT",error_class="TimeoutError")
                for i,(kind,extra) in enumerate([("run.started",{}),("node.started",node),
                    ("node.failed",node|failure),("checkpoint.saved",{"thread_ref":"t","checkpoint_ref":"cp"}),
                    ("run.failed",failure)]):
                    post("/api/executions/events",writer,base|dict(sequence=i,event_id=f"e{i}",kind=kind)|extra)
                plan=post(f"/api/executions/failed-run/recovery-proposals?project_id={pid}",owner,
                          {"thread":"t","build":"v1"})
                route="/api/recoveries/"+plan["id"]
                evidence=dict(thread="t",checkpoint="cp",build="v1",pending=["lookup"],
                              effects=["read"],failure="TIMEOUT",complete=True,runtime=base["framework_version"])
                assert post(route+"/evidence",plan["worker_token"],evidence)["state"]=="review"
                chrome=shutil.which("google-chrome") or shutil.which("chromium")
                assert chrome,"Chromium executable unavailable"
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(executable_path=chrome,args=["--no-sandbox"])
                    page=browser.new_page(viewport={"width":1200,"height":900})
                    page.goto(url)
                    page.get_by_label("Owner token").fill(owner)
                    page.get_by_role("button",name="Connect",exact=True).click()
                    expect(page.locator("#totalRuns")).to_have_text("1")
                    expect(page.locator("#failedRuns")).to_have_text("1")
                    expect(page.locator(".run-row .status")).to_have_text("failed")
                    page.get_by_label("Search loaded runs").fill("not-found")
                    expect(page.locator("#noMatches")).to_be_visible()
                    page.get_by_label("Search loaded runs").clear()
                    page.get_by_label("Reported status").select_option("completed")
                    expect(page.locator("#noMatches")).to_be_visible()
                    page.get_by_label("Reported status").select_option("")
                    page.get_by_role("button",name="Create ingestion token",exact=True).click()
                    expect(page.locator("#tokenOutput details")).to_contain_text("recoverai doctor")
                    expect(page.locator("#tokenOutput details")).to_contain_text("RECOVERAI_PROJECT_ID="+pid)
                    expect(page.locator("#tokenOutput details")).to_contain_text("<your ingestion token>")
                    issued_id=page.locator("#tokenOutput p").first.inner_text().split("ID ")[1]
                    page.locator("#tokenOutput").get_by_role("button",name="Hide").click()
                    page.get_by_role("button",name="Manage tokens",exact=True).click()
                    entry=page.locator("#tokenOutput details").filter(has_text=issued_id[:8])
                    entry.locator("summary").click()
                    page.once("dialog",lambda event:event.accept())
                    entry.get_by_role("button",name="Rotate",exact=True).click()
                    # The previous list can contain multiple details while the async rotation
                    # returns. Wait for the specific replacement-credential panel.
                    expect(page.locator("#tokenOutput details").filter(has_text="Connection setup")).to_contain_text("recoverai doctor")
                    page.get_by_role("button",name="Manage tokens",exact=True).click()
                    entry=page.locator("#tokenOutput details").filter(has_text=issued_id[:8])
                    entry.locator("summary").click()
                    page.once("dialog",lambda event:event.accept())
                    entry.get_by_role("button",name="Revoke",exact=True).click()
                    expect(entry).to_have_count(0)
                    page.locator("#tokenOutput").get_by_role("button",name="Hide").click()
                    page.get_by_role("button",name="failed-run",exact=True).click()
                    expect(page.locator("#runStatus")).to_have_text("failed")
                    expect(page.locator("#diagnosis")).to_contain_text("TIMEOUT")
                    expect(page.locator("#nodeInspector")).to_contain_text("TimeoutError")
                    expect(page.locator("#nodes button")).to_have_attribute("aria-pressed","true")
                    page.locator("#checkpointPanel summary").click()
                    expect(page.locator("#checkpointDetails")).to_contain_text("Checkpoint reference")
                    expect(page.locator("#checkpointDetails")).to_contain_text("not proof of recoverability")
                    expect(page.locator(".aiPanel select option")).to_have_count(3)
                    assert provider_calls==[]
                    for name in ("google","openai","anthropic"):
                        page.get_by_label("Provider",exact=True).select_option(name)
                        page.once("dialog",lambda event:event.accept())
                        page.get_by_role("button",name="Run AI diagnosis",exact=True).click()
                        expect(page.locator(".aiPanel")).to_contain_text("AI-selected investigation priorities")
                        expect(page.locator(".aiPanel")).to_contain_text("Evidence: e2")
                    assert provider_calls==["google","openai","anthropic"]
                    page.once("dialog",lambda event:event.accept())
                    page.get_by_role("button",name="Approve recovery",exact=True).click()
                    expect(page.locator("#recovery")).to_contain_text("Waiting for the registered worker")
                    expect(page.get_by_role("button",name="Approve recovery",exact=True)).to_have_count(0)
                    claim=post(route+"/claim",plan["worker_token"],evidence)
                    child=claim["child_execution"]
                    for i,kind in enumerate(["run.started","run.completed"]):
                        post("/api/executions/events",plan["worker_token"],
                             base|dict(execution_id=child,sequence=i,event_id=f"child{i}",kind=kind))
                    post(route+"/report",plan["worker_token"],
                         dict(claim=claim["claim"],terminal=True,verified=True))
                    page.get_by_role("button",name="Refresh",exact=True).click()
                    expect(page.locator("#recovery")).to_contain_text("Child trace: completed")
                    page.get_by_role("button",name="Inspect recovered execution").click()
                    expect(page.locator("#runStatus")).to_have_text("completed")
                    page.get_by_role("button",name="Original failed run").click()
                    expect(page.locator("#runTitle")).to_have_text("failed-run")
                    # A separate recovery loses its worker after dispatch: use the actual UI to close it.
                    for i,(kind,extra) in enumerate([("run.started",{}),("node.started",node),
                        ("node.failed",node|failure),("checkpoint.saved",{"thread_ref":"t2","checkpoint_ref":"cp2"}),
                        ("run.failed",failure)]):
                        post("/api/executions/events",writer,base|dict(execution_id="lost-run",sequence=i,
                            event_id=f"lost{i}",kind=kind)|extra)
                    lost=post(f"/api/executions/lost-run/recovery-proposals?project_id={pid}",owner,{"thread":"t2","build":"v1"})
                    lost_route="/api/recoveries/"+lost["id"]
                    lost_evidence=evidence|{"thread":"t2","checkpoint":"cp2"}
                    post(lost_route+"/evidence",lost["worker_token"],lost_evidence)
                    post(lost_route+"/approve",owner)
                    post(lost_route+"/claim",lost["worker_token"],lost_evidence)
                    page.get_by_role("button",name="Refresh",exact=True).click()
                    page.get_by_role("button",name="lost-run",exact=True).click()
                    page.once("dialog",lambda event:event.accept())
                    page.get_by_role("button",name="Mark unresolved",exact=True).click()
                    expect(page.get_by_role("button",name="Record manual resolution")).to_be_visible()
                    page.get_by_label("Evidence reference (opaque ID)").fill("browser-incident")
                    page.get_by_label("I confirmed the original worker is stopped.").check()
                    page.once("dialog",lambda event:event.accept())
                    page.get_by_role("button",name="Record manual resolution").click()
                    expect(page.locator("#recovery")).to_contain_text("Manually closed")
                    expect(page.locator("#recovery")).to_contain_text("Operator outcome: unknown")
                    expect(page.get_by_role("button",name="Approve recovery",exact=True)).to_have_count(0)
                    # Even a custom producer supplying a checkpoint-like event is observation-only.
                    for i,(kind,extra) in enumerate([("run.started",{}),("node.started",node),
                        ("node.failed",node|failure),("checkpoint.saved",{"thread_ref":"custom","checkpoint_ref":"cp"}),
                        ("run.failed",failure)]):
                        post("/api/executions/events",writer,base|dict(execution_id="custom-run",
                            framework="custom",framework_version="1",sequence=i,event_id=f"custom{i}",kind=kind)|extra)
                    page.get_by_role("button",name="Refresh",exact=True).click()
                    page.get_by_role("button",name="custom-run",exact=True).click()
                    expect(page.locator("#runStatus")).to_have_text("failed")
                    expect(page.locator("#recovery")).to_contain_text("Observation-only integration")
                    expect(page.locator("#register")).to_be_hidden()
                    # Exercise a second project and framework-specific setup, not fake data.
                    page.locator("#newProject summary").click()
                    page.get_by_label("Project name").fill("Pydantic project")
                    page.get_by_label("Framework",exact=True).select_option("pydantic-ai")
                    page.get_by_role("button",name="Create project",exact=True).click()
                    expect(page.locator("#projectTitle")).to_have_text("Pydantic project")
                    expect(page.locator("#totalRuns")).to_have_text("0")
                    expect(page.locator("#detail")).to_be_hidden()
                    page.get_by_role("button",name="Create ingestion token",exact=True).click()
                    expect(page.locator("#tokenOutput")).to_contain_text("recoverai doctor --framework pydantic-ai")
                    expect(page.locator("#tokenOutput")).to_contain_text("observer.run_pydantic")
                    page.locator("#newProject summary").click()
                    page.get_by_label("Project name").fill("LangChain project")
                    page.get_by_label("Framework",exact=True).select_option("langchain")
                    page.get_by_role("button",name="Create project",exact=True).click()
                    expect(page.locator("#projectTitle")).to_have_text("LangChain project")
                    expect(page.locator("#frameworkInfo")).to_contain_text("Observation only")
                    page.get_by_role("button",name="Create ingestion token",exact=True).click()
                    expect(page.locator("#tokenOutput")).to_contain_text("recoverai doctor --framework langchain")
                    expect(page.locator("#tokenOutput")).to_contain_text("recoverai demo --framework langchain --fail")
                    expect(page.locator("#tokenOutput")).to_contain_text("observer.run_langchain")
                    page.get_by_label("Project",exact=True).select_option(pid)
                    expect(page.locator("#tokenOutput")).to_be_empty()
                    expect(page.locator("#failedRuns")).to_have_text("3")
                    expect(page.locator("#completedRuns")).to_have_text("1")
                    page.get_by_label("Reported status").select_option("failed")
                    expect(page.locator("#listCount")).to_have_text("3 of 4 shown")
                    page.get_by_label("Search loaded runs").fill("custom")
                    expect(page.locator("#listCount")).to_have_text("1 of 4 shown")
                    page.get_by_role("button",name="custom-run",exact=True).click()
                    expect(page.locator("#recovery")).to_contain_text("Observation-only integration")
                    page.set_viewport_size({"width":390,"height":844})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),"mobile overflow"
                    browser.close()
        finally:
            server.should_exit=True
            thread.join(5)
            sock.close()
            engine.dispose()
    print("Browser smoke passed: login, connection setup, token rotation/revocation, inspect, approve, refresh, lineage, reconciliation, observation-only routing and mobile layout")


if __name__=="__main__":
    smoke()
