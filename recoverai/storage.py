"""Versioned relational store for trace ingestion. Schema revision 1."""
import hashlib
import secrets
import uuid

from sqlalchemy import (JSON, Column, ForeignKey, Integer, MetaData, String,
                        Table, UniqueConstraint, create_engine, event, select, insert)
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
        if revision == [1]:
            return
        if revision:
            raise RuntimeError("Unsupported database revision")
        metadata.create_all(db)
        db.execute(insert(versions).values(version=1))


def create_owner(engine):
    owner, key = identifier(), secret()
    with engine.begin() as db:
        db.execute(insert(owners).values(id=owner, digest=digest(key)))
    return owner, key


def ingest(engine, payload, key):
    project = payload["project_id"]
    with engine.begin() as db:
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
