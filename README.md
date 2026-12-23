# RecoverAI

Open-source engineering starter, Apache-2.0. This repository defines the contract for a local agent recovery tool. The agent runtime, dashboard and proposed CLI are still to be built. Do not install a similarly named package expecting this project.

Read [the SRS](docs/SRS.md), then [start the first sprint](docs/SPRINT.md). Decisions ADR-001 through ADR-004 are in sections 04 and 13. The event schema is in contracts/. The example is synthetic and contains no live credentials.

## Run the contract checks

Use Python 3.12 or 3.13. From this directory on Windows PowerShell run

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Linux or macOS

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```

The suite checks wire shape only. The collector must separately enforce size, credential scope, redaction, ordering and idempotency. Never place secrets in identifiers. The planned end-user commands in the SRS are design targets.

## Distribution

Original materials are available under [Apache-2.0](LICENSE). Upstream software keeps its own licence. No third-party runtimes are bundled. See [contribution rules](CONTRIBUTING.md) before proposing changes.