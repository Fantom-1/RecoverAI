"""Versioned evidence-only diagnosis and advisory planning, with no execution authority."""
from collections import defaultdict, deque
from datetime import datetime
import re

from .native_gate import native_timeout_evidence, TIMEOUT_CODES
from .projection import project_trace
from .runtime import RUNTIME_PATTERN

TYPES = {
    "TIMEOUT": TIMEOUT_CODES,
    "INVALID_OUTPUT": {"ValidationError", "JSONDecodeError", "INVALID_OUTPUT"},
    "MODEL_ERROR": {"MODEL_ERROR", "MODEL_RATE_LIMIT"},
    "STATE_ERROR": {"STATE_ERROR", "CHECKPOINT_MISMATCH"},
    "TOOL_ERROR": {"TOOL_ERROR"},
    "EXTERNAL_DEPENDENCY_ERROR": {"DEPENDENCY_UNAVAILABLE", "EXTERNAL_DEPENDENCY_ERROR"},
}
EXPLANATIONS = {
    "TIMEOUT": "A recorded failure matches a timeout signal. The dependency may have exceeded a deadline; completion is unknown.",
    "INVALID_OUTPUT": "A recorded failure matches an output validation or parsing signal. Inspect the output contract.",
    "MODEL_ERROR": "A recorded failure matches a model-service error signal. Inspect the model request and service status.",
    "STATE_ERROR": "A recorded failure matches a state or checkpoint error signal. Inspect state compatibility.",
    "TOOL_ERROR": "A recorded failure matches a tool error signal. Inspect the tool contract and result.",
    "EXTERNAL_DEPENDENCY_ERROR": "A recorded failure matches a dependency-availability signal. Inspect the dependency independently.",
    "RETRY_LOOP": "Three distinct sequential failures of one node with the same classification occurred within 60 seconds. This may indicate a retry loop; retry intent is unknown.",
    "UNKNOWN": "The recorded evidence does not establish a single recognized failure category.",
}


def categories(row):
    return {kind for kind, codes in TYPES.items()
            if row.get("error_code") in codes or row.get("error_class") in codes}


def repetition(rows):
    """Require distinct, nonoverlapping attempts; reset after success or overlap."""
    active = defaultdict(set)
    recent = defaultdict(lambda: deque(maxlen=3))
    seen = set()
    overlapping = set()
    for row in rows:
        kind = row["kind"]
        if not kind.startswith("node."):
            continue
        node, attempt = row["node_id"], row["attempt_id"]
        if kind == "node.started":
            if active[node] or attempt in seen:
                recent[node].clear()
                overlapping.update(active[node] | {attempt})
            active[node].add(attempt)
            seen.add(attempt)
        elif kind in ("node.completed", "node.skipped"):
            active[node].discard(attempt)
            recent[node].clear()
        elif kind == "node.failed":
            valid = active[node] == {attempt} and attempt not in overlapping
            active[node].discard(attempt)
            kinds = categories(row)
            if not valid or len(kinds) != 1:
                recent[node].clear()
                continue
            group = recent[node]
            if group and categories(group[-1]) != kinds:
                group.clear()
            group.append(row)
            if len(group) == 3:
                times = [datetime.fromisoformat(e["occurred_at"]) for e in group]
                if times == sorted(times) and (times[-1] - times[0]).total_seconds() <= 60:
                    return list(group)
    return []


def diagnose(rows):
    graph = project_trace(rows)
    failed = [e for e in rows if e["kind"].endswith(".failed")]
    nodes = [e for e in failed if e["kind"] == "node.failed"]
    kinds = set().union(*(categories(e) for e in failed))
    uncertainties = []
    if not graph["complete"]:
        uncertainties.append("Trace is incomplete or not eligible as native recovery evidence.")
    if len(kinds) > 1:
        uncertainties.append("Recorded failure signals conflict; no single category is established.")
    if any(not categories(e) for e in failed):
        uncertainties.append("Some failure signals are unrecognized.")
    if len(nodes) > 1:
        uncertainties.append("Multiple failed attempts are recorded; a unique root cause is not established.")
    if failed and not nodes:
        uncertainties.append("Only a run-level failure is recorded; the failing step is unknown.")
    if failed:
        uncertainties.append("External action completion and side effects are not established by failure events.")
    if not failed:
        uncertainties.append("No explicit failure event is recorded.")

    loop = repetition(rows) if len(kinds) == 1 and graph["complete"] else []
    kind = "RETRY_LOOP" if loop else next(iter(kinds)) if len(kinds) == 1 else "UNKNOWN"
    relevant = loop or (failed if len(kinds) > 1 else nodes or failed)
    # Keep evidence links bounded. Include a run-level recognized signal when
    # the node signal is unknown, so classification is always supported.
    if kind in TYPES and not any(kind in categories(e) for e in relevant):
        relevant = relevant + [e for e in failed if kind in categories(e)]
    if len(relevant) > 12:
        # Preserve at least one reference for every category, even if its
        # supporting event is in the middle of a long trace.
        mandatory = {next(e["event_id"] for e in relevant if k in categories(e))
                     for k in kinds if any(k in categories(e) for e in relevant)}
        selected = set(mandatory)
        for event in relevant:
            if len(selected) == 12:
                break
            selected.add(event["event_id"])
        relevant = [e for e in relevant if e["event_id"] in selected]
        uncertainties.append("Evidence list is bounded; additional failure events are available in the trace.")
    refs = [e["event_id"] for e in relevant]
    details = [{"event_id": e["event_id"], "kind": e["kind"],
                "node_id": e.get("node_id"), "attempt_id": e.get("attempt_id"),
                "recognized_categories": sorted(categories(e))} for e in relevant]
    confidence = ("medium" if kind != "UNKNOWN" and graph["complete"] and nodes
                  and all(len(categories(e)) == 1 for e in failed)
                  and (len(nodes) == 1 or kind == "RETRY_LOOP") else "low")

    candidate = bool(rows and graph["complete"] and graph["status"] == "failed"
                     and rows[0]["framework"] == "langgraph"
                     and re.fullmatch(RUNTIME_PATTERN, rows[0]["framework_version"])
                     and graph["checkpoints"] and native_timeout_evidence(rows))
    actions = []

    def recommend(action, rationale, preconditions, risks):
        actions.append({"action": action, "rationale": rationale,
                        "preconditions": preconditions, "potential_side_effects": risks,
                        "evidence": refs, "execution_authorized": False})

    if graph["status"] == "completed":
        recommend("STOP", "The run has a completed terminal event; do not replay historical failures.",
                  ["Review final outcome if needed."], [])
    elif not graph["complete"]:
        recommend("INSPECT_TRACE", "Resolve incomplete or observation-only evidence before considering recovery.",
                  ["Inspect trace integrity, missing events and framework capabilities."], [])
    else:
        recommend("INSPECT_TRACE", "Inspect the recorded failure and preserved state without changing execution.",
                  ["Compare evidence with the workflow and dependency behavior."], [])
    if failed and graph["status"] != "completed":
        recommend("RECONCILE_EXTERNAL_EFFECTS", "Failure does not prove that external operations did not complete.",
                  ["Verify external effects with independent records before considering a retry."],
                  ["Replaying an uncertain write could duplicate an external action."])
    if candidate:
        recommend("REQUEST_NATIVE_REVIEW", "Recorded trace matches the narrow native checkpoint review boundary.",
                  ["Validate live checkpoint, runtime, pending node and read-only effects.",
                   "Obtain explicit human approval and revalidate at dispatch."],
                  ["Resuming may repeat work; any unknown or write effect blocks native replay."])

    return {"failure_type": kind, "evidence": refs, "evidence_details": details,
            "rule_version": "2", "confidence": confidence,
            "explanation": EXPLANATIONS[kind], "probable_root_cause": EXPLANATIONS[kind],
            "uncertainties": uncertainties, "trace_status": graph["status"],
            "trace_complete": graph["complete"], "trace_issues": graph["issues"],
            "suggested_action": actions[-1]["rationale"],
            "recommendations": actions, "native_review_candidate": candidate,
            "recovery_allowed": False}
