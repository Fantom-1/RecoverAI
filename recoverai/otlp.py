"""Observation-only OTLP/HTTP JSON trace bridge."""

from datetime import datetime, timezone, timedelta
import json
import re

from fastapi import Depends, HTTPException, Request
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from . import storage as s

PREFIX = "otel:"
MAX_BYTES = 1024 * 1024
MAX_SPANS = 256


def hex_id(value, length):
    if (not isinstance(value,str) or not re.fullmatch(r"[0-9a-fA-F]{"+str(length)+r"}",value)
            or not int(value,16)):
        raise ValueError("Invalid span identifier")
    return value.lower()


def nanos(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,21}",value):
        raise ValueError("Invalid timestamp")
    result=int(value)
    if result>253402300799999999999:
        raise ValueError("Timestamp out of range")
    return result


def timestamp(value):
    seconds,fraction=divmod(value,10**9)
    return (datetime(1970,1,1,tzinfo=timezone.utc)+timedelta(seconds=seconds,microseconds=fraction//1000)).isoformat().replace("+00:00","Z")


def parse(payload):
    spans=[]
    if not isinstance(payload,dict) or not isinstance(payload.get("resourceSpans"),list):
        raise ValueError("Expected resourceSpans")
    for resource in payload["resourceSpans"]:
        for scope in resource.get("scopeSpans",[]):
            for span in scope.get("spans",[]):
                if len(spans)>=MAX_SPANS:
                    raise OverflowError("Too many spans")
                trace=hex_id(span["traceId"],32)
                identifier=hex_id(span["spanId"],16)
                parent=span.get("parentSpanId","")
                if parent:
                    parent=hex_id(parent,16)
                    if parent==identifier:
                        raise ValueError("Self-parent span")
                start,end=nanos(span["startTimeUnixNano"]),nanos(span["endTimeUnixNano"])
                if end<start:
                    raise ValueError("End before start")
                code=span.get("status",{}).get("code",0)
                if type(code) is not int or code not in (0,1,2):
                    raise ValueError("Invalid status")
                # Span names, events, attributes, links, status text and resource metadata
                # can contain secrets. Keep only opaque identifiers and timestamps.
                spans.append(dict(trace=trace,span=identifier,parent=parent,
                                  start=str(start),end=str(end),code=code))
    return spans


def persist(engine, project, key, spans):
    table=s.otel_spans
    with engine.begin() as db:
        if not s.lock_project(db,project) or not s.ingestion_authorized(db,project,key):
            return "denied"
        if any(s.is_deleted(db,project,PREFIX+trace) for trace in {span["trace"] for span in spans}):
            return "deleted"
        try:
            with db.begin_nested():
                for span in sorted(spans,key=lambda x:(x["trace"],x["span"])):
                    try:
                        with db.begin_nested():
                            db.execute(insert(table).values(project=project,
                                execution=PREFIX+span["trace"],span_id=span["span"],payload=span))
                    except IntegrityError:
                        existing=db.execute(select(table.c.payload).where(
                            table.c.project==project,table.c.execution==PREFIX+span["trace"],
                            table.c.span_id==span["span"])).scalar_one_or_none()
                        if existing!=span:
                            raise ValueError("Conflicting span")
        except ValueError:
            return "conflict"
    return "ok"


def rows(db,pid,eid):
    spans=list(db.execute(select(s.otel_spans.c.payload).where(
        s.otel_spans.c.project==pid,s.otel_spans.c.execution==eid)).scalars())
    if not spans:
        return []
    spans.sort(key=lambda x:(int(x["start"]),x["span"]))
    base=dict(schema_version=1,project_id=pid,execution_id=eid,
              framework="opentelemetry",framework_version="1",workflow_version="observation")
    events=[]
    def emit(kind,time,**fields):
        seq=len(events)
        events.append(dict(base,event_id="otel-"+fields.get("attempt_id","run")+"-"+kind,sequence=seq,
                           occurred_at=timestamp(time),kind=kind,**fields))
    emit("run.started",int(spans[0]["start"]))
    error=dict(error_code="OTEL_ERROR",error_class="SpanError")
    for span in spans:
        fields=dict(node_id=span["span"],node_name="span-"+span["span"],attempt_id=span["span"])
        if span["parent"]:
            fields["depends_on"]=[span["parent"]]
        emit("node.started",int(span["start"]),**fields)
        if span["code"]==2:
            emit("node.failed",int(span["end"]),**fields,**error)
        else:
            emit("node.completed",int(span["end"]),**fields)
    last=max(int(span["end"]) for span in spans)
    if any(span["code"]==2 for span in spans):
        emit("run.failed",last,**error)
    elif any(not span["parent"] for span in spans):
        emit("run.completed",last)
    return events


def install(app,engine,credential):
    @app.post("/v1/traces")
    async def export(req: Request,key=Depends(credential)):
        if (req.headers.get("content-type","").split(";")[0].lower()!="application/json" or
            req.headers.get("content-encoding","identity").lower()!="identity"):
            raise HTTPException(415,"Use uncompressed OTLP/HTTP JSON")
        project=req.headers.get("x-recoverai-project","")
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}",project):
            raise HTTPException(400,"X-RecoverAI-Project is required")
        raw=bytearray()
        async for chunk in req.stream():
            if len(raw)+len(chunk)>MAX_BYTES:
                raise HTTPException(413,"OTLP batch too large")
            raw.extend(chunk)
        try:
            spans=parse(json.loads(raw))
        except OverflowError:
            raise HTTPException(413,"OTLP batch too large")
        except (ValueError,KeyError,TypeError,AttributeError,RecursionError):
            raise HTTPException(400,"Invalid OTLP trace batch")
        status=await run_in_threadpool(persist,engine,project,key,spans)
        if status=="denied":
            raise HTTPException(403,"Project ingestion credential required")
        if status=="conflict":
            raise HTTPException(409,"Conflicting immutable span")
        if status=="deleted":
            raise HTTPException(410,"Execution deleted")
        return {}
