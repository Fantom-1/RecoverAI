"""Evidence-only classification. No model or execution authority."""
from collections import defaultdict
from datetime import datetime

TYPES = {
    "TIMEOUT": {"TimeoutError","ReadTimeout","ConnectTimeout","READ_DEADLINE","TIMEOUT"},
    "INVALID_OUTPUT": {"ValidationError","JSONDecodeError","INVALID_OUTPUT"},
    "MODEL_ERROR": {"MODEL_ERROR","MODEL_RATE_LIMIT"},
    "STATE_ERROR": {"STATE_ERROR","CHECKPOINT_MISMATCH"},
    "TOOL_ERROR": {"TOOL_ERROR"},
    "EXTERNAL_DEPENDENCY_ERROR": {"DEPENDENCY_UNAVAILABLE","EXTERNAL_DEPENDENCY_ERROR"},
}


def diagnose(rows):
    failed = [e for e in rows if e["kind"].endswith(".failed")]
    groups = defaultdict(list)
    for e in failed:
        if e.get("node_id") and e.get("occurred_at"):
            groups[(e["node_id"], e.get("error_code"))].append(e)
    loop = []
    for group in groups.values():
        ordered = sorted(group, key=lambda e: datetime.fromisoformat(e["occurred_at"]))
        for i in range(2, len(ordered)):
            elapsed = datetime.fromisoformat(ordered[i]["occurred_at"]) - datetime.fromisoformat(ordered[i-2]["occurred_at"])
            if elapsed.total_seconds() <= 60:
                loop = ordered[i-2:i+1]
                break
        if loop:
            break
    if loop:
        kind = "RETRY_LOOP"
        evidence = [e["event_id"] for e in loop]
    elif failed:
        e = next((e for e in reversed(failed) if e["kind"] == "node.failed"), failed[-1])
        kind = next((k for k, codes in TYPES.items()
                     if e.get("error_class") in codes or e.get("error_code") in codes), "UNKNOWN")
        evidence = [e["event_id"]]
    else:
        kind, evidence = "UNKNOWN", []
    return {"failure_type": kind, "evidence": evidence, "rule_version": "1",
            "confidence": "low" if kind == "UNKNOWN" else "medium",
            "explanation": "No recognised failure evidence." if kind == "UNKNOWN" else
                           f"Recorded events match the {kind} classification.",
            "suggested_action": "Inspect the failed step and reconcile any external writes.",
            "recovery_allowed": False}
