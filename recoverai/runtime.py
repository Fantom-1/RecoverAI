"""Fail-closed runtime identity for the supported native SQLite checkpoint path."""
import hashlib
import json
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

RUNTIME_PATTERN = r"^lg-runtime-v1:[a-f0-9]{64}$"


def native_runtime():
    """Fingerprint the installed runtime and serializer distribution versions."""
    packages = {}
    for name in ("langgraph", "langgraph-checkpoint", "langgraph-checkpoint-sqlite",
                 "langchain-core", "ormsgpack", "orjson", "meteorjson"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            if name in ("langgraph", "langgraph-checkpoint", "langchain-core"):
                raise
            packages[name] = None
    payload = json.dumps({"python": list(sys.version_info[:2]), "packages": packages},
                         sort_keys=True, separators=(",", ":"))
    return "lg-runtime-v1:" + hashlib.sha256(payload.encode()).hexdigest()


def check_sqlite_runtime(folder, *, create=False):
    """Record provenance before creating a new example store; refuse legacy stores."""
    folder = Path(folder)
    identity = native_runtime()
    manifest = folder / "checkpoint-runtime.txt"
    if not create and not (folder / "graph.db").is_file():
        raise RuntimeError("Native checkpoint store is missing; recovery blocked.")
    if create and not (folder / "graph.db").exists():
        try:
            with manifest.open("x", encoding="ascii") as stream:
                stream.write(identity + "\n")
        except FileExistsError:
            pass
    try:
        current = manifest.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        raise RuntimeError("Checkpoint runtime provenance is missing; use a fresh directory.") from None
    if current != identity:
        raise RuntimeError("Checkpoint runtime changed; recovery blocked pending compatibility review.")
    return identity
