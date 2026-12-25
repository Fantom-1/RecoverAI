"""Stable native recovery gate; never consume advisory diagnosis output."""
TIMEOUT_CODES = frozenset({"TimeoutError", "ReadTimeout", "ConnectTimeout", "READ_DEADLINE", "TIMEOUT"})


def native_timeout_evidence(rows):
    """Require exactly one failed node and a matching failed run, both explicit timeouts."""
    failed = [row for row in rows if row["kind"].endswith(".failed")]
    return ([row["kind"] for row in failed] == ["node.failed", "run.failed"]
            and all(row.get("error_code") in TIMEOUT_CODES
                    and row.get("error_class") in TIMEOUT_CODES for row in failed))
