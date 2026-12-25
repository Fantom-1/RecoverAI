"""Persistent, scoped recovery protocol. The native worker owns execution."""
import time
from typing import Annotated, Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from . import storage as s
from .policy import Evidence
from .projection import project_trace
from .native_gate import native_timeout_evidence
from .runtime import RUNTIME_PATTERN


class NativeEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    thread: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")
    checkpoint: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")
    build: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")
    pending: list[Annotated[str,Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")]] = Field(min_length=1, max_length=64)
    effects: list[Literal["read", "write", "unknown"]] = Field(max_length=64)
    failure: Literal["TIMEOUT", "UNKNOWN", "INTERRUPT"]
    complete: bool
    runtime: str = Field(pattern=RUNTIME_PATTERN)

    def native(self):
        return Evidence(self.thread, self.checkpoint, self.build, tuple(self.pending),
                        tuple(self.effects), self.failure, self.complete, self.runtime)


class Result(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    claim: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    terminal: bool
    verified: bool


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    thread: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")
    build: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")


class MarkUnresolved(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reason: Literal["worker_unreachable", "report_lost", "operator_stopped"]
    acknowledge_no_retry: bool


class CheckpointObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    thread: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")
    build: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")
    checkpoint: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")
    terminal: bool


class ManualResolution(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    outcome: Literal["confirmed_completed", "confirmed_not_applied", "unknown"]
    worker_stopped: bool
    effect_status: Literal["not_applicable", "not_applied", "applied", "unknown"]
    observation: CheckpointObservation | None = None
    evidence_ref: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,96}$")


def compare_checkpoint(row, observation):
    if observation is None:
        return "unavailable"
    if (observation.thread, observation.build) != (row["thread"], row["build"]):
        return "incompatible"
    if observation.checkpoint == row["evidence"]["checkpoint"]:
        return "unchanged"
    return "different"  # Opaque IDs do not prove monotonic advancement.


def audit(db, rid, state):
    db.execute(insert(s.recovery_audit).values(id=s.identifier(), recovery_id=rid,
                                              state=state, at_ms=int(time.time()*1000)))


def trace_matches(db, row, evidence):
    rows = list(db.execute(select(s.events.c.payload).where(
        s.events.c.project == row["project"], s.events.c.execution == row["execution"]
    ).order_by(s.events.c.sequence)).scalars())
    if not rows:
        return False
    graph = project_trace(rows)
    failed = [node["node_id"] for node in graph["nodes"] if node["status"] == "failed"]
    return (graph["complete"] and graph["status"] == "failed"
            and rows[0]["framework"] == "langgraph"
            and rows[0]["workflow_version"] == evidence.build
            and rows[0]["framework_version"] == evidence.runtime
            and native_timeout_evidence(rows)
            and failed == evidence.pending
            and bool(graph["checkpoints"])
            and graph["checkpoints"][-1]["thread_ref"] == evidence.thread
            and graph["checkpoints"][-1]["checkpoint_ref"] == evidence.checkpoint)


def install_routes(app, engine, credential, owner, project):
    plans = s.recoveries

    def owned(db, rid, oid):
        row = db.execute(select(plans).where(plans.c.id == rid)).mappings().first()
        if not row:
            raise HTTPException(404, "recovery not found")
        project(db, row["project"], oid)
        return row

    def worker(db, rid, key):
        row = db.execute(select(plans).where(plans.c.id == rid,
                  plans.c.worker_digest == s.digest(key))).mappings().first()
        if not row:
            raise HTTPException(403, "recovery worker credential required")
        return row

    def view(row):
        return {key: row[key] for key in ("id","project","execution","thread","build",
                                           "state","evidence","expires_at")}

    def transition(db, rid, before, after, **fields):
        result = db.execute(update(plans).where(plans.c.id == rid,
                   plans.c.state == before).values(state=after, **fields))
        if result.rowcount != 1:
            raise HTTPException(409, "recovery state changed")
        audit(db, rid, after)

    def record_reconciliation(db, rid, action, oid, record):
        db.execute(insert(s.recovery_reconciliation).values(recovery_id=rid, action=action,
            owner_id=oid, at_ms=int(time.time()*1000), record=record))

    @app.post("/api/executions/{eid}/recovery-proposals",status_code=201)
    def register(eid: str, project_id: str, body: Registration, oid=Depends(owner)):
        if eid.startswith("otel:"):
            raise HTTPException(409,"OTLP traces are observation-only")
        rid, key = s.identifier(), s.secret()
        with engine.begin() as db:
            if not s.lock_project(db,project_id,oid):
                raise HTTPException(404,"project not found")
            if s.is_deleted(db,project_id,eid):
                raise HTTPException(410,"execution deleted")
            first = db.execute(select(s.events.c.payload).where(
                s.events.c.project==project_id,s.events.c.execution==eid
            ).order_by(s.events.c.sequence).limit(1)).scalar_one_or_none()
            if first is None:
                raise HTTPException(404, "execution not found")
            if first.get("framework") != "langgraph":
                raise HTTPException(409, "This framework is observation-only")
            try:
                with db.begin_nested():
                    db.execute(insert(plans).values(id=rid,project=project_id,execution=eid,
                        thread=body.thread,build=body.build,state="registered",worker_digest=s.digest(key)))
            except IntegrityError:
                raise HTTPException(409,"thread or execution already registered")
            audit(db,rid,"registered")
        return {"id": rid,"worker_token":key}

    @app.get("/api/executions/{eid}/recoveries")
    def list_plans(eid: str, project_id: str, oid=Depends(owner)):
        with engine.connect() as db:
            project(db,project_id,oid)
            return [view(r) for r in db.execute(select(plans).where(plans.c.project==project_id,
                        plans.c.execution==eid)).mappings()]

    @app.get("/api/recoveries/{rid}")
    def get_plan(rid: str, oid=Depends(owner)):
        with engine.connect() as db:
            row=owned(db,rid,oid)
            entries=list(db.execute(select(s.recovery_audit.c.state,s.recovery_audit.c.at_ms)
                       .where(s.recovery_audit.c.recovery_id==rid)
                       .order_by(s.recovery_audit.c.sequence)).mappings())
            child = db.execute(select(s.recovery_links.c.child_execution).where(
                s.recovery_links.c.recovery_id == rid)).scalar_one_or_none()
            child_rows = list(db.execute(select(s.events.c.payload).where(
                s.events.c.project == row["project"],s.events.c.execution == child
            ).order_by(s.events.c.sequence)).scalars()) if child else []
            trace = project_trace(child_rows) if child_rows else None
            reconciliation = list(db.execute(select(s.recovery_reconciliation.c.action,
                s.recovery_reconciliation.c.owner_id,s.recovery_reconciliation.c.at_ms,
                s.recovery_reconciliation.c.record).where(s.recovery_reconciliation.c.recovery_id==rid)
                .order_by(s.recovery_reconciliation.c.at_ms,s.recovery_reconciliation.c.action.desc())).mappings())
            dispatched_at = next((e["at_ms"] for e in entries if e["state"]=="dispatched"),None)
            age = max(0,int(time.time()*1000)-dispatched_at) if dispatched_at is not None and row["state"]=="dispatched" else None
            return view(row) | {"audit":[dict(e) for e in entries],
                "reconciliation":[dict(e) for e in reconciliation],"dispatch_age_ms":age,
                "review_recommended":age is not None and age>=300_000,
                "child_execution":child,"child_trace":None if trace is None else
                    {"status":trace["status"],"complete":trace["complete"]}}

    @app.post("/api/recoveries/{rid}/evidence")
    def propose(rid: str, body: NativeEvidence, key=Depends(credential)):
        with engine.begin() as db:
            row=worker(db,rid,key)
            if (row["thread"],row["build"]) != (body.thread,body.build):
                raise HTTPException(409,"registration mismatch")
            state=body.native().route()
            if state=="review" and not trace_matches(db,row,body):
                state="blocked"
            transition(db,rid,"registered",state,evidence=body.model_dump(),
                       expires_at=int(time.time())+900)
            return {"state":state}

    @app.post("/api/recoveries/{rid}/approve")
    def approve(rid: str, oid=Depends(owner)):
        with engine.begin() as db:
            row=owned(db,rid,oid)
            if row["state"]!="review":
                raise HTTPException(409,"proposal not eligible")
            if row["expires_at"]<=int(time.time()):
                transition(db,rid,"review","expired")
                return {"state":"expired"}
            # Old approvals have no runtime provenance and cannot be promoted.
            if not (row["evidence"] or {}).get("runtime"):
                transition(db,rid,"review","blocked")
                return {"state":"blocked"}
            transition(db,rid,"review","approved")
            return {"state":"approved"}

    @app.post("/api/recoveries/{rid}/reject")
    def reject(rid: str, oid=Depends(owner)):
        with engine.begin() as db:
            row=owned(db,rid,oid)
            if row["state"] not in ("review","approved"):
                raise HTTPException(409,"proposal cannot be rejected")
            transition(db,rid,row["state"],"rejected")
            return {"state":"rejected"}

    @app.post("/api/recoveries/{rid}/claim")
    def claim(rid: str, body: NativeEvidence, key=Depends(credential)):
        with engine.begin() as db:
            row=worker(db,rid,key)
            if row["state"]!="approved":
                raise HTTPException(409,"no approved proposal")
            if row["expires_at"]<=int(time.time()):
                state="expired"
            elif (row["evidence"]!=body.model_dump() or body.native().route()!="review"
                    or not trace_matches(db,row,body)):
                state="stale"
            else:
                state="dispatched"
            nonce=s.secret()
            transition(db,rid,"approved",state,claim_digest=s.digest(nonce) if state=="dispatched" else None)
            if state == "dispatched":
                child = s.identifier()
                db.execute(insert(s.recovery_links).values(recovery_id=rid,child_execution=child))
                return {"state":state,"claim":nonce,"child_execution":child,"project_id":row["project"]}
            return {"state":state}

    @app.post("/api/recoveries/{rid}/report")
    def report(rid: str, body: Result, key=Depends(credential)):
        with engine.begin() as db:
            row=worker(db,rid,key)
            if row["claim_digest"]!=s.digest(body.claim):
                raise HTTPException(403,"invalid claim")
            status="verified" if body.terminal and body.verified else "unresolved"
            transition(db,rid,"dispatched",status)
            return {"state":status}

    @app.post("/api/recoveries/{rid}/mark-unresolved")
    def mark_unresolved(rid: str, body: MarkUnresolved, oid=Depends(owner)):
        """An operator records uncertainty; this is not cancellation or a new claim."""
        if not body.acknowledge_no_retry:
            raise HTTPException(422,"acknowledge that the dispatch cannot be retried")
        with engine.begin() as db:
            row=owned(db,rid,oid)
            if row["state"]!="dispatched":
                raise HTTPException(409,"only dispatched recoveries can be marked unresolved")
            transition(db,rid,"dispatched","unresolved")
            record_reconciliation(db,rid,"mark_unresolved",oid,body.model_dump())
            return {"state":"unresolved"}

    @app.post("/api/recoveries/{rid}/reconcile")
    def reconcile(rid: str, body: ManualResolution, oid=Depends(owner)):
        """Record a human attestation, never turn it into automated verification or dispatch."""
        if not body.worker_stopped:
            raise HTTPException(422,"confirm the original worker is stopped before closure")
        with engine.begin() as db:
            row=owned(db,rid,oid)
            if row["state"]!="unresolved":
                raise HTTPException(409,"only unresolved recoveries may be reconciled")
            comparison=compare_checkpoint(row,body.observation)
            if body.outcome=="confirmed_completed" and not (
                comparison=="different" and body.observation.terminal and
                body.effect_status in ("applied","not_applicable")):
                raise HTTPException(422,"completion requires a different compatible terminal checkpoint and known effects")
            if body.outcome=="confirmed_not_applied" and not (
                comparison=="unchanged" and not body.observation.terminal and
                body.effect_status in ("not_applied","not_applicable")):
                raise HTTPException(422,"non-completion requires the original compatible nonterminal checkpoint and known effects")
            transition(db,rid,"unresolved","reconciled")
            record=body.model_dump() | {"checkpoint_comparison":comparison,"source":"operator_attestation"}
            record_reconciliation(db,rid,"reconcile",oid,record)
            return {"state":"reconciled","outcome":body.outcome,"checkpoint_comparison":comparison}
