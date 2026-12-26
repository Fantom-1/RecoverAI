"""Verify the source archive and built wheel; record hashes for candidate review."""
import argparse
import hashlib
import json
import tarfile
import zipfile
from email.parser import BytesParser
from pathlib import Path, PurePosixPath


def verify(dist: Path):
    wheels = list(dist.glob("recoverai-*.whl"))
    sources = list(dist.glob("recoverai-*.tar.gz"))
    if len(wheels) != 1 or len(sources) != 1:
        raise ValueError("Expected exactly one RecoverAI wheel and source archive")
    wheel, source = wheels[0], sources[0]
    with zipfile.ZipFile(wheel) as z:
        names = set(z.namelist())
        required = {"recoverai/__init__.py", "recoverai/contracts/event.schema.json",
                    "recoverai/web/index.html", "recoverai/web/app.js",
                    "recoverai/web/style.css"}
        metadata_path, = [n for n in names if n.endswith(".dist-info/METADATA")]
        info = metadata_path.rsplit("/", 1)[0]
        required.update({f"{info}/entry_points.txt", f"{info}/licenses/LICENSE"})
        if not required <= names:
            raise ValueError(f"Missing wheel files: {required - names}")
        if any(not n.startswith(("recoverai/", info + "/")) for n in names):
            raise ValueError("Unexpected wheel content")
        metadata = BytesParser().parsebytes(z.read(metadata_path))
        if metadata["Name"] != "recoverai" or metadata["License-Expression"] != "Apache-2.0":
            raise ValueError("Package identity or licence mismatch")
        if b"recoverai = recoverai.__main__:main" not in z.read(f"{info}/entry_points.txt"):
            raise ValueError("CLI entry point missing")
        version = metadata["Version"]
        wheel_sources = {n: z.read(n) for n in names if n.startswith("recoverai/") and not n.endswith("/")}
    with tarfile.open(source, "r:gz") as archive:
        files = {}
        for member in archive.getmembers():
            parts = PurePosixPath(member.name).parts
            if not parts or parts[0] != f"recoverai-{version}" or ".." in parts or member.issym() or member.islnk():
                raise ValueError(f"Unexpected source member: {member.name}")
            if member.isfile():
                relative = "/".join(parts[1:])
                if any(p in {".env", ".git", ".recoverai", "__pycache__"} for p in parts) or relative.endswith((".db", ".sqlite", ".pyc")):
                    raise ValueError(f"Unexpected sensitive or generated source file: {relative}")
                files[relative] = member
        required = {"pyproject.toml", "LICENSE", "SECURITY.md", "README.md", "constraints-ci.txt",
                    "examples/restart.py", "benchmarks/evaluate.py", "tests/test_restart.py",
                    "docs/DEPLOYMENT.md", "docs/RELEASE.md", "Dockerfile", "compose.yaml"}
        if not required <= files.keys():
            raise ValueError(f"Missing source files: {required - files.keys()}")
        for name, data in wheel_sources.items():
            if name not in files or archive.extractfile(files[name]).read() != data:
                raise ValueError(f"Wheel/source mismatch: {name}")
    return {"version": version, "artifacts": [
        {"filename": path.name, "bytes": path.stat().st_size,
         "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        for path in (wheel, source)]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.dist), indent=2))
