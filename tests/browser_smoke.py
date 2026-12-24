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
from recoverai.storage import create_owner,make_engine,migrate


def smoke():
    with tempfile.TemporaryDirectory() as folder:
        engine=make_engine("sqlite:///"+str(Path(folder)/"ui.db"))
        migrate(engine)
        _,owner=create_owner(engine)
        app=create_app(engine)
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
                          framework_version="1",workflow_version="v1")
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
                              effects=["read"],failure="TIMEOUT",complete=True)
                assert post(route+"/evidence",plan["worker_token"],evidence)["state"]=="review"
                chrome=shutil.which("google-chrome") or shutil.which("chromium")
                assert chrome,"Chromium executable unavailable"
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(executable_path=chrome,args=["--no-sandbox"])
                    page=browser.new_page(viewport={"width":1200,"height":900})
                    page.goto(url)
                    page.get_by_label("Owner token").fill(owner)
                    page.get_by_role("button",name="Connect",exact=True).click()
                    page.get_by_role("button",name="failed-run",exact=True).click()
                    expect(page.locator("#runStatus")).to_have_text("failed")
                    expect(page.locator("#diagnosis")).to_contain_text("TIMEOUT")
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
                    page.set_viewport_size({"width":390,"height":844})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),"mobile overflow"
                    browser.close()
        finally:
            server.should_exit=True
            thread.join(5)
            sock.close()
            engine.dispose()
    print("Browser smoke passed: login, inspect, approve, refresh, lineage and mobile layout")


if __name__=="__main__":
    smoke()
