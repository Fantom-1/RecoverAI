"""Local trace API. Provision owners through the CLI; no public registration yet."""
import json
import math
import re
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, Depends, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ConfigDict, StrictBool
from typing import Literal
from sqlalchemy import case, delete, func, insert, select, union, update

from . import storage as s
from .projection import project_trace
from . import otlp

from .contract import schema, validator
from .security import APIGuard, RateLimit
bearer = HTTPBearer(auto_error=False)
max_body = 65536


class Project(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    framework: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")


class AssistRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["openai","google","anthropic"]
    consent: StrictBool


def create_app(engine, *, rate_limit=None, rate_window=60, ai_assistant=None):
    app = FastAPI(title="RecoverAI trace API", version="0.1.0")
    from .ai_diagnosis import AssistedDiagnosis
    assistant=AssistedDiagnosis() if ai_assistant is None else ai_assistant
    app.add_middleware(APIGuard,limiter=RateLimit(rate_limit,rate_window))

    @app.exception_handler(RequestValidationError)
    async def invalid_request(req,exc):
        # Pydantic's default errors can echo request input, including secrets.
        return JSONResponse({"detail":"invalid request"},status_code=422)

    def credential(auth: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if auth is None or not re.fullmatch(r"[A-Za-z0-9_-]{43}", auth.credentials):
            raise HTTPException(401, "invalid credential")
        return auth.credentials

    def owner(key=Depends(credential)):
        with engine.connect() as db:
            result = db.execute(select(s.owners.c.id).where(s.owners.c.digest == s.digest(key),
                s.owners.c.expires_at>int(time.time()))).scalar_one_or_none()
        if not result:
            raise HTTPException(403, "owner credential required")
        return result

    def project(db, pid, oid):
        if not db.execute(select(s.projects.c.id).where(s.projects.c.id == pid,
                                                       s.projects.c.owner == oid)).first():
            raise HTTPException(404, "project not found")

    @app.get("/health")
    def health():
        with engine.connect() as db:
            if db.execute(select(s.versions.c.version)).scalars().all() != [s.SCHEMA_VERSION]:
                raise HTTPException(503, "schema unavailable")
        return {"status": "ok"}

    @app.post("/api/projects", status_code=201)
    def new_project(body: Project, oid=Depends(owner)):
        row = dict(id=s.identifier(), name=body.name, framework=body.framework)
        with engine.begin() as db:
            db.execute(insert(s.projects).values(**row, owner=oid))
        return row

    @app.get("/api/projects")
    def list_projects(oid=Depends(owner)):
        with engine.connect() as db:
            return [dict(r) for r in db.execute(select(s.projects.c.id, s.projects.c.name,
                       s.projects.c.framework).where(s.projects.c.owner == oid)).mappings()]

    @app.post("/api/owner/rotate")
    def rotate_owner(oid=Depends(owner),key=Depends(credential)):
        result=s.rotate_owner(engine,oid,key)
        if result is None:
            raise HTTPException(409,"owner credential changed or expired")
        return result

    @app.post("/api/projects/{pid}/tokens", status_code=201)
    def new_token(pid: str, expires_in_days: int=Query(s.TOKEN_DAYS,ge=1,le=365),oid=Depends(owner)):
        tid, key = s.identifier(), s.secret()
        expiry=s.expiration(expires_in_days)
        with engine.begin() as db:
            if not s.lock_project(db,pid,oid):
                raise HTTPException(404,"project not found")
            db.execute(insert(s.tokens).values(id=tid, project=pid, digest=s.digest(key),expires_at=expiry))
        return {"id": tid, "token": key,"expires_at":expiry}

    @app.get("/api/projects/{pid}/tokens")
    def list_tokens(pid: str,oid=Depends(owner)):
        with engine.connect() as db:
            project(db,pid,oid)
            return [dict(r)|{"active":r["expires_at"]>int(time.time())} for r in db.execute(
                select(s.tokens.c.id,s.tokens.c.expires_at).where(s.tokens.c.project==pid)).mappings()]

    @app.post("/api/projects/{pid}/tokens/{tid}/rotate")
    def rotate_token(pid: str,tid: str,expires_in_days: int=Query(s.TOKEN_DAYS,ge=1,le=365),oid=Depends(owner)):
        key,expiry=s.secret(),s.expiration(expires_in_days)
        with engine.begin() as db:
            if not s.lock_project(db,pid,oid):
                raise HTTPException(404,"project not found")
            if db.execute(update(s.tokens).where(s.tokens.c.project==pid,s.tokens.c.id==tid)
                .values(digest=s.digest(key),expires_at=expiry)).rowcount!=1:
                raise HTTPException(404,"ingestion token not found")
        return {"id":tid,"token":key,"expires_at":expiry}

    @app.delete("/api/projects/{pid}/tokens/{tid}", status_code=204)
    def revoke(pid: str, tid: str, oid=Depends(owner)):
        with engine.begin() as db:
            if not s.lock_project(db,pid,oid):
                raise HTTPException(404,"project not found")
            db.execute(delete(s.tokens).where(s.tokens.c.project == pid, s.tokens.c.id == tid))
        return Response(status_code=204)

    @app.get("/api/ingestion/status")
    def ingestion_status(project_id: str = Query(pattern=r"^[A-Za-z0-9_.:-]{1,96}$"),key=Depends(credential)):
        """A read-only connection check: neither owner nor recovery-worker credentials qualify."""
        with engine.connect() as db:
            allowed = s.ingestion_authorized(db,project_id,key)
            if not allowed:
                raise HTTPException(403,"project ingestion credential required")
            received = (db.execute(select(s.events.c.event_id).where(s.events.c.project==project_id).limit(1)).first()
                or db.execute(select(s.otel_spans.c.span_id).where(s.otel_spans.c.project==project_id).limit(1)).first())
            return {"status":"ok","schema_version":1,"first_event_received":bool(received)}

    @app.post("/api/executions/events", status_code=201)
    async def accept(req: Request, key=Depends(credential)):
        raw = bytearray()
        async for chunk in req.stream():
            if len(raw) + len(chunk) > max_body:
                raise HTTPException(413, "event too large")
            raw.extend(chunk)
        try:
            data = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            valid = validator.is_valid(data)
            if isinstance(data, dict):
                valid = valid and all(type(data[k]) is int and 0 <= data[k] <= 2147483647
                    for k in data.keys() if schema["properties"].get(k, {}).get("type") == "integer")
                valid = valid and all(type(v) != float or math.isfinite(v) for v in data.values())
            if not valid:
                raise ValueError()
        except (ValueError, UnicodeError, RecursionError, OverflowError):
            raise HTTPException(422, "invalid event")
        # The database operation runs outside the request event loop.
        from starlette.concurrency import run_in_threadpool
        if data["execution_id"].startswith(otlp.PREFIX):
            raise HTTPException(422, "reserved OTLP execution prefix")
        result = await run_in_threadpool(s.ingest, engine, data, key)
        if result == "denied":
            raise HTTPException(403, "project ingestion credential required")
        if result == "conflict":
            raise HTTPException(409, "conflicting immutable event")
        if result == "deleted":
            raise HTTPException(410,"execution deleted")
        return Response(status_code=200 if result == "duplicate" else 201)

    @app.get("/api/executions")
    def executions(project_id: str, cursor: str = "", limit: int = Query(25, ge=1, le=100),
                   summary: bool = False, oid=Depends(owner)):
        with engine.connect() as db:
            project(db, project_id, oid)
            combined = union(select(s.events.c.execution).where(s.events.c.project==project_id),
                             select(s.otel_spans.c.execution).where(s.otel_spans.c.project==project_id)).subquery()
            ids = list(db.execute(select(combined.c.execution).where(combined.c.execution>cursor)
                       .order_by(combined.c.execution).limit(limit+1)).scalars())
            # Summary is opt-in and limited to the returned page. It describes reported
            # lifecycle only; the full graph remains the authority for trace integrity.
            summaries = []
            if summary and ids:
                page = ids[:limit]
                e = s.events.c
                kind = e.payload["kind"].as_string()
                terminal = kind.in_(["run.completed", "run.failed", "run.interrupted"])
                started = kind == "run.started"
                native = db.execute(select(e.execution,
                    func.count().label("event_count"),
                    func.sum(case((started, 1), else_=0)).label("starts"),
                    func.sum(case((terminal, 1), else_=0)).label("terminals"),
                    func.max(case((terminal, kind), else_=None)).label("terminal_kind"),
                    func.min(e.payload["framework"].as_string()).label("framework"),
                    func.max(e.payload["framework"].as_string()).label("last_framework"),
                    func.min(case((started, e.payload["occurred_at"].as_string()), else_=None)).label("started_at")
                ).where(e.project == project_id, e.execution.in_(page)).group_by(e.execution)).mappings()
                observed = {}
                for row in native:
                    status = ("unknown" if row["starts"] != 1 or row["terminals"] > 1 or
                              row["framework"] != row["last_framework"] else
                              "running" if not row["terminals"] else row["terminal_kind"].split(".")[1])
                    observed[row["execution"]] = {"id": row["execution"], "status": status,
                        "framework": row["framework"] if row["framework"] == row["last_framework"] else None,
                        "started_at": row["started_at"], "event_count": row["event_count"]}
                spans = s.otel_spans.c
                for eid, count in db.execute(select(spans.execution, func.count())
                    .where(spans.project == project_id, spans.execution.in_(page)).group_by(spans.execution)):
                    # An OTLP span batch is not a verified run-terminal marker.
                    observed[eid] = {"id": eid, "status": "observed", "framework": "opentelemetry",
                                     "started_at": None, "span_count": count}
                summaries = [observed.get(eid, {"id": eid, "status": "unknown",
                    "framework": None, "started_at": None}) for eid in page]
        result = {"items": ids[:limit], "next_cursor": ids[limit-1] if len(ids) > limit else None}
        if summary:
            result["summaries"] = summaries
        return result

    def trace(pid, eid, oid):
        with engine.connect() as db:
            project(db, pid, oid)
            if eid.startswith(otlp.PREFIX):
                rows=otlp.rows(db,pid,eid)
            else:
                rows = list(db.execute(select(s.events.c.payload).where(s.events.c.project == pid,
                             s.events.c.execution == eid).order_by(s.events.c.sequence)).scalars())
        if not rows:
            raise HTTPException(404, "execution not found")
        return rows

    @app.get("/api/executions/{eid}")
    def detail(eid: str, project_id: str, oid=Depends(owner)):
        rows = trace(project_id, eid, oid)
        with engine.connect() as db:
            pairs = s.recoveries.join(s.recovery_links,s.recoveries.c.id==s.recovery_links.c.recovery_id)
            parent = db.execute(select(s.recoveries.c.execution,s.recoveries.c.id).select_from(pairs)
                .where(s.recoveries.c.project==project_id,s.recovery_links.c.child_execution==eid)).first()
            children = list(db.execute(select(s.recovery_links.c.child_execution,s.recoveries.c.id)
                .select_from(pairs).where(s.recoveries.c.project==project_id,s.recoveries.c.execution==eid)))
        return {"events": rows, "graph": project_trace(rows),
                "lineage":{"parent":None if parent is None else {"execution":parent[0],"recovery":parent[1]},
                           "children":[{"execution":r[0],"recovery":r[1]} for r in children]}}

    @app.get("/api/executions/{eid}/graph")
    def graph(eid: str, project_id: str, oid=Depends(owner)):
        return project_trace(trace(project_id, eid, oid))

    @app.delete("/api/executions/{eid}",status_code=204)
    def delete_execution(eid: str,project_id: str,oid=Depends(owner)):
        with engine.begin() as db:
            if not s.lock_project(db,project_id,oid):
                raise HTTPException(404,"project not found")
            if s.is_deleted(db,project_id,eid):
                return Response(status_code=204)
            parent=db.execute(select(s.recoveries.c.id).where(s.recoveries.c.project==project_id,
                s.recoveries.c.execution==eid)).first()
            child=db.execute(select(s.recovery_links.c.recovery_id).join(s.recoveries,
                s.recovery_links.c.recovery_id==s.recoveries.c.id).where(s.recoveries.c.project==project_id,
                s.recovery_links.c.child_execution==eid)).first()
            if parent or child:
                raise HTTPException(409,"recovery-linked execution must be preserved")
            if eid.startswith(otlp.PREFIX):
                table=s.otel_spans
                if not db.execute(select(table.c.span_id).where(table.c.project==project_id,
                    table.c.execution==eid).limit(1)).first():
                    raise HTTPException(404,"execution not found")
            else:
                table=s.events
                rows=list(db.execute(select(table.c.payload).where(table.c.project==project_id,
                    table.c.execution==eid).order_by(table.c.sequence)).scalars())
                if not rows:
                    raise HTTPException(404,"execution not found")
                if not project_trace(rows)["complete"]:
                    raise HTTPException(409,"incomplete or running trace must be preserved")
            db.execute(insert(s.deleted_executions).values(project=project_id,execution=eid,deleted_at=int(time.time())))
            db.execute(delete(table).where(table.c.project==project_id,table.c.execution==eid))
        return Response(status_code=204)

    @app.post("/api/executions/{eid}/diagnose")
    def diagnosis(eid: str, project_id: str, oid=Depends(owner)):
        from .diagnosis import diagnose
        return diagnose(trace(project_id, eid, oid))

    @app.get("/api/diagnosis/providers")
    def diagnosis_providers(oid=Depends(owner)):
        return {"providers":assistant.availability()}

    @app.post("/api/executions/{eid}/diagnose/assist")
    def assisted_diagnosis(eid: str, project_id: str, body: AssistRequest, oid=Depends(owner)):
        from .diagnosis import diagnose
        if body.consent is not True:
            raise HTTPException(400,"explicit consent required for external diagnosis")
        baseline=diagnose(trace(project_id,eid,oid))
        return {"diagnosis":baseline,"assisted":assistant.assist(baseline,body.provider)}

    from .recovery import install_routes
    install_routes(app,engine,credential,owner,project)
    otlp.install(app,engine,credential)
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles
    web = Path(__file__).with_name("web")
    app.mount("/assets",StaticFiles(directory=web),name="assets")

    @app.get("/",include_in_schema=False)
    def dashboard():
        return FileResponse(web / "index.html",headers={
            "Content-Security-Policy":"default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            "Cache-Control":"no-store","X-Content-Type-Options":"nosniff"})
    return app
