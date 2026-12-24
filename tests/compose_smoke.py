"""Run in an isolated CI runner with Docker. Only this test's unique project is deleted."""
import argparse
import json
import os
import secrets
import socket
import subprocess
import uuid
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def check(mode):
    project = "ra13-" + uuid.uuid4().hex[:12]
    compose = ["docker", "compose", "-p", project, "-f", "compose.yaml"]
    if mode == "postgres":
        compose += ["-f", "compose.postgres.yaml"]
    env = os.environ.copy()
    env["RECOVERAI_DB_PASSWORD"] = secrets.token_urlsafe(32) + "@:/?"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env["RECOVERAI_PORT"] = str(port)
    base = f"http://127.0.0.1:{port}"

    def docker(*args, **kwargs):
        return subprocess.run(compose + list(args), env=env, check=True, text=True, **kwargs)

    def api(path, token=None, body=None, expected=200):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = Request(base + path, headers=headers, data=None if body is None else json.dumps(body).encode())
        try:
            with urlopen(req, timeout=10) as response:
                assert response.status == expected, response.status
                payload = response.read()
                return json.loads(payload) if payload and "application/json" in response.headers.get("Content-Type", "") else None
        except HTTPError as error:
            assert error.code == expected, error.code
            return None

    try:
        docker("up", "--build", "-d", "--wait", "--wait-timeout", "120")
        assert api("/health") == {"status": "ok"}
        api("/")
        api("/api/projects", expected=401)
        owner = json.loads(docker("exec", "-T", "api", "recoverai", "owner", capture_output=True).stdout)["token"]
        project_id = api("/api/projects", owner, {"name": "compose smoke", "framework": "python"}, 201)["id"]
        writer = api(f"/api/projects/{project_id}/tokens", owner, {}, 201)["token"]
        event = dict(schema_version=1, event_id="smoke-event", project_id=project_id,
                     execution_id="compose-run", sequence=0, occurred_at="2026-12-24T00:00:00Z",
                     framework="python", framework_version="1", workflow_version="v1", kind="run.started")
        api("/api/executions/events", writer, event, 201)
        result = docker("logs", "--no-color", capture_output=True)
        logs = result.stdout + result.stderr
        assert owner not in logs and writer not in logs, "credential found in service logs"
        docker("down")  # Deliberately preserves the volumes.
        docker("up", "-d", "--wait", "--wait-timeout", "120")
        assert api("/health") == {"status": "ok"}
        assert api("/api/projects", owner)[0]["id"] == project_id
        detail = api(f"/api/executions/compose-run?project_id={project_id}", owner)
        assert detail["events"] == [event]
        api("/api/executions/events", writer, event, 200)
        api("/api/projects", writer, expected=403)
        print(f"Compose {mode}: health, owner, scope, ingestion, persistence and replay passed")
    finally:
        # The generated project name is unique to this process; never target a user stack.
        docker("down", "--volumes", "--remove-orphans")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["sqlite", "postgres"])
    check(parser.parse_args().mode)
