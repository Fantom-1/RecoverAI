"""Dependency-free client settings; no implicit dotenv or credential writes."""
import ipaddress
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit


def endpoint(value):
    try:
        if (not isinstance(value,str) or any(c.isspace() or ord(c)<33 or ord(c)==127 for c in value)
            or any(c in value for c in "\\?#")):
            raise ValueError()
        parts=urlsplit(value)
        host=parts.hostname
        if (parts.scheme not in ("http","https") or not host or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment or parts.path not in ("","/")
            or (parts.port is not None and not 1<=parts.port<=65535)):
            raise ValueError()
        if parts.scheme=="http":
            try:
                local=ipaddress.ip_address(host).is_loopback
            except ValueError:
                local=host=="localhost"
            if not local:
                raise ValueError()
    except (ValueError,UnicodeError):
        raise ValueError("RECOVERAI_URL must be an HTTPS origin or a loopback HTTP origin, without credentials, path or query") from None
    return value.rstrip("/")


def identifier(value, name):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}",value):
        raise ValueError(f"{name} must be a non-secret opaque identifier (1-96 ASCII characters)")
    return value


@dataclass(frozen=True)
class Settings:
    url: str
    project: str
    token: str=field(repr=False)
    build: str | None=None

    def __post_init__(self):
        object.__setattr__(self,"url",endpoint(self.url))
        identifier(self.project,"RECOVERAI_PROJECT_ID")
        if not isinstance(self.token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",self.token):
            raise ValueError("RECOVERAI_INGESTION_TOKEN must be a project ingestion token")
        if self.build is not None:
            identifier(self.build,"RECOVERAI_BUILD")

    @classmethod
    def from_env(cls, *, url=None, project=None, token=None, build=None):
        return cls(url if url is not None else os.environ.get("RECOVERAI_URL","http://127.0.0.1:8765"),
                   project if project is not None else os.environ.get("RECOVERAI_PROJECT_ID"),
                   token if token is not None else os.environ.get("RECOVERAI_INGESTION_TOKEN"),
                   build if build is not None else os.environ.get("RECOVERAI_BUILD"))
