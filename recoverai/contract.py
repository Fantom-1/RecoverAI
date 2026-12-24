"""Validate the version-one wire contract without optional date-validator imports."""
import json
import re
from datetime import datetime
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

schema = json.loads((Path(__file__).resolve().parent / "contracts/event.schema.json").read_text(encoding="utf8"))
checker = FormatChecker()


@checker.checks("date-time", raises=ValueError)
def utc_timestamp(value):
    if not isinstance(value, str):
        return True
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z", value):
        return False
    datetime.fromisoformat(value)
    return True


validator = Draft202012Validator(schema, format_checker=checker)
