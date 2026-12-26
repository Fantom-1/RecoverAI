"""End-to-end smoke with a separate CrewAI client venv and server venv."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time

import httpx
import uvicorn

from recoverai.api import create_app
from recoverai.storage import create_owner, make_engine, migrate


def main(client_python):
    with tempfile.TemporaryDirectory() as folder:
        engine = make_engine("sqlite:///" + str(Path(folder) / "collector.db"))
        migrate(engine)
        _, owner = create_owner(engine)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(create_app(engine), log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            with httpx.Client(base_url=url, timeout=5, trust_env=False,
                              headers={"Authorization": "Bearer " + owner}) as api:
                p = api.post("/api/projects", json={"name": "CrewAI local fixture", "framework": "crewai"})
                p.raise_for_status()
                pid = p.json()["id"]
                t = api.post(f"/api/projects/{pid}/tokens")
                t.raise_for_status()
                token = t.json()["token"]
                env = os.environ | {"RECOVERAI_URL": url, "RECOVERAI_PROJECT_ID": pid,
                    "RECOVERAI_INGESTION_TOKEN": token, "CREWAI_DISABLE_TELEMETRY": "true",
                    "CREWAI_TRACING_ENABLED": "false", "OTEL_SDK_DISABLED": "true"}
                def cli(command, expected, *extra):
                    args = [client_python, "-m", "recoverai", command, "--framework", "crewai", "--json", *extra]
                    proc = subprocess.run(args, env=env, cwd=folder, capture_output=True, text=True, timeout=75)
                    assert token not in proc.stdout + proc.stderr
                    assert proc.returncode == expected, (proc.returncode, proc.stdout, proc.stderr)
                    return json.loads(proc.stdout)
                assert not cli("doctor", 0)["first_event_received"]
                cases = []
                for fail, expected in ((False, 0), (True, 3)):
                    params = {"project_id": pid}
                    before = set(api.get("/api/executions", params=params).json()["items"])
                    report = cli("demo", expected, *(["--fail"] if fail else []))
                    assert report["delivery"]["delivered"] > 0 and not report["delivery"]["dropped"]
                    after = set(api.get("/api/executions", params=params).json()["items"])
                    assert len(after - before) == 1
                    eid = next(iter(after - before))
                    base = "/api/executions/" + eid
                    graph = api.get(base + "/graph", params=params).json()
                    assert graph["status"] == ("failed" if fail else "completed")
                    assert graph["complete"], graph["issues"]
                    assert not graph["recoverable"] and not graph["checkpoints"]
                    diagnosis = api.post(base + "/diagnose", params=params).json()
                    assert not diagnosis["native_review_candidate"] and not diagnosis["recovery_allowed"]
                    assert all(not r["execution_authorized"] for r in diagnosis["recommendations"])
                    if fail:
                        assert diagnosis["failure_type"] == "TIMEOUT"
                        denied = api.post(base + "/recovery-proposals", params=params,
                                          json={"thread": "fixture", "build": "quickstart-v2"})
                        assert denied.status_code == 409
                    cases.append({"case": "timeout" if fail else "success", "status": graph["status"],
                                  "complete": graph["complete"], "recovery_allowed": diagnosis["recovery_allowed"]})
                assert cli("doctor", 0)["first_event_received"]
                print(json.dumps({"cases": cases, "passed": True}))
        finally:
            server.should_exit = True
            thread.join(5)
            sock.close()
            engine.dispose()


if __name__ == "__main__":
    main(sys.argv[1])
