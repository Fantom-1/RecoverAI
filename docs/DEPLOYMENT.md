# Local deployment (RA-13)

RecoverAI supports a single-instance developer deployment. The dashboard, API and schema
migrations use the same built image. No LLM credentials or cloud account are required.

## Fast path: Docker Compose

Prerequisite: Docker with a running Linux container engine and Compose v2 (or newer).
Clone the repository and run from its root:

```sh
docker compose up --build -d --wait
docker compose exec -T api recoverai owner
```

Open http://127.0.0.1:8765 and paste the token displayed by the second command. That command
intentionally creates a new owner each time; run it just once for your workspace and store the
secret in a password manager. The database stores only its digest. Do not paste the token into
shell command arguments, issue reports or logs. On restart, reuse the same owner token.

Create a project in the dashboard and create an ingestion token for its SDK integration.
Owner credentials can manage projects and approve recoveries; ingestion credentials cannot.
See the [integration and recovery demo](../README.md#end-to-end-local-recovery-demo).
The app's native checkpoint stays in the application/worker environment, not the API volume.

The default backend is SQLite, inside the named `recoverai-data` volume. This is a
single-instance developer configuration. `RECOVERAI_PORT` changes the host port if 8765 is
occupied (update the SDK endpoint accordingly). The API is published only to loopback.
The container runs as a non-root user, has a read-only root filesystem and a writable data volume.

## Optional PostgreSQL

Store a strong, random password in an untracked `.env` file at the repository root. Create the file
with restrictive local permissions. Use a long random alphanumeric or URL-safe password to avoid
Compose dotenv interpolation issues. For example, the following command generates a random value
that you can save into the file (do not use the example literal below):

```sh
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

```dotenv
RECOVERAI_DB_PASSWORD=replace_with_your_generated_password
```

```sh
docker compose -f compose.yaml -f compose.postgres.yaml up --build -d --wait
docker compose -f compose.yaml -f compose.postgres.yaml exec -T api recoverai owner
```

The PostgreSQL service is reachable only on the Compose network; it has no published host port.
The API waits for database readiness, then migrates before accepting traffic. The password is passed
as a container environment variable (Docker administrators can inspect it); do not share `docker
compose config` output or use this configuration on an untrusted Docker host. The PostgreSQL
volume is independent of the SQLite volume. Selecting a different backend does **not** migrate
existing data. The password initializes a new PostgreSQL volume; updating `.env` later does not
rotate an existing database password. Apply an explicit PostgreSQL password rotation first.

## Without Docker

In an activated Python 3.12/3.13 virtual environment, from the repository root:

```sh
python -m pip install -c constraints-ci.txt ".[server]"
recoverai start
```

In another terminal in the same directory, with the same environment activated:

```sh
recoverai owner
```

Open http://127.0.0.1:8765. `start` initializes/migrates the database and runs the API;
`serve` remains available for operators who migrate separately. The default DB is
`.recoverai/trace.db`. Use `RECOVERAI_DATABASE_URL` for a custom database, installing
`[postgres]` for PostgreSQL. The explicitly supplied `--database` takes precedence over the
environment; prefer environment variables for secrets. `--host` and `--port` customise binding.
Do not bind an unencrypted service to an untrusted network.

## Operations and failure routing

| Situation | Action |
|---|---|
| Startup succeeds | `/health` reports `{"status":"ok"}`. Connect with your owner token. |
| Migration rejects an unsupported revision | Startup stops. Back up the database and use a compatible release; never reset it to bypass the failure. |
| API unhealthy | `docker compose ps` and `docker compose logs --tail 100 api`; inspect locally, redact credentials before sharing. |
| Port already in use | Change `RECOVERAI_PORT` or use `recoverai start --port 8766`. |
| Database unavailable | Fix the connection/credentials and restart. Do not recreate the database volume to troubleshoot. |
| Worker loses connection or dies after dispatch | Do not retry blindly; inspect the native checkpoint and external action status. |
| Stop or upgrade | `docker compose down`, then `docker compose up --build -d --wait`. Use the same override flags and project name for PostgreSQL. |

`down` preserves named volumes. `down --volumes` deletes RecoverAI's persisted history and is not
part of normal operation. Back up SQLite when the API is stopped; for PostgreSQL use a consistent
`pg_dump` and separately back up the application checkpoint store. Test restore before upgrading.

## Verification and limits

The deployment CI job builds the actual image for both backends, checks health, issues an owner
and ingestion credential, ingests a trace, recreates containers without deleting volumes and checks
that the same credentials and trace work afterwards. It also checks replay deduplication and scope.
The test uses a unique disposable Compose project and deletes only its own volumes at the end.
Run `python tests/compose_smoke.py sqlite` or `python tests/compose_smoke.py postgres` on a
Docker-enabled test machine. Python runtime dependencies use the existing CI constraints; base image
tags and build tools are not hash-pinned. This is a local alpha, not a hardened multi-tenant hosted
installation. TLS, production secret stores, automated backups and multi-instance migration locking
are out of scope for RA-13. Do not deploy it on the public internet yet.
