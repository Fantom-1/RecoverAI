"""Versioned relational store for trace ingestion. Schema revision 5."""
import hashlib
import secrets
import uuid

from sqlalchemy import (JSON, BigInteger, Column, ForeignKey, Integer, MetaData, String,
                        Table, UniqueConstraint, create_engine, event, select, insert, update)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError

metadata = MetaData()
versions = Table("schema_version", metadata, Column("version", Integer, primary_key=True))
owners = Table("owners", metadata, Column("id", String(96), primary_key=True),
               Column("digest", String(64), unique=True, nullable=False))
projects = Table("projects", metadata, Column("id", String(96), primary_key=True),
                 Column("owner", String(96), ForeignKey("owners.id"), nullable=False),
                 Column("name", String(120), nullable=False),
                 Column("framework", String(96), nullable=False))
tokens = Table("tokens", metadata, Column("id", String(96), primary_key=True),
               Column("project", String(96), ForeignKey("projects.id"), nullable=False),
               Column("digest", String(64), unique=True, nullable=False))
events = Table("events", metadata,
               Column("project", String(96), ForeignKey("projects.id"), primary_key=True),
               Column("event_id", String(96), primary_key=True),
               Column("execution", String(96), nullable=False),
               Column("sequence", Integer, nullable=False),
               Column("payload", JSON().with_variant(JSONB, "postgresql"), nullable=False),
               UniqueConstraint("project", "execution", "sequence"))

recoveries = Table("recoveries",metadata,
    Column("id",String(96),primary_key=True),
    Column("project",String(96),ForeignKey("projects.id"),nullable=False),
    Column("execution",String(96),nullable=False),
    Column("thread",String(96),nullable=False),
    Column("build",String(96),nullable=False),
    Column("state",String(32),nullable=False),
    Column("worker_digest",String(64),unique=True,nullable=False),
    Column("evidence",JSON().with_variant(JSONB,"postgresql")),
    Column("expires_at",BigInteger),
    Column("claim_digest",String(64)),
    UniqueConstraint("project","thread"),UniqueConstraint("project","execution"))
recovery_audit = Table("recovery_audit",metadata,
    Column("sequence",Integer,primary_key=True,autoincrement=True),
    Column("id",String(96),unique=True,nullable=False),
    Column("recovery_id",String(96),ForeignKey("recoveries.id"),nullable=False),
    Column("state",String(32),nullable=False),Column("at_ms",BigInteger,nullable=False))
recovery_links = Table("recovery_links",metadata,
    Column("recovery_id",String(96),ForeignKey("recoveries.id"),primary_key=True),
    Column("child_execution",String(96),unique=True,nullable=False))
recovery_reconciliation = Table("recovery_reconciliation", metadata,
    Column("recovery_id",String(96),ForeignKey("recoveries.id"),primary_key=True),
    Column("action",String(32),primary_key=True),
    Column("owner_id",String(96),ForeignKey("owners.id"),nullable=False),
    Column("at_ms",BigInteger,nullable=False),
    Column("record",JSON().with_variant(JSONB,"postgresql"),nullable=False))
otel_spans = Table("otel_spans",metadata,
    Column("project",String(96),ForeignKey("projects.id"),primary_key=True),
    Column("execution",String(96),primary_key=True),
    Column("span_id",String(16),primary_key=True),
    Column("payload",JSON().with_variant(JSONB,"postgresql"),nullable=False))
SCHEMA_VERSION=5


def identifier():
    return uuid.uuid4().hex


def secret():
    return secrets.token_urlsafe(32)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def make_engine(url):
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def foreign_keys(dbapi, _):
            dbapi.execute("PRAGMA foreign_keys=ON")
    return engine


def migrate(engine):
    # Run once before serving traffic. Future revisions must supply explicit upgrades.
    with engine.begin() as db:
        versions.create(db, checkfirst=True)
        revision = db.execute(select(versions.c.version)).scalars().all()
        if revision == [SCHEMA_VERSION]:
            return
        if revision in ([1],[2],[3],[4]):
            recoveries.create(db,checkfirst=True)
            recovery_audit.create(db,checkfirst=True)
            recovery_links.create(db,checkfirst=True)
            otel_spans.create(db,checkfirst=True)
            recovery_reconciliation.create(db,checkfirst=True)
            db.execute(update(versions).values(version=SCHEMA_VERSION))
            return
        if revision:
            raise RuntimeError("Unsupported database revision")
        metadata.create_all(db)
        db.execute(insert(versions).values(version=SCHEMA_VERSION))


def create_owner(engine):
    owner, key = identifier(), secret()
    with engine.begin() as db:
        db.execute(insert(owners).values(id=owner, digest=digest(key)))
    return owner, key


def ingest(engine, payload, key):
    project = payload["project_id"]
    with engine.begin() as db:
        reserved = db.execute(select(recoveries).join(recovery_links,
            recovery_links.c.recovery_id == recoveries.c.id).where(
            recoveries.c.project == project,
            recovery_links.c.child_execution == payload["execution_id"])).mappings().first()
        if reserved:
            authorized = (reserved["worker_digest"] == digest(key) and
                reserved["state"] in ("dispatched","verified","unresolved") and
                reserved["build"] == payload["workflow_version"] and payload["framework"] == "langgraph")
        else:
            authorized = db.execute(select(tokens.c.id).where(
                tokens.c.digest == digest(key), tokens.c.project == project)).first()
        if not authorized:
            return "denied"
        try:
            with db.begin_nested():
                db.execute(insert(events).values(project=project, event_id=payload["event_id"],
                    execution=payload["execution_id"], sequence=payload["sequence"], payload=payload))
            return "inserted"
        except IntegrityError:
            existing = db.execute(select(events.c.payload).where(
                events.c.project == project, events.c.event_id == payload["event_id"])).scalar_one_or_none()
            return "duplicate" if existing == payload else "conflict"
